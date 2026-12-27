"""The screen's edges lit while cuse works: one colour while it has the mouse and
keyboard, another while it waits for the person (Claude's computer use does the
same). Four thin windows along each screen's edges, each a soft gradient.

They are overlay only:
- click-through (WS_EX_TRANSPARENT on a layered window): the person's and the
  agent's clicks go to what is under them, the corner stop still works;
- left out of every screen capture (WDA_EXCLUDEFROMCAPTURE), so MAI-UI and OCR
  never see them, and titled "cuse edge", which surface skips;
- never activated, not in Alt+Tab.

Every screen, at its own scaling: the monitors are read in real pixels (the
thread is per-monitor DPI aware) and read again each second, so a monitor
plugged in, a resolution or a scaling changed, or the laptop docked, is lit
edge to edge within a second (live, 28 Sept: a 150% display, measured unaware,
was lit on its top-left two-thirds only). A strip is 22 px at 100%, thicker
with the scaling.

Motion ("flow", the default): a light runs clockwise round each screen, as a
brighter, thicker, paler band. Cheap by construction: each strip's bitmap holds
the edge plus one period of the band, drawn once; a frame only tells
UpdateLayeredWindow to show it from a different offset (pptSrc), so no pixel is
computed per frame, 30 times a second. While waiting it also pulses. "pulse":
the older even glow that breathes.

What it does next (the "pointer" setting, agent-desktop's cursor overlay): a
drawn pointer glides to the control a moment before the input goes there, with
the move in words beside it ("click 'Save changes'"), so the person watching
sees the intent before the input, and sees it where no real pointer moves (over
CDP, or in an app worked behind their window). It is a picture only: the real
pointer is never moved for it.

Where it acts (the "outline" setting): four corner brackets close in on the
control the agent is about to use, hold for a second and fade (browser-use's
interaction highlight, 1 s, corners sliding in). Over CDP no pointer moves, so
without them nothing on screen says where a click went. Drawn once per size as
four small windows of the same kind as the edges (click-through, left out of
captures); a frame only moves them and sets their alpha.
"""
import ctypes
import math
import queue
import threading
import time
from ctypes import wintypes

TITLE = "cuse edge"
IN_CAPTURES = False         # True only for a demo recording ([screen] glow_in_captures)
DEFAULTS = {"edge": False, "motion": "flow", "working": "#5EE6C0", "waiting": "#FFB547", "danger": "#FF3B3B",
            "outline": True, "pointer": True}
THICK = 22                  # px at 100%
FPS = 30
SLIDE, HOLD, FADE = 0.18, 1.1, 0.3      # s: the corners close in, stay, and go
GLIDE, STAY = 0.3, 1.4                  # s: the pointer glides to the control, then stays
CAPTION = 48                            # characters of the move, at most
LEVELS = 24                 # the band's brightness, in steps: one gradient drawn per step
LOOK_EVERY = 1.0            # s between readings of the monitors

user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                     ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, MONITORENUMPROC, wintypes.LPARAM]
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


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]

EX = 0x80000 | 0x20 | 0x8 | 0x80 | 0x8000000     # LAYERED, TRANSPARENT, TOPMOST, TOOLWINDOW, NOACTIVATE
WS_POPUP = 0x80000000


def rgb(hexcolor):
    h = hexcolor.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else (94, 230, 192)


def screens():
    """[(x, y, w, h, scale)] of every monitor, in real pixels."""
    found = []

    def one(hmon, hdc, rect, data):
        info = MONITORINFO(ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(hmon, ctypes.byref(info))
        r = info.rcMonitor
        dpi_x, dpi_y = wintypes.UINT(96), wintypes.UINT(96)
        try:
            ctypes.windll.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
        except (AttributeError, OSError):
            pass
        found.append((r.left, r.top, r.right - r.left, r.bottom - r.top, dpi_x.value / 96))
        return True
    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(one), 0)
    return found or [(0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1), 1.0)]


def band(s, period):
    """The running light's strength at `s` px along the perimeter: 0..1, one
    soft band per period."""
    return (0.5 + 0.5 * math.cos(2 * math.pi * s / period)) ** 3


def column(color, depth, amount):
    """BGRA premultiplied pixels of one line across an edge, the screen's edge
    first: a crisp line, then a soft falloff that reaches further, brighter and
    paler where the band is (`amount` 0..1)."""
    r, g, b = (int(c + (255 - c) * 0.35 * amount) for c in color)
    reach = depth * (0.6 + 0.4 * amount)
    out = []
    for d in range(depth):
        f = max(0.0, 1 - d / reach)
        a = int(255 * (0.95 if d < 2 else (0.55 + 0.45 * amount) * 0.85 * f ** 2))
        out.append(bytes((b * a // 255, g * a // 255, r * a // 255, a)))
    return out


def glow(length, depth, side, color, strength):
    """The strip's bitmap: `length` px along the edge by `depth` across, the
    screen's edge on `side`; strength(u) says the band's strength at u."""
    cols = [column(color, depth, i / (LEVELS - 1)) for i in range(LEVELS)]
    at = [cols[min(LEVELS - 1, int(strength(u) * (LEVELS - 1) + 0.5))] for u in range(length)]
    if side in ("top", "bottom"):          # rows run across the edge
        order = range(depth) if side == "top" else range(depth - 1, -1, -1)
        return b"".join(b"".join(c[d] for c in at) for d in order)
    return b"".join(b"".join(c if side == "left" else c[::-1]) for c in at)


class Strip:
    """One edge's window and its bitmap. `base` and `way`: where it sits on the
    screen's perimeter, going clockwise (top left to right, right down, bottom
    right to left, left up), so the band runs on round the corners."""

    def __init__(self, side, rect, depth, base, way, cls):
        self.side, (self.x, self.y, self.w, self.h), self.depth = side, rect, depth
        self.base, self.way = base, way
        self.length = self.w if side in ("top", "bottom") else self.h
        self.hwnd = user32.CreateWindowExW(EX, cls, TITLE, WS_POPUP, self.x, self.y, self.w, self.h,
                                           None, None, kernel32.GetModuleHandleW(None), None)
        if not IN_CAPTURES:
            user32.SetWindowDisplayAffinity(self.hwnd, 0x11)      # WDA_EXCLUDEFROMCAPTURE
        self.dc = gdi32.CreateCompatibleDC(None)
        self.bitmap = None

    def paint(self, color, period, flowing):
        """Drawn once per colour: the edge and one period more, to slide along."""
        extra = math.ceil(period) + 1 if flowing else 0
        strength = (lambda u: band(self.way * u, period)) if flowing else (lambda u: 0.55)
        across, along = self.depth, self.length + extra
        w, h = (along, across) if self.side in ("top", "bottom") else (across, along)
        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(self.dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        data = glow(along, across, self.side, color, strength)
        ctypes.memmove(bits, data, len(data))
        gdi32.SelectObject(self.dc, bitmap)
        if self.bitmap:
            gdi32.DeleteObject(self.bitmap)
        self.bitmap = bitmap

    def show(self, alpha, travelled, period):
        """On screen at `alpha`, the band `travelled` px along the perimeter."""
        off = int((self.way * (self.base - travelled)) % period) if period else 0
        src = wintypes.POINT(off, 0) if self.side in ("top", "bottom") else wintypes.POINT(0, off)
        screen = user32.GetDC(None)
        blend = BLENDFUNCTION(0, 0, max(0, min(255, int(alpha * 255))), 1)     # AC_SRC_ALPHA
        user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(wintypes.POINT(self.x, self.y)),
                                   ctypes.byref(wintypes.SIZE(self.w, self.h)), self.dc,
                                   ctypes.byref(src), 0, ctypes.byref(blend), 2)
        user32.ReleaseDC(None, screen)

    def close(self):
        user32.DestroyWindow(self.hwnd)
        if self.bitmap:
            gdi32.DeleteObject(self.bitmap)
        gdi32.DeleteDC(self.dc)


def strips_for(screen, cls):
    """The four strips of one monitor, and its band's period in px."""
    x, y, w, h, scale = screen
    t = max(8, int(THICK * scale))
    # A whole number of bands round the screen, so the light has no seam where
    # the perimeter closes (the top-left corner).
    perimeter = 2 * (w + h)
    period = perimeter / max(1, round(perimeter / max(200, max(w, h) * 0.45)))
    return [Strip("top", (x, y, w, t), t, 0, 1, cls),
            Strip("right", (x + w - t, y, t, h), t, w, 1, cls),
            Strip("bottom", (x, y + h - t, w, t), t, 2 * w + h, -1, cls),
            Strip("left", (x, y, t, h), t, 2 * w + 2 * h, -1, cls)], period


class Edge:
    """The edges of every screen, on their own thread. set_state("working" | "waiting" | "danger" | None).
    "danger": red, the light running at full speed, while cuse-hands waits for a yes."""

    def __init__(self, settings=None):
        self.settings = {**DEFAULTS, **(settings or {})}
        self.jobs = queue.Queue()
        self.state = None
        threading.Thread(target=self._loop, daemon=True, name="cuse-edge").start()

    def set_state(self, state):
        self.jobs.put(("state", state))

    def target(self, box, says=""):
        """The corners round `box` (left, top, right, bottom, in screen pixels),
        and the pointer gliding to it with `says`, the move in words."""
        self.jobs.put(("target", (tuple(box), says)))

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
        try:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))     # PER_MONITOR_AWARE_V2
        except (AttributeError, OSError):
            pass
        self._proc = WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self._proc, 0, 0, kernel32.GetModuleHandleW(None),
                          None, None, None, None, "CuseEdge", None)
        user32.RegisterClassExW(ctypes.byref(cls))
        layout, sets, looked = None, [], 0.0         # sets: [(strips, period)] per screen
        painted, level, shown, started = None, 0.0, False, time.monotonic()
        travelled, last = 0.0, time.monotonic()
        focus, aiming = Focus("CuseEdge"), False
        pointer = Pointer("CuseEdge")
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
                    elif kind == "target":
                        box, says = value
                        if self.settings.get("outline", True) and layout:
                            focus.aim(box, scale_at(layout, box), rgb(self.settings["working"]),
                                      time.monotonic())
                        if self.settings.get("pointer", True) and layout:
                            pointer.aim(box, says, scale_at(layout, box), rgb(self.settings["working"]),
                                        time.monotonic())
                    else:
                        self.settings.update(value)
            except queue.Empty:
                pass
            now = time.monotonic()
            aiming = focus.frame(now) | pointer.frame(now)
            if now - looked >= LOOK_EVERY:           # a screen added, resized or rescaled
                looked = now
                found = screens()
                if found != layout:
                    for strips, _ in sets:
                        for s in strips:
                            s.close()
                    layout, sets = found, [strips_for(sc, "CuseEdge") for sc in found]
                    painted, shown = None, False
            on = self.state if self.settings.get("edge") else None
            flowing = self.settings.get("motion", "flow") == "flow"
            level += ((1.0 if on else 0.0) - level) * 0.2                # a quick fade in and out
            if on and painted != (on, self.settings[on], flowing):
                for strips, period in sets:
                    for s in strips:
                        s.paint(rgb(self.settings[on]), period, flowing)
                painted = (on, self.settings[on], flowing)
            dt, last = now - last, now
            if level > 0.01 and painted:
                waiting = painted[0] == "waiting"
                if flowing:
                    # Working: the light runs round (a screen's width in about 2.5 s);
                    # waiting: it slows, and the whole edge pulses.
                    travelled += dt * (0.4 if waiting else 1.0) * max(sc[2] for sc in layout) / 2.5
                    beat = math.sin(math.pi * (now - started) / 1.3) ** 2 if waiting else 1.0
                    low = 0.45
                else:
                    beat = math.sin(math.pi * (now - started) / (1.3 if waiting else 2.6)) ** 2
                    low = 0.35 if waiting else 0.7
                for strips, period in sets:
                    for s in strips:
                        s.show(level * (low + (1 - low) * beat), travelled, period if flowing else 0)
                if not shown:
                    for strips, _ in sets:
                        for s in strips:
                            user32.ShowWindow(s.hwnd, 4)                  # SW_SHOWNOACTIVATE
                    shown = True
            elif shown:
                for strips, _ in sets:
                    for s in strips:
                        user32.ShowWindow(s.hwnd, 0)
                shown = False
            # The corners' slide is 0.18 s: at 60 frames it is smooth, and only then.
            time.sleep(1 / 60 if aiming else 1 / FPS if shown or on else 0.1)


def bracket(arm, thick, halo, color, flip_x=False, flip_y=False):
    """BGRA premultiplied pixels of one corner bracket, and its size: a bright
    L, `arm` px each way, over a dark halo, so it reads on a white page and a
    dark app alike. Unflipped it is the top-left one, its corner at (c, c)."""
    c = halo + thick / 2
    size = int(math.ceil(arm + 2 * c))
    r, g, b = color
    out = bytearray(size * size * 4)
    for y in range(size):
        py = (size - 1 - y if flip_y else y) + 0.5
        for x in range(size):
            px = (size - 1 - x if flip_x else x) + 0.5
            # Distance to the L: two arms from the corner (c, c), along and down.
            d = min(math.hypot(px - min(max(px, c), c + arm), py - c),
                    math.hypot(px - c, py - min(max(py, c), c + arm)))
            line = min(1.0, max(0.0, thick / 2 + 0.5 - d))
            shade = 0.5 * max(0.0, 1 - (d - thick / 2) / halo) ** 2 if d > thick / 2 else 0.5
            a = line + shade * (1 - line)
            i = (y * size + x) * 4
            out[i:i + 4] = bytes((int(b * line), int(g * line), int(r * line), int(255 * a)))
    return bytes(out), size


class Sprite:
    """One small click-through window showing one bitmap, moved and faded per frame."""

    def __init__(self, cls):
        self.hwnd = user32.CreateWindowExW(EX, cls, TITLE, WS_POPUP, 0, 0, 1, 1,
                                           None, None, kernel32.GetModuleHandleW(None), None)
        if not IN_CAPTURES:
            user32.SetWindowDisplayAffinity(self.hwnd, 0x11)      # WDA_EXCLUDEFROMCAPTURE
        self.dc = gdi32.CreateCompatibleDC(None)
        self.bitmap, self.size, self.shown = None, 0, False

    def paint(self, data, size):
        """`size`: one side of a square, or (width, height)."""
        w, h = size if isinstance(size, tuple) else (size, size)
        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(self.dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, data, len(data))
        gdi32.SelectObject(self.dc, bitmap)
        if self.bitmap:
            gdi32.DeleteObject(self.bitmap)
        self.bitmap, self.size, self.wh = bitmap, size, (w, h)

    def show(self, x, y, alpha):
        screen = user32.GetDC(None)
        blend = BLENDFUNCTION(0, 0, max(0, min(255, int(alpha * 255))), 1)
        user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(wintypes.POINT(int(x), int(y))),
                                   ctypes.byref(wintypes.SIZE(*self.wh)), self.dc,
                                   ctypes.byref(wintypes.POINT(0, 0)), 0, ctypes.byref(blend), 2)
        user32.ReleaseDC(None, screen)
        if not self.shown:
            user32.ShowWindow(self.hwnd, 4)                          # SW_SHOWNOACTIVATE
            self.shown = True

    def hide(self):
        if self.shown:
            user32.ShowWindow(self.hwnd, 0)
            self.shown = False


def corners_at(box, off, size, c):
    """Where each corner's window goes: its bracket's corner `off` px outside
    the box's. (flip_x, flip_y) -> (left, top)."""
    left, top, right, bottom = box
    near, far = -off - c, off - (size - c)
    return {(False, False): (left + near, top + near), (True, False): (right + far, top + near),
            (False, True): (left + near, bottom + far), (True, True): (right + far, bottom + far)}


class Focus:
    """The four corner brackets round the control being used."""
    FLIPS = ((False, False), (True, False), (False, True), (True, True))

    def __init__(self, cls):
        self.sprites = {f: Sprite(cls) for f in self.FLIPS}
        self.box, self.at, self.scale, self.painted = None, 0.0, 1.0, None

    def aim(self, box, scale, color, now):
        left, top, right, bottom = box
        if right - left < 2 or bottom - top < 2:
            return
        self.box, self.at, self.scale = box, now, scale
        arm = max(8 * scale, min(20 * scale, min(right - left, bottom - top) * 0.35))
        thick, halo = max(2, round(3 * scale)), max(2, round(3 * scale))
        look = (round(arm), thick, halo, color)
        if look != self.painted:
            for (fx, fy), sprite in self.sprites.items():
                sprite.paint(*bracket(round(arm), thick, halo, color, fx, fy))
            self.painted, self.c = look, halo + thick / 2

    def frame(self, now):
        """Moved and faded for this moment; False once it has gone."""
        if self.box is None:
            return False
        age = now - self.at
        if age > SLIDE + HOLD + FADE:
            for sprite in self.sprites.values():
                sprite.hide()
            self.box = None
            return False
        k = min(1.0, age / SLIDE)
        ease = 1 - (1 - k) ** 3
        off = (10 * (1 - ease) + 3 * ease) * self.scale        # from 10 px out to 3
        alpha = min(1.0, age / 0.08) if age < SLIDE + HOLD else 1 - (age - SLIDE - HOLD) / FADE
        size = next(iter(self.sprites.values())).size
        for flip, (x, y) in corners_at(self.box, off, size, self.c).items():
            self.sprites[flip].show(x, y, alpha)
        return True

    def close(self):
        for sprite in self.sprites.values():
            user32.DestroyWindow(sprite.hwnd)


def pointer_image(says, scale, color):
    """BGRA premultiplied pixels of the pointer and its caption, their size,
    and where the pointer's tip is in them: an arrow, white with a dark edge,
    and the move in a dark pill beside it, edged in the working colour."""
    from PIL import Image, ImageDraw, ImageFont
    says = says if len(says) <= CAPTION else says[:CAPTION - 1] + "…"
    s = max(1.0, scale)
    arrow = [(0, 0), (0, 17), (4.5, 13), (7.5, 20), (10.5, 18.5), (7.5, 12), (13, 12)]
    k = 1.3 * s
    pad = round(2 * s)
    points = [(pad + x * k, pad + y * k) for x, y in arrow]
    try:
        font = ImageFont.truetype("segoeui.ttf", round(13 * s))
    except OSError:
        font = ImageFont.load_default()
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    tw, th = (probe.textbbox((0, 0), says, font=font)[2:] if says else (0, 0))
    left = round(16 * k)                            # the caption starts right of the arrow
    top = round(14 * k)
    w = max(round(14 * k) + 2 * pad, (left + tw + round(20 * s)) if says else 0)
    h = max(round(21 * k) + 2 * pad, (top + th + round(12 * s)) if says else 0)
    image = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    if says:
        box = (left, top, left + tw + round(16 * s), top + th + round(9 * s))
        draw.rounded_rectangle(box, radius=round(7 * s), fill=(18, 20, 26, 235),
                               outline=tuple(color) + (255,), width=max(1, round(1.5 * s)))
        draw.text((left + round(8 * s), top + round(3 * s)), says, font=font, fill=(240, 244, 248, 255))
    draw.polygon(points, fill=(255, 255, 255, 255), outline=(20, 20, 24, 255), width=max(1, round(1.5 * s)))
    r, g, b, a = image.split()
    from PIL import ImageChops
    r, g, b = (ImageChops.multiply(c, a) for c in (r, g, b))
    return Image.merge("RGBA", (b, g, r, a)).tobytes(), (w, h), (pad, pad)


def glide(start, end, age):
    """Where the pointer is `age` s into its glide from `start` to `end`: eased
    out, so it slows as it arrives."""
    k = 1 - (1 - min(1.0, max(0.0, age / GLIDE))) ** 3
    return start[0] + (end[0] - start[0]) * k, start[1] + (end[1] - start[1]) * k


class Pointer:
    """A drawn pointer gliding to the control about to be used, with the move
    in words. One sprite; it starts from where it last pointed."""

    def __init__(self, cls):
        self.sprite = Sprite(cls)
        self.at, self.start, self.end, self.tip, self.last = 0.0, None, None, (0, 0), None

    def aim(self, box, says, scale, color, now):
        left, top, right, bottom = box
        if right - left < 2 or bottom - top < 2:
            return
        end = ((left + right) / 2, (top + bottom) / 2)
        data, size, self.tip = pointer_image(says, scale, color)
        self.sprite.paint(data, size)
        self.start = self.last or (end[0] - 90 * scale, end[1] - 60 * scale)
        self.end, self.at = end, now

    def frame(self, now):
        """Moved and faded for this moment; False once it has gone."""
        if self.end is None:
            return False
        age = now - self.at
        if age > GLIDE + STAY + FADE:
            self.sprite.hide()
            self.end = None
            return False
        x, y = glide(self.start, self.end, age)
        self.last = (x, y)
        alpha = min(1.0, age / 0.08) if age < GLIDE + STAY else 1 - (age - GLIDE - STAY) / FADE
        self.sprite.show(x - self.tip[0], y - self.tip[1], alpha)
        return True


def scale_at(layout, box):
    """The scaling of the screen the box's middle is on."""
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return next((s for sx, sy, w, h, s in layout if sx <= x < sx + w and sy <= y < sy + h),
                layout[0][4] if layout else 1.0)


def state_of(event, current, running):
    """The edge's state after one of the panel's events: (state, run still going)."""
    kind = event.get("kind")
    if kind == "run":
        return "working", True
    if kind == "ask" and (event.get("request") or {}).get("danger"):
        return "danger", running                    # cuse-hands asks before it changes the PC
    if kind in ("ask", "attention", "held"):         # held: the person took over
        return "waiting", running
    if kind in ("answered", "now", "released") and running:
        return "working", running
    if kind == "answered" and current == "danger":  # a hands question outside any run
        return None, running
    if kind == "end":
        return None, False
    return current, running
