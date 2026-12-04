"""The person's own answer (docs/designs/app-v4.md, Safety): an answer that reaches the server
from cuse's own windows (the main window's card, the floating approval) counts only when the
person's own hand just pressed on a cuse window.

The agent must never answer its own approval. The device layer already refuses every input the
agent's tools aim at a cuse window (agent/native/own.py). This is the layer behind it, for input
that does not pass through those tools (a script the agent runs that sends keys or clicks, or
drives UI Automation):

- Low-level keyboard and mouse hooks record each button press and key press on the machine:
  when, whether Windows marked it injected (SendInput, keybd_event, mouse_event, pyautogui: every
  program's input), and which window it went to (the window under the pointer, or the window in
  front for a key).
- An answer is taken only when, among the presses that went to a cuse window in the last WITHIN
  seconds, the latest is not injected. A posted message or a UI Automation Invoke leaves no press
  at all, so it finds none and is refused; a synthetic click or key is injected and is refused.
- And never while the agent's own input is being sent (own.busy()).

A refused answer leaves the request open: the person presses again. Answers from a paired phone
or Telegram do not come through here (they are the person's by their own proof, reach.md).

Cost: input from assistive programs that inject it (the on-screen keyboard, voice control) is
injected too and is refused here; such a person answers from the phone. If the hooks cannot be
set, no answer from a window is taken (FAIL_CLOSED): the request then runs out as no.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass

WITHIN = 3.0                    # seconds between the person's press and the answer reaching here
KEEP = 512                      # presses kept (a fast typist elsewhere does not push the click out)
PRESSES = frozenset({0x201, 0x204, 0x207, 0x20B})           # button downs: left, right, middle, X
KEYS = frozenset({0x100, 0x104})                            # WM_KEYDOWN, WM_SYSKEYDOWN
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01

NOT_WATCHING = ("cuse could not confirm the answer came from you (it cannot watch for your click on "
                "this PC). Answer from your phone, or restart cuse.")
AGENT_BUSY = "The agent was using the mouse or keyboard at that moment. Press your answer again."
NO_PRESS = "cuse did not see your click or key on its window. Press your answer again."
INJECTED = ("That answer came from a program's input, not your own hand, so it was not taken. "
            "Press your answer again.")


@dataclass(frozen=True)
class Press:
    t: float
    injected: bool
    hwnd: int
    kind: str                   # "mouse" or "key"


class AnswerGuard:
    """`own` is agent.native.own (tests hand in their own); `clock` is time.monotonic."""

    def __init__(self, own=None, clock=time.monotonic, within: float = WITHIN):
        if own is None:
            from agent.native import own
        self.own, self.clock, self.within = own, clock, within
        self.presses: deque[Press] = deque(maxlen=KEEP)
        self.watching = False
        self._procs = ()

    # -- what the hooks see

    def record(self, injected: bool, hwnd: int, kind: str, t: float | None = None) -> None:
        self.presses.append(Press(self.clock() if t is None else t, bool(injected), int(hwnd or 0), kind))

    # -- the decision

    def refuse(self) -> str:
        """"" when an answer arriving now is the person's; else why not, for the person."""
        if not self.watching:
            return NOT_WATCHING
        if self.own.busy():
            return AGENT_BUSY
        now = self.clock()
        mine = {}
        aimed = None
        for p in reversed(list(self.presses)):
            if now - p.t > self.within:
                break
            if p.hwnd not in mine:
                mine[p.hwnd] = bool(self.own.is_own(p.hwnd))
            if mine[p.hwnd]:
                aimed = p
                break
        if aimed is None:
            return NO_PRESS
        if aimed.injected:
            return INJECTED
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
            if code == 0 and message in KEYS:
                e = ctypes.cast(data, ctypes.POINTER(Key)).contents
                self.record(e.flags & LLKHF_INJECTED, user32.GetForegroundWindow() or 0, "key")
            return user32.CallNextHookEx(None, code, message, data)

        def on_mouse(code, message, data):
            if code == 0 and message in PRESSES:
                e = ctypes.cast(data, ctypes.POINTER(Mouse)).contents
                self.record(e.flags & LLMHF_INJECTED, user32.WindowFromPoint(w.POINT(e.x, e.y)) or 0, "mouse")
            return user32.CallNextHookEx(None, code, message, data)

        procs = (HOOKPROC(on_key), HOOKPROC(on_mouse))
        self._procs = procs                                  # kept alive for the callbacks
        took, ok = threading.Event(), []

        def pump():
            module = kernel32.GetModuleHandleW(None)
            ok.append(all(user32.SetWindowsHookExW(kind, proc, module, 0)
                          for kind, proc in zip((13, 14), procs)))   # WH_KEYBOARD_LL, WH_MOUSE_LL
            took.set()
            msg = ctypes.create_string_buffer(64)
            while user32.GetMessageW(msg, None, 0, 0) > 0:
                pass

        threading.Thread(target=pump, name="answer-guard", daemon=True).start()
        self.watching = took.wait(2) and ok == [True]
        return self.watching


def for_app() -> AnswerGuard | None:
    """The guard the real app runs with (cuse/app/__main__.py): on Windows, hooks set; elsewhere
    none (no cuse windows of this kind exist there)."""
    if sys.platform != "win32":
        return None
    guard = AnswerGuard()
    guard.start()               # not watching: every answer from a window is refused (fail closed)
    return guard
