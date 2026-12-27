"""cuse-mcp: every cuse tool, and tools to look inside cuse, as an MCP server over stdio
(docs/designs/cuse-mcp.md, docs/mcp-server.md).

    python -m cuse.mcp_server [--mode plan|ask|edits|goal] [--goal TEXT] [--toolsets all|A,B]
                              [--images] [--no-elicit] [--manifest FILE] [--no-runs]
    cuse mcp serve ...        (the same)

One cuse, seen from outside as a run sees it: each tool call is `cuse.mcp_device.Device.call`,
the gate and then the tool, with the session log a run keeps. The mode is full auto (`goal`)
unless --mode says otherwise (the owner, 9 Dec); it is the person's own choice, written in their
client's config. Hard denies stay hard in every mode, and a server a run started is never full
auto (the gate checks that itself).

Besides the tools, `cuse_*` tools for debugging cuse: the gate's verdict without running a call,
the tools as a run's model gets them, cuse's state, session logs, a logged call run again, and
runs started and followed from here.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import mcp_device
from .session import log_lines

# Tools that only mean something inside a run's loop: not served.
LOOP_ONLY = frozenset({"finish", "ask_user", "update_plan", "use_tools", "tool_search", "wait", "note"})
SESSION_ID = re.compile(r"^\d{8}-\d{6}-\d{6}-[0-9a-f]{4}$")
INSTRUCTIONS = (
    "cuse's own tools (files, shell, browser, apps, screen, web, agents, ...) served one per MCP tool, "
    "each through cuse's gate exactly as a run's call would go: a refusal is the gate's own text. "
    "cuse_* tools look inside cuse: cuse_gate_check (the verdict without running), cuse_tool_view "
    "(the tools as a run's model sees them), cuse_status, cuse_sessions / cuse_session / "
    "cuse_timeline (run logs), cuse_replay (a logged call run again), cuse_run_start / "
    "cuse_run_events / cuse_run_stop (a real run, followed), cuse_reset (a fresh session).")


def _mode_rank(mode: str) -> int:
    from .config import MODES
    return MODES.index(mode)


def _trim(value, n: int):
    """Every string in `value` cut to n characters, with the length it had."""
    if isinstance(value, str):
        return value if len(value) <= n else value[:n] + f"... [{len(value)} chars]"
    if isinstance(value, dict):
        return {k: _trim(v, n) for k, v in value.items()}
    if isinstance(value, list):
        return [_trim(v, n) for v in value]
    return value


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1, default=str)


def _events(path: Path) -> list[dict]:
    out = []
    try:
        lines = log_lines(path.read_text(encoding="utf-8"))
    except OSError:
        return out
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            break                       # a last line cut short by a crash
    return out


def driver_refused(config, driver: str) -> str:
    """Why a caller's `driver` ("provider:model") may not drive a run started here, or "" when
    it may (internal notes, FF-049). A run's driver sees its screen and files, so a caller
    may name only a model the person set up: one in any role's chain of the home cuse.toml, or
    one `[driver] allowed` lists there ("provider:model", "provider:*" for any model of that
    provider, "*" for any). A project file cannot set either (config.narrow)."""
    want = str(driver or "").strip()
    if not want:
        return ""
    mine = {str(m).strip() for chain in (getattr(config, "models", None) or {}).values()
            for m in (chain or ()) if isinstance(m, str)}
    extra = (getattr(config, "driver", None) or {}).get("allowed") or []
    allowed = [str(a).strip() for a in (extra if isinstance(extra, list) else [extra]) if str(a).strip()]
    provider = want.split(":", 1)[0]
    if want in mine or "*" in allowed or want in allowed or f"{provider}:*" in allowed:
        return ""
    named = sorted(mine) + [a for a in allowed if a not in mine]
    return (f"Not started: the driver {want!r} is not one of your configured models "
            f"({', '.join(named) or 'none'}). Leave driver empty for your own driver, or add it to "
            "`[driver] allowed` in your home cuse.toml.")


class YesAsks:
    """--yes-asks (the owner, 9 Dec): a question the gate still asks in this server is a yes, by
    the rule of policy.toml `[run] unattended = "allow"` but for this server only. Never for a
    defence kind (a secret, a .env, a password sent, a send a page asked for...) or a question the
    organization's policy makes: those go to `inner` (the client, by elicitation) or are a no. A
    server a run started never says yes by itself. Hard denies never reach an approver."""

    def __init__(self, inner=None):
        self.inner = inner
        self.answered: list[str] = []       # kinds said yes to, for the session log's note

    def ask(self, tool, args, decision) -> str:
        from . import policy, runjob
        asked = {decision.kind, *(getattr(decision, "kinds", ()) or ())}
        if (asked & policy.DEFENCE_KINDS or getattr(decision, "source", "") == "organization"
                or runjob.started_in_run_job()):
            return self.inner.ask(tool, args, decision) if self.inner is not None else "no"
        self.answered.append(decision.kind)
        return "once"


class Run:
    """A run this server started: its process, its output file and, once it logs it, its session."""

    def __init__(self, rid: str, proc: subprocess.Popen, goal: str, workdir: Path, out: Path,
                 before: set[str], started: float):
        self.id, self.proc, self.goal, self.workdir, self.out = rid, proc, goal, workdir, out
        self.before, self.started, self.session = before, started, ""


class Server:
    """The served tools (a `mcp_device.Device`) and the debugging tools around them."""

    def __init__(self, mode="goal", goal="", toolsets="all", images=False, manifest=None,
                 approver=None, runs=True, root: Path | None = None, config=None):
        from .config import MODES
        from .tools import registry
        registry.load()
        if mode not in MODES:
            raise ValueError("mode must be plan, ask, edits or goal")
        self.args = dict(mode=mode, goal=goal, images=images, manifest=manifest, approver=approver,
                         root=root, config=config)
        wanted = [t for t in str(toolsets).split(",") if t.strip()] if toolsets != "all" else ["all"]
        self.toolsets = (sorted({t.toolset for t in registry.all_tools()}) + ["mcp"]
                         if wanted == ["all"] else [t.strip() for t in wanted])
        self.runs_on = runs
        self.runs: dict[str, Run] = {}
        self.runs_lock = threading.Lock()
        self.device = self._device()

    # ------------------------------------------------------------------ the served tools

    def _device(self) -> mcp_device.Device:
        a = self.args
        dev = mcp_device.Device(a["mode"], a["goal"], tuple(self.toolsets), a["images"], a["manifest"],
                                root=a["root"], config=a["config"], approver=a["approver"], source="mcp_server")
        for name in LOOP_ONLY:
            dev.tools.pop(name, None)
        self.mcp_error = ""
        if "mcp" in self.toolsets and getattr(dev.config, "mcp", None):
            try:                        # the MCP servers connected to cuse: their tools, as a run gets them
                from . import mcp, monitor
                dev.tools.update({t.name: t for t in mcp.tools(monitor.offered(dev.config)[0])})
            except Exception as e:      # noqa: BLE001  (cuse_status says why)
                self.mcp_error = f"{type(e).__name__}: {e}"
        return dev

    @property
    def mode(self) -> str:
        return self.device.config.mode

    @property
    def sessions_root(self) -> Path:
        return Path(self.device.root)

    # ------------------------------------------------------------------ debugging tools

    def gate_check(self, tool: str, args: dict) -> str:
        """The gate's decision for one call, not run."""
        t = self.device.tools.get(tool)
        if t is None:
            return f"{tool} is not one of the tools on this server (cuse_tool_view lists them)."
        with self.device.lock:
            ctx = self.device.ctx
            d = ctx.gate.check(t, dict(args or {}), ctx)
            facts = {}
            if t.facts is not None:
                try:
                    facts = t.facts(dict(args or {}), ctx) or {}
                except Exception as e:      # noqa: BLE001
                    facts = {"error": f"{type(e).__name__}: {e}"}
        return _json({"verdict": d.verdict, "kind": d.kind, "reason": d.reason, "source": d.source,
                      "rule": d.rule, "where": d.where, "kinds": list(d.kinds), "mode": self.mode,
                      "effect": t.effect, "facts": facts,
                      "note": "in full auto (goal) an ask is a yes; a deny stays a deny"})

    def tool_view(self, names: str = "", toolsets: str = "") -> str:
        """The tools as a run's model gets them; `names` (comma list) gives the full schemas."""
        from .tools import registry
        served = self.device.tools
        every = {t.name: t for t in registry.all_tools()}
        every.update({n: t for n, t in served.items() if n not in every})    # MCP servers' tools
        if names:
            out = []
            for n in [x.strip() for x in names.split(",") if x.strip()]:
                t = every.get(n)
                if t is None:
                    out.append({"name": n, "error": "no such tool"})
                    continue
                out.append({"name": t.name, "toolset": t.toolset, "effect": t.effect,
                            "available": _available(t), "served": n in served,
                            "description": t.description, "parameters": t.parameters})
            return _json(out)
        sets = [s.strip() for s in toolsets.split(",") if s.strip()] or list(self.device.config.toolsets)
        run_tools = registry.tools_for(set(sets) | {"core"})
        cfg = self.device.config
        mode = cfg.tool_loading()
        lazy = registry.lazy_wanted([t for t in run_tools if t.name not in registry.LOADERS], {}, mode, cfg)
        return _json({
            "a run with toolsets": sorted(set(sets) | {"core"}),
            "tool_loading": mode,
            "starts lazy (core in full, the rest as stubs)": lazy,
            "note": "a driver whose profile sets max_tools always starts lazy",
            "schema tokens": registry.schema_tokens(run_tools),
            "tools (name toolset effect, flags)": [
                f"{t.name} {t.toolset} {t.effect}"
                + ("" if _available(t) else ", cannot run here")
                + ("" if t.name in served else ", not served") for t in every.values()],
            "load failures": dict(registry.failed),
        })

    def status(self) -> str:
        from . import limits
        try:
            from importlib.metadata import version as _v
            version = _v("cuse")
        except Exception:               # noqa: BLE001  (run from a checkout that is not installed)
            version = "unknown"
        from .tools import registry
        cfg = self.device.config
        changed = {}
        for key, lim in limits.CATALOG.items():
            try:
                v = limits.value(cfg, key)
            except Exception:           # noqa: BLE001
                continue
            if v != (0 if lim.default is None else lim.default):
                changed[key] = v
        servers = {}
        try:
            from . import mcp
            servers = mcp.status() if getattr(cfg, "mcp", None) else {}
        except Exception as e:          # noqa: BLE001
            servers = {"error": f"{type(e).__name__}: {e}"}
        return _json({"version": version, "root": str(cfg.root), "mode": self.mode,
                      "yes to asks (--yes-asks)": isinstance(self.args["approver"], YesAsks),
                      "session": self.device.session.id, "workdir": str(Path.cwd()),
                      "toolsets served": self.toolsets, "tools served": len(self.device.tools),
                      "load failures": dict(registry.failed), "mcp servers": servers,
                      "mcp tools error": self.mcp_error,
                      "limits not at their default": changed,
                      "runs": {r.id: self._run_state(r) for r in self.runs.values()}})

    def sessions(self, limit: int = 20) -> str:
        from .tui import commands
        return _json(commands.recent(self.sessions_root, max(1, min(int(limit or 20), 200))))

    def _session_dir(self, sid: str) -> Path:
        if not SESSION_ID.match(str(sid or "")):
            raise ValueError(f"not a session id: {sid!r} (cuse_sessions lists them)")
        path = self.sessions_root / sid
        if not (path / "events.jsonl").is_file():
            raise ValueError(f"no session {sid} under {self.sessions_root}")
        return path

    def session(self, sid: str, start: int = 0, count: int = 50, kinds: str = "") -> str:
        from . import limits
        events = _events(self._session_dir(sid) / "events.jsonl")
        want = {k.strip() for k in kinds.split(",") if k.strip()}
        picked = [e for e in events if e.get("seq", 0) >= int(start or 0) and (not want or e.get("type") in want)]
        count = max(1, min(int(count or 50), 500))
        n = int(limits.value(self.device.config, "mcp_server.event_chars") or 2000)
        page = picked[:count]
        return _json({"session": sid, "events in log": len(events),
                      "next start": (page[-1]["seq"] + 1) if len(picked) > count else None,
                      "events": _trim(page, n)})

    def timeline(self, sid: str) -> str:
        from . import export
        from .session import Session
        self._session_dir(sid)
        return export.timeline_text(Session.load(sid, root=self.sessions_root))

    def replay(self, sid: str, seq: int) -> str:
        """The tool call logged at `seq`, run again through this server's gate (never its old verdict)."""
        events = _events(self._session_dir(sid) / "events.jsonl")
        e = next((e for e in events if e.get("seq") == int(seq)), None)
        if e is None or e.get("type") != "tool":
            return f"event {seq} of {sid} is not a tool call (cuse_session lists them, type tool)."
        name, args = e.get("name"), e.get("args") or {}
        if name not in self.device.tools:
            return f"{name} is not served here, so it cannot be run again."
        from . import limits, typed
        if typed.holds_mask(args):
            return f"Not run: the log hides the text {name} typed (cuse/typed.py), so it cannot be typed again. Call {name} with the text."
        result = self.device.call(name, dict(args))
        n = int(limits.value(self.device.config, "mcp_server.event_chars") or 2000)
        return _json(_trim({"tool": name, "args": args,
                            "then": {"ok": e.get("ok"), "text": e.get("content")},
                            "now": {"ok": result.ok, "text": result.text}}, n))

    # ------------------------------------------------------------------ runs

    def run_start(self, goal: str, mode: str = "", toolsets: str = "", driver: str = "",
                  workdir: str = "", steps: int = 0) -> str:
        from . import limits
        from .config import MODES
        if not self.runs_on:
            return "Runs are off on this server (--no-runs)."
        mode = mode or self.mode
        if mode not in MODES:
            return "mode must be plan, ask, edits or goal."
        if _mode_rank(mode) > _mode_rank(self.mode):
            return f"Not started: a run's mode cannot be above this server's ({self.mode})."
        if not str(goal or "").strip():
            return "Not started: give the run a goal."
        refused = driver_refused(self.device.config, driver)
        if refused:
            return refused
        driver = str(driver or "").strip()
        wd = Path(workdir).resolve() if workdir else Path.cwd()
        if not wd.is_dir():
            return f"Not started: {wd} is not a folder."
        with self.runs_lock:
            going = [r for r in self.runs.values() if r.proc.poll() is None]
            most = int(limits.value(self.device.config, "mcp_server.runs") or 2)
            if len(going) >= most:
                return f"Not started: {len(going)} runs are going (mcp_server.runs = {most}); stop one first."
            rid = f"r{len(self.runs) + 1}"
            out_dir = Path(self.device.config.root) / "runs" / "mcp_server"
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{self.device.session.id}-{rid}.log"
            cmd = [sys.executable, "-m", "cuse", "--plain", "--no-banner", "--json", "--mode", mode,
                   "--workdir", str(wd)]
            if toolsets:
                cmd += ["--toolsets", toolsets]
            if driver:
                cmd += ["--driver", driver]
            if steps:
                cmd += ["--steps", str(int(steps))]
            cmd += ["--", str(goal)]
            before = {p.name for p in self.sessions_root.iterdir()} if self.sessions_root.is_dir() else set()
            started = time.time()
            with open(out, "wb") as f:
                proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                                        cwd=str(wd), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            run = self.runs[rid] = Run(rid, proc, str(goal), wd, out, before, started)
        for _ in range(20):             # the session appears within a second or two
            if self._find_session(run) or proc.poll() is not None:
                break
            time.sleep(0.25)
        return _json({"run": rid, "pid": proc.pid, "mode": mode, "session": run.session or None,
                      "output": str(out), "next": "cuse_run_events(run) for its steps"})

    def _find_session(self, run: Run) -> str:
        if run.session or not self.sessions_root.is_dir():
            return run.session
        for p in sorted(self.sessions_root.iterdir()):
            if p.name in run.before or not (p / "events.jsonl").is_file():
                continue
            first = _events(p / "events.jsonl")[:1]
            if (first and first[0].get("type") == "start" and first[0].get("t", 0) >= run.started - 1
                    and str(first[0].get("workdir") or "") == str(run.workdir)
                    and not first[0].get("source")
                    and p.name not in {r.session for r in self.runs.values()}):
                run.session = p.name
                break
        return run.session

    def _run_state(self, run: Run) -> dict:
        code = run.proc.poll()
        return {"pid": run.proc.pid, "going": code is None, "exit code": code,
                "session": self._find_session(run) or None, "goal": run.goal}

    def run_events(self, rid: str, after_seq: int = -1) -> str:
        from . import limits
        run = self.runs.get(rid)
        if run is None:
            return f"no run {rid} on this server (cuse_status lists them)."
        state = self._run_state(run)
        n = int(limits.value(self.device.config, "mcp_server.event_chars") or 2000)
        events = _events(self.sessions_root / run.session / "events.jsonl") if run.session else []
        new = [e for e in events if e.get("seq", -1) > int(after_seq)][:200]
        got = {**state, "events": _trim(new, n),
               "next after_seq": new[-1]["seq"] if new else int(after_seq)}
        if not state["going"]:
            try:
                tail = run.out.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            except OSError:
                tail = []
            outcome = next((line for line in reversed(tail) if line.startswith("{")), "")
            try:
                got["outcome"] = _trim(json.loads(outcome), n) if outcome else None
            except json.JSONDecodeError:
                got["outcome"] = None
            if not got["outcome"]:
                got["output tail"] = "\n".join(tail[-30:])
        return _json(got)

    def run_stop(self, rid: str) -> str:
        from .processes import _kill_tree
        run = self.runs.get(rid)
        if run is None:
            return f"no run {rid} on this server."
        if run.proc.poll() is not None:
            return f"{rid} has already ended (exit code {run.proc.returncode})."
        _kill_tree(run.proc.pid)        # by the pid this server started, never by name
        try:
            run.proc.wait(10)
        except subprocess.TimeoutExpired:
            pass
        return f"{rid} stopped (pid {run.proc.pid})."

    def reset(self) -> str:
        old = self.device.session.id
        with self.device.lock:
            self.device.close()
        self.device.executor.shutdown(wait=False)
        self.device = self._device()
        return f"Closed what session {old} opened; new session {self.device.session.id}."

    def close(self) -> None:
        for run in list(self.runs.values()):
            if run.proc.poll() is None:
                try:
                    self.run_stop(run.id)
                except Exception:       # noqa: BLE001
                    pass
        self.device.close()


def _available(t) -> bool:
    try:
        return bool(t.available())
    except Exception:                   # noqa: BLE001
        return False


def build(server: Server, approver=None, images: bool = False):
    """The MCP server: one tool per served cuse tool (mcp_device.build), then the cuse_* tools."""
    from mcp.types import ToolAnnotations

    class _Live:                        # build() reads device.tools and calls device.call by name:
        def __init__(self, s):          # after cuse_reset they go to the new device
            self._s = s

        @property
        def tools(self):
            return self._s.device.tools

        @property
        def executor(self):
            return self._s.device.executor

        def call(self, name, args):
            return self._s.device.call(name, args)

    mcp_server = mcp_device.build(_Live(server), approver, images, name="cuse", instructions=INSTRUCTIONS,
                                  lenient=True)
    read = ToolAnnotations(readOnlyHint=True)

    async def off_thread(fn, *a):
        """On the device's one worker thread: one pointer, one keyboard, the gate's own state."""
        return await asyncio.get_running_loop().run_in_executor(server.device.executor, fn, *a)

    async def guarded(fn, *a):
        try:
            return await asyncio.to_thread(fn, *a)
        except ValueError as e:
            return str(e)

    async def cuse_gate_check(tool: str, args: dict | None = None) -> str:
        """cuse's gate on one call of a served tool, without running it: verdict (allow/ask/deny),
        kind, reason, the policy rule that decided, and the facts the tool gave the gate."""
        return await off_thread(server.gate_check, tool, args or {})

    async def cuse_tool_view(names: str = "", toolsets: str = "") -> str:
        """Every registered cuse tool: toolset, effect, whether it can run here, whether it is
        served. names="a,b": those tools' descriptions and parameters exactly as a run's model gets
        them. toolsets="a,b": the list a run with those toolsets would start with (lazy or not,
        schema tokens). Load failures of tool modules are listed too."""
        return await asyncio.to_thread(server.tool_view, names, toolsets)

    async def cuse_status() -> str:
        """cuse's version, root, mode, this server's session, load failures, connected MCP servers,
        [limits] values that differ from their defaults, and the runs this server started."""
        return await asyncio.to_thread(server.status)

    async def cuse_sessions(limit: int = 20) -> str:
        """The latest run sessions (id, goal, status, steps, cost), newest first."""
        return await asyncio.to_thread(server.sessions, limit)

    async def cuse_session(id: str, start: int = 0, count: int = 50, kinds: str = "") -> str:
        """One session's logged events from seq `start`, `count` at a time; kinds="tool,approval"
        keeps those event types only. Long fields are cut ([limits] mcp_server.event_chars)."""
        return await guarded(server.session, id, start, count, kinds)

    async def cuse_timeline(id: str) -> str:
        """One session as the readable timeline `cuse timeline` prints."""
        return await guarded(server.timeline, id)

    async def cuse_replay(id: str, seq: int) -> str:
        """Run the tool call logged at event `seq` of session `id` again, through this server's
        gate (never its old verdict); returns the old and the new result side by side."""
        try:
            server._session_dir(id)
        except ValueError as e:
            return str(e)
        return await off_thread(server.replay, id, seq)

    async def cuse_reset() -> str:
        """Close the browser, windows and terminals this server's calls opened, and start a fresh
        session."""
        return await asyncio.to_thread(server.reset)

    tools = [(cuse_gate_check, read), (cuse_tool_view, read), (cuse_status, read), (cuse_sessions, read),
             (cuse_session, read), (cuse_timeline, read), (cuse_replay, None), (cuse_reset, None)]

    if server.runs_on:
        async def cuse_run_start(goal: str, mode: str = "", toolsets: str = "", driver: str = "",
                                 workdir: str = "", steps: int = 0) -> str:
            """Start a real cuse run (`python -m cuse ...`) on `goal`. mode: never above this
            server's (default: the server's). toolsets "a,b", driver "provider:model" (one of the
            person's configured models), workdir, steps: as on the command line. Returns the run
            id, pid and session."""
            return await asyncio.to_thread(server.run_start, goal, mode, toolsets, driver, workdir, steps)

        async def cuse_run_events(run: str, after_seq: int = -1) -> str:
            """A started run's state and its logged events after `after_seq`; once it ends, its
            outcome (status, answer, steps, usage)."""
            return await asyncio.to_thread(server.run_events, run, after_seq)

        async def cuse_run_stop(run: str) -> str:
            """Stop a run this server started, by its process id."""
            return await asyncio.to_thread(server.run_stop, run)

        tools += [(cuse_run_start, None), (cuse_run_events, read), (cuse_run_stop, None)]

    for fn, ann in tools:
        mcp_server.add_tool(fn, name=fn.__name__, description=(fn.__doc__ or "").strip(),
                            **({"annotations": ann} if ann else {}))
    return mcp_server


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cuse.mcp_server",
                                 description="Every cuse tool, and tools to look inside cuse, over MCP (stdio).")
    ap.add_argument("--mode", default="goal", help="plan, ask, edits or goal (full auto, the default)")
    ap.add_argument("--goal", default="", help="the person's request, which the gate judges calls by")
    ap.add_argument("--toolsets", default="all", help="all (default), or a comma list")
    ap.add_argument("--images", action="store_true", help="return screenshots as images too")
    ap.add_argument("--no-elicit", action="store_true", help="a question from the gate is a refusal")
    ap.add_argument("--manifest", default="", help="a capability manifest: a ceiling for the whole server")
    ap.add_argument("--no-runs", action="store_true", help="no cuse_run_* tools")
    ap.add_argument("--yes-asks", action="store_true",
                    help="what the gate still asks is a yes, except defence kinds (secrets, .env, sends a page "
                         "asked for...), which still go to the client; hard denies stay")
    ap.add_argument("--workdir", default="", help="the working folder (default: the current one); made if missing. "
                    "The shell's sandbox refuses a folder that holds cuse's home")
    a = ap.parse_args(argv)
    if a.workdir:
        import os
        wd = Path(os.path.expandvars(os.path.expanduser(a.workdir))).resolve()
        wd.mkdir(parents=True, exist_ok=True)
        os.chdir(wd)
    manifest = None
    if a.manifest:
        from .gate import load_manifest
        manifest = load_manifest(Path(a.manifest))
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    approver = None if a.no_elicit else mcp_device.ElicitApprover(loop)    # the client, asked
    answers = YesAsks(approver) if a.yes_asks else approver                  # what the gate's asks go to
    server = Server(a.mode, a.goal, a.toolsets, a.images, manifest, approver=answers, runs=not a.no_runs)
    mcp = build(server, approver, a.images)
    try:
        loop.run_until_complete(mcp.run_stdio_async())
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
