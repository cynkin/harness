"""cuse's own windows, which the agent's input never reaches (docs/designs/app-v4.md, Safety).

The agent must never answer its own approval. The answer is the person's: the floating approval
(the Tauri window "cuse approval"), the main window's card, the cuse panel. So every way the
device layer sends input refuses a cuse window before anything is sent:

- real input (pyautogui, SendInput: clicks, keys, typing, drags, scrolls, raw moves) aimed at a
  point on a cuse window, or keys while a cuse window is in front;
- a posted click or posted keys (PostMessage) to a cuse window;
- UI Automation: a Window (agent/native/window.py) is never made for a cuse window, and the
  element under a point is never invoked there;
- the window lists the agent picks from (app_list, the screen tools) never show one.

What is a cuse window (is_own): its top-level window belongs to one of cuse's processes:
  - this process (the server, where the runs and their tools live; the development window);
  - every pid claimed with claim(): the desktop shell (cuse.exe, which owns the main window and
    the floating approval) is claimed by the server at start (--parent-pid), and the claim is
    kept in CUSE_OWN_PIDS so helpers the server starts (the admin helper, the device worker)
    inherit it;
  - the cuse panel's process (agent/panel writes its pid in panel.json; a stale file, whose pid
    now belongs to another program or a newer process, counts for nothing). For refusing only:
    the file is one a program could write, so the answer guard leaves the panel out (panel=False);
    a forged file can make the agent refuse more, never make a press count;
  - the island (docs/designs/island.md), by its program's name, in every cuse process however it was
    started. For refusing only, like the panel: a program that takes the name makes the agent refuse more;
  - a WebView2 process (msedgewebview2.exe) started by one of those (its popups).
Never by title: anyone can copy a title.

This is one layer of five (app-v4.md, Safety). The others: the floating approval is excluded from
screen capture; the server takes an answer or a gate change from its windows only after the
person's own click or key on a cuse window (cuse/app/answer_guard.py: input Windows marks as
injected never counts); the page binds each press to the control it went to (ui/ui/gesture.js);
the token is in no URL.

`acting()` marks the time the agent's input is being sent: the answer guard refuses an answer
that arrives meanwhile (busy()).
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path

ENV = "CUSE_OWN_PIDS"
WEBVIEW = "msedgewebview2.exe"
GA_ROOT, GA_ROOTOWNER = 2, 3
TABLE_TTL = 2.0                             # seconds a process table is reused
BUSY_TAIL = 0.3                             # an answer this soon after the agent's input is refused

REFUSAL = ("nothing was sent: that is one of cuse's own windows (its approval, its panel or its main "
           "window). The agent never clicks, types into or reads them; only the person answers there.")


class OwnWindow(Exception):
    """Input aimed at a cuse window was refused; nothing was sent."""

    def __init__(self, message: str = REFUSAL):
        super().__init__(message)


_win = sys.platform == "win32"
_lock = threading.Lock()
_acting = {"n": 0, "last": 0.0}
_table = {"at": 0.0, "parent": {}, "exe": {}}


def _u():
    u = ctypes.WinDLL("user32")             # private: other modules set argtypes on windll.user32
    u.GetAncestor.restype = w.HWND
    u.GetAncestor.argtypes = [w.HWND, w.UINT]
    u.WindowFromPoint.restype = w.HWND
    u.WindowFromPoint.argtypes = [w.POINT]
    u.GetForegroundWindow.restype = w.HWND
    u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    u.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
    u.IsWindow.argtypes = [w.HWND]
    return u


_user32 = _u() if _win else None


# ---------------------------------------------------------------- whose processes

def claim(*pids) -> None:
    """Mark processes as cuse's own (the desktop shell). Kept in the environment, so processes
    started from here later inherit the claim."""
    have = _claimed()
    have.update(int(p) for p in pids if p and int(p) > 0)
    os.environ[ENV] = ",".join(str(p) for p in sorted(have))


def _claimed() -> set[int]:
    out = set()
    for part in (os.environ.get(ENV) or "").split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return out


ISLAND = "cuse-island.exe"
PANEL_EXES = frozenset({"python.exe", "pythonw.exe", "cuse.exe", "cuse-server.exe"})


def _started(pid: int) -> float | None:
    """When process `pid` started (time.time() seconds), or None."""
    if not _win:
        return None
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = w.HANDLE
    k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k32.CloseHandle.argtypes = [w.HANDLE]
    h = k32.OpenProcess(0x1000, False, int(pid))           # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return None
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return ticks / 1e7 - 11644473600
    finally:
        k32.CloseHandle(h)


def _panel_pid() -> int:
    """The cuse panel's process, from panel.json; 0 when that file is stale: the pid now belongs
    to another program, or to a process started after the file was written."""
    try:
        from agent import config
        f = Path(config.RUNS_DIR / "panel.json")
        info = json.loads(f.read_text(encoding="utf-8"))
        pid = int(info.get("pid") or 0)
        if not pid or not _win:
            return 0
        _, exe = _processes()
        started = _started(pid)
        if exe.get(pid) not in PANEL_EXES or started is None or started > f.stat().st_mtime + 2:
            return 0
        return pid
    except Exception:
        return 0


def pids(panel: bool = True) -> set[int]:
    """The processes whose windows are cuse's. With panel=False, without the panel's and the island's: panel.json
    is a file under RUNS_DIR that a program the agent runs could write, so it may only ever make
    the agent refuse more (the device layer), never make a press count (answer_guard)."""
    out = {os.getpid()} | _claimed()
    if panel and (p := _panel_pid()):
        out.add(p)
    if panel and _win:
        out.update(p for p, exe in _processes()[1].items() if exe == ISLAND)
    return out


def refresh() -> None:
    """Read the process table again at the next question (the island has just started)."""
    _table["at"] = 0.0


class _Entry(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32),
                ("th32ProcessID", ctypes.c_uint32), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", ctypes.c_uint32), ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_uint32), ("szExeFile", ctypes.c_wchar * 260)]


def _processes() -> tuple[dict, dict]:
    """(pid -> parent pid, pid -> exe name in lower case), reused for TABLE_TTL seconds."""
    now = time.monotonic()
    if now - _table["at"] < TABLE_TTL and _table["parent"]:
        return _table["parent"], _table["exe"]
    parent, exe = {}, {}
    k32 = ctypes.WinDLL("kernel32")
    k32.CreateToolhelp32Snapshot.restype = w.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    k32.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(_Entry)]
    k32.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(_Entry)]
    k32.CloseHandle.argtypes = [w.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(2, 0)          # TH32CS_SNAPPROCESS
    if not snap or snap == w.HANDLE(-1).value:
        return parent, exe
    try:
        e = _Entry()
        e.dwSize = ctypes.sizeof(_Entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            parent[e.th32ProcessID] = e.th32ParentProcessID
            exe[e.th32ProcessID] = e.szExeFile.lower()
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    _table.update(at=now, parent=parent, exe=exe)
    return parent, exe


def own_pid(pid: int, mine: set[int] | None = None, table=None) -> bool:
    """Is process `pid` cuse's: one of `mine`, or a WebView2 process one of them started.
    `table` stands in for the process table in tests: (parent, exe)."""
    if not pid:
        return False
    mine = pids() if mine is None else mine
    if pid in mine:
        return True
    parent, exe = table if table is not None else (_processes() if _win else ({}, {}))
    return exe.get(pid) == WEBVIEW and parent.get(pid) in mine


# ---------------------------------------------------------------- whose windows

def _pid_of(hwnd) -> int:
    pid = w.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def is_own(hwnd, panel: bool = True) -> bool:
    """Is `hwnd`, or the top-level window it is part of, or that window's owner, cuse's? By the
    process only: a title can be copied by anyone (an Explorer window on a folder named cuse).
    panel=False leaves the cuse panel out (see pids)."""
    if not _win or not hwnd:
        return False
    hwnd = int(hwnd)
    mine = pids(panel)
    seen = set()
    for h in (hwnd, _user32.GetAncestor(hwnd, GA_ROOT), _user32.GetAncestor(hwnd, GA_ROOTOWNER)):
        if not h or h in seen:
            continue
        seen.add(h)
        if own_pid(_pid_of(h), mine):
            return True
    return False


def at_point(x, y) -> int:
    """The window under screen point (x, y), 0 if none."""
    if not _win:
        return 0
    return _user32.WindowFromPoint(w.POINT(int(x), int(y))) or 0


def foreground() -> int:
    return (_user32.GetForegroundWindow() or 0) if _win else 0


def cursor() -> tuple[int, int] | None:
    if not _win:
        return None
    p = w.POINT()
    return (p.x, p.y) if _user32.GetCursorPos(ctypes.byref(p)) else None


# ---------------------------------------------------------------- the refusals

def refuse_window(hwnd) -> None:
    """Raise OwnWindow when `hwnd` is cuse's."""
    if is_own(hwnd):
        raise OwnWindow()


def refuse_point(x, y) -> None:
    """Raise OwnWindow when screen point (x, y) is on a cuse window."""
    if is_own(at_point(x, y)):
        raise OwnWindow()


def refuse_keys() -> None:
    """Raise OwnWindow when keys sent now would reach a cuse window (it is in front)."""
    if is_own(foreground()):
        raise OwnWindow()


def refuse_here() -> None:
    """Raise OwnWindow when the pointer is on a cuse window now (a click with no point given)."""
    at = cursor()
    if at is not None:
        refuse_point(*at)


# The pyautogui calls that press at a point (or where the pointer is when none is given), and
# those that move by an amount. A bare move (moveTo) presses nothing and is let through: putting
# the person's pointer back where it was may land on a cuse window.
POINTED = frozenset({"click", "doubleClick", "tripleClick", "rightClick", "middleClick",
                     "dragTo", "mouseDown", "mouseUp", "scroll", "hscroll"})
SCROLLS = frozenset({"scroll", "hscroll"})         # (clicks, x, y): the point comes second
KEYED = frozenset({"press", "write", "typewrite", "hotkey", "keyDown", "keyUp"})
RELATIVE = frozenset({"moveRel", "dragRel"})
_num = (int, float)


def _point(name: str, args: tuple, kwargs: dict):
    first = 1 if name in SCROLLS else 0
    x = kwargs.get("x", args[first] if len(args) > first else None)
    y = kwargs.get("y", args[first + 1] if len(args) > first + 1 else None)
    if isinstance(x, (tuple, list)) and len(x) == 2:
        x, y = x
    return (x, y) if isinstance(x, _num) and isinstance(y, _num) else None


def check_send(name: str, args: tuple, kwargs: dict) -> None:
    """The check for one pyautogui call `name` (agent/primitives.py wraps every one with it)."""
    if name in KEYED:
        refuse_keys()
        return
    at = _point(name, args, kwargs)
    if name in POINTED:
        if at is not None:
            refuse_point(*at)
        if at is None or name == "dragTo":
            refuse_here()                   # where the pointer is now: no point given, a drag's start
    elif name in RELATIVE:
        refuse_here()
        now = cursor()
        if at is not None and now is not None:
            refuse_point(now[0] + at[0], now[1] + at[1])


# ---------------------------------------------------------------- the agent is acting

@contextmanager
def acting():
    """Around every send of the agent's input: busy() is True meanwhile and BUSY_TAIL after."""
    with _lock:
        _acting["n"] += 1
    try:
        yield
    finally:
        with _lock:
            _acting["n"] -= 1
            _acting["last"] = time.monotonic()


def busy(tail: float = BUSY_TAIL) -> bool:
    """Is the agent's input being sent now, or was it within `tail` seconds?"""
    with _lock:
        return _acting["n"] > 0 or (bool(_acting["last"]) and time.monotonic() - _acting["last"] < tail)
