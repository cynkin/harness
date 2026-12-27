"""`cuse rpc`: the harness driven over JSON lines on stdio (docs/designs/part-rows.md, section 2).

One JSON object per line in, one per line out. A request is {"id", "method", "params"}; the reply
is {"id", "result"} or {"id", "error"}; a run's events arrive as {"event": {...}} lines carrying
the session id. Methods: run, message, answer, stop, sessions.

The gate, the limits and the approval timeout are the terminal's: a question the gate asks goes
out as a "request" event and waits for an `answer` for limits.approval_seconds; no answer is "no".
"""
from __future__ import annotations

import copy
import json
import queue
import secrets
import threading
from pathlib import Path

from .approve import Approver, normalise

STOP_WAIT = 5.0         # seconds the runs get to end after EOF
METHODS = ("run", "message", "answer", "stop", "sessions")


class _Writer:
    """Protocol lines onto `out`, one at a time, flushed."""

    def __init__(self, out):
        self.out, self.lock = out, threading.Lock()

    def __call__(self, message: dict) -> None:
        line = json.dumps(message, ensure_ascii=False, default=str)
        with self.lock:
            try:
                self.out.write(line + "\n")
                self.out.flush()
            except (ValueError, OSError):       # the reader closed its end: nothing to tell
                pass


class _Pending:
    def __init__(self, session: str):
        self.session, self.done, self.answer = session, threading.Event(), None


class _Server:
    def __init__(self, out, config, run_kw):
        self.write = _Writer(out)
        self.config = config
        self.run_kw = run_kw or {}
        self.runs: dict[str, dict] = {}         # session id -> {goal, thread, cancel, inbox, status}
        self.pending: dict[str, _Pending] = {}
        self.lock = threading.Lock()

    # ---- questions

    def ask(self, session: str, body: dict, seconds: float):
        rid = secrets.token_hex(6)
        pend = _Pending(session)
        with self.lock:
            self.pending[rid] = pend
        self.write({"event": {"type": "request", "id": rid, "session": session, **body}})
        pend.done.wait(max(0.0, seconds))
        with self.lock:
            self.pending.pop(rid, None)
        self.write({"event": {"type": "settled", "id": rid, "session": session}})
        return pend.answer

    def release(self, session: str) -> None:
        with self.lock:
            waiting = [p for p in self.pending.values() if p.session == session]
        for p in waiting:
            p.done.set()

    # ---- methods

    def run(self, p: dict):
        from . import config as cfgmod
        from .session import Session
        goal = str(p.get("goal") or "").strip()
        if not goal:
            raise ValueError("give a goal")
        workdir = Path(p.get("workdir") or Path.cwd()).resolve()
        if not workdir.is_dir():
            raise ValueError("the working folder does not exist")
        cfg = copy.copy(self.config) if self.config is not None else cfgmod.load(workdir=workdir)
        mode = p.get("mode")
        if mode:
            if mode not in cfgmod.MODES:
                raise ValueError(f"mode must be one of {', '.join(cfgmod.MODES)}")
            from .sdk import program_mode
            program_mode(cfg, mode)
            cfg.mode = mode
        session = Session.new(goal, root=Path(cfg.root) / "runs" / "sessions", workdir=workdir)
        sid = session.id
        cancel, inbox = threading.Event(), queue.Queue()
        approver = _RpcApprover(self, sid, cfg.limit("approval_seconds"))
        session.listener = lambda e: self.write({"event": {**e, "session": sid}})
        entry = {"goal": goal, "cancel": cancel, "inbox": inbox, "status": "running", "thread": None}

        def work():
            from . import loop
            try:
                out = loop.run(goal, config=cfg, approver=approver, session=session,
                               state={"ask_user": approver.ask_user, "inbox": inbox},
                               cancel=cancel, workdir=workdir, **self.run_kw)
                entry["status"] = out.status
            except Exception as e:      # the loop's own errors end it; this is the unexpected rest
                entry["status"] = "error"
                session.append("end", status="error", answer=f"The run failed: {type(e).__name__}: {str(e)[:300]}",
                               steps=0, seconds=0, usage={}, verified="")

        entry["thread"] = threading.Thread(target=work, daemon=True, name=f"rpc-{sid}")
        with self.lock:
            self.runs[sid] = entry
        return {"session": sid}, entry["thread"]

    def message(self, p: dict):
        entry = self._entry(p)
        text = str(p.get("text") or "").strip()
        if not text:
            raise ValueError("write a note")
        if not entry["thread"].is_alive():
            raise ValueError("that run is not going")
        entry["inbox"].put({"text": text, "now": True} if p.get("now") else text)
        return {"ok": True}

    def answer(self, p: dict):
        rid = str(p.get("id") or "")
        with self.lock:
            pend = self.pending.get(rid)
            if pend is None or pend.done.is_set() or (p.get("session") and p["session"] != pend.session):
                raise ValueError("no such open request")
            pend.answer = p.get("answer")
            pend.done.set()
        return {"ok": True}

    def stop(self, p: dict):
        entry = self._entry(p)
        entry["cancel"].set()
        self.release(str(p["session"]))
        return {"ok": True}

    def sessions(self, p: dict):
        with self.lock:
            runs = list(self.runs.items())
        return {"sessions": [{"session": s, "goal": e["goal"],
                              "status": "running" if e["thread"].is_alive() else e["status"]}
                             for s, e in runs]}

    def _entry(self, p: dict) -> dict:
        entry = self.runs.get(str(p.get("session") or ""))
        if entry is None:
            raise ValueError("no such session")
        return entry

    # ---- the loop

    def handle(self, line: str) -> None:
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError("a request is a JSON object")
        except ValueError as e:
            self.write({"id": None, "error": f"bad JSON: {e}"})
            return
        rid, method = req.get("id"), req.get("method")
        params = req.get("params") or {}
        try:
            if method not in METHODS:
                raise ValueError(f"unknown method {method!r}")
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
            if method == "run":
                result, thread = self.run(params)
                self.write({"id": rid, "result": result})
                thread.start()                  # after the reply: the events follow it
                return
            result = getattr(self, method)(params)
        except Exception as e:
            self.write({"id": rid, "error": str(e) or type(e).__name__})
            return
        self.write({"id": rid, "result": result})

    def close(self) -> None:
        with self.lock:
            runs = list(self.runs.items())
        for sid, e in runs:
            e["cancel"].set()
            self.release(sid)
        for _, e in runs:
            if e["thread"].is_alive():
                e["thread"].join(STOP_WAIT)


class _RpcApprover(Approver):
    """The gate's "ask" and the agent's ask_user, answered by an `answer` request."""

    answers_itself = True       # a program answers: the admin question needs elevated.program_yes

    def __init__(self, server: _Server, session: str, seconds: float):
        self.server, self.session, self.seconds = server, session, seconds

    def ask(self, tool, args, decision) -> str:
        from .app import approver as shown
        body = {"kind": "approval", "tool": tool.name, "args": shown.shown_args(args, decision),
                "what": shown.what(tool, args), "why": shown.why(decision),
                "decision": decision.kind or "", "always": shown.always_allowed(decision)}
        return normalise(self.server.ask(self.session, body, self.seconds))

    def ask_user(self, question: str, options: list[str] | None = None, multi: bool = False) -> str:
        body = {"kind": "question", "question": str(question)[:2000]}
        if options:
            body["options"], body["multi"] = list(options), bool(multi)
        answer = self.server.ask(self.session, body, self.seconds)
        if isinstance(answer, dict):
            answer = answer.get("text") or answer.get("answer")
        return str(answer or "").strip()


def serve(inp, out, *, config=None, run_kw=None) -> None:
    """Read requests from `inp` until EOF, writing replies and events to `out`. At EOF the
    running runs are stopped. `run_kw` goes to every loop.run (tests inject driver, gate, ...)."""
    server = _Server(out, config, run_kw)
    try:
        for line in inp:
            if line.strip():
                server.handle(line)
    finally:
        server.close()
