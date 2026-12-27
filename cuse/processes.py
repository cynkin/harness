"""Held processes (docs/designs/held-processes.md): every process a run starts, and nothing else.

A background shell command or an app the agent opened goes into the run's registry,
ctx.state["started_pids"], and into <session>/processes.json so the app can list and stop them
after the run. A stop is by pid, only for a pid in a registry, and only while that pid is still
the same process (its start time matches): a reused pid belongs to someone else and is never
touched. Nothing is ever stopped by name.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

FILE = "processes.json"
WINDOWS = sys.platform == "win32"


# ------------------------------------------------------------------ the operating system

def started_at(pid: int) -> float | None:
    """When process `pid` started (seconds since the epoch), or None when there is no such process."""
    if WINDOWS:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))       # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            code = wintypes.DWORD()
            if k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:   # STILL_ACTIVE
                return None
            c, e, k, u = (wintypes.FILETIME() for _ in range(4))
            if not k32.GetProcessTimes(h, *(ctypes.byref(x) for x in (c, e, k, u))):
                return None
            ticks = (c.dwHighDateTime << 32) | c.dwLowDateTime
            return ticks / 1e7 - 11644473600
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return None
    try:
        return Path(f"/proc/{int(pid)}").stat().st_ctime
    except OSError:
        return 0.0                      # alive; no start time on this system


def _same(entry: dict) -> bool:
    """The entry's pid is still the process that was registered."""
    now = started_at(entry["pid"])
    if now is None:
        return False
    want = entry.get("os_started")
    return not want or not now or abs(now - want) < 2.0


def _kill_tree(pid: int) -> None:
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))], capture_output=True)
    else:
        from agent.shell import kill_tree
        kill_tree(int(pid))


# ------------------------------------------------------------------ the registry

def _save(ctx) -> None:
    folder = getattr(getattr(ctx, "session", None), "dir", None)
    if folder is None:
        return
    try:
        (Path(folder) / FILE).write_text(json.dumps(ctx.state.get("started_pids", []), indent=1), encoding="utf-8")
    except OSError:
        pass


def register(ctx, pid: int, command: str, kind: str, not_before: float | None = None) -> dict | None:
    """Add a process the run started. `not_before`: a time the process must have started after
    (an app window may belong to a program that was already running: that one is not ours)."""
    os_started = started_at(pid)
    if os_started is None or (not_before and os_started and os_started < not_before - 1.0):
        return None
    reg = ctx.state.setdefault("started_pids", [])
    if any(e["pid"] == pid and e["state"] == "running" for e in reg):
        return None
    entry = {"pid": int(pid), "command": str(command)[:300], "kind": kind, "started": time.time(),
             "os_started": os_started, "state": "running"}
    reg.append(entry)
    _save(ctx)
    return entry


def refresh(entries: list[dict]) -> list[dict]:
    for e in entries:
        if e.get("state") == "running" and not _same(e):
            e["state"] = "ended"
    return entries


def listing(ctx) -> list[dict]:
    out = refresh(ctx.state.get("started_pids", []))
    _save(ctx)
    return out


def stop_entry(entries: list[dict], pid: int) -> tuple[bool, str]:
    """Stop `pid` if it is in `entries` and still the same process. Marks the entry."""
    entry = next((e for e in reversed(entries) if e["pid"] == int(pid)), None)
    if entry is None:
        return False, f"pid {pid} was not started by cuse in this run; it is not stopped."
    if entry["state"] != "running" or not _same(entry):
        entry["state"] = entry["state"] if entry["state"] == "stopped" else "ended"
        return False, f"pid {pid} ({entry['command'][:60]}) is not running any more."
    from .sandbox import docker        # a Docker job: its container first, by its recorded id
    docker.kill_by_client(entry["pid"])
    _kill_tree(entry["pid"])
    entry["state"], entry["stopped"] = "stopped", time.time()
    return True, f"stopped pid {pid} ({entry['command'][:60]})."


def stop(ctx, pid: int) -> tuple[bool, str]:
    ok, text = stop_entry(ctx.state.setdefault("started_pids", []), pid)
    _save(ctx)
    return ok, text


# ------------------------------------------------------------------ across sessions (the app)

def all_sessions(root: Path) -> list[dict]:
    """Every registered process under the sessions folder `root`, newest first, with its session."""
    out = []
    for f in Path(root).glob(f"*/{FILE}"):
        try:
            entries = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for e in refresh(entries):
            out.append({**e, "session": f.parent.name})
    return sorted(out, key=lambda e: -e.get("started", 0))


def stop_in_sessions(root: Path, pid: int) -> tuple[bool, str]:
    for f in Path(root).glob(f"*/{FILE}"):
        try:
            entries = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if any(e.get("pid") == int(pid) for e in entries):
            ok, text = stop_entry(entries, pid)
            f.write_text(json.dumps(entries, indent=1), encoding="utf-8")
            return ok, text
    return False, f"pid {pid} was not started by cuse; it is not stopped."
