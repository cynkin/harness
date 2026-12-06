"""Everything that touches the actual machine: grabbing the screen, moving the mouse."""
import ctypes
import ctypes.wintypes
import os
import re
import time
from contextlib import contextmanager
import pyautogui
import uiautomation as auto
from PIL import ImageGrab
from . import config, marks, timing, vision
from .native import own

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


def check_turn():
    """Raise NotYourTurn when the harness says the person has the PC."""
    if TURN is not None:
        why = TURN()
        if why:
            raise NotYourTurn(why)


def check_unlocked():
    """Raise ScreenLocked when the screen is locked. On Windows 11 the lock screen
    is on the desktop cuse types into: keys sent to it go into the password box,
    and an Enter is a wrong password. Ten of them locked the owner's account out
    after a run (8 Oct). Every real key and click passes through here first."""
    if screen_locked():
        raise ScreenLocked("the screen is locked: no key or click was sent")


def _guarded(send, name=""):
    def guarded(*a, **k):
        check_unlocked()
        own.check_send(name, a, k)          # never at a cuse window (app-v4.md, Safety)
        with own.acting():
            return send(*a, **k)
    guarded.__wrapped__ = send
    guarded.lock_guarded = True
    return guarded


# Every real key and pointer input pyautogui sends, from any part of cuse.
for _name in ("press", "write", "typewrite", "hotkey", "keyDown", "keyUp", "click", "doubleClick",
              "tripleClick", "rightClick", "middleClick", "moveTo", "moveRel", "dragTo", "dragRel",
              "scroll", "hscroll", "mouseDown", "mouseUp"):
    if hasattr(pyautogui, _name) and not getattr(getattr(pyautogui, _name), "lock_guarded", False):
        setattr(pyautogui, _name, _guarded(getattr(pyautogui, _name), _name))


def screenshot(attempts=3):
    """Grab the screen, retrying briefly.

    Windows refuses the grab while the desktop is switching — during a lock, a
    UAC prompt, or an app taking the foreground — and it usually succeeds a
    moment later. One failed grab should not end a run.
    """
    for remaining in range(attempts - 1, -1, -1):
        try:
            with timing.timed("screenshots"):
                return ImageGrab.grab().convert("RGB")
        except OSError:
            if not remaining:
                raise
            time.sleep(0.5)


def to_click_space(x, y, img):
    """Screenshot pixels -> pyautogui coords, clamped on screen.

    The two are identical at 100% scaling on a single monitor, but diverge under
    Windows display scaling, so never assume it.
    """
    # One pixel in from every edge. pyautogui treats the exact corner pixels
    # as the emergency stop, so a wild prediction clamped into a corner would
    # trip it, and then refuse every later click.
    return (min(max(x * SCREEN_W / img.width, 1), SCREEN_W - 2),
            min(max(y * SCREEN_H / img.height, 1), SCREEN_H - 2))


class Refused(Exception):
    """The control under the pointer is not one the agent may click.

    `label` is that control's real name, so the engine can refuse it again
    however the planner describes it next time. `reason` is the gate's reason
    (CONSENT, RISKY, LEAVES), so the planner can be told what to do instead.
    """

    def __init__(self, message, label="", reason=""):
        super().__init__(message)
        self.label = label
        self.reason = reason


class Covered(Exception):
    """A click reached something in front of the control, not the control itself.

    `label` is the name of the control that was aimed at.
    """

    def __init__(self, message, label=""):
        super().__init__(message)
        self.label = label


def page_address():
    """The address of the web page in front, or "" when there is none to read."""
    with timing.timed("reading controls (UIA)"):
        try:
            return marks.page_address()
        except Exception:
            return ""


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
    2263, 1378). Clamped to the screen, since a maximised window's border hangs
    off it. None when it cannot be read, or when what is left is under 200x120:
    a minimised window, or something too small to be the task.
    """
    rect = (_frame_rect(handle) or _outer_rect(handle)) if handle else None
    if rect is None:
        return None
    left, top = max(rect[0], 0), max(rect[1], 0)
    right, bottom = min(rect[2], SCREEN_W), min(rect[3], SCREEN_H)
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
    return frame.crop((round(left * sx), round(top * sy), round(right * sx), round(bottom * sy)))


def window_pixels(handle):
    """(what window `handle` draws, at the screen's scale, its screen rect), or
    None when PrintWindow cannot draw it: its own pixels, whatever covers it."""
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
    except pyautogui.FailSafeException:
        raise
    except Exception as e:
        return {"why": f"the pointer could not be moved: {e}"}
    at = ctypes.wintypes.POINT()
    if not ctypes.windll.user32.GetCursorPos(ctypes.byref(at)):
        return {"why": "the pointer cannot be read: a secure prompt may be up"}
    if abs(at.x - x) > 2 or abs(at.y - y) > 2:
        return {"why": f"the pointer stopped at ({at.x}, {at.y}), not ({x}, {y})"}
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


# Typing as Unicode key events (SendInput with KEYEVENTF_UNICODE), the way
# typesafe-computer-use's Windows adapter types. SendKeys reads braces and some
# words as key names and needs its own escaping, which cuse got wrong: "{" and
# "}" both became "{}". A Unicode event is the character itself, whatever it is,
# and Windows marks it injected, so person_input_at never takes it for the person.
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004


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


def type_text(text, interval=0.005):
    """Type `text` into whatever has the keyboard focus, character for character."""
    for n, unit in enumerate(unicode_units(text)):
        if n % 8 == 0:
            check_unlocked()        # it may lock part way through a long text
            own.refuse_keys()       # and a cuse window may come in front: never type into it
        with own.acting():
            for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
                event = _Input(type=1)
                event.ki = _KeyInput(wVk=0, wScan=unit, dwFlags=flags)
                ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input))
        if interval:
            time.sleep(interval)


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
    import threading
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
    title = ctypes.create_unicode_buffer(16)

    def on_panel(hwnd):
        """Input to the cuse panel is the person talking to the run (a note, Take
        over, an answer), not using the machine: it holds nothing up (live, 29 Sept:
        a note typed there made the run wait 24 s, and it missed its step)."""
        root = user32.GetAncestor(hwnd, 2) if hwnd else None          # GA_ROOT
        return bool(root) and user32.GetWindowTextW(root, title, 16) and title.value == "cuse panel"

    def hook(struct, injected):
        def proc(code, message, data):
            # Kept to a flag and a clock: every key and click on the machine waits on it.
            if code == 0 and message in _WM_PRESSES:
                event = ctypes.cast(data, ctypes.POINTER(struct)).contents
                if not event.flags & injected:
                    where = (user32.WindowFromPoint(ctypes.wintypes.POINT(event.x, event.y))
                             if struct is _MouseHook else user32.GetForegroundWindow())
                    if not on_panel(where):
                        _watch["at"] = time.time()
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
            control.SetActive()
        else:
            ctypes.windll.user32.SetForegroundWindow(window)
    except Exception:
        pass
    wait_for(lambda: active_window() == window, 0.3, "bringing the window back")
    return active_window() == window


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


# Controls that keep the keyboard focus when clicked. Buttons and links also
# take it, but a click on one can remove it or leave the page, so its focus
# proves nothing either way. Nor does a dropdown's: clicking one opens its list
# and the focus moves into the list, so a live run was told "something is in
# front of it" about a dropdown that had opened perfectly well. Radio buttons and
# checkboxes are left out too: a live run was told the same about an Express
# radio button it had selected, twice, even after looking a second time. Every
# click that really was covered, on the cookie, pop-up and misclick pages, was a
# click into a text field — the case where typing then goes somewhere else.
_FOCUSES = frozenset({"EditControl"})


def _reached(element):
    """Did the keyboard focus land on `element`, or inside it? None when it cannot be told.

    Inside counts: a date field hands the focus to its day, month or year box.
    Around does not: a click on a backdrop leaves the focus on the whole page,
    which contains every control on it.
    """
    try:
        r = auto.GetFocusedControl().BoundingRectangle
        left, top, right, bottom = element.rect
    except Exception:
        return None
    slack = 4
    return (r.left >= left - slack and r.top >= top - slack
            and r.right <= right + slack and r.bottom <= bottom + slack)


class NotThere(Exception):
    """The page has controls, and none of them is the one asked for.

    `label`, when given, names the nearest control that was found instead.
    `onward` names a Next or Continue button on the page, when there is one: what
    was asked for may be on the next page of a form. `dropdown` names the
    dropdown on the page that was most likely meant: an option of a closed
    dropdown is not on screen until it is opened.
    """

    def __init__(self, message, label="", onward="", dropdown=""):
        super().__init__(message)
        self.label = label
        self.onward = onward
        self.dropdown = dropdown


# A button that takes a form on to its next page.
_ONWARD = re.compile(r"^(next|continue|proceed)\b", re.I)


# Words that say where a control is or what kind it is, not which one it is.
# Used to give a field one name however the planner words it.
_GENERIC = """
a an the this that these those it its of to in on at by for from with and or any
other one field input box text textbox entry area button link checkbox check tick
ticked unticked checked unchecked empty radio tab option menu item icon control
element label labeled labelled called named marked saying say showing show
contain containing visible current page form screen window section row column
top bottom left right upper lower middle center centre near next below above
beside under over side corner first second third last small big large blue red
green grey gray white black yellow orange could would should which
""".split()


def _stems(text):
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in re.findall(r"[a-z0-9]+", text.lower())}


_GENERIC_WORDS = _stems(" ".join(_GENERIC))


def label_words(text):
    """The words in `text` that could say which control is meant, lightly stemmed."""
    return _stems(text) - _GENERIC_WORDS


# The controls the last grounding walk found, or None when it found none. The
# engine compares them with a walk after the action to say what appeared.
_seen = None


def seen_controls():
    """The controls the last grounding walk found, or None."""
    return _seen


def controls_now():
    """A fresh walk of the window in front; [] when it cannot be read."""
    with timing.timed("reading controls (UIA)"):
        try:
            return marks.enumerate_elements(SCREEN_W, SCREEN_H)
        except Exception:
            return []


def locate_by_marks(img, description):
    """Set-of-marks grounding. Returns (coords, element), or (None, None).

    The element comes back with the coordinates because its real name and
    control type are the only trustworthy description of what is about to be
    clicked. The words the planner used are what it meant, not what it found.

    (None, None) whenever the window exposes no usable controls, so the caller
    can fall back to predicting a pixel. When it does expose controls and the
    model says none of them is the one described, NotThere is raised instead.
    Falling back to a pixel then clicks whatever is on screen: the long form's
    Email field was below the fold, the predicted pixel landed in the Name box,
    and the email was typed there.
    """
    global _seen
    _seen = None                         # never a walk from an earlier step
    try:
        with timing.timed("reading controls (UIA)"):
            elements = marks.enumerate_elements(SCREEN_W, SCREEN_H)
    except Exception:                    # a window that refuses UIA is not an error
        return None, None
    _seen = elements or None
    if not elements:
        return None, None

    index = vision.pick_mark(marks.annotate(img, elements),
                             marks.describe_elements(elements), description)
    chosen = next((e for e in elements if e.index == index), None)
    if chosen is None:
        onward = next((e.name.strip() for e in elements
                       if e.kind in ("ButtonControl", "HyperlinkControl")
                       and _ONWARD.match(e.name.strip())), "")
        raise NotThere(f"nothing on screen matches {description!r}", onward=onward,
                       dropdown=_dropdown_meant(elements, description))
    return to_click_space(*chosen.center, img), chosen


def _dropdown_meant(elements, description):
    """The name of the dropdown `description` most plausibly meant, or "".

    Live desktop runs asked to click "the Express option in the Delivery
    dropdown" while it was closed, and were told to look for Next. The one that
    shares a word with the description, else the only one on the page.
    """
    combos = [e for e in elements if e.kind == "ComboBoxControl"]
    wanted = label_words(description)
    named = next((e.name.strip() for e in combos if label_words(e.name) & wanted), "")
    if named:
        return named
    # The only dropdown on the page counts only when the description sounds
    # like one. Without that, a Save button below the fold on a long form
    # with one dropdown would get this note instead of a scroll.
    if len(combos) == 1 and _DROPDOWNISH.search(description):
        return combos[0].name.strip()
    return ""


_DROPDOWNISH = re.compile(r"\b(drop-?down|select|option|menu|list|choose|combo)\b", re.I)


def click(description, img=None, gate=None, at="centre"):
    """Find `description` on screen and click it. Returns the point clicked."""
    return _click(description, img, gate, at)[0]


def _click(description, img=None, gate=None, at="centre", found=None):
    """Find `description` on screen and click it.

    Pass `img` to ground against a frame you already grabbed — one less round trip,
    and it clicks what the planner actually saw rather than a newer frame.

    `gate(name, kind, url, page)` is consulted once the real control is known
    (`url` is where a link leads and `page` the page it is on, "" when UIA does
    not say), and raises
    Refused if it returns a reason. The approval check upstream only ever sees
    the planner's words: ask for "the confirmation checkbox" on a page that has
    none and that sails through, while grounding is free to land on a
    subscription box. Asking the OS what is actually under the pointer is the
    only description of it that cannot be wrong. Pixel prediction has no name
    to offer, so there the gate simply does not apply.
    """
    img = img or screenshot()

    point, element = found or (locate_by_marks(img, description)
                               if config.GROUNDING == "marks" else (None, None))
    if point is None:                    # no marks available, or none matched
        point = to_click_space(*vision.locate(img, description), img)
    elif at == "start":
        # Near the left edge rather than the middle: see fill() on date fields.
        left, top, right, bottom = element.rect
        point = to_click_space(left + min(24, (right - left) / 4), (top + bottom) / 2, img)

    if element is not None:
        _found(element, gate)

    x, y = point
    pyautogui.click(x, y)
    if element is not None and element.kind in _FOCUSES:
        # The focus landing in the field is the click arriving: no need to wait out the rest.
        wait_for(lambda: _reached(element) is True, config.SETTLE, "pause after a click")
    else:
        timing.sleep(config.SETTLE, "pause after a click")
    # A cookie banner's backdrop, a pop-up or a suggestion list can sit in front
    # of a field that UI Automation still reports, and grounding picks the field.
    # The click then lands on whatever is in front, and a fill's select-all
    # selected the whole page and its typing went nowhere: two live runs then
    # skipped the step as one the page did not have. Where the focus went says
    # whether the click arrived.
    if element is not None and element.kind in _FOCUSES and _reached(element) is False:
        # Look once more before saying so: the focus can land a moment after
        # the pause. A radio button that had been clicked correctly was once
        # reported as covered.
        wait_for(lambda: _reached(element) is not False, 0.3, "pause after a click")
    if element is not None and element.kind in _FOCUSES and _reached(element) is False:
        raise Covered(f"the click on the {element.name!r} {element.kind} did not reach "
                      f"it: something is in front of it", label=element.name)
    return (x, y), element


def _found(element, gate):
    """Say which control was found, and raise Refused if `gate` turns it down.

    Printed so a transcript says what was really clicked, not only what was
    asked for. The words are not checked against the name: the planner
    describes a control by what it shows as often as by what it is called, and
    a check on shared words refused the right search box four times over ("the
    field containing 'previous query'" is the 'Search' box). The model picking
    the mark sees both.
    """
    url = getattr(element, "url", "")
    print(f"  -> found the {element.name!r} {element.kind}"
          + (f", leading to {url}" if url else ""))
    if gate is None:
        return
    reason = gate(element.name, element.kind, url, getattr(element, "page", ""))
    if reason:
        leads = f" leading to {url}" if reason == "LEAVES" else ""
        raise Refused(f"{reason}: that is the {element.name!r} "
                      f"{element.kind}{leads}, which the goal never named",
                      label=element.name, reason=reason)


def wait_until(claim, timeout=None, poll=0.8, confirm=2):
    """Block until the VLM agrees `claim` holds, `confirm` polls in a row."""
    timeout = timeout or config.WAIT_TIMEOUT
    start, streak, img = time.time(), 0, None
    while time.time() - start < timeout:
        img = screenshot()
        streak = streak + 1 if vision.is_true(img, claim) else 0
        if streak >= confirm:
            return True
        time.sleep(poll)
    if img:
        img.save(config.RUNS_DIR / "timeout_frame.png")
    raise TimeoutError(f'wait_until("{claim}") timed out after {timeout}s — see {config.RUNS_DIR / "timeout_frame.png"}')


def unquote(text):
    """Drop quotes the planner wrapped around the text it means to type.

    Goals are written with the text quoted — change the name to 'Ana' — and the
    planner copies the quotes straight through. Typing them leaves the field
    containing 'Ana' rather than Ana, which fails a check that reads "contains
    exactly Ana" and is never what was asked for.
    """
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    return text


def split_fill(arg, verb="fill"):
    """A fill (or select) argument as (field, text). Raises ValueError if the text is missing or empty.

    One place parses this, because the engines need the text too: they refuse a
    `type` that would enter it a second time.
    """
    field, sep, text = arg.partition("=")
    if not sep:
        raise ValueError(f"{verb} needs '<field> = <text>', got {arg!r}")
    if not unquote(text):
        # An empty fill clicked the field, selected everything and typed
        # nothing, which empties it: a clear by accident. One search run did
        # exactly that and then typed the query separately. Emptying a field is
        # what `clear` is for, so say so rather than guess.
        raise ValueError(f"{verb} needs text to put in the field; to empty a "
                         f"field, use clear. Got {arg!r}")
    return field.strip(), text


# A date written with separators: 05/10/2026, 2026-10-05, 5.10.26.
DATE_LIKE = re.compile(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}$")


def fill(description, text, img=None, gate=None):
    """Put `text` into a field: click it, select what is there, then type.

    The planner used to have to build this out of three actions — click, clear,
    type — in the right order, knowing that `type` goes wherever the keyboard
    focus happens to be. A live run skipped the click and typed the new name
    into nothing; the form then saved the old value and the run looked like it
    had worked. One action per visible outcome removes the whole class of
    mistake, which is also how every browser-automation API does it.

    Returns the click point, but callers deliberately do NOT judge a fill by
    whether the screen changed. A live run filled the search box correctly, the
    change test missed it — new text in a box is about as many pixels as the
    clock ticking over, and the threshold has to sit above the clock — and the
    history then said the fill may have failed. The planner obligingly typed
    the text again, leaving "hello worldhello world". A false alarm costs more
    here than a missed one: typed text is checked properly by the sub-goal
    tracker, which reads the field and asks whether it contains exactly what
    was wanted.

    `gate`, when given, is asked about the real field with the text about to go
    into it (`text=`), and raises Refused before anything is clicked or typed.
    """
    field_gate = None
    if gate is not None:
        def field_gate(name, kind, url="", page=""):
            return gate(name, kind, url, page, text=unquote(text))
    # A browser's date field is three boxes in one — day, month, year — and
    # typing starts in whichever one the click landed on. Clicked in the middle,
    # 05/10/2026 went into the wrong boxes and the field stayed empty; clicked
    # at its left edge, the same keystrokes set it, and set it again over an
    # existing date. A text field does not mind where it is clicked.
    at = "start" if DATE_LIKE.match(unquote(text)) else "centre"
    # The click stays even when the value is set another way: it shows where
    # the caret went, and it is how a field behind a backdrop is found out.
    point, element = _click(description, img, field_gate, at=at)
    native = not _in_browser()
    if native:
        # A native text box offers its value through UI Automation: set it
        # there and read it back, rather than trust keys that do nothing in
        # some boxes. Browsers are left to keystrokes: a value set that way
        # does not go through the page's own input events.
        got, why = _set_value(getattr(element, "control", None), unquote(text))
        if got == unquote(text):
            print(f"  (native text box: set through UI Automation, reads back {got!r})")
            return point
        print(f"  (native text box: UI Automation could not set it "
              f"({why or f'reads back {got!r}'}); typing instead)")
    pyautogui.hotkey("ctrl", "a")
    pyautogui.press("delete")
    if native:
        # A single-line WinForms text box ignores Ctrl+A, so the Delete removed
        # nothing and a live run saved "Old NameAna". Ctrl+End then
        # Ctrl+Shift+Home selects everything in any standard Windows edit box,
        # one line or many. Done every time outside a browser, not only when the
        # field reads back non-empty: the read-back through UI Automation did not
        # work on WinForms, and the next live run saved "Anald Name". A fill
        # replaces the whole field either way. Browsers are left alone: Ctrl+A
        # works there, and the same keys would upset a date field.
        print("  (native text box: selecting everything with Ctrl+End, Ctrl+Shift+Home)")
        pyautogui.hotkey("ctrl", "end")
        pyautogui.hotkey("ctrl", "shift", "home")
        pyautogui.press("delete")
    with timing.timed("typing"):
        pyautogui.write(unquote(text), interval=0.02)
    return point


_CHOICES = frozenset({"RadioButtonControl", "CheckBoxControl", "ListItemControl",
                      "TabItemControl", "MenuItemControl", "ButtonControl",
                      "HyperlinkControl", "TextControl"})


def select(description, option, img=None, gate=None):
    """Choose `option` in a dropdown: open it, type the option's name, press Enter.

    A native dropdown opens a list the browser draws itself, and that list
    takes typing: the first option starting with what was typed is highlighted,
    and Enter picks it. Clicking the option instead would need grounding in a
    list UI Automation may not show as part of the page. If the typing does not
    take, Enter keeps the choice that was there, and the step check says so.

    The planner also reaches for `select` where there is no dropdown. A live
    run asked to "select the Delivery speed radio button = Express", grounding
    found the Standard radio button, and the typing and the Enter went to it.
    So what grounding finds decides: a set of choices has the option clicked
    instead, and a text field is filled.
    """
    img = img or screenshot()
    try:
        found = (locate_by_marks(img, description) if config.GROUNDING == "marks"
                 else (None, None))
    except NotThere:
        # No dropdown by that name, but the option itself may be on the page
        # as a radio button or a list item. A wizard run asked to select from
        # "the Delivery speed dropdown" on a page of radio buttons, twice, and
        # reached Express only through reflection. The option is what was
        # meant; the control kind was the planner's guess.
        wanted = unquote(option)
        choice = next((e for e in seen_controls() or []
                       if e.kind in _CHOICES and _same_choice(e.name, wanted)), None)
        if choice is None:
            raise
        print(f"  -> no such dropdown, but {wanted!r} is a {choice.kind} on the page; "
              f"clicking it instead")
        return click(f"the '{wanted}' option", img, gate)
    element = found[1]
    if element is not None and element.kind == "EditControl":
        return fill(description, option, img, gate)
    if element is not None and element.kind in _CHOICES:
        print(f"  -> found the {element.name!r} {element.kind}, one of a set of choices; "
              f"clicking the {unquote(option)!r} one instead")
        return click(f"the '{unquote(option)}' option", img, gate)
    if (element is not None and element.kind == "ComboBoxControl"
            and getattr(element, "control", None) is not None and not _in_browser()):
        # Set through UI Automation, the dropdown is never opened, so no list
        # is left open over the next field (a live run's next fill was covered).
        _found(element, gate)
        if _in_front(element) is False:
            # Nothing is clicked on this path, so nothing else would notice.
            raise Covered(f"the {element.name!r} {element.kind} has something in front "
                          f"of it", label=element.name)
        got, why = _set_value(element.control, unquote(option))
        if _same_choice(got, unquote(option)):
            print(f"  (native dropdown: set through UI Automation, reads back {got!r})")
            return found[0]
        print(f"  (native dropdown: UI Automation could not set it "
              f"({why or f'reads back {got!r}'}); opening it instead)")
        gate = None                 # already asked about this control, above
    point, _ = _click(description, img, gate, found=found if found[0] else None)
    with timing.timed("typing"):
        pyautogui.write(unquote(option), interval=0.02)
    pyautogui.press("enter")
    if element is not None and element.kind == "ComboBoxControl" and not _in_browser():
        _step_to_choice(unquote(option))
    return point


def _in_browser():
    """Is the window in front a browser? True when it cannot be told, so the
    browser's behaviour is what stays unchanged."""
    try:
        return (auto.GetForegroundControl().ClassName or "").startswith(marks._BROWSER_CLASSES)
    except Exception:
        return True


def _set_value(control, text):
    """Set a control's value through its ValuePattern: (value read back, None),
    or (None, why not). Never raises: the caller falls back to keystrokes."""
    if control is None:
        return None, "no control from the walk"
    try:
        parent = control.GetParentControl()
        if parent is not None and parent.ControlTypeName in marks.ITEM_KINDS:
            return None, "a list cell"      # setting it would rename the item
    except Exception:
        pass
    try:
        pattern = control.GetValuePattern()
    except Exception:
        pattern = None
    if pattern is None:
        return None, "no value pattern"
    try:
        if pattern.IsReadOnly:
            return None, "read-only"
        pattern.SetValue(text)
        return pattern.Value, None
    except Exception as e:
        return None, type(e).__name__


def _in_front(element):
    """Is `element` what a person would reach at its centre? None when it cannot be told.

    Asked of UI Automation directly: the control at that point is the element,
    or inside it (a dropdown's arrow button). Measured on the desktop form, the
    hit test at the centre of the Name box, the Delivery dropdown and Save
    changes returned those very controls.
    """
    try:
        want = element.control.GetRuntimeId()
        node = auto.ControlFromPoint(*(int(v) for v in element.center))
        for _ in range(7):                  # the control there, and up to six parents
            if node is None:
                return False
            if node.GetRuntimeId() == want:
                return True
            node = node.GetParentControl()
        return False
    except Exception:
        return None


def _focused_value():
    """The text or choice in the control that has the keyboard focus, or None."""
    try:
        control = auto.GetFocusedControl()
    except Exception:
        return None
    try:
        return control.GetValuePattern().Value
    except Exception:
        pass
    try:
        chosen = control.GetSelectionPattern().GetSelection()
        return chosen[0].Name if chosen else None
    except Exception:
        return None


def _same_choice(value, option):
    return (value or "").strip().lower() == option.strip().lower()


def _step_to_choice(option, limit=60):
    """Walk a native dropdown to `option` with the arrow keys, if typing missed it.

    A Windows dropdown jumps on each letter to the next item starting with that
    letter, not to the word: typing "Express" ended on "Standard", on its
    s's, and Enter kept it. Home and Down, reading the choice back after each,
    reach any item. It stops at the end of the list, and never runs where the
    choice cannot be read.
    """
    value = _focused_value()
    if value is None:
        print("  (native dropdown: its choice cannot be read, so it is left to the step check)")
        return
    if _same_choice(value, option):
        return
    print(f"  (native dropdown: typing left {value!r}; walking the list to {option!r})")
    pyautogui.press("home")
    for _ in range(limit):
        value = _focused_value()
        if value is None or _same_choice(value, option):
            return
        pyautogui.press("down")
        if _focused_value() == value:
            return                          # the last item: the option is not in the list


def act(verb, arg, img=None, gate=None):
    """Perform one action. Returns the click point for a click, otherwise None.

    Raises if `verb` has no executor, and Refused if `gate` turns down the
    control a click resolved to.
    """
    global _seen
    _seen = None            # set again only by this action's own grounding walk
    if verb == "click":
        return click(arg, img, gate)
    elif verb == "fill":
        # A text field is nobody's consent, but where the text goes is gated.
        return fill(*split_fill(arg), img, gate)
    elif verb == "select":
        return select(*split_fill(arg, "select"), img, gate)
    elif verb == "type":
        with timing.timed("typing"):
            pyautogui.write(unquote(arg), interval=0.02)
    elif verb == "key":
        pyautogui.hotkey(*[k.strip() for k in arg.lower().split("+") if k.strip()])
    elif verb == "clear":
        pyautogui.hotkey("ctrl", "a"); pyautogui.press("delete")
    elif verb == "scroll":
        a = arg.lower()
        if   a.startswith("bottom"): pyautogui.press("end")
        elif a.startswith("top"):    pyautogui.press("home")
        elif a.startswith("up"):     pyautogui.scroll(600)
        else:                        pyautogui.scroll(-600)
    elif verb == "launch":
        pyautogui.press("win");              time.sleep(0.6)
        pyautogui.write(arg, interval=0.03); time.sleep(1.2)
        pyautogui.press("enter");            time.sleep(2.5)
    elif verb == "wait":
        wait_until(arg)
    else:
        raise ValueError(f"no executor for verb {verb!r}")
