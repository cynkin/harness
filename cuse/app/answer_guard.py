"""The person's own press (docs/designs/app-v4.md, Safety): an answer to a request, or a write that
widens what the agent may do, counts from cuse's windows only when the person's own hand just
pressed the control that sent it.

The agent must never answer its own approval. The device layer already refuses every input the
agent's tools aim at a cuse window (agent/native/own.py). This is the layer behind it, for input
that does not pass through those tools (a script the agent runs that sends keys or clicks, or
drives UI Automation):

- Low-level keyboard and mouse hooks record each button press and key press on the machine:
  when, whether Windows marked it injected (SendInput, keybd_event, mouse_event, pyautogui: every
  program's input), and which window it went to (the window under the pointer, or the window in
  front for a key).
- The page sends a guarded request only from a control the person's press is bound to
  (ui/ui/gesture.js), and says so in the X-Cuse-Press header: "mouse:<ms>" or "key:<ms>", the kind
  of that press and how long ago it was. A request without it is refused: a UI Automation Invoke,
  a value set by a program, or a control that sends on a change nobody pressed for.
- The server then takes it only when, among the presses that went to a cuse window in the last
  WITHIN seconds, the latest is of that kind, no older than the page's press (plus SLACK), not
  injected, and has not already carried a request. One press carries one guarded request: a
  script racing the person's click wins at most that one, and the person's own answer then fails
  where they see it. A posted message or a UI Automation Invoke leaves no press at all; a
  synthetic click or key is injected.
- Never while the agent's own input is being sent (own.busy()).
- Windows drops a low-level hook that is slow to return, without a word. Each check compares the
  last input Windows saw (GetLastInputInfo) with the last event the hooks saw (stamped with
  GetTickCount inside the hook, not the event's own time, which an injector sets): if Windows saw
  input the hooks missed, the old hooks are removed and set again (at most once in REHOOK_EVERY
  seconds), and this request is refused.

The guarded requests (needs_press) are derived from the phone's classes (phone_router.CLASSES), so
the two lists cannot drift: POST /api/requests/{rid} (answers); every write whose phone class is
"password" or "laptop" (keys, sign-ins, policy, settings, limits, trust, Telegram, plugins,
presets, every /api/devices* route, and any route nobody classified yet), except the few in
EXEMPT, which change nothing the gate decides; and PUT /api/settings except a body that only saves
the window's layout ({"ui": ...}). A refused request changes nothing (409); the person presses
again. Answers from a paired phone do not come through here (their own proof, reach.md).

Cost: input from assistive programs that inject it (the on-screen keyboard, voice control) is
injected too and is refused here; such a person answers from the phone. If the hooks cannot be
set, no guarded request from a window is taken (fail closed): a request then runs out as no.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass

WITHIN = 3.0                    # seconds between the person's press and the request reaching here
SLACK = 1.0                     # the hook's press may be this much older than the page says (delivery)
KEEP = 512                      # presses kept (a fast typist elsewhere does not push the click out)
MISSED_MS = 1500                # input Windows saw this long after the hooks' last event: hooks lost
REHOOK_EVERY = 10.0             # seconds between two re-hooks at most
PRESSES = frozenset({0x201, 0x204, 0x207, 0x20B})           # button downs: left, right, middle, X
KEYS = frozenset({0x100, 0x104})                            # WM_KEYDOWN, WM_SYSKEYDOWN
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01
WM_QUIT = 0x0012
HEADER = "X-Cuse-Press"

NOT_WATCHING = ("cuse could not confirm this came from you (it cannot watch for your click on "
                "this PC). Answer from your phone, or restart cuse.")
REWATCH = "cuse lost track of your clicks for a moment and is watching again. Press once more."
AGENT_BUSY = "The agent was using the mouse or keyboard at that moment. Press again."
NO_PRESS = "cuse did not see your click or key on its window. Press again."
NOT_BOUND = "cuse did not see you press this button. Press it again."
TAMPERED = ("A program changed a field on this page (not your typing or your press), so nothing was "
            "sent. Close this page or card, open it again and make your change there.")
INJECTED = ("That came from a program's input, not your own hand, so it was not taken. "
            "Press again.")

# Writes the phone may not make (or makes only with its password) that change nothing the gate
# decides; the window's own use of them is not guarded. Each with why.
EXEMPT = {
    ("POST", "/api/pick-folder"): "opens the folder dialog; the folder it gives is used by a guarded write",
    ("POST", "/api/reveal"): "shows a folder in Explorer",
    ("POST", "/api/sessions/{sid}/pane/open"): "opens the research pane's view",
    ("POST", "/api/sessions/{sid}/pane/close"): "closes the research pane's view",
    ("POST", "/api/sessions/{sid}/research/search"): "a search the person types in the research pane",
    ("POST", "/api/sessions/{sid}/research/crawl"): "reads pages for the research pane",
    ("POST", "/api/sessions/{sid}/research/crawl/{cid}/{act}"): "pauses or stops that reading",
}


# The only routes an "any:" press (a dialog's answer: gesture.js confirmByHand, afterDialog) may
# carry: removing a paired device after "Remove …?", and adding the workspace the folder dialog
# just gave. Never a write that widens the gate.
ANY_OK = {("DELETE", "/api/devices/{did}"), ("POST", "/api/workspaces")}


def _route(method: str, path: str):
    """(pattern, params) of the server's route for this request, or None."""
    from . import server
    found = server.ROUTES.match_full(method, path)
    if found is None:
        return None
    _, params, pattern = found
    return pattern, params


def guarded(method: str, pattern: str) -> bool:
    """Does a write to this route need the person's press whatever its body? (Routes the phone
    judges per request are decided by needs_press from the body.)"""
    from .phone_router import OPEN, route_class
    if method == "GET":
        return False
    if (method, pattern) == ("POST", "/api/requests/{rid}"):
        return True
    if (method, pattern) in EXEMPT:
        return False
    cls = route_class(method, pattern)
    return not callable(cls) and cls != OPEN        # "password" or "laptop"


def needs_press(method: str, path: str, body, app=None) -> bool:
    if method == "GET":
        return False
    found = _route(method, path)
    if found is None:
        return False                                # no such route: 404 anyway
    pattern, params = found
    from .phone_router import OPEN, route_class
    cls = route_class(method, pattern)
    if callable(cls) and (method, pattern) != ("POST", "/api/requests/{rid}"):
        # Starting, resuming or following up a run, adding a workspace, branching from a prompt:
        # the phone's own judgment of this very body (the admin or sign-ins tick, goal mode, a
        # folder outside the workspaces, a run that kept such options). Anything but open is guarded.
        body = body if isinstance(body, dict) else {}
        # The phone drops the bot-checks tick and checks a profile's effect later
        # (runs.guard_full_phone); on the desktop both are the person's own choice to make: a
        # profile can bring goal mode or looser limits, the tick lets the agent solve bot checks.
        if body.get("bot_checks") is True or body.get("profile") not in (None, ""):
            return True
        try:
            return cls(app, body, None, None, params) != OPEN
        except Exception:  # noqa: BLE001  (cannot tell: guard it)
            return True
    if not guarded(method, pattern):
        return False
    if pattern == "/api/settings" and isinstance(body, dict) and body and set(body) <= {"ui"}:
        return False                                # the page saving its own layout
    return True


def any_ok(method: str, path: str) -> bool:
    found = _route(method, path)
    return found is not None and (method, found[0]) in ANY_OK


def parse_press(header) -> tuple[str, float] | None:
    """"mouse:120" -> ("mouse", 0.12); None when missing or malformed."""
    if not isinstance(header, str) or ":" not in header:
        return None
    kind, _, age = header.partition(":")
    if kind not in ("mouse", "key", "any"):         # any: the answer in a confirm dialog (gesture.js)
        return None
    try:
        ms = float(age)
    except ValueError:
        return None
    if not (0 <= ms <= WITHIN * 1000):
        return None
    return kind, ms / 1000


@dataclass(frozen=True)
class Press:
    t: float
    injected: bool
    hwnd: int
    kind: str                   # "mouse" or "key"
    n: int = 0                  # its number, so one press is used once


class AnswerGuard:
    """`own` is agent.native.own (tests hand in their own); `clock` is time.monotonic;
    `last_input` gives GetLastInputInfo's tick (None: not known); `tick` gives GetTickCount."""

    def __init__(self, own=None, clock=time.monotonic, within: float = WITHIN, last_input=None, tick=None):
        if own is None:
            from agent.native import own
        self.own, self.clock, self.within = own, clock, within
        self.presses: deque[Press] = deque(maxlen=KEEP)
        self.watching = False
        self.used = 0                       # the number of the last press that carried a request
        self._n = 0
        self._seen = 0                      # the hooks' last event, in GetTickCount ms
        self._last_input = last_input if last_input is not None else _last_input_tick
        self._tick = tick if tick is not None else _tick
        self._procs = ()
        self._pump = None                   # (thread id, hooks) of the hooks now set
        self._rehooked = -1e9
        self._lock = threading.Lock()
        self._start_lock = threading.Lock()

    # -- what the hooks see

    def record(self, injected: bool, hwnd: int, kind: str, t: float | None = None, tick: int | None = None) -> None:
        with self._lock:
            self._n += 1
            self.presses.append(Press(self.clock() if t is None else t, bool(injected), int(hwnd or 0), kind, self._n))
        if tick is not None:
            self.saw(tick)

    def saw(self, tick: int) -> None:
        """The hooks saw an event at `tick` (GetTickCount, taken in the hook)."""
        self._seen = int(tick) & 0xFFFFFFFF

    def injected_recently(self, seconds: float) -> bool:
        """Did a program send a click or key anywhere on this PC in the last `seconds`?"""
        now = self.clock()
        with self._lock:
            return any(p.injected and now - p.t <= seconds for p in self.presses)

    # -- the decision

    def refuse_request(self, method: str, path: str, body, press=None, app=None) -> str:
        """"" when the request may go on; else why not, for the person. `press` is the page's
        X-Cuse-Press header ("" or None when it sent none)."""
        if not needs_press(method, path, body, app):
            return ""
        press = press or ""
        if press.startswith("any:") and not any_ok(method, path):
            return NOT_BOUND                        # a dialog's answer carries no gate change
        return self.refuse(press)

    def hooks_lost(self) -> bool:
        """Did Windows see input the hooks did not (they were dropped)?"""
        last = self._last_input()
        seen = self._seen
        if last is None or not seen:
            return False
        gap = (int(last) - seen) & 0xFFFFFFFF
        return gap < 0x80000000 and gap > MISSED_MS

    def refuse(self, press: str | None = None) -> str:
        """`press` is the page's header; None skips that check (the guard's own tests)."""
        if not self.watching:
            return NOT_WATCHING
        if self.hooks_lost():
            if self.clock() - self._rehooked >= REHOOK_EVERY:
                self._rehooked = self.clock()
                self.start()
            return REWATCH if self.watching else NOT_WATCHING
        if self.own.busy():
            return AGENT_BUSY
        if press is not None and press.startswith("tampered:"):
            return TAMPERED                         # the page saw a field set by a program
        page = parse_press(press) if press is not None else None
        now = self.clock()
        mine: dict[int, bool] = {}
        with self._lock:
            aimed = None
            for p in reversed(list(self.presses)):
                if now - p.t > self.within:
                    break
                if p.hwnd not in mine:
                    mine[p.hwnd] = bool(self.own.is_own(p.hwnd, panel=False))
                if mine[p.hwnd]:
                    aimed = p
                    break
            if aimed is None or aimed.n <= self.used:
                return NO_PRESS
            if aimed.injected:
                return INJECTED
            if press is not None:
                if page is None:
                    return NOT_BOUND        # the page saw no press bound to what sent this
                kind, age = page
                if (kind != "any" and aimed.kind != kind) or now - aimed.t > age + SLACK:
                    return NOT_BOUND        # the page's press is not the hook's latest press
            self.used = aimed.n             # this press has carried its one request
        return ""

    # -- the hooks (Windows)

    def start(self) -> bool:
        """Set the hooks on a thread of their own, removing any set before. True when they took."""
        if sys.platform != "win32":
            return False
        with self._start_lock:
            self._stop_pump()
            return self._start()

    def _stop_pump(self) -> None:
        if self._pump is None:
            return
        tid, _ = self._pump
        self._pump = None
        user32 = ctypes.WinDLL("user32")
        user32.PostThreadMessageW.argtypes = (ctypes.c_uint32, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
        user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)        # its pump unhooks both and ends

    def _start(self) -> bool:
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
        tick = kernel32.GetTickCount
        tick.restype = ctypes.c_uint32

        class Key(ctypes.Structure):
            _fields_ = [("vkCode", ctypes.c_uint32), ("scanCode", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                        ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]

        class Mouse(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                        ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]

        # Kept to a few calls: every click and key on the machine waits on these. The tick is the
        # hook's own (GetTickCount), never the event's time field, which the sender of input sets.
        def on_key(code, message, data):
            if code == 0:
                self.saw(tick())
                if message in KEYS:
                    e = ctypes.cast(data, ctypes.POINTER(Key)).contents
                    self.record(e.flags & LLKHF_INJECTED, user32.GetForegroundWindow() or 0, "key")
            return user32.CallNextHookEx(None, code, message, data)

        def on_mouse(code, message, data):
            if code == 0:
                self.saw(tick())
                if message in PRESSES:
                    e = ctypes.cast(data, ctypes.POINTER(Mouse)).contents
                    self.record(e.flags & LLMHF_INJECTED, user32.WindowFromPoint(w.POINT(e.x, e.y)) or 0, "mouse")
            return user32.CallNextHookEx(None, code, message, data)

        procs = (HOOKPROC(on_key), HOOKPROC(on_mouse))
        self._procs = self._procs[-4:] + procs               # kept alive for the callbacks (the last ones too)
        took, ok = threading.Event(), []

        def pump():
            module = kernel32.GetModuleHandleW(None)
            hooks = [user32.SetWindowsHookExW(kind, proc, module, 0) for kind, proc in zip((13, 14), procs)]
            ok.append((kernel32.GetCurrentThreadId(), hooks) if all(hooks) else None)
            took.set()
            msg = ctypes.create_string_buffer(64)
            if all(hooks):
                while user32.GetMessageW(msg, None, 0, 0) > 0:
                    pass
            for h in hooks:
                if h:
                    user32.UnhookWindowsHookEx(h)

        threading.Thread(target=pump, name="answer-guard", daemon=True).start()
        self.watching = took.wait(2) and bool(ok) and ok[0] is not None
        if self.watching:
            self._pump = ok[0]
            self.saw(self._tick())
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
