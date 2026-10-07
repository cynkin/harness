"""The cuse panel, from the run's side: a window always on screen with the run's
log, what it is doing now, its budgets, and the person's yes (docs/designs/panel.md).

The panel is its own process (python -m agent.panel) and outlives a run; a run
connects to it, or starts it. Nothing here ever holds a run up: events go out
from a background thread, and when there is no panel (no pywebview, CUSE_PANEL=0,
a bench, the window closed) every question goes to the terminal as before.

    connect()        find the panel, or start it; True if connected
    tee()            the terminal's lines go to the panel's log too
    begin/end        a run's start and its result (the outermost run only)
    now, plan, stats what it is doing, the plan's steps, the budgets
    put(request)     a question answered in the panel, or NOBODY
    stopped()        the person pressed Stop
    target(box)      where the next input goes, for the corners on screen
    held()           the person pressed Take over, and has not handed back
    notes()          what the person has told the run while it works (steering)
    avoid(x, y)      move the window if a real click is about to land on it
"""
import ctypes
import ctypes.wintypes
import importlib.util
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid

import requests

from .. import config

TITLE = "cuse panel"            # the window's title: how the engine knows to leave it alone
INFO = config.RUNS_DIR / "panel.json"
NOBODY = object()               # put(): no panel to ask; ask at the terminal
TIMED_OUT = object()            # put(): nobody answered within the time given

_link = None                    # {"url", "token"} while connected
_http = requests.Session()
_out = queue.Queue()
_stop = threading.Event()
_held = threading.Event()       # the person took over (Take over in the panel)
_notes = []                     # the person's notes to this run, in order
_remember = set()               # approval kinds the person said not to ask about again, this run
_stats, _dirty = {}, threading.Event()
_depth = [0]                    # begin() nesting: a plan's steps are runs inside a run
_result = {}
_sender = None
_failures = [0]


# ------------------------------------------------------------- connecting

def enabled():
    return os.getenv("CUSE_PANEL", "1") != "0" and not config.UNATTENDED


def available():
    """Can a panel be started here? pywebview is the one extra it needs."""
    return importlib.util.find_spec("webview") is not None


def connected():
    return _link is not None


def _read_info():
    try:
        return json.loads(INFO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _call(method, route, timeout=2.0, **kw):
    r = _http.request(method, _link["url"] + route, timeout=timeout,
                      headers={"X-Cuse-Token": _link["token"]}, **kw)
    r.raise_for_status()
    return r.json()


def _alive(info):
    try:
        r = _http.get(info["url"] + "/ping", headers={"X-Cuse-Token": info["token"]}, timeout=0.5)
        return r.ok
    except (requests.RequestException, KeyError, TypeError):
        return False


def code_stamp():
    """What the panel's code is now: its files' latest change. A panel started
    before a change runs the old code (live, 29 Sept: Take over and steering
    did nothing, the open panel predating them)."""
    here = os.path.dirname(os.path.abspath(__file__))
    files = [os.path.join(here, f) for f in os.listdir(here) if f.endswith(".py")]
    files += [os.path.join(here, "ui", f) for f in os.listdir(os.path.join(here, "ui"))]
    return int(max(os.path.getmtime(f) for f in files))


def _retire(info):
    """Ask an out-of-date panel to close (the run's token may: it only closes)."""
    try:
        _http.post(info["url"] + "/retire", headers={"X-Cuse-Token": info["token"]}, timeout=1)
    except requests.RequestException:
        pass
    end = time.time() + 5
    while time.time() < end and _alive(info):
        time.sleep(0.15)


def connect(start=True, wait=10.0):
    """Connect to the panel, starting it when it is not running. True if connected."""
    global _link, _sender
    if _link:
        return True
    if not enabled():
        return False
    info = _read_info()
    if start and info and info.get("code") != code_stamp() and _alive(info):
        _retire(info)
    if not (info and _alive(info)):
        if not (start and available()):
            return False
        _start_panel()
        end = time.time() + wait
        while time.time() < end:
            info = _read_info()
            if info and _alive(info):
                break
            time.sleep(0.15)
        else:
            return False
    _link, _failures[0] = info, 0
    if _sender is None or not _sender.is_alive():
        _sender = threading.Thread(target=_send_loop, daemon=True, name="cuse-panel-events")
        _sender.start()
    return True


def _start_panel():
    """python -m agent.panel, detached: it stays when this run ends."""
    exe = sys.executable
    windowless = os.path.join(os.path.dirname(exe), "pythonw.exe")
    flags = 0x00000008 | 0x00000200 | 0x08000000    # DETACHED_PROCESS, NEW_PROCESS_GROUP, NO_WINDOW
    subprocess.Popen([windowless if os.path.exists(windowless) else exe, "-m", "agent.panel"],
                     cwd=str(config.PROJECT_ROOT), creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _gone():
    """The panel stopped answering: questions go back to the terminal."""
    global _link
    _link = None


# ----------------------------------------------------------------- events

def event(kind, **data):
    if _link:
        _out.put({"kind": kind, "t": time.time(), **data})


def _send_loop():
    """Send events in small batches; at least once a second, for the Stop."""
    while True:
        batch = []
        try:
            batch.append(_out.get(timeout=0.25))
            while len(batch) < 200:
                batch.append(_out.get_nowait())
        except queue.Empty:
            pass
        if _dirty.is_set():
            _dirty.clear()
            batch.append({"kind": "stats", "t": time.time(), **_stats})
        if not _link:
            continue
        # Twice a second at least: a Take over is felt within half a second.
        if not batch and time.time() - _send_loop.last < 0.5:
            continue
        try:
            reply = _call("POST", "/events", json={"events": batch})
            _send_loop.last, _failures[0] = time.time(), 0
            if reply.get("stop"):
                _stop.set()
            (_held.set if reply.get("held") else _held.clear)()
            if len(reply.get("notes") or ()) > len(_notes):
                _notes[:] = reply["notes"]
        except requests.RequestException:
            _failures[0] += 1
            if _failures[0] >= 3:
                _gone()


_send_loop.last = 0.0


def flush(timeout=1.5):
    """Wait until the events so far have gone out (before the process ends)."""
    end = time.time() + timeout
    while _link and (not _out.empty() or _dirty.is_set()) and time.time() < end:
        time.sleep(0.05)
    time.sleep(0.1)


def begin(goal, mode, **limits):
    """A run starts. True for the outermost one (a plan, not its steps): it is
    the one that resets the panel, the Stop and the budgets."""
    _depth[0] += 1
    if _depth[0] > 1:
        return False
    from .. import ledger, usage
    usage.reset()
    ledger.start(goal, mode, **limits)
    _stop.clear()
    _held.clear()
    _notes.clear()
    _remember.clear()
    _stats.clear()
    _result.clear()
    event("run", goal=goal, mode=mode, started=time.time(), **limits)
    return True


def end(outer, claimed, why):
    _depth[0] = max(_depth[0] - 1, 0)
    if outer:
        from .. import ledger
        ledger.finish(claimed, why, _result.get("answer"))
        event("end", claimed=bool(claimed), why=why, **_result)
        flush()


def answer(text=None, rows=None):
    """What the goal asked to know, for the result card."""
    if text:
        _result["answer"] = text
    if rows:
        _result["rows"] = rows


def now(action, target="", detail=""):
    """What the run is doing this moment: "CLICK", '"Search"'."""
    event("now", action=action, target=str(target or "")[:300], detail=str(detail or "")[:300])


def target(box, says=""):
    """Where the next input goes, (left, top, right, bottom) in screen pixels,
    and the move in words ("click 'Save changes'"): the panel closes four
    corners in on it and glides a drawn pointer there (agent/panel/edge.py)."""
    event("target", box=[int(v) for v in box], says=str(says or "")[:120])


def plan(steps, at):
    """The plan's steps as text, and how many are done."""
    from .. import ledger
    ledger.plan(steps, at)
    event("plan", steps=steps, at=at)


def stats(**values):
    """Budgets: steps, max_steps, decisions, tokens (usage.totals()), waited..."""
    _stats.update(values)
    if _link:
        _dirty.set()


# ------------------------------------------------------------ the terminal

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class _Tee:
    """sys.stdout that also sends each whole line to the panel's log."""

    def __init__(self, inner):
        self.inner, self.part = inner, ""

    def write(self, text):
        written = self.inner.write(text)
        if _link:
            self.part += text
            *lines, self.part = self.part.split("\n")
            for line in lines:
                if (line := ANSI.sub("", line).rstrip()):
                    event("log", text=line[:2000])
        return written

    def __getattr__(self, name):
        return getattr(self.inner, name)


def tee():
    if not isinstance(sys.stdout, _Tee):
        sys.stdout = _Tee(sys.stdout)


# -------------------------------------------------------------- questions

def category(request):
    """The [approval] kind a request is about, for the card's colour and its
    "don't ask again": purchase, message, delete, account, apps, risky_apps..."""
    if request.get("category"):
        return request["category"]
    if request.get("kind") != "approval":
        return None
    from .. import policy, surface
    if request.get("verb") == "launch":
        return "risky_apps" if surface.on_risky_list(request.get("arg") or "") else "apps"
    return policy.kind_of(f"{request.get('arg') or ''}")


def remembers(request):
    """Did the person say not to ask again about this kind, this run?"""
    kind = category(request)
    return bool(kind) and kind in _remember


def put(request, timeout=None):
    """The person's answer from the panel; TIMED_OUT after `timeout` s with none;
    NOBODY when there is no panel to ask (the caller asks at the terminal)."""
    if not _link and not connect(start=False):
        return NOBODY
    qid = uuid.uuid4().hex
    request = {**request, "category": category(request)}
    if request["category"]:
        from .. import policy
        request["mode"] = policy.mode(request["category"])
    if timeout is not None:
        request["deadline"] = time.time() + timeout
    try:
        _call("POST", "/ask", json={"id": qid, "request": request})
        end = None if timeout is None else time.time() + timeout
        while True:
            wait = 20 if end is None else max(min(end - time.time(), 20), 0)
            got = _call("GET", "/answer", timeout=wait + 5, params={"id": qid, "wait": wait})
            if got.get("answered") and got.get("auto"):
                # Given up on: the time-out's own default, never a yes for a question without one.
                return TIMED_OUT if timeout is not None else None
            if got.get("answered"):
                if got.get("remember") and request["category"]:
                    _remember.add(request["category"])
                return got.get("answer")
            if got.get("gone"):
                return NOBODY
            if end is not None and time.time() >= end:
                _call("POST", "/cancel", json={"id": qid, "note": "no answer: allowed"
                      if request["kind"] == "approval" else
                      f"no answer: took \"{request.get('default')}\""})
                return TIMED_OUT
    except requests.RequestException:
        _gone()
        return NOBODY


def stopped():
    """The person pressed Stop in the panel."""
    return _stop.is_set()


def held():
    """The person pressed Take over in the panel and has not handed back."""
    return _held.is_set()


def wait_while_held(log=print):
    """While the person has the machine: no input, no reading, until they hand
    back (or Stop). Seconds waited, not counted as the run's; 0 if not held."""
    if not _held.is_set():
        return 0.0
    from .. import timing
    log("  .. you have taken over: cuse waits until you hand back in the panel")
    start = time.monotonic()
    with timing.waiting():
        while _held.is_set() and not _stop.is_set() and _link:
            time.sleep(0.2)
    took = time.monotonic() - start
    log(f"  .. handed back after {took:.0f} s: reading the screen again")
    return took


def notes():
    """What the person has told this run while it works, oldest first."""
    return list(_notes)


# ----------------------------------------------------------- the window

def window():
    """The panel's window handle, or None."""
    try:
        ctypes.windll.user32.FindWindowW.restype = ctypes.wintypes.HWND
        return ctypes.windll.user32.FindWindowW(None, TITLE) or None
    except (AttributeError, OSError):
        return None


def is_panel(hwnd):
    """Is `hwnd` the panel, or one of its lit screen edges? Never a window to work in."""
    try:
        buf = ctypes.create_unicode_buffer(64)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 64)
        return buf.value in (TITLE, "cuse edge")
    except (AttributeError, OSError):
        return False


def avoid(x, y, margin=12):
    """Before a real click at (x, y): if the panel is over that point, move it
    to the other side of the screen. The panel is always on top, and a click
    there would land on it, not on the app."""
    hwnd = window()
    if not hwnd:
        return False
    r = ctypes.wintypes.RECT()
    user32 = ctypes.windll.user32
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    if not (r.left - margin <= x <= r.right + margin and r.top - margin <= y <= r.bottom + margin):
        return False
    area = ctypes.wintypes.RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)      # SPI_GETWORKAREA
    width = r.right - r.left
    on_right = (r.left + r.right) / 2 > (area.left + area.right) / 2
    new_x = area.left + 16 if on_right else area.right - width - 16
    user32.SetWindowPos.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.HWND] + [ctypes.c_int] * 4 + [ctypes.c_uint]
    user32.SetWindowPos(hwnd, ctypes.wintypes.HWND(-1), new_x, r.top, 0, 0, 0x0001 | 0x0010)  # TOPMOST; NOSIZE, NOACTIVATE
    time.sleep(0.05)
    return True

