"""The sessions the app knows: running ones on their threads, finished ones from their logs.

A run is loop.run on its own thread with its own cancel event. Its session's listener fans every
event out to the stream (Hub). The person's notes go into ctx.state["inbox"], which the loop
reads before each model call. At most MAX_RUNNING runs go at once.
"""
from __future__ import annotations

import json
import queue
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import loop, undo
from ..config import Config, load as load_config
from ..session import Session
from .approver import AppApprover, Requests

MAX_RUNNING = 3
STOP_WAIT = 5.0             # seconds a stopping run gets to close its browsers and write its end
FINAL = ("done", "gave_up", "stopped", "error", "out_of_budget")
OPTIONS = ("mode", "driver", "workdir", "toolsets", "browser")


class Refused(Exception):
    """A request the registry will not do; `status` is the HTTP status that says why."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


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


class Runs:
    """`config` makes a fresh Config for each run (settings may change between runs); `inject`
    gives extra loop.run arguments (tests hand in a scripted driver, a gate and a checker)."""

    def __init__(self, hub: Hub, config=None, inject=None, max_running: int = MAX_RUNNING):
        self.hub = hub
        self.config = config or load_config
        self.inject = inject or (lambda: {})
        self.max_running = max_running
        self.live: dict[str, Live] = {}
        self.lock = threading.Lock()
        self.requests = Requests(self._request_changed)

    @property
    def root(self) -> Path:
        return Path(self.config().root) / "runs" / "sessions"

    # ---- the stream

    def _request_changed(self, session: str, what: str, request) -> None:
        if what == "request":
            self.hub.publish({"type": "request", "session": session, "request": request.body})
        else:
            self.hub.publish({"type": "settled", "session": session, "id": request.id})
        self.hub.publish({"type": "status", "session": session, "status": self.status(session)})

    def hello(self) -> list[dict]:
        """What a newly connected stream is told first: the live runs and their open requests."""
        out = [{"type": "status", "session": sid, "status": self.status(sid)} for sid in list(self.live)]
        for sid in list(self.live):
            out += [{"type": "request", "session": sid, "request": r} for r in self.requests.pending(sid)]
        return out

    # ---- starting, stopping, resuming

    def start(self, goal: str, options: dict | None = None) -> str:
        goal = str(goal or "").strip()
        if not goal:
            raise Refused("Give a goal.", 400)
        options = {k: v for k, v in (options or {}).items() if k in OPTIONS and v not in (None, "")}
        cfg = self._configure(self.config(), options)          # checks the options first
        with self.lock:
            self._room()
            session = Session.new(goal, root=Path(cfg.root) / "runs" / "sessions")
            (session.dir / "app.json").write_text(json.dumps(options), encoding="utf-8")
            self._describe(session, cfg, options)
            self._launch(session, cfg, options)
        return session.id

    def resume(self, sid: str) -> None:
        with self.lock:
            if self.running(sid):
                raise Refused("That run is still going.")
            session = self._load(sid)
            options = self._options(sid)
            cfg = self._configure(self.config(), options)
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

    def stop_all(self, wait: float = STOP_WAIT) -> None:
        """Stop every run and give each a moment to close what it opened (loop's own close)."""
        lives = list(self.live.values())
        for live in lives:
            live.cancel.set()
            self.requests.cancel(live.session.id)
        deadline = time.monotonic() + wait
        for live in lives:
            if live.thread:
                live.thread.join(max(0.0, deadline - time.monotonic()))

    def message(self, sid: str, text: str) -> None:
        text = str(text or "").strip()
        if not text:
            raise Refused("Write a note.", 400)
        live = self.live.get(sid)
        if live is None:
            raise Refused("That run is not going; resume it first.")
        live.inbox.put(text)

    def running(self, sid: str) -> bool:
        live = self.live.get(sid)
        return bool(live and live.thread and live.thread.is_alive())

    def _room(self) -> None:
        if sum(self.running(s) for s in list(self.live)) >= self.max_running:
            raise Refused(f"{self.max_running} tasks are already running, the most at once. "
                          "Stop one or wait for one to finish.", 429)

    def _configure(self, cfg: Config, options: dict) -> Config:
        """The run's own Config: the settings with this run's choices on top."""
        if "mode" in options:
            if options["mode"] not in ("ask", "goal", "plan"):
                raise Refused("mode must be ask, goal or plan.", 400)
            cfg.mode = options["mode"]
        if "driver" in options:
            spec = str(options["driver"])
            if spec.partition(":")[0] not in cfg.providers or not spec.partition(":")[2]:
                raise Refused(f"No provider for the model {spec!r}.", 400)
            cfg.models["driver"] = [spec]
        if "toolsets" in options:
            if not isinstance(options["toolsets"], list):
                raise Refused("toolsets must be a list.", 400)
            cfg.toolsets = [str(t) for t in options["toolsets"]]
        if "browser" in options:
            if options["browser"] not in ("own", "everyday", "headless", "hidden", "visible"):
                raise Refused("browser must be own, everyday, headless, hidden or visible.", 400)
            use = {"hidden": "headless", "visible": "own"}.get(options["browser"], options["browser"])
            cfg.browser["use"] = use
        if "workdir" in options and not Path(str(options["workdir"])).is_dir():
            raise Refused("The working folder does not exist.", 400)
        return cfg

    def _describe(self, session: Session, cfg: Config, options: dict) -> None:
        """Put the run's choices (mode, working folder, tool sets, model) into its `start` event.
        Only a session nothing else has written to yet: its log is the start line alone."""
        workdir = Path(options["workdir"]).resolve() if options.get("workdir") else self.workdir(cfg)
        start = {**session._events[0], "mode": cfg.mode, "workdir": str(workdir),
                 "toolsets": list(cfg.toolsets), "model": (cfg.chain("driver") or [None])[0]}
        line = json.dumps(start, ensure_ascii=False, default=str)
        (session.dir / "events.jsonl").write_text(line + "\n", encoding="utf-8")
        session._events[0] = json.loads(line)

    def _launch(self, session: Session, cfg: Config, options: dict) -> None:
        sid = session.id
        live = Live(session, threading.Event(), queue.Queue(), options=options)
        approver = AppApprover(self.requests, sid, cfg.limit("approval_seconds"))
        session.listener = lambda e: self.hub.publish({"type": "event", "session": sid, "event": e})
        workdir = Path(options["workdir"]).resolve() if options.get("workdir") else self.workdir(cfg)

        def work():
            try:
                loop.run(session.goal, config=cfg, approver=approver, session=session,
                         state={"ask_user": approver.ask_user, "inbox": live.inbox},
                         cancel=live.cancel, workdir=workdir, **self.inject())
            except Exception as e:      # the loop's own errors end it; this is the unexpected rest
                session.append("end", status="error", answer=f"The run failed: {type(e).__name__}: {str(e)[:300]}",
                               steps=0, seconds=0, usage={}, verified="")
            finally:
                with self.lock:
                    if self.live.get(sid) is live:
                        del self.live[sid]
                self.hub.publish({"type": "status", "session": sid, "status": self.status(sid)})

        live.thread = threading.Thread(target=work, daemon=True, name=f"run-{sid}")
        self.live[sid] = live
        live.thread.start()
        self.hub.publish({"type": "status", "session": sid, "status": "running"})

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
            return "waiting" if sid in self.requests.sessions_waiting() else "running"
        try:
            events = self.events(sid)
        except (Refused, OSError):
            return "error"
        end = next((e for e in reversed(events) if e["type"] == "end"), None)
        return end["status"] if end and end.get("status") in FINAL else "stopped"

    def summary(self, sid: str) -> dict:
        events = self.events(sid)
        start = events[0] if events else {}
        end = next((e for e in reversed(events) if e["type"] == "end"), None) if not self.running(sid) else None
        return {"id": sid, "goal": start.get("goal", ""), "status": self.status(sid),
                **self.details(sid, start),
                "started": start.get("t"), "ended": end and end.get("t"),
                "steps": end.get("steps") if end else sum(e["type"] == "assistant" for e in events),
                "seconds": end.get("seconds") if end else None,
                "cost": ((end or {}).get("usage") or {}).get("cost"),
                "verified": (end or {}).get("verified", "")}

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
