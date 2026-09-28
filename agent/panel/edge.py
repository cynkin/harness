"""The screen's edges lit while cuse works: one colour while it has the mouse and
keyboard, another while it waits for the person (Claude's computer use does the
same). Four thin windows along the screen's edges, each a soft gradient.

They are overlay only:
- click-through (WS_EX_TRANSPARENT on a layered window): the person's and the
  agent's clicks go to what is under them, the corner stop still works;
- left out of every screen capture (WDA_EXCLUDEFROMCAPTURE), so MAI-UI and OCR
  never see them, and titled "cuse edge", which surface skips;
- never activated, not in Alt+Tab.

They belong to one thread of the panel's process, which owns them, draws them
with UpdateLayeredWindow (per-pixel alpha) and animates their brightness: a slow
breath while working, a quicker pulse while waiting.
"""
import ctypes
import math
import queue
import threading
import time
from ctypes import wintypes

TITLE = "cuse edge"
DEFAULTS = {"edge": True, "working": "#5EE6C0", "waiting": "#FFB547"}

user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
# Every handle typed: a 64-bit handle passed as a C int overflows (and did).
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_byte)]


user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]

EX = 0x80000 | 0x20 | 0x8 | 0x80 | 0x8000000     # LAYERED, TRANSPARENT, TOPMOST, TOOLWINDOW, NOACTIVATE
WS_POPUP = 0x80000000


def rgb(hexcolor):
    h = hexcolor.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else (94, 230, 192)


def glow(width, height, side, color):
    """BGRA bytes, premultiplied, of one edge: brightest at the screen's edge,
    fading inward (a crisp line, then a soft falloff)."""
    r, g, b = color
    depth = height if side in ("top", "bottom") else width
    ramp = []
    for d in range(depth):              # d: distance from the screen's edge
        f = 1 - d / depth
        a = int(255 * (0.95 if d < 2 else 0.78 * f ** 2))
        ramp.append(bytes((b * a // 255, g * a // 255, r * a // 255, a)))
    if side in ("top", "bottom"):
        rows = ramp if side == "top" else ramp[::-1]
        return b"".join(px * width for px in rows)
    row = b"".join(ramp if side == "left" else ramp[::-1])
    return row * height


class Strip:
    """One edge's window and its bitmap."""

    def __init__(self, side, rect, cls):
        self.side, (self.x, self.y, self.w, self.h) = side, rect
        self.hwnd = user32.CreateWindowExW(EX, cls, TITLE, WS_POPUP, self.x, self.y, self.w, self.h,
                                           None, None, kernel32.GetModuleHandleW(None), None)
        user32.SetWindowDisplayAffinity(self.hwnd, 0x11)          # WDA_EXCLUDEFROMCAPTURE
        self.dc = gdi32.CreateCompatibleDC(None)
        self.bitmap = None

    def paint(self, color):
        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), self.w, -self.h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(self.dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        data = glow(self.w, self.h, self.side, color)
        ctypes.memmove(bits, data, len(data))
        gdi32.SelectObject(self.dc, bitmap)
        if self.bitmap:
            gdi32.DeleteObject(self.bitmap)
        self.bitmap = bitmap

    def show(self, alpha):
        screen = user32.GetDC(None)
        blend = BLENDFUNCTION(0, 0, max(0, min(255, int(alpha * 255))), 1)     # AC_SRC_ALPHA
        user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(wintypes.POINT(self.x, self.y)),
                                   ctypes.byref(wintypes.SIZE(self.w, self.h)), self.dc,
                                   ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(blend), 2)
        user32.ReleaseDC(None, screen)


class Edge:
    """The four edges, on their own thread. set_state("working" | "waiting" | None)."""

    def __init__(self, settings=None):
        self.settings = {**DEFAULTS, **(settings or {})}
        self.jobs = queue.Queue()
        self.state = None
        threading.Thread(target=self._loop, daemon=True, name="cuse-edge").start()

    def set_state(self, state):
        self.jobs.put(("state", state))

    def configure(self, **settings):
        self.jobs.put(("settings", settings))

    def _loop(self):
        try:
            self._run()
        except Exception:               # the panel has no console: say why the edges went dark
            import traceback
            from .. import config
            with open(config.RUNS_DIR / "panel.log", "a", encoding="utf-8") as log:
                log.write(f"{time.ctime()} the screen edges stopped:\n{traceback.format_exc()}\n")

    def _run(self):
        # Real pixels: unaware, a 150% display was lit on its top-left two-thirds only (live, 28 Sept).
        try:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))     # PER_MONITOR_AWARE_V2
        except (AttributeError, OSError):
            pass
        self._proc = WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self._proc, 0, 0, kernel32.GetModuleHandleW(None),
                          None, None, None, None, "CuseEdge", None)
        user32.RegisterClassExW(ctypes.byref(cls))
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        try:
            scale = user32.GetDpiForSystem() / 96
        except (AttributeError, OSError):
            scale = 1.0
        t = int(22 * scale)
        strips = [Strip("top", (0, 0, sw, t), "CuseEdge"), Strip("bottom", (0, sh - t, sw, t), "CuseEdge"),
                  Strip("left", (0, 0, t, sh), "CuseEdge"), Strip("right", (sw - t, 0, t, sh), "CuseEdge")]
        painted, level, shown, started = None, 0.0, False, time.monotonic()
        msg = wintypes.MSG()
        while True:
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):      # PM_REMOVE
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            try:
                while True:
                    kind, value = self.jobs.get_nowait()
                    if kind == "state":
                        self.state = value
                    else:
                        self.settings.update(value)
            except queue.Empty:
                pass
            on = self.state if self.settings.get("edge") else None
            target = 1.0 if on else 0.0
            level += (target - level) * 0.2                 # a quick fade in and out
            if on and painted != (on, self.settings[on]):
                for s in strips:
                    s.paint(rgb(self.settings[on]))
                painted = (on, self.settings[on])
            if level > 0.01 and painted:
                period = 1.3 if painted[0] == "waiting" else 2.6
                beat = math.sin(math.pi * (time.monotonic() - started) / period) ** 2
                low = 0.35 if painted[0] == "waiting" else 0.7
                for s in strips:
                    s.show(level * (low + (1 - low) * beat))
                if not shown:
                    for s in strips:
                        user32.ShowWindow(s.hwnd, 4)                          # SW_SHOWNOACTIVATE
                    shown = True
            elif shown:
                for s in strips:
                    user32.ShowWindow(s.hwnd, 0)
                shown = False
            time.sleep(1 / 30 if shown or on else 0.1)


def state_of(event, current, running):
    """The edge's state after one of the panel's events: (state, run still going)."""
    kind = event.get("kind")
    if kind == "run":
        return "working", True
    if kind in ("ask", "attention"):
        return "waiting", running
    if kind in ("answered", "now") and running:
        return "working", running
    if kind == "end":
        return None, False
    return current, running
