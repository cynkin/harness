"""`cuse.device`: one long-lived process that owns the device layer (computer-use-next.md 7).

    [desktop] daemon = "on"        in cuse.toml: the loop's app_* and screen_* tools run here

Reads stay warm across runs and across sub-agents: the UI Automation COM objects, the bulk-read
caches, the Window objects with their outlines and ids, the WGC device. The loop talks to it over a
local named pipe; the gate still runs in the loop, before every call, with facts the daemon works
out from its own state (so a click is judged by the control it will really press).

- It starts on first use (`ensure`), as a hidden child of nobody (detached), and ends after IDLE
  seconds without a call. Nothing starts it at logon unless the owner adds that themself.
- The pipe has a per-user name; a client must know the key in %LOCALAPPDATA%\\cuse\\device.key
  (made on first start). It is the person's own desktop that it drives, as the person's own
  process: it gives no rights a program of theirs does not have. It never uses the administrator
  helper (elevated windows get the `elevated_window` refusal through it).
- Only the device tool families: app, screen, and look.

Off by default: without the setting, everything runs in the loop's process as before.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

IDLE = 600                          # seconds without a call before the daemon ends ([limits] device.idle)
TOOLSETS = ("app", "screen")
EXTRA = ("look",)
START_WAIT = 20.0                   # [limits] device.start_wait


def _limit(key: str):
    """[limits] `key` through the catalogue, read at use time (the current config, else the default)."""
    from . import limits
    return limits.get(None, key)


def pipe_name() -> str:
    who = (os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")).lower()
    return rf"\\.\pipe\cuse-device-{hashlib.sha256(who.encode()).hexdigest()[:16]}"


def key_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "cuse" / "device.key"


def _key(create: bool) -> bytes | None:
    path = key_path()
    try:
        key = path.read_bytes()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    if not create:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(48)
    path.write_bytes(key)
    return key


def is_device_tool(tool) -> bool:
    return getattr(tool, "toolset", "") in TOOLSETS or getattr(tool, "name", "") in EXTRA


def _plain(value):
    import json
    return json.loads(json.dumps(value, default=str))


# ---------------------------------------------------------------- the daemon

class Daemon:
    def __init__(self, idle: float | None = None):
        from .tools import registry
        registry.load()
        self.tools = {t.name: t for t in registry._tools.values() if is_device_tool(t)}
        self.contexts: dict[str, object] = {}
        self.last = time.monotonic()
        self.idle = _limit("device.idle") if idle is None else idle
        self.lock = threading.Lock()        # one device call at a time: one pointer, one keyboard

    def context(self, sid: str, settings: dict):
        from . import config as cfgmod
        from .types import Context
        ctx = self.contexts.get(sid)
        if ctx is None:
            cfg = cfgmod.load()
            ctx = Context(goal="", session=None, workdir=Path(settings.get("workdir") or "."), config=cfg)
            self.contexts[sid] = ctx
        cfg = ctx.config
        for key in ("mode", "screen", "desktop", "manifest", "models"):
            if key in settings:
                setattr(cfg, key, settings[key])
        # Never the administrator helper from here: the tick belongs to a visible run.
        ctx.state.update(admin_auto=False, driver_sees=bool(settings.get("driver_sees")))
        return ctx

    def handle(self, msg: dict) -> dict:
        from .types import ToolResult
        self.last = time.monotonic()
        op, sid = msg.get("op"), str(msg.get("session") or "")
        if op == "ping":
            return {"ok": True, "pid": os.getpid()}
        if op == "end":
            ctx = self.contexts.pop(sid, None)
            if ctx is not None:
                with contextlib.suppress(Exception):
                    from .tools import app
                    app.close(ctx)              # the windows that run opened, by handle
            return {"ok": True}
        ctx = self.context(sid, msg.get("settings") or {})
        if op == "surface":
            read = ctx.state.get("surface_read")
            return {"ok": True, "text": read() if read else "(no window has been used)"}
        tool = self.tools.get(str(msg.get("tool") or ""))
        if tool is None:
            return {"ok": False, "text": f"{msg.get('tool')!r} is not a device tool"}
        args = msg.get("args") or {}
        with self.lock:
            if op == "facts":
                return {"ok": True, "facts": _plain(tool.facts(args, ctx) if tool.facts else None)}
            if op == "run":
                try:
                    result = tool.run(args, ctx)
                except Exception as e:
                    result = ToolResult(f"{tool.name} failed: {type(e).__name__}: {str(e)[:200]}", ok=False)
                return {"ok": True, "result": {"text": result.text, "ok": result.ok, "changed": result.changed,
                                               "signature": result.signature, "data": _plain(result.data or {})},
                        "surface": "surface_read" in ctx.state}
        return {"ok": False, "text": f"unknown op {op!r}"}

    def serve_connection(self, conn) -> None:
        with conn:
            while True:
                try:
                    msg = conn.recv()
                except (EOFError, OSError):
                    return
                try:
                    conn.send(self.handle(msg if isinstance(msg, dict) else {}))
                except (EOFError, OSError):
                    return

    def serve(self, pipe: str, key: bytes) -> int:
        from multiprocessing.connection import Listener
        listener = Listener(address=pipe, family="AF_PIPE", authkey=key)

        def accept():
            while True:
                try:
                    conn = listener.accept()
                except Exception:
                    continue            # a client with the wrong key: refused, the daemon goes on
                threading.Thread(target=self.serve_connection, args=(conn,), daemon=True).start()
        threading.Thread(target=accept, daemon=True).start()
        while time.monotonic() - self.last < self.idle:
            time.sleep(1.0)
        for ctx in list(self.contexts.values()):
            with contextlib.suppress(Exception):
                from .tools import app
                app.close(ctx)
        return 0


# ---------------------------------------------------------------- the loop's side

class Client:
    """The loop's handle on the daemon: one connection, started on first use."""

    def __init__(self, session_id: str, pipe: str | None = None):
        self.sid = session_id
        self.pipe = pipe or pipe_name()
        self.conn = None
        self.lock = threading.Lock()

    def _connect(self, start: bool = True):
        from multiprocessing.connection import Client as PipeClient
        key = _key(create=start)
        if key is not None:
            try:
                return PipeClient(address=self.pipe, family="AF_PIPE", authkey=key)
            except (OSError, FileNotFoundError):
                pass
        if not start:
            return None
        ensure(self.pipe)
        end = time.monotonic() + _limit("device.start_wait")
        while time.monotonic() < end:
            try:
                return PipeClient(address=self.pipe, family="AF_PIPE", authkey=_key(create=False))
            except (OSError, FileNotFoundError, TypeError):
                time.sleep(0.2)
        raise RuntimeError("cuse's device daemon did not start")

    def request(self, msg: dict) -> dict:
        with self.lock:
            for attempt in (0, 1):
                if self.conn is None:
                    self.conn = self._connect()
                try:
                    self.conn.send({**msg, "session": self.sid})
                    return self.conn.recv()
                except (EOFError, OSError):
                    self.conn = None        # it ended (idle): started again once
                    if attempt:
                        raise
        return {"ok": False}

    def close(self) -> None:
        with contextlib.suppress(Exception):
            if self.conn is not None:
                self.request({"op": "end"})
                self.conn.close()
        self.conn = None


def ensure(pipe: str | None = None) -> None:
    """Start the daemon, detached and hidden, unless it answers already."""
    args = ([sys.executable, "--device-daemon"] if getattr(sys, "frozen", False)
            else [sys.executable, "-m", "cuse.device_daemon"])
    if pipe:
        args += ["--pipe", pipe]
    args += ["--idle", str(_limit("device.idle"))]       # the starting run's setting
    flags = 0x00000008 | 0x00000200 | 0x08000000      # DETACHED, NEW_PROCESS_GROUP, NO_WINDOW
    subprocess.Popen(args, creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, cwd=str(Path(__file__).resolve().parents[1]))


def settings_of(ctx) -> dict:
    cfg = ctx.config
    return {"mode": getattr(cfg, "mode", "ask"), "screen": dict(getattr(cfg, "screen", {}) or {}),
            "desktop": dict(getattr(cfg, "desktop", {}) or {}), "manifest": getattr(cfg, "manifest", None),
            "models": dict(getattr(cfg, "models", {}) or {}), "workdir": str(getattr(ctx, "workdir", ".")),
            "driver_sees": bool(ctx.state.get("driver_sees"))}


def wrap(tools: dict, ctx, client: Client | None = None) -> dict:
    """The run's tools with app_*, screen_* and look running in the daemon. Their facts come from
    the daemon too, so the gate (still here) judges what will really be pressed."""
    from .types import ToolResult
    client = client or Client(getattr(getattr(ctx, "session", None), "id", "") or secrets.token_hex(8))
    ctx.state["device_client"] = client

    def remote(tool):
        def run(args, c):
            got = client.request({"op": "run", "tool": tool.name, "args": args, "settings": settings_of(c)})
            if not got.get("ok"):
                return ToolResult(got.get("text") or "the device daemon did not answer", ok=False)
            if got.get("surface"):
                c.state["surface_read"] = lambda: client.request({"op": "surface", "settings": settings_of(c)}).get("text", "")
            r = got["result"]
            return ToolResult(r["text"], ok=r["ok"], changed=r["changed"], signature=r["signature"], data=r["data"])

        def facts(args, c):
            got = client.request({"op": "facts", "tool": tool.name, "args": args, "settings": settings_of(c)})
            if not got.get("ok"):
                raise RuntimeError(got.get("text") or "the device daemon gave no facts")    # the gate fails closed
            return got.get("facts")
        return replace(tool, run=run, facts=facts if tool.facts else None)
    return {name: (remote(t) if is_device_tool(t) else t) for name, t in tools.items()}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m cuse.device_daemon")
    ap.add_argument("--pipe", default="")
    ap.add_argument("--idle", type=float, default=None)
    a = ap.parse_args(argv)
    key = _key(create=True)
    return Daemon(a.idle).serve(a.pipe or pipe_name(), key)


if __name__ == "__main__":
    sys.exit(main())
