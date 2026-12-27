"""Everything that touches the actual machine: grabbing the screen, moving the mouse."""
import ctypes
import ctypes.wintypes
import os
import sys
import threading
import time
from contextlib import contextmanager

# Under the GPL, and used by nothing here: pyautogui asks for both and works without them
# (THIRD_PARTY_NOTICES.md). The builds leave them out; this makes a run from source the same.
for _name in ("mouseinfo", "pymsgbox"):
    sys.modules.setdefault(_name, None)     # its import fails, as if not installed

import pyautogui  # noqa: E402
import uiautomation as auto
from PIL import ImageGrab
from . import config, timing
from .native import own, stop

pyautogui.FAILSAFE = True                 # slam the pointer into a corner to abort
pyautogui.PAUSE = config.INPUT_PAUSE            # see config.INPUT_PAUSE
SCREEN_W, SCREEN_H = pyautogui.size()

# The emergency stop: pyautogui raises this whenever the pointer sits in a
# screen corner. Re-exported so loop.py and graph.py can let it through
# without importing pyautogui themselves.
FailSafeException = pyautogui.FailSafeException


class ScreenLocked(Exception):
    """No real input was sent: the screen is locked (or Windows' secure screen is up)."""


class NotYourTurn(RuntimeError):
    """The person has the PC (docs/designs/core-next.md, C1): the input was not sent."""


# Set by the harness while a run may use real input with the pause on: called before real
# input is borrowed; returns "" to go ahead, or why nothing was sent. None: no pause.
TURN = None


class Interrupted(NotYourTurn):
    """The person took the PC (docs/designs/island.md): nothing more was sent."""

    def __init__(self):
        super().__init__("the person took the PC, so nothing more was sent; what was sent before may have "
                         "arrived. Look again before acting")


# Set by the harness while tasks run: True when no real input may be sent from this thread, because
# the person has the PC, or has handed it back and the task has not looked since. None: never asked.
INTERRUPTED = None


# Set by the harness: True when this thread's task was started headless (island.md, 4). None: never asked.
HEADLESS = None
HEADLESS_WHY = ("this task was started headless, so the real mouse and keyboard are not used; use another control or way, "
                "or finish and say that it needs a task that is not headless")


def check_headless():
    if HEADLESS is not None and HEADLESS():
        from cuse.tools.own_desktop import NoRealInput
        raise NoRealInput(f"nothing was sent: {HEADLESS_WHY}")


# Set by the harness: True while the person has the PC. Narrower than INTERRUPTED, which also asks for a new look.
HELD = None


def _check_held():
    if HELD is not None and HELD():
        raise Interrupted()


stop.HELD = _check_held             # so every place that asks before it reads, posts or presses hears of it


def check_interrupted():
    """Raise Interrupted while the person has the PC. Asked before each real input, and between the
    pieces of a long one. Letting go of what is held never asks."""
    if INTERRUPTED is not None and INTERRUPTED():
        raise Interrupted()


def check_turn():
    """Raise NotYourTurn when the harness says the person has the PC, NoRealInput in a headless task."""
    check_headless()
    check_interrupted()
    if TURN is not None:
        why = TURN()
        if why:
            raise NotYourTurn(why)


def check_unlocked():
    """Raise ScreenLocked when the screen is locked. On Windows 11 the lock screen
    is on the desktop cuse types into: keys sent to it go into the password box,
    and an Enter is a wrong password. Ten of them locked the owner's account out
    after a run (8 Oct). Every real key and click passes through here first.
    ControlStopped while the person has Control stopped (native/stop.py), Interrupted while they have the PC,
    NoRealInput in a headless task."""
    check_headless()
    check_interrupted()
    stop.refuse()
    _check_screen()


def _check_screen():
    if screen_locked():
        raise ScreenLocked("the screen is locked: no key or click was sent")


DRAGS = ("dragTo", "dragRel")
LETS_GO = ("keyUp", "mouseUp")      # what is held is let go also while Control is stopped


def _turn_sideways(clicks, x, y):
    """pyautogui turns the vertical wheel for hscroll on Windows (issue 89). At a point off the screen, at its edge."""
    x, y = min(max(x, 0), SCREEN_W - 1), min(max(y, 0), SCREEN_H - 1)
    pyautogui.platformModule._sendMouseEvent(0x1000, x, y, dwData=clicks)        # MOUSEEVENTF_HWHEEL


if os.name == "nt":
    pyautogui.platformModule._hscroll = _turn_sideways

_sending = threading.local()        # .on: an input that may be broken off is being sent on this thread


def _between_steps(move):
    """pyautogui's own steps of a slow move or drag: the person may take the PC between two."""
    def moved(*a, **k):
        if getattr(_sending, "on", False):
            check_interrupted()
        return move(*a, **k)
    return moved


if os.name == "nt":
    pyautogui.platformModule._moveTo = _between_steps(pyautogui.platformModule._moveTo)


def _guarded(send, name=""):
    def guarded(*a, **k):
        letting_go = name in LETS_GO
        _check_screen() if letting_go else check_unlocked()
        own.check_send(name, a, k)          # never at a cuse window (app-v4.md, Safety)
        start, was = pointer() if name in DRAGS else None, getattr(_sending, "on", False)
        _sending.on = not letting_go
        try:
            with own.acting():
                return send(*a, **k)
        except Interrupted:
            if name in DRAGS:
                let_go(start)
            raise
        finally:
            _sending.on = was
    guarded.__wrapped__ = send
    guarded.lock_guarded = True
    return guarded


# Every real key and pointer input pyautogui sends, from any part of cuse.
for _name in ("press", "write", "typewrite", "hotkey", "keyDown", "keyUp", "click", "doubleClick",
              "tripleClick", "rightClick", "middleClick", "moveTo", "moveRel", "dragTo", "dragRel",
              "scroll", "hscroll", "mouseDown", "mouseUp"):
    if hasattr(pyautogui, _name) and not getattr(getattr(pyautogui, _name), "lock_guarded", False):
        setattr(pyautogui, _name, _guarded(getattr(pyautogui, _name), _name))


def _guard_send_keys():
    """uiautomation's SendKeys, which a control's own SendKeys calls too, behind the same guard."""
    inner = sys.modules[auto.SendKeys.__module__]
    if not getattr(inner.SendKeys, "lock_guarded", False):
        inner.SendKeys = auto.SendKeys = _guarded(inner.SendKeys, "typewrite")


if os.name == "nt":
    _guard_send_keys()


def let_go(start):
    """The left button up after a drag that did not get to its end, where the pointer is: at its end the drag would still be made.
    With one of cuse's windows there, back at the drag's `start`, so nothing is dropped on it. Always up: whatever the guard says."""
    try:
        pyautogui.mouseUp()
        return
    except own.OwnWindow:
        put_pointer(start)
    except Exception:
        pass                            # the screen locked, or the emergency stop: up where it is
    up, watched = getattr(pyautogui.mouseUp, "__wrapped__", pyautogui.mouseUp), getattr(pyautogui, "FAILSAFE", True)
    pyautogui.FAILSAFE = False          # it refuses the button's release too
    try:
        with own.acting():
            up()
    finally:
        pyautogui.FAILSAFE = watched


def screenshot(attempts=3):
    """Grab the screen, retrying briefly.

    Windows refuses the grab while the desktop is switching — during a lock, a
    UAC prompt, or an app taking the foreground — and it usually succeeds a
    moment later. One failed grab should not end a run.
    """
    for remaining in range(attempts - 1, -1, -1):
        stop.refuse()
        try:
            with timing.timed("screenshots"):
                return ImageGrab.grab().convert("RGB")
        except OSError:
            if not remaining:
                raise
            time.sleep(0.5)


def wheel(notches, *at, sideways=False):
    """Turn the wheel `notches` (up or right is more than 0) at screen point `at`, or where the pointer is. One event a notch, as
    a real wheel sends them: some apps count an event as one step however far it turned (issue 76). The pause
    after an input is made once, not for each."""
    turn = pyautogui.hscroll if sideways else pyautogui.scroll
    for left in reversed(range(abs(notches))):
        turn(120 if notches > 0 else -120, *at, _pause=not left)


def _virtual_screen():
    """The rectangle around every monitor (SM_X/Y/CX/CYVIRTUALSCREEN). One left of or above the primary has negative coordinates."""
    metric = ctypes.windll.user32.GetSystemMetrics
    x, y = metric(76), metric(77)
    return x, y, x + metric(78), y + metric(79)


def _on_primary(rect):
    return rect[0] >= 0 and rect[1] >= 0 and rect[2] <= SCREEN_W and rect[3] <= SCREEN_H


def screen_crop(rect):
    """What the screen shows at `rect`, on whichever monitors that is."""
    if _on_primary(rect):
        return screenshot().crop(rect)
    stop.refuse()
    return ImageGrab.grab(bbox=tuple(rect), all_screens=True).convert("RGB")


def window_title(handle=None):
    """The title of the window `handle`, or of the window in front; "" when it cannot be read."""
    try:
        control = auto.ControlFromHandle(handle) if handle else auto.GetForegroundControl()
        return control.Name or ""
    except Exception:
        return ""


def window_process(handle):
    """The id of the process that owns window `handle`, or None.

    How a window is known to belong to the task: a Save As dialog or a second
    window is a new top-level window of the app's own process, and the owner's
    other windows are not.
    """
    try:
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        return pid.value or None
    except Exception:
        return None


def active_window():
    """The window in front, as a handle, or None."""
    try:
        return ctypes.windll.user32.GetForegroundWindow() or None
    except Exception:
        return None


class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _frame_rect(handle):
    """What is visible of the window: DWM's extended frame bounds, or None."""
    r = _Rect()
    try:
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(handle, 9, ctypes.byref(r),
                                                      ctypes.sizeof(r)) == 0:
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


def _outer_rect(handle):
    """GetWindowRect: the window plus its invisible resize border, or None."""
    r = _Rect()
    try:
        if ctypes.windll.user32.GetWindowRect(handle, ctypes.byref(r)):
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


def window_rect(handle):
    """The visible rectangle of window `handle` in screen coordinates, or None.

    What the vision model is shown (graph.seen). GetWindowRect includes a border
    Windows draws nothing in, so DWM's frame bounds come first: measured on the
    two-windows fixture, (924, 609, 2274, 1389) against a visible (935, 609,
    2263, 1378). Clamped to the monitors, all of them, since a maximised window's
    border hangs off it. None when it cannot be read, or when what is left is under 200x120:
    a minimised window, or something too small to be the task.
    """
    rect = (_frame_rect(handle) or _outer_rect(handle)) if handle else None
    if rect is None:
        return None
    x0, y0, x1, y1 = _virtual_screen()
    left, top = max(rect[0], min(x0, 0)), max(rect[1], min(y0, 0))
    right, bottom = min(rect[2], max(x1, SCREEN_W)), min(rect[3], max(y1, SCREEN_H))
    if right - left < 200 or bottom - top < 120:
        return None
    return left, top, right, bottom


def _shown(handle):
    """Is window `handle` still there, shown and not minimised?"""
    u = ctypes.windll.user32
    try:
        return bool(u.IsWindow(handle) and u.IsWindowVisible(handle) and not u.IsIconic(handle))
    except Exception:
        return False


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32)]


def _gdi():
    """user32 and gdi32 loaded privately, so the pointer-sized types set here do not
    change the shared ctypes.windll functions uiautomation calls too."""
    u, g, p = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32"), ctypes.c_void_p
    u.GetDC.restype = g.CreateCompatibleDC.restype = g.CreateCompatibleBitmap.restype = p
    u.GetDC.argtypes, u.ReleaseDC.argtypes = [p], [p, p]
    g.CreateCompatibleDC.argtypes, g.DeleteDC.argtypes, g.DeleteObject.argtypes = [p], [p], [p]
    g.CreateCompatibleBitmap.argtypes = [p, ctypes.c_int, ctypes.c_int]
    g.SelectObject.argtypes, g.SelectObject.restype = [p, p], p
    u.PrintWindow.argtypes = [p, p, ctypes.c_uint]
    g.GetDIBits.argtypes = [p, p, ctypes.c_uint, ctypes.c_uint, p, p, ctypes.c_uint]
    return u, g


def _printed(handle):
    """PrintWindow(PW_RENDERFULLCONTENT): (image of GetWindowRect, its top-left), or None."""
    from PIL import Image
    u, g = _gdi()
    outer = _outer_rect(handle)
    if outer is None:
        return None
    w, h = outer[2] - outer[0], outer[3] - outer[1]
    screen = u.GetDC(None)
    dc = g.CreateCompatibleDC(screen)
    bitmap = g.CreateCompatibleBitmap(screen, w, h)
    try:
        g.SelectObject(dc, bitmap)
        if not u.PrintWindow(handle, dc, 2):
            return None
        info = _BitmapInfo(ctypes.sizeof(_BitmapInfo), w, -h, 1, 32, 0)   # top-down BGRX
        buf = ctypes.create_string_buffer(w * h * 4)
        g.GetDIBits(dc, bitmap, 0, h, buf, ctypes.byref(info), 0)
        return Image.frombuffer("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1), outer[:2]
    finally:
        g.DeleteObject(bitmap)
        g.DeleteDC(dc)
        u.ReleaseDC(None, screen)


def _dpi_scale(handle):
    """The window's DPI over the screen's: 96/144 for a DPI-unaware window here, else 1."""
    try:
        own, screen = (ctypes.windll.user32.GetDpiForWindow(handle),
                       ctypes.windll.user32.GetDpiForSystem())
        return own / screen if own and screen else 1
    except Exception:
        return 1


def window_image(handle, frame):
    """What window `handle` shows, even where another window covers it, at `frame`'s
    scale; None when it is gone, hidden or minimised.

    A task can have two windows, and the one behind holds what the one in front
    needs: desktop-two's code. The screenshot's crop of the main window was the
    second window 3 times in 3 ("There is no code shown"); PrintWindow drew the
    main window itself and MAI-UI read 4817 3 times in 3 (scripts/probe_window.py
    covered). A DPI-unaware window, like the WinForms fixtures under PowerShell
    5.1, is drawn at its own 96 DPI, two thirds of the screen's size with the rest
    of the bitmap black, so it is cut out and scaled back up. An app PrintWindow
    cannot draw (it returns 0, or one colour) gets the crop, overlap and all.
    """
    rect = window_rect(handle) if _shown(handle) else None
    if rect is None:
        return None
    left, top, right, bottom = rect
    sx, sy = frame.width / SCREEN_W, frame.height / SCREEN_H
    size = (round((right - left) * sx), round((bottom - top) * sy))
    drawn = window_pixels(handle)
    if drawn is not None:
        return drawn[0].resize(size)
    if not _on_primary(rect):               # `frame` is the primary monitor
        return screen_crop(rect).resize(size)
    return frame.crop((round(left * sx), round(top * sy), round(right * sx), round(bottom * sy)))


STEADY_MOST = 5         # pictures of a window that never agrees with itself (an animation)


def _finish_paint(handle):
    """Return once the window has finished a paint it is in the middle of, 200 ms at most: it answers an empty message (WM_NULL) only then."""
    _gdi()[0].SendMessageTimeoutW(ctypes.c_void_p(handle), 0, None, None, 2, 200, ctypes.byref(ctypes.c_size_t()))


def _printed_steady(handle):
    """(`_printed`, the window's rect) once two tries in a row agree to the pixel. Asked for its picture, a window may paint itself
    again and the copy is taken part way: what it paints last is missing (issue 79). Now and then two agree and are
    still half drawn: who misses something in it looks again (cuse/tools/screen.py, `_find`)."""
    last = None
    for _ in range(STEADY_MOST):
        if last is not None:
            _finish_paint(handle)
        rect = window_rect(handle) if _shown(handle) else None
        printed = _printed(handle) if rect is not None else None
        if printed is None or printed[0].getcolors(1) is not None:
            return last or (printed, rect)      # it does not draw itself (now): asking again would not help
        now = (printed, rect)
        if last is not None and last[1] == rect and last[0][1] == printed[1] and last[0][0].size == printed[0].size \
                and last[0][0].tobytes() == printed[0].tobytes():
            return now
        last = now
    return last


def window_pixels(handle, steady=False):
    """(what window `handle` draws, at the screen's scale, its screen rect), or
    None when PrintWindow cannot draw it: its own pixels, whatever covers it.
    `steady`: only a picture that two tries in a row agree on, or the last of STEADY_MOST."""
    stop.refuse()
    if steady:
        printed, rect = _printed_steady(handle)
    else:
        rect = window_rect(handle) if _shown(handle) else None
        printed = _printed(handle) if rect is not None else None
    if printed is None or printed[0].getcolors(1) is not None:      # one colour: it did not draw
        # DirectComposition, GPU and some occluded windows: the compositor's own copy of the
        # window through Windows.Graphics.Capture, before any crop of the screen
        # (docs/designs/computer-use-next.md item 2). The callers' password blackout runs on it.
        return _wgc_pixels(handle, rect) if rect is not None else None
    image, (ox, oy) = printed
    left, top, right, bottom = rect
    k = _dpi_scale(handle)
    box = (round((left - ox) * k), round((top - oy) * k), round((right - ox) * k), round((bottom - oy) * k))
    return image.crop(box).resize((right - left, bottom - top)), rect


WGC = os.environ.get("CUSE_WGC", "1") != "0"


def _wgc_pixels(handle, rect):
    """(the window through Windows.Graphics.Capture at the screen's scale, its rect), or None."""
    if not WGC:
        return None
    try:
        from .native import wgc
        image = wgc.capture(handle)
    except Exception:
        return None
    if image is None or image.getcolors(1) is not None:
        return None
    left, top, right, bottom = rect
    if image.size != (right - left, bottom - top):
        image = image.resize((right - left, bottom - top))
    return image, rect


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint32)]


def idle_seconds():
    """Seconds since anyone last clicked, typed or moved the mouse; None if unknown.

    The OS's own counter (GetLastInputInfo). The agent's clicks and keys count
    as input too (measured: a pyautogui click took it from 80.88s to 0.06s, a
    key press from 2.06s to 0.05s) and its pointer moves do not (SetCursorPos),
    so it is only read against when the agent last acted (graph._at_keyboard).
    """
    try:
        info = _LastInput(ctypes.sizeof(_LastInput))
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        ctypes.windll.kernel32.GetTickCount.restype = ctypes.c_uint32
        now = ctypes.windll.kernel32.GetTickCount()
        return ((now - info.dwTime) & 0xFFFFFFFF) / 1000     # the tick count wraps
    except Exception:
        return None


def screen_locked():
    """Is the workstation locked? Then no real click or key can reach an app.

    Two facts Windows gives: the input desktop is not "Default" (the sign-in
    screen has its own, which a user process cannot even open), or the lock
    screen's full-screen backstop is what a click in the middle of the screen
    would land on (Windows 11's lock screen keeps the Default desktop, with
    LockApp's window in front of the backstop). A live demo batch ran
    into the lock: every click was refused as "covered by 'Backstop Window'",
    and each run spent its decisions and the advisor's on a screen no input
    could reach.
    """
    user32 = ctypes.windll.user32
    desk = user32.OpenInputDesktop(0, False, 0x0001)      # DESKTOP_READOBJECTS
    if not desk:
        # Refused too while an administrator window has the front (live, 1 Oct):
        # that is the person's window, not the lock screen.
        return not elevated_in_front()
    try:
        name = ctypes.create_unicode_buffer(64)
        user32.GetUserObjectInformationW(desk, 2, name, ctypes.sizeof(name), None)   # UOI_NAME
        if name.value.lower() != "default":
            return True
    finally:
        user32.CloseDesktop(desk)
    user32.WindowFromPoint.restype = ctypes.c_void_p
    user32.WindowFromPoint.argtypes = [ctypes.wintypes.POINT]
    user32.GetAncestor.restype = ctypes.c_void_p
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    middle = ctypes.wintypes.POINT(user32.GetSystemMetrics(0) // 2, user32.GetSystemMetrics(1) // 2)
    top = user32.GetAncestor(user32.WindowFromPoint(middle), 2)          # GA_ROOT
    cls = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(ctypes.c_void_p(top), cls, 64)
    return cls.value == "LockScreenBackstopFrame"


def _elevated(pid):
    """Is process `pid` elevated (run as administrator)? None when it cannot be told.

    A process that is not elevated may not open an elevated one's token: that
    refusal is itself the answer, as Task Manager's "Elevated" column reads it."""
    kernel32, advapi32 = ctypes.windll.kernel32, ctypes.windll.advapi32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    process = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    try:
        token = ctypes.c_void_p()
        if not advapi32.OpenProcessToken(ctypes.c_void_p(process), 0x0008, ctypes.byref(token)):
            return kernel32.GetLastError() == 5                  # ERROR_ACCESS_DENIED
        try:
            elevation, size = ctypes.c_uint32(), ctypes.c_uint32()
            if not advapi32.GetTokenInformation(token, 20, ctypes.byref(elevation), 4,   # TokenElevation
                                                ctypes.byref(size)):
                return None
            return bool(elevation.value)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(process))


def user32_foreground():
    """The window in front now."""
    return ctypes.windll.user32.GetForegroundWindow()


def elevated_in_front():
    """The title of the window in front when it runs as administrator and cuse
    does not, else None. Windows lets no clicks or keys from cuse reach such a
    window (UIPI), so it is handed to the person (the owner, 1 Oct)."""
    if _elevated(os.getpid()):
        return None
    pid, title = _front_window()
    if not pid or not _elevated(pid):
        return None
    return title or "a window"


def admin_in_front_note():
    """Why real input failed when an administrator window is in front, else "" (issue 74).

    Windows then drops cuse's pointer moves and keys and lets it bring no app forward, so no
    other way of sending them works either. Asked only after an input failed: a working one
    pays nothing for it."""
    try:
        title = elevated_in_front()
    except Exception:
        return ""
    if not title:
        return ""
    title = " ".join(title.split()).replace('"', "'")
    title = title if len(title) <= 60 else title[:57] + "..."
    return (f'the administrator window "{title}" is in front, and Windows then takes no real mouse or '
            "keyboard input from cuse: only the person can minimise it, so ask them to")


def _front_window():
    """(process id, title) of the window in front; (0, "") when there is none."""
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    front = user32.GetForegroundWindow()
    if not front:
        return 0, ""
    pid = ctypes.wintypes.DWORD()
    user32.GetWindowThreadProcessId(ctypes.c_void_p(front), ctypes.byref(pid))
    title = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(ctypes.c_void_p(front), title, 256)
    return pid.value, title.value


def secure_desktop():
    """Is the input desktop not the person's own (a UAC prompt, the sign-in screen)?"""
    user32 = ctypes.windll.user32
    desk = user32.OpenInputDesktop(0, False, 0x0001)
    if not desk:
        return True
    try:
        name = ctypes.create_unicode_buffer(64)
        user32.GetUserObjectInformationW(desk, 2, name, ctypes.sizeof(name), None)
        return name.value.lower() != "default"
    finally:
        user32.CloseDesktop(desk)


STOPPED_WHY = ("stopped: the emergency stop (the pointer put in a corner of the screen, or Stop "
               "in the cuse panel). Nothing more was done.")


def stop_asked():
    """Is the pointer in a corner of the screen: the person's emergency stop?

    pyautogui stops only its own moves and clicks when the pointer sits in a
    corner (FAILSAFE). A click posted to a window, a UI Automation pattern, a
    CDP event or a message to a background app never asks it, so the engine
    asks this before every input it makes (typesafe's corner check)."""
    from . import panel
    if panel.stopped():
        return True                     # Stop, pressed in the cuse panel
    at = ctypes.wintypes.POINT()
    if not ctypes.windll.user32.GetCursorPos(ctypes.byref(at)):
        return False                    # a secure screen: screen_locked says so
    w, h = pyautogui.size()
    corners = {(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)}
    return any(abs(at.x - x) <= 1 and abs(at.y - y) <= 1 for x, y in corners)


def reach(x, y, window=None):
    """Move the pointer to screen point (x, y) and read it back before a real
    click (typesafe's Windows adapter). None when it is there, else why not:
    a secure desktop (a UAC prompt, the lock screen) takes no pointer, and the
    pointer stops short of where it was sent. With `window` (a top-level
    handle), the point must also still be on that window once the pointer is
    there: a window that came up over it in the meantime takes no click
    meant for the app (issue 33)."""
    if screen_locked():
        return {"why": "the screen is locked or a secure prompt is up"}
    from . import panel
    panel.avoid(x, y)                   # always on top: it would take the click (moved out of the way first)
    if own.is_own(own.at_point(x, y)) or (window is not None and own.is_own(window)):
        return {"why": own.REFUSAL.removeprefix("nothing was sent: "), "own": True}
    try:
        pyautogui.moveTo(x, y)
    except (pyautogui.FailSafeException, stop.ControlStopped, Interrupted):
        raise
    except Exception as e:
        return {"why": admin_in_front_note() or f"the pointer could not be moved: {e}"}
    at = ctypes.wintypes.POINT()
    if not ctypes.windll.user32.GetCursorPos(ctypes.byref(at)):
        return {"why": admin_in_front_note() or "the pointer cannot be read: a secure prompt may be up"}
    if abs(at.x - x) > 2 or abs(at.y - y) > 2:
        return {"why": admin_in_front_note() or f"the pointer stopped at ({at.x}, {at.y}), not ({x}, {y})"}
    if window is not None:
        user32 = ctypes.windll.user32
        user32.WindowFromPoint.restype = ctypes.c_void_p
        user32.WindowFromPoint.argtypes = [ctypes.wintypes.POINT]
        user32.GetAncestor.restype = ctypes.c_void_p
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        under = user32.WindowFromPoint(at)
        if not under or user32.GetAncestor(under, 2) != window:              # GA_ROOT
            top = user32.GetAncestor(under, 2) if under else None
            return {"why": "covered", "by": (window_title(top) if top else "") or "another window"}
    return None


# Typing with SendInput. SendKeys reads braces and some words as key names and needs its own
# escaping, which cuse got wrong: "{" and "}" both became "{}". Characters on the keyboard layout
# of the app in front go as their keys, a few at a time. The others go as Unicode events, which
# are the character itself, one by one: Windows keeps one pending Unicode character per thread,
# and the next replaces it when the app has not read it (issue 102). Windows marks
# all of them injected, so person_input_at never takes them for the person.
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
TYPE_KEYS = 4               # keys a batch: with 16 Notepad lost some in half the lines, with 4 rarely (issue 101)
TYPE_PAUSE = 0.015          # for the app to fetch what was sent
ANSWER_MS, PROMPT = 100, 0.008          # how long the app is asked, and how soon an idle one answers
APP_BUSY_LIMIT, MODIFIER_LIMIT, FOCUS_LIMIT = 5.0, 0.3, 0.1
VK_SHIFT, VK_CONTROL, VK_MENU, VK_CAPITAL, VK_RMENU = 0x10, 0x11, 0x12, 0x14, 0xA5
ALTGR = (VK_CONTROL, VK_RMENU)
# Languages whose keyboards may combine Latin letters into other characters: Chinese, Japanese,
# Korean, Vietnamese, and the phonetic ones of India, Nepal, Sri Lanka and Ethiopia.
COMPOSING = {0x04, 0x11, 0x12, 0x2A, 0x39, 0x45, 0x46, 0x47, 0x48, 0x49, 0x4A, 0x4B, 0x4C, 0x4D, 0x4E, 0x4F, 0x57, 0x5B, 0x5E,
             0x61, 0x73}


class _KeyInput(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _Input(ctypes.Structure):
    class _Union(ctypes.Union):
        # The union's size is its largest member, MOUSEINPUT (32 bytes on x64).
        _fields_ = [("ki", _KeyInput), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _Union)]


def unicode_units(text):
    """The UTF-16 code units of `text`, one key down and up each: what type_text sends.
    A character outside the basic plane is two units, as Windows expects."""
    data = text.replace("\r\n", "\n").encode("utf-16-le")
    return [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                *((name, ctypes.c_void_p) for name in ("hwndActive", "hwndFocus", "hwndCapture", "hwndMenuOwner", "hwndMoveSize", "hwndCaret")),
                ("rcCaret", ctypes.wintypes.RECT)]


def _focus_window():
    """The window that has the keyboard, or 0."""
    info = _GuiThreadInfo(cbSize=ctypes.sizeof(_GuiThreadInfo))
    found = ctypes.windll.user32.GetGUIThreadInfo(0, ctypes.byref(info))        # 0: the thread in front
    return (info.hwndFocus if found else 0) or 0


def _keyboard_focus():
    """The window the keys go to now, or 0."""
    return _focus_window() or own.foreground() or 0


def wait_for_focus():
    """Wait until a window has the keyboard, FOCUS_LIMIT at most: just after an app came in front none has it for some 5 to 20 ms
    (seen on Notepad), and what is asked about the focus then is answered for the desktop."""
    end = time.monotonic() + FOCUS_LIMIT
    while os.name == "nt" and not _focus_window() and time.monotonic() < end:
        time.sleep(0.005)


def _layout_in_front():
    """(keyboard layout of the app in front, or 0; whether Caps Lock is on)."""
    user32 = ctypes.windll.user32
    user32.GetKeyboardLayout.restype = ctypes.c_void_p
    thread = user32.GetWindowThreadProcessId(ctypes.c_void_p(_keyboard_focus()), None)
    return (thread and user32.GetKeyboardLayout(thread)) or 0, bool(user32.GetKeyState(VK_CAPITAL) & 1)


def _key_for(char, layout, caps):
    """(virtual key, scan code, modifiers to hold) that types exactly `char` on `layout`, or None. Windows is asked what the key
    types: Caps Lock shifts the digits too on some layouts, and a dead key waits for the next one."""
    if char < " " or char > "\uffff" or not layout or layout & 0x3FF in COMPOSING:
        return None                     # a line break and a Tab stay characters: their keys would send or leave the field
    user32, on = ctypes.windll.user32, ctypes.c_void_p(layout)
    vk = user32.VkKeyScanExW(ctypes.c_wchar(char), on) & 0xFF
    if vk == 0xFF or 0x60 <= vk <= 0x6F:                    # none, or on the keypad, which depends on Num Lock
        return None
    scan = user32.MapVirtualKeyExW(vk, 0, on) & 0xFF
    for held in ((), (VK_SHIFT,), ALTGR, (VK_SHIFT, *ALTGR)):
        state, typed = (ctypes.c_ubyte * 256)(), ctypes.create_unicode_buffer(8)
        for key in held:
            state[key] = 0x80
        state[VK_MENU] = state[VK_RMENU]
        state[VK_CAPITAL] = int(caps)
        # 4: the question does not change what the person types next
        if user32.ToUnicodeEx(vk, scan, state, typed, 8, 4, on) == 1 and typed[0] == char:
            return vk, scan, held
    return None


def _key_event(vk, scan, flags):
    event = _Input(type=1)
    event.ki = _KeyInput(wVk=vk, wScan=scan, dwFlags=flags)
    return event


def _send_keys(keys):
    """Press and let go `keys` (see _key_for) in one batch, which no other input can come between. What may be down is let go
    when Windows takes only a part of it."""
    def event(vk, flags):
        return _key_event(vk, ctypes.windll.user32.MapVirtualKeyW(vk, 0) & 0xFF, flags | (KEYEVENTF_EXTENDEDKEY if vk == VK_RMENU else 0))

    events = []
    for vk, scan, held in keys:
        events += [event(m, 0) for m in held]
        events += [_key_event(vk, scan, 0), _key_event(vk, scan, KEYEVENTF_KEYUP)]
        events += [event(m, KEYEVENTF_KEYUP) for m in reversed(held)]
    if 0 < _send_events(events) < len(events):
        _send_events([e for e in events if e.ki.dwFlags & KEYEVENTF_KEYUP])


def _send_events(events):
    with own.acting():
        return ctypes.windll.user32.SendInput(len(events), ctypes.byref((_Input * len(events))(*events)), ctypes.sizeof(_Input))


def _modifier_held():
    """Is a Shift, Ctrl, Alt or Windows key down? It would turn typed keys into shortcuts."""
    return any(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000 for vk in (VK_SHIFT, VK_CONTROL, VK_MENU, 0x5B, 0x5C))


def _read_by_app(pause):
    """Wait until the app has read what was sent: a pause to fetch it, then an answer from its input thread. After a late answer it
    was busy and may have fetched nothing, so it gets a second pause; two are enough, for an app that reads once a frame never
    answers promptly. False when it did not answer for APP_BUSY_LIMIT."""
    late, end = 0, time.monotonic() + APP_BUSY_LIMIT
    while True:
        time.sleep(pause)
        hwnd = _keyboard_focus()
        if not hwnd:
            return True
        asked, result = time.monotonic(), ctypes.c_size_t()
        answered = ctypes.windll.user32.SendMessageTimeoutW(ctypes.c_void_p(hwnd), 0, 0, None, 0, ANSWER_MS, ctypes.byref(result))
        now = time.monotonic()
        late += bool(answered)
        if now - asked < PROMPT or late == 2:           # a question refused at once counts too: it says nothing about the app
            return True
        if now >= end:
            return False


EM_REPLACESEL, ES_MULTILINE, ES_PASSWORD, ES_READONLY, SMTO_ABORTIFHUNG = 0xC2, 0x4, 0x20, 0x800, 2


def _put_whole(text):
    """`text` put at the caret of a rich text page in one message, as typed text that can be undone: Notepad's page loses keys that
    come just after a space, however they are parted (issue 102). False when nothing was sent and keys have to do it:
    any other field, and a line break or a Tab, which the app may act on."""
    if any(c in text for c in "\r\n\t"):
        return False
    user32, hwnd, cls = ctypes.windll.user32, ctypes.c_void_p(_keyboard_focus()), ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, cls, 64)
    if not cls.value.lower().startswith("richedit") \
            or user32.GetWindowLongW(hwnd, -16) & (ES_MULTILINE | ES_PASSWORD | ES_READONLY) != ES_MULTILINE:
        return False
    # Windows hands the app a message before keys that still wait: a Ctrl+A and Delete just pressed would take the text away again.
    if not _read_by_app(TYPE_PAUSE):
        raise TimeoutError("the app stopped reading its input: nothing was sent")
    check_unlocked()
    own.refuse_keys()
    asked, result = time.monotonic(), ctypes.c_size_t()
    with own.acting():
        answered = user32.SendMessageTimeoutW(hwnd, EM_REPLACESEL, 1, ctypes.c_wchar_p(text), SMTO_ABORTIFHUNG,
                                              int(APP_BUSY_LIMIT * 1000), ctypes.byref(result))
    if not answered and time.monotonic() - asked > APP_BUSY_LIMIT / 2:      # refused at once: it never got there
        raise TimeoutError("the app stopped reading its input: the text was sent and may not have arrived. "
                           "Read the field before typing it again")
    return bool(answered)


def put_whole(text):
    """_put_whole, once a window has the keyboard. Asked before keys are sent, by cuse or through control."""
    wait_for_focus()
    return _put_whole(text)


def type_text(text, interval=TYPE_PAUSE):
    """Type `text` into whatever has the keyboard focus, character for character. `interval`: the pause after every few
    characters; 0 also does not ask whether the app has read them. TimeoutError when the app stops reading."""
    if put_whole(text):
        return
    units, n, patience = unicode_units(text), 0, MODIFIER_LIMIT
    while n < len(units):
        while (held := _modifier_held()) and patience > 0:
            time.sleep(0.01)
            patience -= 0.01
        check_unlocked()            # it may lock part way through a long text
        own.refuse_keys()           # and a cuse window may come in front: never type into it
        keys = []
        if not held:                # still held: the characters themselves, which make no shortcut
            layout, caps = _layout_in_front()
            for unit in units[n:n + TYPE_KEYS]:
                if (key := _key_for(chr(unit), layout, caps)) is None:
                    break
                keys.append(key)
        check_interrupted()         # the person may have taken the PC while the keys were looked up
        if keys:
            _send_keys(keys)
        else:
            _send_events([_key_event(0, units[n], flags) for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)])
        n += len(keys) or 1
        if interval and not _read_by_app(interval):
            raise TimeoutError(f"the app stopped reading its input: {n} of {len(units)} characters were sent, and the last few may "
                               "not have arrived. Read the field before typing the rest")


# Game input (docs/designs/computer-use-next.md, section 5). Games read raw input and often
# ignore virtual-key messages: keys go as hardware scan codes (KEYEVENTF_SCANCODE), and the
# pointer moves by relative amounts (MOUSEEVENTF_MOVE with no absolute flag), which is what a
# mouse sends. Both are the person's real input: callers wait for the person's pause first.
KEYEVENTF_SCANCODE, KEYEVENTF_EXTENDEDKEY = 0x0008, 0x0001
MOUSEEVENTF_MOVE = 0x0001
# Keys whose scan code needs the E0 prefix: arrows, Insert/Delete, Home/End, PageUp/PageDown,
# right ctrl/alt, the Windows keys, numpad divide, and the context-menu key.
EXTENDED_VK = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x6F, 0xA3, 0xA5}
SCAN_MODIFIERS = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10}


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _MouseEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("pad", ctypes.c_uint32), ("mi", _MouseInput)]


def scan_events(vks, map_vk=None):
    """(scan code, flags) for pressing `vks` in order and letting them go in reverse: the events
    SendInput gets for one chord. `map_vk` stands in for MapVirtualKeyW in tests."""
    map_vk = map_vk or (lambda vk: ctypes.windll.user32.MapVirtualKeyW(vk, 0))     # MAPVK_VK_TO_VSC
    downs = []
    for vk in vks:
        scan = int(map_vk(vk)) & 0xFF
        if not scan:
            raise ValueError(f"virtual key 0x{vk:02X} has no scan code")
        downs.append((scan, KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VK else 0)))
    ups = [(scan, flags | KEYEVENTF_KEYUP) for scan, flags in reversed(downs)]
    return downs + ups


def send_scan_chord(vks, hold=0.03):
    """Press and release virtual keys `vks` (modifiers first) as hardware scan codes."""
    check_unlocked()
    own.refuse_keys()
    events = scan_events(vks)
    half = len(events) // 2
    with own.acting():
        for n, (scan, flags) in enumerate(events):
            event = _Input(type=1)
            event.ki = _KeyInput(wVk=0, wScan=scan, dwFlags=flags)
            ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input))
            if n == half - 1 and hold:
                time.sleep(hold)    # held a moment: a game polls its keys on its own frame


def relative_steps(dx, dy, steps):
    """`dx`, `dy` split into `steps` whole moves that add up exactly."""
    steps = max(1, int(steps))
    out, sx, sy = [], 0, 0
    for n in range(1, steps + 1):
        x, y = round(dx * n / steps), round(dy * n / steps)
        out.append((x - sx, y - sy))
        sx, sy = x, y
    return out


def move_relative(dx, dy, steps=1, pause=0.01):
    """Move the pointer by (dx, dy) mickeys, as a mouse does: what a game that reads raw input
    turns into a look or an aim. Windows' pointer speed applies to the on-screen pointer."""
    check_unlocked()
    own.refuse_keys()               # a raw move goes to the window in front, as keys do
    for x, y in relative_steps(dx, dy, steps):
        check_interrupted()
        stop.refuse()
        with own.acting():
            event = _MouseEvent(type=0)
            event.mi = _MouseInput(dx=int(x), dy=int(y), mouseData=0, dwFlags=MOUSEEVENTF_MOVE)
            ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_MouseEvent))
        if pause:
            time.sleep(pause)


# The person's own clicks and keys, told apart from the agent's: Windows marks
# input sent by a program (pyautogui's SendInput) as injected. A mouse that only
# moves is not counted. idle_seconds counted it, and a nudged mouse handed a
# live ChatGPT run over to the person after its first step.
_WM_PRESSES = frozenset({0x100, 0x104,                       # WM_KEYDOWN, WM_SYSKEYDOWN
                         0x201, 0x204, 0x207, 0x20A, 0x20B, 0x20E})  # buttons down, wheels
_watch = {"started": False, "at": None, "procs": ()}

# The island (docs/designs/island.md, Safety). `pid`: the island program cuse has checked. `enter`: when the
# person last pressed Enter in its window, or let go of a click there (its buttons), for real. What they press there is them talking to
# cuse, not using the PC, so it never counts in _watch["at"].
ISLAND = {"pid": 0, "enter": None}
VK_RETURN, WM_LBUTTONUP = 0x0D, 0x202
# Called from the hooks when the person presses while cuse's input is being sent; it must return at once.
ON_PRESS = None


def island_entered(within=0.3):
    """Did the person press Enter or click in the island's window in the last `within` seconds? One press answers once.
    What it is for comes over the pipe in a few milliseconds; 0.3 s is for a busy PC."""
    at, ISLAND["enter"] = ISLAND["enter"], None
    return at is not None and time.monotonic() - at <= within


class _KeyHook(ctypes.Structure):
    _fields_ = [("vkCode", ctypes.c_uint32), ("scanCode", ctypes.c_uint32),
                ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("dwExtraInfo", ctypes.c_size_t)]


class _MouseHook(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("dwExtraInfo", ctypes.c_size_t)]


def _start_watch():
    """Low-level keyboard and mouse hooks on a thread of their own. True if they took."""
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")   # private: see _gdi
    LRESULT, WPARAM, LPARAM = ctypes.c_ssize_t, ctypes.c_size_t, ctypes.c_ssize_t
    HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)
    user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, ctypes.c_void_p, ctypes.c_uint32)
    user32.SetWindowsHookExW.restype = ctypes.c_void_p
    user32.CallNextHookEx.argtypes = (ctypes.c_void_p, ctypes.c_int, WPARAM, LPARAM)
    user32.CallNextHookEx.restype = LRESULT
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p

    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.WindowFromPoint.restype = ctypes.c_void_p
    user32.WindowFromPoint.argtypes = (ctypes.wintypes.POINT,)
    user32.GetAncestor.restype = ctypes.c_void_p
    user32.GetAncestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    user32.GetWindowTextW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)
    user32.GetWindowThreadProcessId.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    title = ctypes.create_unicode_buffer(16)

    def on_panel(hwnd):
        """Input to the cuse panel is the person talking to the run (a note, Take
        over, an answer), not using the machine: it holds nothing up (live, 29 Sept:
        a note typed there made the run wait 24 s, and it missed its step)."""
        root = user32.GetAncestor(hwnd, 2) if hwnd else None          # GA_ROOT
        return bool(root) and user32.GetWindowTextW(root, title, 16) and title.value == "cuse panel"

    def on_island(hwnd):
        pid = ctypes.c_uint32()
        return bool(ISLAND["pid"] and hwnd and user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    and pid.value == ISLAND["pid"])

    def hook(struct, injected):
        def proc(code, message, data):
            if code == 0 and message == WM_LBUTTONUP and struct is _MouseHook and ISLAND["pid"]:
                event = ctypes.cast(data, ctypes.POINTER(struct)).contents      # a button acts when it is let go
                if not event.flags & injected and on_island(user32.WindowFromPoint(ctypes.wintypes.POINT(event.x, event.y))):
                    ISLAND["enter"] = time.monotonic()
            # Kept to a flag and a clock: every key and click on the machine waits on it.
            if code == 0 and message in _WM_PRESSES:
                event = ctypes.cast(data, ctypes.POINTER(struct)).contents
                if not event.flags & injected:
                    where = (user32.WindowFromPoint(ctypes.wintypes.POINT(event.x, event.y))
                             if struct is _MouseHook else user32.GetForegroundWindow())
                    if on_island(where):
                        if struct is _KeyHook and event.vkCode == VK_RETURN:
                            ISLAND["enter"] = time.monotonic()
                    elif not on_panel(where):
                        _watch["at"] = time.time()
                        if ON_PRESS is not None and own.busy():
                            ON_PRESS()
            return user32.CallNextHookEx(None, code, message, data)
        return HOOKPROC(proc)

    procs = (hook(_KeyHook, 0x10), hook(_MouseHook, 0x01))   # LLKHF_INJECTED, LLMHF_INJECTED
    _watch["procs"] = procs                                  # kept alive for the callbacks
    took = threading.Event()
    ok = []

    def pump():
        module = kernel32.GetModuleHandleW(None)
        ok.append(all(user32.SetWindowsHookExW(kind, proc, module, 0)
                      for kind, proc in zip((13, 14), procs)))   # WH_KEYBOARD_LL, WH_MOUSE_LL
        took.set()
        msg = ctypes.create_string_buffer(64)                # a MSG; only ever handed back
        while user32.GetMessageW(msg, None, 0, 0) > 0:
            pass

    threading.Thread(target=pump, name="person-watch", daemon=True).start()
    return took.wait(2) and ok == [True]


def person_input_at():
    """When the person last clicked, typed or scrolled (time.time()); None if not since the watch began.

    The first call starts the watch. Where the hooks cannot be set, falls back
    to idle_seconds, which also counts moves and the agent's own input.
    """
    if not _watch["started"]:
        _watch["started"] = True
        _watch["hooked"] = _start_watch()
    if _watch.get("hooked"):
        return _watch["at"]
    idle = idle_seconds()
    return None if idle is None else time.time() - idle


_awake = {"depth": 0}
ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2


@contextmanager
def awake():
    """While a run works, Windows is asked to keep the display on and the PC
    awake, as a video player does (SetThreadExecutionState): the display going
    off is what locked the laptop mid-run (8 Oct), and behind the lock no app
    can be read or reached. No setting is changed; the request ends with the
    run. The person can still lock it (Win+L), and a policy's own inactivity
    lock still applies: then the run waits (engine_graph._wait_for_unlock)."""
    kernel32 = ctypes.windll.kernel32
    if _awake["depth"] == 0:
        kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    _awake["depth"] += 1
    try:
        yield
    finally:
        _awake["depth"] -= 1
        if _awake["depth"] == 0:
            kernel32.SetThreadExecutionState(ES_CONTINUOUS)


def wait_for_pause(quiet=0.8, cap=5.0):
    """Wait until the person has not clicked or typed for `quiet` seconds, at most
    `cap` seconds: input borrowed for a moment (docs/designs/background-input.md)
    goes between theirs, not into the middle of it. True if they paused."""
    end = time.time() + cap
    while True:
        at = person_input_at()
        if at is None or time.time() - at >= quiet:
            return True
        if time.time() >= end:
            return False
        time.sleep(0.1)


def pointer():
    at = ctypes.wintypes.POINT()
    return (at.x, at.y) if ctypes.windll.user32.GetCursorPos(ctypes.byref(at)) else None


def put_pointer(at):
    """The pointer back where it was, with no click: SetCursorPos, not a move pyautogui watches."""
    if at is not None:
        ctypes.windll.user32.SetCursorPos(*at)


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32),
                ("th32ProcessID", ctypes.c_uint32), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", ctypes.c_uint32), ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_uint32), ("szExeFile", ctypes.c_wchar * 260)]


def _parents(pid, levels=6):
    """`pid` and the processes that started it, nearest first."""
    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)          # TH32CS_SNAPPROCESS
    if snapshot in (0, -1):
        return [pid]
    try:
        entry = _ProcessEntry(ctypes.sizeof(_ProcessEntry))
        parent = {}
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parent[entry.th32ProcessID] = entry.th32ParentProcessID
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    chain = [pid]
    while len(chain) < levels and parent.get(chain[-1]):
        chain.append(parent[chain[-1]])
    return chain


def _window_of(pid):
    """A visible top-level window of process `pid` that has a title, or None."""
    user32 = ctypes.windll.user32
    found = []

    def look(hwnd, _):
        owner = user32.GetWindow(hwnd, 4)                       # GW_OWNER: a dialog's owner
        if not owner and user32.IsWindowVisible(hwnd) and window_process(hwnd) == pid \
                and window_title(hwnd):
            found.append(hwnd)
            return False
        return True
    try:
        user32.EnumWindows(EnumWindowsProc(look), 0)
    except Exception:
        return None
    return found[0] if found else None


EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)


def terminal_window():
    """The window the person sees this program's output in, or None.

    Windows Terminal runs the shell through a pseudo-console, so
    GetConsoleWindow gives a hidden window of its own; the window they look at
    belongs to WindowsTerminal.exe, which started the shell that started this.
    """
    try:
        console = ctypes.windll.kernel32.GetConsoleWindow()
        if console and ctypes.windll.user32.IsWindowVisible(console):
            return console
        for pid in _parents(os.getpid()):
            window = _window_of(pid)
            if window:
                return window
    except Exception:
        pass
    return None


def bring_back(window):
    """Put `window` back in front. True if it is in front afterwards.

    Answering a question means clicking into the terminal, and the terminal
    keeps the keyboard. A live run carried on acting on it: it found "the ''
    CustomControl", clicked it and typed a date into PowerShell, which ran it as
    a sum once the bench had finished.
    """
    if not window or active_window() == window:
        return True
    try:
        control = auto.ControlFromHandle(window)
        if hasattr(control, "SetActive"):
            control.SetActive(waitTime=0)
        else:
            ctypes.windll.user32.SetForegroundWindow(window)
    except Exception:
        pass
    if active_window() != window:
        _foreground_unlocked(window)
    wait_for(lambda: active_window() == window, 0.1, "bringing the window back")
    return active_window() == window


# A key no layout or app uses (VK 0xE8, unassigned): tapping it makes this process the one
# that sent the last input, which is what Windows' foreground lock asks before it lets
# SetForegroundWindow through. Without it, giving the person's window back after an app came
# forward was refused every time and cost 0.3 s per try (measured 10 Dec, speed-screen.md).
# Alt is the usual key for this trick, but a lone Alt opens the menu bar of the window in front.
# The person-input watch skips injected input, so the tap is not read as the person.
_UNUSED_VK = 0xE8


def bring_forward(window, cap=0.3) -> bool:
    """`window` in front, through the foreground lock; True only when it is. Real input is
    sent only after this said True: since the person's window really comes back
    (bring_back), an app left behind it is the normal case, not a rare one."""
    if not window:
        return False
    if active_window() == window:
        return True
    check_interrupted()             # never over the box the person types in
    stop.refuse()
    try:
        ctypes.windll.user32.SetForegroundWindow(window)
    except Exception:
        pass
    if active_window() != window:
        _foreground_unlocked(window)
    return wait_for(lambda: active_window() == window, cap, "bringing the app forward")


def _foreground_unlocked(window):
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(_UNUSED_VK, 0, 0, 0)
        user32.keybd_event(_UNUSED_VK, 0, 2, 0)          # KEYEVENTF_KEYUP
        user32.SetForegroundWindow(window)
    except Exception:
        pass


def wait_for(signal, cap, kind="waiting on purpose", poll=0.02):
    """Wait until `signal()` is true, at most `cap` seconds; counted under `kind`.

    Replaces a fixed pause taken to let a window catch up: it ends as soon as the window
    shows it has, and takes the whole `cap` (what the pause was) when it never does.
    A signal that raises counts as not yet. Returns whether the signal came.
    """
    if cap <= 0:
        return False
    with timing.timed(kind):
        end = time.monotonic() + cap
        while True:
            try:
                if signal():
                    return True
            except Exception:
                pass
            left = end - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(poll, left))


def wait_for_window(window, seconds):
    """Wait for `window` to come to the front, say by the person clicking it."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if active_window() == window:
            return True
        time.sleep(0.5)
    return False
