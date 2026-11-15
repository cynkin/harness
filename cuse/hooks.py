"""Hooks: the person's own commands, run by the harness at fixed points of a run.

See docs/designs/hooks.md. A hook gets one JSON object on stdin and answers by its exit code:
0 goes on (stdout, if any, is a note for the model), 2 blocks (before_tool and finish only;
stderr is the reason), anything else, or a timeout, is an error that is logged and ignored, so
a broken hook never breaks a run. A hook can never grant anything: the gate has already said
yes before a hook is asked. No model, no network.
"""
from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field

EVENTS = ("run_start", "before_tool", "after_tool", "finish", "run_end")
TOOL_EVENTS = ("before_tool", "after_tool")
BLOCKING = ("before_tool", "finish")    # where exit 2 means "no"; elsewhere it is an error
BLOCK = 2
DEFAULT_TIMEOUT, MAX_TIMEOUT = 10, 120
NOTE_CHARS = 1000                       # of a hook's stdout (a note) or stderr (a reason)
RESULT_CHARS = 4000                     # of a tool result in the after_tool payload


class HookError(ValueError):
    """A bad [[hooks]] entry in cuse.toml."""


@dataclass
class Hook:
    on: str
    run: str
    match: str = ""                     # a tool-name glob; "" is every tool
    timeout: float = DEFAULT_TIMEOUT

    def wants(self, event: str, tool: str = "") -> bool:
        if self.on != event:
            return False
        if event in TOOL_EVENTS and self.match:
            return fnmatch.fnmatchcase(tool, self.match)
        return True


@dataclass
class HookResult:
    blocked: bool = False
    reason: str = ""
    notes: list[str] = field(default_factory=list)


def load(config) -> list[Hook]:
    """The hooks of cuse.toml, in file order. Raises HookError naming the first bad entry."""
    out = []
    for n, entry in enumerate(getattr(config, "hooks", None) or [], 1):
        where = f"cuse.toml [[hooks]] entry {n}"
        if not isinstance(entry, dict):
            raise HookError(f"{where} is not a table")
        on, run = entry.get("on"), entry.get("run")
        if on not in EVENTS:
            raise HookError(f"{where}: on = {on!r}; it must be one of {', '.join(EVENTS)}")
        if not isinstance(run, str) or not run.strip():
            raise HookError(f"{where}: run, the command to run, is missing")
        match = entry.get("match", "")
        if not isinstance(match, str):
            raise HookError(f"{where}: match must be a tool-name pattern such as \"shell_*\"")
        timeout = entry.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise HookError(f"{where}: timeout must be a number of seconds above 0")
        unknown = set(entry) - {"on", "run", "match", "timeout"}
        if unknown:
            raise HookError(f"{where}: unknown key {sorted(unknown)[0]!r} (the keys are on, run, match, timeout)")
        out.append(Hook(on, run.strip(), match, min(float(timeout), MAX_TIMEOUT)))
    return out


def fire(event: str, ctx, hooks: list[Hook] | None = None, **payload) -> HookResult:
    """Run the hooks of `event`, in file order, and log each as a `hook` event. The first block
    wins and the rest are not run. `payload`: tool, args, result (a ToolResult), answer, status.
    Never raises: a hook that cannot even start is an error like any other."""
    if hooks is None:
        try:
            hooks = load(ctx.config)
        except HookError:
            return HookResult()         # reported once, at run start
    tool = payload.get("tool") or ""
    chosen = [h for h in hooks if h.wants(event, tool)]
    out = HookResult()
    if not chosen:
        return out
    data = _payload(event, ctx, payload)
    for hook in chosen:
        code, stdout, stderr, seconds, error = _call(hook, data, ctx)
        blocked = code == BLOCK and event in BLOCKING
        note = ""
        if code == 0:
            note = stdout.strip()[:NOTE_CHARS]
        elif code == BLOCK and not blocked:
            error = f"exit 2 cannot block a {event} hook"
        elif code is not None and code != BLOCK:
            error = error or f"exit {code}"
        fields = {"on": event, "run": hook.run, "tool": tool or None, "code": code,
                  "seconds": seconds, "blocked": blocked, "note": note}
        if error:
            fields["error"] = (error + (f": {stderr.strip()[:300]}" if stderr.strip() else ""))[:500]
        if blocked:
            fields["reason"] = stderr.strip()[:NOTE_CHARS]
        try:
            ctx.session.append("hook", **fields)
        except Exception:
            pass
        if note:
            out.notes.append(note)
        if blocked:
            out.blocked = True
            out.reason = stderr.strip()[:NOTE_CHARS] or f"a hook said no ({hook.run})"
            break
    return out


def _payload(event: str, ctx, payload: dict) -> dict:
    session = getattr(ctx, "session", None)
    data = {"event": event, "session": getattr(session, "id", ""), "goal": ctx.goal,
            "workdir": str(ctx.workdir), "depth": ctx.depth}
    request = (ctx.state or {}).get("request")
    if request:
        data["request"] = request       # the latest follow-up; goal stays the first request
    if event in TOOL_EVENTS:
        data["tool"] = payload.get("tool", "")
        data["args"] = payload.get("args") or {}
    if event == "after_tool" and payload.get("result") is not None:
        r = payload["result"]
        data["result"] = {"ok": r.ok, "changed": r.changed, "text": str(r.text)[:RESULT_CHARS]}
    if event in ("finish", "run_end"):
        data["answer"] = payload.get("answer", "")
    if event == "run_end":
        data["status"] = payload.get("status", "")
    return data


def _call(hook: Hook, data: dict, ctx) -> tuple[int | None, str, str, float, str]:
    """(exit code or None, stdout, stderr, seconds, error). Through the system shell, in the
    home folder, with no window; on a timeout the hook and what it started are stopped by id."""
    start = time.monotonic()
    root = str(getattr(ctx.config, "root", "") or os.getcwd())
    kw: dict = {}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(hook.run, shell=True, cwd=root, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    except Exception as e:
        return None, "", "", 0.0, f"could not start: {type(e).__name__}: {e}"
    raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
    try:
        out, err = proc.communicate(raw, timeout=hook.timeout)
    except subprocess.TimeoutExpired:
        _stop(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        return None, "", "", round(time.monotonic() - start, 2), f"timed out after {hook.timeout:g} s"
    except Exception as e:              # a hook that closed stdin early, and the like
        _stop(proc)
        return None, "", "", round(time.monotonic() - start, 2), f"{type(e).__name__}: {e}"
    seconds = round(time.monotonic() - start, 2)
    return (proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), seconds, "")


def _stop(proc: subprocess.Popen) -> None:
    """The hook's process and its children, by the id this module started it with."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass
