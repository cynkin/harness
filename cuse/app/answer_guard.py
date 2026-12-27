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

What needs what (the person's choice, 11 and 24 Dec 2026): an answer to the agent's request
(POST /api/requests/{rid}) and every change of policy, trust or paired devices need the person's
press (needs_press); so does turning on [control] or [monitor], or choosing what [monitor] lets a run read, which
the settings route writes (PROGRAMS), and a looser permission mode for a going run (MODE). Adding or changing an API key
and adding a sign-in need Windows Hello, asked from this process and owned by cuse's window
(needs_hello, refuse_hello). Turning YOLO on keeps its UAC prompt (store.save_settings). Every
other write from the window is taken as it comes. A refused request changes nothing (409 for a
press, 403 for Hello); the person presses again. Answers from a paired phone do not come through
here (their own proof, reach.md).

An answer from the keyboard (Enter or Space on a button, a screen reader's or a voice program's press)
proves no hand by itself: a program could have moved the focus there. The page then says "uac:" and
Windows asks the person (the owner, 25 Dec 2026: UAC, since not everyone has Windows Hello): the UAC
prompt on the secure desktop, naming the answer and the request in this process's own words. Only for
an answer to an open request; a plain "no" allows nothing and needs no prompt; a declined prompt holds
the next back DECLINED_FOR seconds, so a program that raises them cannot wear the person down. If the hooks cannot be
set, no guarded request from a window is taken (fail closed): a request then runs out as no.
"""
from __future__ import annotations

import ctypes
import json
import os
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
APPROVE_ASKED = "approve-asked"    # <home>/approve-asked: the last UAC prompt for an answer
FITS = 400                      # characters the prompt's words may have: longer is not confirmed there, never cut
TOO_LONG = "The Windows prompt cannot show all of this. Read it here and click the button with the mouse."
ASKING = "Windows is already asking you about an answer. Finish that prompt first."
NO_KEYS = "cuse cannot confirm a key press on this PC. Click the button with the mouse."
DECLINED_FOR = 30.0             # seconds no prompt for an answer is shown after the person declined one
ANSWERS = {"once": "Allow once", "session": "Allow for this run", "always": "Always allow"}
WHY_HEADER = "X-Cuse-Press-Why"   # diagnostic only: why the page had no press to send (never decides)
DIAG_MAX = 1_000_000              # bytes the diagnostic log keeps before it starts again

NOT_WATCHING = ("cuse could not confirm this came from you (it cannot watch for your click on "
                "this PC). Answer from your phone, or restart cuse.")
REWATCH = "cuse lost track of your clicks for a moment and is watching again. Press once more."
AGENT_BUSY = "The agent was using the mouse or keyboard at that moment. Press again."
NO_PRESS = "cuse did not see your click or key on its window. Press again."
BY_MOUSE = "To loosen a running task's permissions, click the choice with the mouse."
NOT_BOUND = "cuse did not see you press this button. Press it again."
TAMPERED = ("A program changed a field on this page (not your typing or your press), so nothing was "
            "sent. Close this page or card, open it again and make your change there.")
INJECTED = ("That came from a program's input, not your own hand, so it was not taken. "
            "Press again.")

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


# The person's choice (11 Dec 2026; policy, trust and devices added 24 Dec, open issue 71): these need their
# press. Other writes from the window are taken as they come; adding or changing an API key or a sign-in needs
# Windows Hello (HELLO); turning YOLO on keeps its UAC prompt (store.save_settings).
PRESS_ONLY = {("POST", "/api/requests/{rid}")}
MODE = ("POST", "/api/sessions/{sid}/mode")          # a going run's permission mode: a looser one needs the press
PRESS_UNDER = ("/api/policy", "/api/trust", "/api/devices")          # every write there, also of a route added later
PROGRAMS = ("control", "monitor")       # in a body of PUT /api/settings; only turning one off needs no press
HELLO = {("PUT", "/api/keys/{provider}"): "save an API key", ("POST", "/api/sign_ins"): "add a sign-in",
         ("PUT", "/api/automations/{aid}/password"): "save a mail password"}


def needs_press(method: str, path: str, body, app=None) -> bool:
    if method == "GET":
        return False
    found = _route(method, path)
    if found is None:
        return False
    if (method, found[0]) == ("PUT", "/api/settings") and isinstance(body, dict):
        return any(name in body and body[name] != {"use": "off"} for name in PROGRAMS)
    if (method, found[0]) == MODE:
        return not _stricter_mode(body, found[1], app)
    return (method, found[0]) in PRESS_ONLY or any(found[0] == p or found[0].startswith(p + "/") for p in PRESS_UNDER)


def _stricter_mode(body, params: dict, app) -> bool:
    """Is this the same mode as the run's, or a stricter one? False when it cannot be told, or when the page
    chose on another mode than the run has; with its `was`, Runs.set_mode holds the change to the mode judged here."""
    from ..config import MODES
    live = app.runs.live.get(params.get("sid")) if app is not None else None
    now = getattr(getattr(live, "cfg", None), "mode", None)
    want, was = (body.get("mode"), body.get("was")) if isinstance(body, dict) else (None, None)
    return now in MODES and was == now and want in MODES and MODES.index(want) <= MODES.index(now)


def needs_hello(method: str, path: str, broker=None) -> str:
    """What Windows Hello is asked for (\"\" when this write needs no Hello). A key goes to the key
    service, when it is installed, behind that service's own UAC prompt: no second prompt then."""
    if method == "GET":
        return ""
    found = _route(method, path)
    what = HELLO.get((method, found[0]), "") if found is not None else ""
    if what and found[0] == "/api/keys/{provider}":
        if broker is None:
            from .. import keybroker
            broker = keybroker.installed
        try:
            if broker():
                return ""
        except Exception:  # noqa: BLE001  (cannot tell: ask)
            pass
    return what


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
        self._declined = -1e9               # when the person last declined a prompt for an answer
        self._asking = threading.Lock()     # held while a prompt for an answer is open: one at a time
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

    def refuse_request(self, method: str, path: str, body, press=None, app=None, why=None, prompt=None) -> str:
        """"" when the request may go on; else why not, for the person. `press` is the page's
        X-Cuse-Press header ("" or None when it sent none); `why` its X-Cuse-Press-Why, logged only."""
        if not needs_press(method, path, body, app):
            return ""
        press = press or ""
        snap = self._snapshot()                     # before refuse() marks a press used
        if press.startswith("any:") and not any_ok(method, path):
            out = NOT_BOUND                         # a dialog's answer carries no gate change
        elif press.startswith("uac:"):
            out = self._by_windows(method, path, body, app, prompt or _uac)
        elif not press and (_route(method, path) or ("",))[0] == MODE[1]:
            out = BY_MOUSE                          # picked with a key, which proves no hand (gesture.js)
        else:
            out = self.refuse(press)
        self._diag(method, path, press, why, out, snap)
        return out

    def _by_windows(self, method: str, path: str, body, app, prompt) -> str:
        """"" once the person confirmed this answer in Windows' own prompt; else why not. What is asked
        comes from the open request, never from the page."""
        pattern, params = _route(method, path) or ("", {})
        if (method, pattern) not in PRESS_ONLY:
            return NOT_BOUND
        request = app.runs.requests.body(params.get("rid", "")) if app is not None else None
        if request is None:
            return "This request is no longer open."
        body = body if isinstance(body, dict) else {}
        text, choice = str(body.get("text") or "").strip(), body.get("answer")
        if choice == "no" and not text:
            return ""
        if self.own.busy():
            return AGENT_BUSY
        if text:
            said, asked = _whole(text), _whole(request.get("question") or request.get("what"))
            words = f"answer '{said}' to: {asked}" if said and asked else ""
        elif isinstance(choice, str) and choice in ANSWERS and request.get("kind") != "question":
            said = _whole(request.get("what"))
            words = f"{ANSWERS[choice]}: {said}" if said else ""
        else:
            return NOT_BOUND
        if not words:
            return TOO_LONG
        if not self._asking.acquire(blocking=False):
            return ASKING
        try:
            if self.clock() - self._declined < DECLINED_FOR:
                return "You just declined this in Windows. Click the button with the mouse, or try again in half a minute."
            ok, why = prompt(f"cuse: {words}", "high", APPROVE_ASKED)
            if not ok and why == CANCELLED:         # only the person's own no holds the next one back
                self._declined = self.clock()
        except Exception as e:  # noqa: BLE001  (anything but a clear yes is a no)
            ok, why = False, f"the Windows prompt failed ({type(e).__name__})"
        finally:
            self._asking.release()
        return "" if ok else f"Not answered: {why or 'Windows did not confirm it was you'}."

    # -- diagnostics (decide nothing): why a person's press was refused

    def _snapshot(self) -> dict:
        try:
            now = self.clock()
            with self._lock:
                recent = [p for p in self.presses if now - p.t <= self.within + 2]
            rows = []
            for p in recent[-8:]:
                try:
                    own = bool(self.own.is_own(p.hwnd, panel=False))
                except Exception:  # noqa: BLE001
                    own = None
                rows.append({"n": p.n, "kind": p.kind, "age_ms": round((now - p.t) * 1000),
                             "injected": p.injected, "own": own, "used": p.n <= self.used})
            last, seen = self._last_input(), self._seen
            lag = ((int(last) - seen) & 0xFFFFFFFF) if (last is not None and seen) else None
            return {"presses": rows, "hooks_lag_ms": lag if lag is None or lag < 0x80000000 else -1,
                    "watching": self.watching, "busy": bool(self.own.busy())}
        except Exception as e:  # noqa: BLE001  (diagnostics never break a request)
            return {"error": type(e).__name__}

    def _diag(self, method, path, press, why, out, snap) -> None:
        try:
            path_ = _diag_path()
            if path_ is None:
                return
            path_.parent.mkdir(parents=True, exist_ok=True)
            if path_.exists() and path_.stat().st_size > DIAG_MAX:
                path_.unlink()
            entry = {"t": round(time.time(), 3), "req": f"{method} {path.split('?')[0]}", "press": press,
                     "why": (why or "")[:200], "result": out or "ok", **snap}
            with open(path_, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def refuse_hello(self, method: str, path: str, hello=None, body=None) -> str:
        """"" when this write needs no Hello or the person passed it; else why not. Asked from
        this process, owned by cuse's own window, so no body or header can say it passed."""
        what = needs_hello(method, path)
        if not what:
            return ""
        if self.own.busy():
            return AGENT_BUSY
        mail = "mail" in what
        if mail and isinstance(body, dict):
            what = f"save the mail password of {_plain(body.get('imap_user'))} at {_plain(body.get('imap_host'))}:{_plain(body.get('imap_port'), 5)}"
        try:
            # The prompt's program for a mail password is the sign-in one: keys_install.CONFIRM has none of its own.
            ok, why = (hello or _hello)(f"cuse: {what}?", "sign-in" if mail or "sign-in" in what else "key")
        except Exception as e:  # noqa: BLE001  (anything but a clear yes is a no)
            ok, why = False, f"Windows Hello failed ({type(e).__name__})"
        return "" if ok else f"Not saved: {why or 'Windows Hello did not confirm it was you'}."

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


def dpi_aware() -> bool:
    """Make this process DPI aware (system aware: the same call pyautogui makes on import, so the
    agent's tools see what they always saw once they ran).

    The mouse hook's point is in physical pixels, but its callback reads WindowFromPoint in the
    process's DPI mode (a thread's own SetThreadDpiAwarenessContext does not reach the callback).
    An unaware process at 200% scaling looks at twice the point: a click on cuse finds another
    window or none, and the person's press is refused. Before this ran at start, only a server
    that had imported pyautogui (the agent's first mouse or key action) saw the right window."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.WinDLL("user32").SetProcessDPIAware())
    except (AttributeError, OSError):
        return False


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


def _main_window() -> int:
    """cuse's own largest visible top-level window (the desktop shell's), 0 if none."""
    if sys.platform != "win32":
        return 0
    from ctypes import wintypes as w
    from agent.native import own
    u = ctypes.WinDLL("user32")
    u.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    u.GetWindowRect.argtypes = (w.HWND, ctypes.POINTER(w.RECT))
    u.IsWindowVisible.argtypes = (w.HWND,)
    mine, best = own.pids(panel=False), [(0, 0)]   # (area, hwnd) of the largest so far

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(h, _):
        pid = w.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value in mine and u.IsWindowVisible(h):
            r = w.RECT()
            u.GetWindowRect(h, ctypes.byref(r))
            area = max(0, r.right - r.left) * max(0, r.bottom - r.top)
            if area > best[0][0]:
                best[0] = (area, int(h))
        return True
    u.EnumWindows(each, 0)
    return best[0][1]


SECRET_ASKED = "secret-asked"   # <home>/secret-asked: the last UAC prompt for a key or a sign-in
SECRET_EVERY = 60               # seconds an open prompt holds the next one back; an answered or cancelled one does not (24 Dec, issue 71)


CANCELLED = "the Windows prompt was cancelled"         # keys_install.windows_prompt's words for a declined one


def _whole(value) -> str:
    """The words the person confirms, on one line (a line break is a gap, a double quote a single one), or
    "" when they do not fit, were already cut ("…"), or hold a character that shows nothing or reorders the rest."""
    text = " ".join(str(value or "").split()).replace('"', "'")
    return "" if len(text) > FITS or text.endswith("…") or not text.isprintable() else text


def _plain(value, most: int = 80) -> str:
    """A value of the request for the prompt's words: no quote, control or direction character, short."""
    text = "".join(c for c in str(value or "") if c.isprintable() and c != '"')
    return text if len(text) <= most else text[:most] + "…"


def _hello(message: str, action: str = "key") -> tuple[bool, str]:
    """(confirmed, why not): the UAC prompt (the person's choice, 12 Dec 2026: UAC everywhere, no
    Windows Hello). The Windows password on a standard account, Yes on an administrator's, on the
    secure desktop that no program of the person's can read or answer."""
    return _uac(message, action, SECRET_ASKED)


def _uac(message: str, action: str, asked: str) -> tuple[bool, str]:
    """(confirmed, why not): one UAC prompt naming `message`; `asked` keeps its pace apart from the others'."""
    from cuse import keys_install
    why = keys_install.windows_prompt(purpose='"' + message.replace('"', "'") + '"', asked=asked,
                                      every=SECRET_EVERY, action=action, only_open=True)
    return not why, why


def _diag_path():
    """%LOCALAPPDATA%\\cuse\\press-guard.log on Windows; None elsewhere (or CUSE_PRESS_DIAG=0)."""
    if sys.platform != "win32" or os.environ.get("CUSE_PRESS_DIAG") == "0" or "pytest" in sys.modules:
        return None
    from pathlib import Path
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "cuse" / "press-guard.log"


def for_app() -> AnswerGuard | None:
    """The guard the real app runs with (cuse/app/__main__.py): on Windows, hooks set; elsewhere
    none (no cuse window of this kind exists there: the Linux development window has no guard)."""
    if sys.platform != "win32":
        return None
    dpi_aware()                 # before the hooks: their points and WindowFromPoint must agree
    guard = AnswerGuard()
    guard.start()               # not watching: every guarded request from a window is refused
    return guard
