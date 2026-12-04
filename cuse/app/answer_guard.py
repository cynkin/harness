"""The person's own press (docs/designs/app-v4.md, Safety): an answer to a request, or a write that
widens what the agent may do, counts from cuse's windows only when the person's own hand just
pressed on a cuse window.

The agent must never answer its own approval. The device layer already refuses every input the
agent's tools aim at a cuse window (agent/native/own.py). This is the layer behind it, for input
that does not pass through those tools (a script the agent runs that sends keys or clicks, or
drives UI Automation):

- Low-level keyboard and mouse hooks record each button press and key press on the machine:
  when, whether Windows marked it injected (SendInput, keybd_event, mouse_event, pyautogui: every
  program's input), and which window it went to (the window under the pointer, or the window in
  front for a key).
- A guarded request (needs_press) is taken only when, among the presses that went to a cuse window
  in the last WITHIN seconds, the latest is not injected and has not already been used. One press
  carries one guarded request: a script racing the person's click wins at most that one, and the
  person's own answer then fails where they see it. A posted message or a UI Automation Invoke
  leaves no press at all and is refused; a synthetic click or key is injected and is refused.
- Never while the agent's own input is being sent (own.busy()).
- Windows drops a low-level hook that is slow to return, without a word. Each check compares the
  last input Windows saw (GetLastInputInfo) with the last event the hooks saw: if Windows saw
  input the hooks missed, they are set again, and this request is refused as not watched.

The guarded requests: POST /api/requests/{rid} (answers), and the writes that widen the gate:
PUT /api/settings (except a body that only saves the window's layout, {"ui": ...}), anything under
/api/policy, PUT /api/limits, /api/presets, /api/keys. A refused request changes nothing (409);
the person presses again. Answers from a paired phone or Telegram do not come through here (they
are the person's by their own proof, reach.md).

Cost: input from assistive programs that inject it (the on-screen keyboard, voice control) is
injected too and is refused here; such a person answers from the phone. If the hooks cannot be
set, no guarded request from a window is taken (fail closed): a request then runs out as no.
"""
from __future__ import annotations

import ctypes
import re
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field

WITHIN = 3.0                    # seconds between the person's press and the request reaching here
KEEP = 512                      # presses kept (a fast typist elsewhere does not push the click out)
MISSED_MS = 1500                # input Windows saw this long after the hooks' last event: hooks lost
PRESSES = frozenset({0x201, 0x204, 0x207, 0x20B})           # button downs: left, right, middle, X
KEYS = frozenset({0x100, 0x104})                            # WM_KEYDOWN, WM_SYSKEYDOWN
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01

NOT_WATCHING = ("cuse could not confirm this came from you (it cannot watch for your click on "
                "this PC). Answer from your phone, or restart cuse.")
REWATCH = "cuse lost track of your clicks for a moment and is watching again. Press once more."
AGENT_BUSY = "The agent was using the mouse or keyboard at that moment. Press again."
NO_PRESS = "cuse did not see your click or key on its window. Press again."
INJECTED = ("That came from a program's input, not your own hand, so it was not taken. "
            "Press again.")

# (method, path) that need the person's press. A body of only {"ui": ...} on /api/settings (the
# saved layout, written by the page itself after a drag or a resize) does not.
GUARDED = [
    ("POST", re.compile(r"^/api/requests/[^/]+$")),
    ("PUT", re.compile(r"^/api/settings$")),
    ("*", re.compile(r"^/api/policy(/.*)?$")),
    ("PUT", re.compile(r"^/api/limits$")),
    ("*", re.compile(r"^/api/presets(/.*)?$")),
    ("*", re.compile(r"^/api/keys(/.*)?$")),
]


def needs_press(method: str, path: str, body) -> bool:
    if method == "GET":
        return False
    for m, rx in GUARDED:
        if (m == "*" or m == method) and rx.match(path):
            if path == "/api/settings" and isinstance(body, dict) and body and set(body) <= {"ui"}:
                return False
            return True
    return False


@dataclass(frozen=True)
class Press:
    t: float
    injected: bool
    hwnd: int
    kind: str                   # "mouse" or "key"
    n: int = 0                  # its number, so one press is used once


@dataclass
class _Ticks:
    seen: int = 0               # the hooks' last event, in GetTickCount ms
    lock: threading.Lock = field(default_factory=threading.Lock)


class AnswerGuard:
    """`own` is agent.native.own (tests hand in their own); `clock` is time.monotonic;
    `last_input` gives GetLastInputInfo's tick (None: not known)."""

    def __init__(self, own=None, clock=time.monotonic, within: float = WITHIN, last_input=None):
        if own is None:
            from agent.native import own
        self.own, self.clock, self.within = own, clock, within
        self.presses: deque[Press] = deque(maxlen=KEEP)
        self.watching = False
        self.used = 0                       # the number of the last press that carried a request
        self._n = 0
        self._ticks = _Ticks()
        self._last_input = last_input if last_input is not None else _last_input_tick
        self._procs = ()
        self._lock = threading.Lock()

    # -- what the hooks see

    def record(self, injected: bool, hwnd: int, kind: str, t: float | None = None, tick: int | None = None) -> None:
        with self._lock:
            self._n += 1
            self.presses.append(Press(self.clock() if t is None else t, bool(injected), int(hwnd or 0), kind, self._n))
        if tick is not None:
            self.saw(tick)

    def saw(self, tick: int) -> None:
        """The hooks saw an event at `tick` (any event, moves included)."""
        self._ticks.seen = int(tick) & 0xFFFFFFFF

    # -- the decision

    def refuse_request(self, method: str, path: str, body) -> str:
        """"" when the request may go on; else why not, for the person."""
        return self.refuse() if needs_press(method, path, body) else ""

    def hooks_lost(self) -> bool:
        """Did Windows see input the hooks did not (they were dropped)?"""
        last = self._last_input()
        seen = self._ticks.seen
        if last is None or not seen:
            return False
        return ((int(last) - seen) & 0xFFFFFFFF) < 0x80000000 and ((int(last) - seen) & 0xFFFFFFFF) > MISSED_MS

    def refuse(self) -> str:
        if not self.watching:
            return NOT_WATCHING
        if self.hooks_lost():
            self.watching = False
            self.start()
            return REWATCH if self.watching else NOT_WATCHING
        if self.own.busy():
            return AGENT_BUSY
        now = self.clock()
        mine: dict[int, bool] = {}
        with self._lock:
            aimed = None
            for p in reversed(list(self.presses)):
                if now - p.t > self.within:
                    break
                if p.hwnd not in mine:
                    mine[p.hwnd] = bool(self.own.is_own(p.hwnd))
                if mine[p.hwnd]:
                    aimed = p
                    break
            if aimed is None or aimed.n <= self.used:
                return NO_PRESS
            if aimed.injected:
                return INJECTED
            self.used = aimed.n             # this press has carried its one request
        return ""

    # -- the hooks (Windows)

    def start(self) -> bool:
        """Set the hooks on a thread of their own. True when they took."""
        if sys.platform != "win32":
            return False
        from ctypes import wintypes as w
        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        LRESULT, WPARAM, LPARAM = ctypes.c_ssize_t, ctypes.c_size_t, ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)
        user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, ctypes.c_void_p, ctypes.c_uint32)
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.UnhookWindowsHookEx.argtypes = (ctypes.c_void_p,)
        user32.CallNextHookEx.argtypes = (ctypes.c_void_p, ctypes.c_int, WPARAM, LPARAM)
        user32.CallNextHookEx.restype = LRESULT
        user32.WindowFromPoint.restype = ctypes.c_void_p
        user32.WindowFromPoint.argtypes = (w.POINT,)
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetMessageW.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint)
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p

        class Key(ctypes.Structure):
            _fields_ = [("vkCode", ctypes.c_uint32), ("scanCode", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                        ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]

        class Mouse(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                        ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]

        # Kept to a few calls: every click and key on the machine waits on these.
        def on_key(code, message, data):
            if code == 0:
                e = ctypes.cast(data, ctypes.POINTER(Key)).contents
                self.saw(e.time)
                if message in KEYS:
                    self.record(e.flags & LLKHF_INJECTED, user32.GetForegroundWindow() or 0, "key")
            return user32.CallNextHookEx(None, code, message, data)

        def on_mouse(code, message, data):
            if code == 0:
                e = ctypes.cast(data, ctypes.POINTER(Mouse)).contents
                self.saw(e.time)
                if message in PRESSES:
                    self.record(e.flags & LLMHF_INJECTED, user32.WindowFromPoint(w.POINT(e.x, e.y)) or 0, "mouse")
            return user32.CallNextHookEx(None, code, message, data)

        procs = (HOOKPROC(on_key), HOOKPROC(on_mouse))
        self._procs = self._procs + procs                    # kept alive for the callbacks (old ones too)
        took, ok = threading.Event(), []

        def pump():
            module = kernel32.GetModuleHandleW(None)
            hooks = [user32.SetWindowsHookExW(kind, proc, module, 0) for kind, proc in zip((13, 14), procs)]
            ok.append(all(hooks))                            # WH_KEYBOARD_LL, WH_MOUSE_LL
            took.set()
            msg = ctypes.create_string_buffer(64)
            while user32.GetMessageW(msg, None, 0, 0) > 0:
                pass

        threading.Thread(target=pump, name="answer-guard", daemon=True).start()
        self.watching = took.wait(2) and ok == [True]
        if self.watching:
            self.saw(_tick())
        return self.watching


def _tick() -> int:
    if sys.platform != "win32":
        return 0
    return int(ctypes.WinDLL("kernel32").GetTickCount()) & 0xFFFFFFFF


def _last_input_tick() -> int | None:
    """GetLastInputInfo: the tick of the last input Windows saw, from anyone."""
    if sys.platform != "win32":
        return None

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint32)]
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.WinDLL("user32").GetLastInputInfo(ctypes.byref(info)):
        return None
    return int(info.dwTime)


def for_app() -> AnswerGuard | None:
    """The guard the real app runs with (cuse/app/__main__.py): on Windows, hooks set; elsewhere
    none (no cuse window of this kind exists there: the Linux development window has no guard)."""
    if sys.platform != "win32":
        return None
    guard = AnswerGuard()
    guard.start()               # not watching: every guarded request from a window is refused
    return guard
