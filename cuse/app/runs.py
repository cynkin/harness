"""The sessions the app knows: running ones on their threads, finished ones from their logs.

A run is loop.run on its own thread with its own cancel event. Its session's listener fans every
event out to the stream (Hub). The person's notes go into ctx.state["inbox"], which the loop
reads before each model call. At most MAX_RUNNING runs go at once.
"""
from __future__ import annotations

import inspect
import json
import queue
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import config as config_mod, loop, undo
from ..config import EFFORTS, MODES, Config, load as load_config
from ..live_output import ShellStream, known_keys
from ..session import Session
from .approver import AppApprover, Requests

MAX_RUNNING = 3
STOP_WAIT = 5.0             # seconds a stopping run gets to close its browsers and write its end
# MAX_RUNNING and STOP_WAIT are the defaults of server.runs_at_once and run.stop_wait in
# Settings › Limits, read when they are used.
FINAL = ("done", "doubted", "gave_up", "stopped", "error", "out_of_budget", "plan")

def untrusted_for_prompt(cfg, workdir) -> list[dict]:
    """What the project file carries that is off (config.untrusted), as the trust prompt shows
    it: kind, status, every command in full, the content now, what was trusted before and the
    digest the person's click must match (so a file changed after it was shown is not granted)."""
    from .. import trust
    out = []
    for u in getattr(cfg, "untrusted", None) or []:
        try:
            now, sha = trust.canonical(u["value"]), trust.digest(u["kind"], u["value"])
        except (ValueError, TypeError):
            now, sha = "", ""
        out.append({"kind": u["kind"], "status": u["status"], "commands": list(u.get("commands") or []),
                    "content": now[:trust.TEXT_CHARS], "digest": sha,
                    "before": trust.before(cfg.root, workdir, u["kind"]) if u["status"] == "changed" else "",
                    "folder": str(workdir)})
    return out

OPTIONS = ("mode", "driver", "workdir", "toolsets", "browser", "effort", "sign_ins", "admin", "bot_checks", "profile", "plan",
           "from_phone")
# From a paired phone or the Telegram channel (docs/designs/mobile.md, Start level): a new goal
# takes only these options; resume and follow-up drop the PC's ticks for that launch, and every
# launch runs in `ask` mode at the widest (a stricter mode is kept).
PHONE_START = ("workdir", "toolsets")
PHONE_DROPS = ("sign_ins", "admin", "bot_checks")
PHONE_MODE = "ask"


def from_full_phone() -> bool:
    """True while the phone router (phone_router.py) runs a handler for a Full-level phone: the run
    is marked from_phone (the gate takes no site, place or file from its words) but keeps every
    option, unlike `phone=True`. Only the router sets the context variable; the desktop server never."""
    try:
        from . import phone_router
    except Exception:  # noqa: BLE001
        return False
    return phone_router.CURRENT_DEVICE.get() is not None


def _proof_checked() -> bool:
    """True while the phone router runs a handler after a good phone-password proof (or a live grant)."""
    try:
        from . import phone_router
    except Exception:  # noqa: BLE001
        return False
    return bool(phone_router.PROOF_CHECKED.get())


def guard_full_phone(cfg: Config, options: dict) -> None:
    """The check the router cannot skip (phone-app.md, 3): from a Full-level phone, the EFFECTIVE
    run (settings, profile and options together) in goal mode, or with the administrator or the
    sign-ins tick, needs the phone password, proven for this request. Refused 428: the router turns
    it into the 428 body with the salt. The desktop (no phone context) is never limited here."""
    if not from_full_phone() or _proof_checked():
        return
    why = ("goal mode" if getattr(cfg, "mode", "") == "goal" else
           "the administrator tick" if options.get("admin") is True else
           "the sign-ins tick" if options.get("sign_ins") is True else "")
    if why:
        raise Refused(f"This run uses {why}: it needs the phone password.", 428)


def _phone_mode(cfg: Config) -> None:
    """A launch from a phone: `ask` mode, or the settings' own when it is stricter (plan)."""
    if cfg.mode not in MODES or MODES.index(cfg.mode) > MODES.index(PHONE_MODE):
        cfg.mode = PHONE_MODE


class Deltas:
    """A run's streamed reply onto the stream as {"type": "delta", session, kind, text}, at most
    RATE messages a second: pieces of the same kind that arrive sooner are joined (O1)."""

    RATE = 20

    def __init__(self, hub, sid: str, clock=time.monotonic):
        self.hub, self.sid, self.clock = hub, sid, clock
        self.kind, self.text, self.last = "", "", -1e9
        self.lock = threading.Lock()

    def __call__(self, d: dict) -> None:
        kind = d.get("kind") or "text"
        text = d.get("text") or ""
        if kind == "tool":              # the UI shows "calling <tool>", not the argument pieces
            text = d.get("name") or ""
        with self.lock:
            if kind != self.kind:
                self._send()
                self.kind = kind
            self.text = text if kind == "tool" else self.text + text
            if self.clock() - self.last >= 1 / self.RATE:
                self._send()

    def _send(self) -> None:
        if self.kind and self.text:
            self.hub.publish({"type": "delta", "session": self.sid, "kind": self.kind, "text": self.text})
            self.last = self.clock()
        self.text = ""


def _research(hub, sid: str, box: dict, message: dict) -> None:
    """A crawl's progress (research-pane.md 1): kept as the newest for the pane's digest and
    published for display. Never written to the session's events."""
    if message.get("id"):
        box.setdefault("progress", {})[message["id"]] = {**message, "t": box.get("progress", {}).get(
            message["id"], {}).get("t") or time.time()}
    hub.publish({"type": "research", "session": sid, "kind": message.get("kind"), "id": message.get("id"),
                 "progress": message})


def report(events: list[dict]) -> str:
    """A run as Markdown: goal, plan, one line per step, the answer, the facts line."""
    goal = next((e.get("goal", "") for e in events if e["type"] == "start"), "")
    plan = next((e["args"].get("steps") for e in reversed(events) if e["type"] == "tool"
                 and e.get("name") == "update_plan" and isinstance(e.get("args"), dict)), None) or []
    lines = [f"# {goal or 'Run'}", ""]
    if plan:
        lines += ["## Plan", ""] + [f"{i}. [{'x' if s.get('status') in ('done', 'completed') else ' '}] {s.get('text', '')}"
                                    for i, s in enumerate(plan, 1)] + [""]
    lines += ["## Steps", ""]
    for e in events:
        if e["type"] == "tool" and e.get("name") not in ("update_plan", "finish"):
            args = e.get("args") if isinstance(e.get("args"), dict) else {}
            what = next((str(args[k]) for k in ("path", "command", "url", "query", "text") if args.get(k)), "")
            first = " ".join(re.sub(r"</?data>", " ", str(e.get("content") or "")).split())[:160]
            mark = "" if e.get("ok", True) else " (failed)"
            lines.append(f"- `{e.get('name')}` {what[:120]}{mark}: {first}".rstrip(": "))
        elif e["type"] == "user" and e.get("from_person"):
            lines.append(f"- You: {' '.join(str(e.get('content') or '').split())[:300]}")
        elif e["type"] == "checkpoint":
            lines.append(f"- Checkpoint: {e.get('label', '')}")
    end = next((e for e in reversed(events) if e["type"] == "end"), None)
    if end:
        usage = end.get("usage") or {}
        tokens = int(usage.get("prompt", 0)) + int(usage.get("completion", 0))
        cost = f", ${float(usage['cost']):.4f}" if usage.get("cost") is not None else ""
        lines += ["", "## Answer", "", str(end.get("answer") or "(no answer)"), "",
                  f"*{end.get('status')}, checked: {end.get('verified') or 'no'}, {end.get('steps', 0)} steps, "
                  f"{end.get('seconds', 0)} s, {tokens} tokens{cost}*"]
    return "\n".join(lines) + "\n"


class Refused(Exception):
    """A request the registry will not do; `status` is the HTTP status that says why."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def _limit(key: str, default):
    """[limits] `key` (cuse/limits.py, floor and ceiling applied) when the current config sets it,
    else `default`, the module constant: no setting behaves as before."""
    from .. import limits
    cfg = limits.current()
    table = getattr(cfg, "limits", None)
    if isinstance(table, dict) and key in table:
        got = limits.get(cfg, key)
        return default if got is None else got
    return default


class Hub:
    """The stream's subscribers: each gets its own queue of messages. None ends a subscription."""

    def __init__(self):
        self.queues: list[queue.Queue] = []
        self.lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        q = queue.Queue()
        with self.lock:
            self.queues.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self.queues:
                self.queues.remove(q)

    def publish(self, message: dict) -> None:
        with self.lock:
            for q in self.queues:
                q.put(message)

    def close(self) -> None:
        with self.lock:
            for q in self.queues:
                q.put(None)
            self.queues.clear()


@dataclass
class Live:
    session: Session
    cancel: threading.Event
    inbox: queue.Queue
    thread: threading.Thread | None = None
    options: dict = field(default_factory=dict)
    pause: threading.Event = field(default_factory=threading.Event)     # set: wait between steps
    control: dict = field(default_factory=dict)     # loop.Run.control: in_call, a compaction asked for
    running: dict = field(default_factory=dict)     # call id -> stop, for the commands going now (live-view.md A)
    secrets: list = field(default_factory=list)     # the goal secrets the loop typed: masked in live output
    boards: dict = field(default_factory=dict)      # "board": the run's task board, once a task starts
    pane: dict = field(default_factory=dict)        # "page": a hidden/isolated tab the browser pane may show
    research: dict = field(default_factory=dict)    # research-pane.md: "crawls" id -> Control, "progress" id -> newest


class Runs:
    """`config` makes a fresh Config for each run (settings may change between runs); `inject`
    gives extra loop.run arguments (tests hand in a scripted driver, a gate and a checker)."""

    def __init__(self, hub: Hub, config=None, inject=None, max_running: int | None = None):
        self.hub = hub
        self.config = config or load_config
        self.inject = inject or (lambda: {})
        self._max_running = max_running     # None: server.runs_at_once at each start
        self.live: dict[str, Live] = {}
        self.lock = threading.Lock()
        self.requests = Requests(self._request_changed)

    @property
    def max_running(self) -> int:
        if self._max_running is not None:
            return self._max_running
        return max(1, int(_limit("server.runs_at_once", MAX_RUNNING)))

    @property
    def root(self) -> Path:
        return Path(self.config().root) / "runs" / "sessions"

    # ---- the stream

    def _request_changed(self, session: str, what: str, request) -> None:
        if what == "request":
            self.hub.publish({"type": "request", "session": session, "request": request.body})
        else:
            self.hub.publish({"type": "settled", "session": session, "id": request.id})
        self.hub.publish(self.status_message(session))

    def status_message(self, sid: str) -> dict:
        """The stream's status message: the status and the seconds spent paused so far."""
        status = self.status(sid)
        return {"type": "status", "session": sid, "status": status,
                "paused_seconds": self.paused_seconds(sid, status=status)}

    def paused_seconds(self, sid: str, events: list[dict] | None = None, status: str | None = None) -> float:
        """Seconds between `pause {on: true}` and the next `pause {on: false}`; a pause still
        open counts up to now while the run is paused, or up to the session's `end` event."""
        try:
            events = self.events(sid) if events is None else events
        except (Refused, OSError):
            return 0.0
        total, since = 0.0, None
        for e in events:
            if e.get("type") == "end" and since is not None and isinstance(e.get("t"), (int, float)):
                total += max(0.0, e["t"] - since)       # a pause left open when the run ended
                since = None
                continue
            if e.get("type") != "pause" or not isinstance(e.get("t"), (int, float)):
                continue
            if e.get("on") and since is None:
                since = e["t"]
            elif not e.get("on") and since is not None:
                total += max(0.0, e["t"] - since)
                since = None
        if since is not None and (status or self.status(sid)) == "paused":
            total += max(0.0, time.time() - since)
        return round(total, 1)

    def hello(self) -> list[dict]:
        """What a newly connected stream is told first: the live runs and their open requests."""
        out = [self.status_message(sid) for sid in list(self.live)]
        for sid in list(self.live):
            out += [{"type": "request", "session": sid, "request": r} for r in self.requests.pending(sid)]
        return out

    # ---- starting, stopping, resuming

    def start(self, goal: str, options: dict | None = None, phone: bool = False) -> str:
        """A new run. `phone`: sent from a paired phone or the Telegram channel; only PHONE_START
        options are taken, the run is marked from_phone (its start event, so the gate's
        person_texts leaves its goal out) and runs in `ask` mode at the widest."""
        goal = str(goal or "").strip()
        if not goal:
            raise Refused("Give a goal.", 400)
        if phone:
            options = {k: v for k, v in (options or {}).items() if k in PHONE_START}
        goal = self._command(goal, options)
        options = {k: v for k, v in (options or {}).items() if k in OPTIONS and v not in (None, "")}
        if options.get("from_phone") is not True:
            options.pop("from_phone", None)     # kept by a retry of a phone's goal (stricter only)
        if from_full_phone():                   # the phone app at the Full level: marked, nothing else limited
            options["from_phone"] = True
        cfg = self._configure(self._settings(options), options)          # checks the options first
        guard_full_phone(cfg, options)
        if phone:
            _phone_mode(cfg)
            options.update(from_phone=True, mode=cfg.mode)
        with self.lock:
            self._room()
            session = Session.new(goal, root=Path(cfg.root) / "runs" / "sessions")
            (session.dir / "app.json").write_text(json.dumps(options), encoding="utf-8")
            self._describe(session, cfg, options)
            self._launch(session, cfg, options)
        return session.id

    def resume(self, sid: str, phone: bool = False) -> None:
        """Carry a stopped run on. `phone`: from a paired phone; this launch has none of the PC's
        ticks and runs in `ask` mode at the widest (app.json is not changed)."""
        with self.lock:
            if self.running(sid):
                raise Refused("That run is still going.")
            session = self._load(sid)
            options = self._options(sid)
            if phone:
                options = {k: v for k, v in options.items() if k not in PHONE_DROPS}
            cfg = self._configure(self._settings(options), options)
            guard_full_phone(cfg, options)
            if phone:
                _phone_mode(cfg)
            self._room()
            self._launch(session, cfg, options)

    def stop(self, sid: str, wait: float = 0.0) -> bool:
        live = self.live.get(sid)
        if live is None:
            return False
        live.cancel.set()
        self.requests.cancel(sid)
        if wait and live.thread:
            live.thread.join(wait)
        return True

    def stop_all(self, wait: float | None = None) -> None:
        """Stop every run and give each a moment to close what it opened (loop's own close)."""
        if wait is None:
            wait = float(_limit("run.stop_wait", STOP_WAIT))
        lives = list(self.live.values())
        for live in lives:
            live.cancel.set()
            self.requests.cancel(live.session.id)
        deadline = time.monotonic() + wait
        for live in lives:
            if live.thread:
                live.thread.join(max(0.0, deadline - time.monotonic()))

    def stop_call(self, sid: str, call: str) -> None:
        """End one command of a running run: the process tree that call started, by its id."""
        live = self.live.get(sid)
        if live is None:
            raise Refused("That run is not going.")
        stop = live.running.get(call)
        if stop is None:
            raise Refused("That command is not running.")
        stop()

    def message(self, sid: str, text: str, from_phone: bool = False) -> None:
        """A note to a going run. From a paired phone it is marked so (loop.read_inbox): the
        person's words, but never the ones the gate takes to name a place or a file."""
        text = str(text or "").strip()
        from_phone = from_phone or from_full_phone()      # a Full phone's notes are marked too
        if not text:
            raise Refused("Write a note.", 400)
        live = self.live.get(sid)
        if live is None:
            raise Refused("That run is not going; resume it first.")
        live.inbox.put({"text": text, "from_phone": True} if from_phone else text)

    # ---- pause, checkpoint, rewind, follow-up (docs/designs/app-controls.md)

    def pause(self, sid: str, on: bool = True) -> None:
        """Pause (on) or resume (off) a going run between steps; a call under way finishes first."""
        live = self.live.get(sid)
        if live is None or not self.running(sid):
            raise Refused("That run is not going.")
        if live.pause.is_set() == on:
            return
        (live.pause.set if on else live.pause.clear)()
        live.session.append("pause", on=on)
        self.hub.publish(self.status_message(sid))

    def checkpoint(self, sid: str, label: str = "") -> dict:
        """A named point in the run, with the file backups made so far (undo.mark)."""
        live = self.live.get(sid)
        session = live.session if live else self._load(sid)
        return undo.checkpoint(session, label)

    def rewind(self, sid: str, seq: int) -> dict:
        """Put back every file backup made after checkpoint `seq`, then fork the session up to
        it. The old session is kept. Clicks, messages and commands already run are not undone."""
        if sid in self.live:
            raise Refused("Stop the run before rewinding it.")
        session = self._load(sid)
        try:
            fork, restored = undo.rewind(session, seq)
        except ValueError as e:
            raise Refused(str(e), 404)
        (fork.dir / "app.json").write_text(json.dumps(self._options(sid)), encoding="utf-8")
        return {"id": fork.id, "restored": restored}

    def from_prompt(self, sid: str, seq: int, action: str, text: str | None = None) -> dict:
        """Branch, Retry or Edit at one of the person's prompts (docs/designs/app.md, "Per-prompt
        actions"). The run is forked to just before that prompt; the original is kept. branch
        makes the fork and runs nothing (the page puts the prompt in its box); retry sends the same
        prompt again; edit sends `text`. At the first prompt (the goal) there is nothing before it:
        retry and edit start a new run with the same settings, branch returns no id. Files the run
        changed are not put back (rewind to a checkpoint does that)."""
        if action not in ("branch", "retry", "edit"):
            raise Refused("Unknown action.", 400)
        if sid in self.live:
            raise Refused("Stop the run first.")
        session = self._load(sid)
        events = session.events()
        at = next((e for e in events if e["seq"] == seq), None)
        if at is None or not (at["type"] == "start" or (at["type"] == "user" and at.get("follow_up"))):
            raise Refused("That is not one of your prompts.", 404)
        original = at.get("goal") if at["type"] == "start" else (at.get("request") or at.get("content") or "")
        prompt = str(text if action == "edit" else original or "").strip()
        if action != "branch" and not prompt:
            raise Refused("Write the prompt.", 400)
        options = self._options(sid)
        if at["type"] == "start":
            if action == "branch":
                return {"id": None, "text": prompt}
            return {"id": self.start(prompt, options), "text": prompt}
        before = max(e["seq"] for e in events if e["seq"] < seq)
        fork = session.fork(before)
        (fork.dir / "app.json").write_text(json.dumps(options), encoding="utf-8")
        if action != "branch":
            self.follow_up(fork.id, prompt)
        return {"id": fork.id, "text": prompt}

    def _command(self, text: str, options: dict | None = None) -> str:
        """`/name args` typed in the composer: a custom command becomes the request (parity F2)."""
        if not text.startswith("/"):
            return text
        from .. import commands as custom
        cfg = config_mod.load()
        workdir = (options or {}).get("workdir") or self.workdir(cfg)
        expanded, c = custom.resolve(text, cfg.root, workdir)
        return expanded if c is not None else text

    def follow_up(self, sid: str, text: str, effort: str | None = None, mode: str | None = None,
                  phone: bool = False) -> None:
        """Carry a finished, stopped or forked run on with the person's next request. `effort`
        sets the driver's effort and `mode` this task's permission mode, for this turn and the
        ones after (kept in app.json). A mode is checked exactly as for a new run (_configure:
        a known mode, and never wider than a project file allows).

        `phone`: from a paired phone. No effort or mode is taken; this launch has none of the PC's
        ticks and runs in `ask` mode at the widest; the request is marked from_phone (the gate's
        person_texts leaves it out); and a run whose last turn ended in a plan stays in plan mode,
        so a phone can change a plan but never approve it."""
        text = self._command(str(text or "").strip())
        if not text:
            raise Refused("Write the next request.", 400)
        if phone:
            effort = mode = None
        with self.lock:
            if self.running(sid):
                raise Refused("That run is still going; send a note instead.")
            session = self._load(sid)
            options = self._options(sid)
            if phone:
                options = {k: v for k, v in options.items() if k not in PHONE_DROPS}
            if effort not in (None, ""):
                options["effort"] = effort
            if mode not in (None, ""):
                options["mode"] = mode
            cfg = self._configure(self._settings(options), options)
            guard_full_phone(cfg, options)
            if phone:
                _phone_mode(cfg)
            if effort not in (None, "") or mode not in (None, ""):
                (self.dir(sid) / "app.json").write_text(json.dumps(options), encoding="utf-8")
            self._room()
            undo.auto_checkpoint(session, cfg, text)         # run.auto_checkpoint: rewind can come back here
            ends = [e for e in session.events() if e.get("type") == "end"]
            keep_plan = phone and bool(ends) and ends[-1].get("status") == "plan"
            self._launch(session, cfg, options, follow_up=text, phone=phone, keep_plan=keep_plan)

    # ---- artifacts and export

    FILE_TOOLS = ("write_file", "edit_file", "download")
    IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp")

    def artifacts(self, sid: str) -> list[dict]:
        """Files the run created or wrote (file tools' data.path), files it backed up, and the
        pictures in its session folder; each once, with size and whether it still exists."""
        folder = self.dir(sid)
        found: dict[str, str] = {}
        for e in self.events(sid):
            if e["type"] == "tool" and e.get("ok") and e.get("name") in self.FILE_TOOLS:
                path = (e.get("data") or {}).get("path") if isinstance(e.get("data"), dict) else None
                if path:
                    found.setdefault(str(Path(path).resolve()), e["name"])
        for c in undo.changes(folder):
            for p in list(c.get("kept") or {}) + list(c.get("not_kept") or []):
                found.setdefault(str(Path(p).resolve()), "backup")
        for p in sorted(folder.rglob("*")):
            if p.suffix.lower() in self.IMAGES and "backup" not in p.relative_to(folder).parts:
                found.setdefault(str(p.resolve()), "screenshot")
        out = []
        for path, how in found.items():
            p = Path(path)
            exists = p.is_file()
            out.append({"path": path, "name": p.name, "how": how, "exists": exists,
                        "size": p.stat().st_size if exists else None,
                        "image": p.suffix.lower() in self.IMAGES})
        return out

    def export(self, sid: str, fmt: str = "md") -> dict:
        """{filename, kind, content}: the log as JSON lines' list, or a Markdown report."""
        events = self.events(sid)
        if fmt == "json":
            return {"filename": f"{sid}.json", "kind": "application/json",
                    "content": json.dumps(events, ensure_ascii=False, indent=1, default=str)}
        if fmt != "md":
            raise Refused("format must be md or json.", 400)
        return {"filename": f"{sid}.md", "kind": "text/markdown", "content": report(events)}

    def running(self, sid: str) -> bool:
        live = self.live.get(sid)
        return bool(live and live.thread and live.thread.is_alive())

    def _room(self) -> None:
        if sum(self.running(s) for s in list(self.live)) >= self.max_running:
            raise Refused(f"{self.max_running} tasks are already running, the most at once. "
                          "Stop one or wait for one to finish.", 429)

    def _settings(self, options: dict) -> Config:
        """The settings for a run in its working folder: the home file, narrowed by the folder's
        project file (config.load(workdir=...)); what it tried to widen is in cfg.ignored."""
        cfg = self.config()
        if "workdir" in inspect.signature(self.config).parameters:
            wd = options.get("workdir")
            folder = Path(str(wd)) if wd else self.workdir(cfg)
            if folder.is_dir():
                home, cfg = cfg, self.config(workdir=folder.resolve())
                # What the project file narrowed, so a run's own choices cannot widen it again.
                cfg.app_narrowed = {"mode": cfg.mode if MODES.index(cfg.mode) < MODES.index(home.mode) else None,
                                    "toolsets": set(cfg.toolsets) if set(cfg.toolsets) != set(home.toolsets) else None}
        return cfg

    def _configure(self, cfg: Config, options: dict) -> Config:
        """The run's own Config: the settings with this run's choices on top."""
        if "profile" in options:            # first: the run's own choices below override it
            from .. import profiles
            try:
                profiles.apply(cfg, str(options["profile"]),
                               Path(str(options["workdir"])) if options.get("workdir") else None)
            except profiles.ProfileError as e:
                raise Refused(str(e), 400) from None
        if "mode" in options:
            if options["mode"] not in MODES:
                raise Refused(f"mode must be one of {', '.join(MODES)}.", 400)
            narrowed = getattr(cfg, "app_narrowed", {})
            if narrowed.get("mode") and MODES.index(options["mode"]) > MODES.index(narrowed["mode"]):
                cfg.ignored.append(f"the run's mode {options['mode']!r} (the project file sets {narrowed['mode']!r})")
            else:
                cfg.mode = options["mode"]
        if "driver" in options:
            spec = str(options["driver"])
            if spec.partition(":")[0] not in cfg.providers or not spec.partition(":")[2]:
                raise Refused(f"No provider for the model {spec!r}.", 400)
            cfg.models["driver"] = [spec]
        if "toolsets" in options:
            if not isinstance(options["toolsets"], list):
                raise Refused("toolsets must be a list.", 400)
            wanted = [str(t) for t in options["toolsets"]]
            allowed = getattr(cfg, "app_narrowed", {}).get("toolsets")
            if allowed is not None:
                cfg.ignored += [f"the run's tool set {t!r} (not in the project file)" for t in wanted if t not in allowed]
                wanted = [t for t in wanted if t in allowed]
            cfg.toolsets = wanted
        if "browser" in options:
            if options["browser"] not in ("own", "everyday", "headless", "hidden", "visible"):
                raise Refused("browser must be own, everyday, headless, hidden or visible.", 400)
            use = {"hidden": "headless", "visible": "own"}.get(options["browser"], options["browser"])
            cfg.browser["use"] = use
        if "effort" in options:
            if options["effort"] not in EFFORTS + ("default",):
                raise Refused(f"effort must be one of {', '.join(EFFORTS)} or default.", 400)
            if options["effort"] == "default":
                cfg.effort.pop("driver", None)
            else:
                cfg.effort["driver"] = options["effort"]
        if "workdir" in options and not Path(str(options["workdir"])).is_dir():
            raise Refused("The working folder does not exist.", 400)
        return cfg

    def _describe(self, session: Session, cfg: Config, options: dict) -> None:
        """Put the run's choices (mode, working folder, tool sets, model) into its `start` event.
        Only a session nothing else has written to yet: its log is the start line alone."""
        workdir = Path(options["workdir"]).resolve() if options.get("workdir") else self.workdir(cfg)
        start = {**session._events[0], "mode": cfg.mode, "workdir": str(workdir),
                 "toolsets": list(cfg.toolsets), "model": (cfg.chain("driver") or [None])[0],
                 "sign_ins": options.get("sign_ins") is True,
                 "admin": options.get("admin") is True,
                 "bot_checks": options.get("bot_checks") is True,
                 "plan": options.get("plan") is True,
                 "untrusted": untrusted_for_prompt(cfg, workdir),
                 "untrusted_line": config_mod.untrusted_line(cfg)}
        if options.get("from_phone") is True:   # gate.person_texts: this goal names no place or file
            start["from_phone"] = True
        line = json.dumps(start, ensure_ascii=False, default=str)
        (session.dir / "events.jsonl").write_text(line + "\n", encoding="utf-8")
        session._events[0] = json.loads(line)

    def _launch(self, session: Session, cfg: Config, options: dict, follow_up: str | None = None,
                phone: bool = False, keep_plan: bool = False) -> None:
        sid = session.id
        guard_full_phone(cfg, options)          # the last stop: no path to a run skips it
        live = Live(session, threading.Event(), queue.Queue(), options=options)
        approver = AppApprover(self.requests, sid, cfg.limit("approval_seconds"))
        session.listener = lambda e: self.hub.publish({"type": "event", "session": sid, "event": e})
        workdir = Path(options["workdir"]).resolve() if options.get("workdir") else self.workdir(cfg)
        marked = phone or from_full_phone()       # read here: the run's thread has no phone context
        deltas = Deltas(self.hub, sid)
        output = ShellStream(lambda m: self.hub.publish({"type": "shell", "session": sid, **m}),
                             secrets=live.secrets, keys=known_keys(cfg))

        def work():
            try:
                loop.run(session.goal, config=cfg, approver=approver, session=session,
                         state={"ask_user": approver.ask_user, "inbox": live.inbox, "pause": live.pause,
                                "on_delta": deltas, "control": live.control, "on_output": output,
                                "running": live.running, "secrets": live.secrets,
                                # Tick A (bridge.md 4): the person's own tick for this task only,
                                # in a browser they can see. Off unless the start says true.
                                "security_auto": options.get("sign_ins") is True,
                                # Tick B: administrator commands for this task (bridge.md 4).
                                "admin_auto": options.get("admin") is True,
                                # Tick D: solve CAPTCHAs and bot checks in this task (captcha.md).
                                "bot_checks_auto": options.get("bot_checks") is True,
                                "visible": cfg.browser.get("use") != "headless",
                                "scheduled": bool(options.get("scheduled")),
                                # A follow-up sent from a phone: its user event is marked from_phone.
                                "follow_up_from_phone": marked and follow_up is not None,
                                "board_box": live.boards,
                                "pane_box": live.pane,     # browser-pane.md: the hidden/isolated tab
                                # research-pane.md 1: a crawl's controls and its progress, live
                                "research_box": live.research,
                                "on_research": lambda m: _research(self.hub, sid, live.research, m),
                                "on_task": lambda row: self.hub.publish({"type": "task", "session": sid, "task": row})},
                         cancel=live.cancel, workdir=workdir, follow_up=follow_up,
                         # Plan mode is the first turn only; a follow-up (Approve, Change) has every tool.
                         # A phone's follow-up to a plan stays a plan (approving is for the PC).
                         plan=(options.get("plan") is True and follow_up is None) or keep_plan, **self.inject())
            except Exception as e:      # the loop's own errors end it; this is the unexpected rest
                session.append("end", status="error", answer=f"The run failed: {type(e).__name__}: {str(e)[:300]}",
                               steps=0, seconds=0, usage={}, verified="")
            finally:
                with self.lock:
                    if self.live.get(sid) is live:
                        del self.live[sid]
                self.hub.publish(self.status_message(sid))

        live.thread = threading.Thread(target=work, daemon=True, name=f"run-{sid}")
        self.live[sid] = live
        live.thread.start()
        self.hub.publish({**self.status_message(sid), "status": "running"})

    @staticmethod
    def workdir(cfg: Config) -> Path:
        """Where a run works when the person picked no folder: <home>/work."""
        path = Path(cfg.root) / "work"
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ---- reading sessions

    def dir(self, sid: str) -> Path:
        """The session's folder; Refused 404 for an id that is not one (or tries to escape)."""
        root = self.root.resolve()
        path = (root / str(sid)).resolve()
        if path.parent != root or not (path / "events.jsonl").is_file():
            raise Refused("No such session.", 404)
        return path

    def _load(self, sid: str) -> Session:
        self.dir(sid)
        return Session.load(sid, root=self.root)

    def _options(self, sid: str) -> dict:
        try:
            return dict(json.loads((self.dir(sid) / "app.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}

    def events(self, sid: str) -> list[dict]:
        live = self.live.get(sid)
        return live.session.events() if live else self._load(sid).events()

    def status(self, sid: str) -> str:
        if sid in self.live and (self.running(sid) or self.live[sid].thread is None):
            if sid in self.requests.sessions_waiting():
                return "waiting"
            return "paused" if self.live[sid].pause.is_set() else "running"
        try:
            events = self.events(sid)
        except (Refused, OSError):
            return "error"
        end = next((e for e in reversed(events) if e["type"] == "end"), None)
        parent = events[0].get("parent") if events else None
        if end is None and parent and parent in self.live and self.running(parent):
            return "running"            # a delegated child, run inside its parent's thread
        return end["status"] if end and end.get("status") in FINAL else "stopped"

    def summary(self, sid: str) -> dict:
        events = self.events(sid)
        start = events[0] if events else {}
        end = next((e for e in reversed(events) if e["type"] == "end"), None) if not self.running(sid) else None
        status = self.status(sid)
        return {"id": sid, "goal": start.get("goal", ""), "status": status,
                "paused_seconds": self.paused_seconds(sid, events, status),
                **self.details(sid, start),
                "started": start.get("t"), "ended": end and end.get("t"),
                "steps": end.get("steps") if end else sum(e["type"] == "assistant" for e in events),
                "seconds": end.get("seconds") if end else None,
                "cost": ((end or {}).get("usage") or {}).get("cost"),
                "verified": (end or {}).get("verified", ""),
                # delegated work is its own conversation (child-sessions.md): links both ways
                "parent": start.get("parent"), "children": [e["session"] for e in events if e["type"] == "child"]}

    def details(self, sid: str, start: dict | None = None) -> dict:
        """folder, mode, workdir, toolsets, model: from the start event (None for older sessions)."""
        if start is None:
            events = self.events(sid)
            start = events[0] if events else {}
        return {"folder": str(self.dir(sid)), **{k: start.get(k) for k in ("mode", "workdir", "toolsets", "model")}}

    def list(self, q: str = "") -> list[dict]:
        root = self.root
        if not root.is_dir():
            return []
        out, q = [], (q or "").lower().strip()
        for path in sorted(root.iterdir(), reverse=True):        # ids sort by time
            if not (path / "events.jsonl").is_file():
                continue
            try:
                row = self.summary(path.name)
            except (OSError, ValueError, Refused):
                continue
            if not q or q in row["goal"].lower():
                out.append(row)
        return out

    def delete(self, sid: str) -> None:
        path = self.dir(sid)
        if sid in self.live:
            raise Refused("Stop the run before removing it.")
        shutil.rmtree(path)

    # ---- changes and files

    def tasks(self, sid: str) -> list[dict]:
        from ..tools import tasks
        return tasks.rows(self.dir(sid))

    def task_act(self, sid: str, tid: int, act: str, text: str = "", from_phone: bool = False) -> dict:
        """The board's buttons: Message and Cancel, on a running session's task."""
        from ..tools import tasks
        live = self.live.get(sid)
        board = live.boards.get("board") if live else None
        t = board.tasks.get(int(tid)) if board else None
        if t is None or t["state"] in tasks.ENDED:
            raise Refused("that task is not running", 404)
        if act == "cancel":
            t["_stop"].set()
        else:
            # The person's own words, so they reach the child as the person's note; from a phone
            # (loop.read_inbox's dict form) they never name a place or a file to the gate.
            text = str(text or "")
            t["_inbox"].put({"text": text, "from_phone": True} if (from_phone or from_full_phone()) else text)
        return {"ok": True}

    def changes(self, sid: str) -> list[dict]:
        return [{"n": r["n"], "tool": r.get("tool", ""), "paths": list(r.get("kept") or {}) + list(r.get("not_kept") or []),
                 "when": r.get("time", ""), "undone": r.get("undone", "")}
                for r in undo.changes(self.dir(sid))]

    def undo(self, sid: str, n: int | None = None) -> list[str]:
        try:
            return undo.undo(self.dir(sid), n)
        except ValueError as e:
            raise Refused(str(e).replace(str(self.dir(sid)), "this session"), 404) from None

    def folders(self, sid: str) -> list[Path]:
        """The session's folder and its working folder: the places /file may read."""
        options = self._options(sid)
        folders = [self.dir(sid)]
        work = options.get("workdir") or self.details(sid).get("workdir")
        folders.append(Path(work).resolve() if work else (Path(self.config().root) / "work").resolve())
        return folders
