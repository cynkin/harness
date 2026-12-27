"""The development shell: a pywebview (WebView2) window over the server.

The production shell is Tauri (docs/designs/app.md, "The shell and the server"), which starts
the server with --no-window --parent-pid. This window is for working on the app from a checkout.
Closing it stops the runs cleanly (each closes the browsers and windows it opened) and exits.

The title bar is the page's own (internal notes, "Arrangement and polish"). pywebview's
frameless window has no hit-testing (no resizing from the edges, no snapping), so the window
stays a normal resizable Windows window and only its caption and top frame are taken away
(`_drop_caption`, WM_NCCALCSIZE): edges, snapping and the taskbar behave as before. The page drags the window
through `Api.start_drag`, which hands the drag to Windows itself (SC_MOVE | HTCAPTION), so
Aero snap and double-click work as on any title bar. Elsewhere than Windows nothing changes.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

TITLE = "cuse"
SIZE = (1280, 820)
MINIMUM = (640, 480)             # half of a 1280-wide screen fits: Snap can split it
WINDOWS = sys.platform == "win32"


class Api:
    """What the page's title bar may do to its own window, and nothing else."""

    def __init__(self, url: str = ""):
        self._window = None
        self._url = url
        self._beside = None             # the Api of the second window, while one is open
        self._first = None              # on the second window: the first one's Api

    def open_beside(self, look: str):
        """A second window on the same server, showing the old or the new look, the two side by
        side (docs/designs/app-looks.md). One at a time: asked again, the open one comes forward."""
        first = self._first or self
        if look not in LOOKS:
            return
        if first._beside is None:
            first._beside = second = Api(first._url)
            second._first = first
            _make_window(second, beside_url(first._url, look))
        else:
            second = first._beside
            second._window.load_url(beside_url(first._url, look))
        _side_by_side(first._hwnd(), second._hwnd())

    def _hwnd(self) -> int:
        try:
            return int(self._window.native.Handle.ToInt64())
        except Exception:
            return 0

    def minimize(self):
        self._window.minimize()

    def toggle_maximize(self):
        if not WINDOWS:
            return
        import ctypes
        hwnd = self._hwnd()
        if hwnd:
            u = ctypes.windll.user32
            u.ShowWindow(hwnd, 9 if u.IsZoomed(hwnd) else 3)      # SW_RESTORE / SW_MAXIMIZE

    def is_maximized(self) -> bool:
        if not WINDOWS:
            return False
        import ctypes
        hwnd = self._hwnd()
        return bool(hwnd and ctypes.windll.user32.IsZoomed(hwnd))

    def close(self):
        self._window.destroy()

    def snap_layouts(self):
        """The pointer rests on the page's maximise button: show Windows 11's snap layouts, as
        its own maximise button does. The page cannot be the native button (WebView2 covers
        the window), so this asks Windows for the same flyout with its own key, Win+Z, and only
        while this window is in front."""
        if not WINDOWS:
            return
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        hwnd = self._hwnd()
        if not hwnd or u.GetForegroundWindow() != hwnd:
            return

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 8)]

        def key(vk, up):
            return INPUT(1, KEYBDINPUT(vk, 0, 0x0002 if up else 0, 0, 0))
        seq = (INPUT * 4)(key(0x5B, False), key(0x5A, False), key(0x5A, True), key(0x5B, True))
        u.SendInput(4, seq, ctypes.sizeof(INPUT))

    def start_drag(self):
        """The mouse went down on the title bar: Windows moves the window from here."""
        if not WINDOWS:
            return
        import ctypes
        hwnd = self._hwnd()
        if hwnd:
            u = ctypes.windll.user32
            u.ReleaseCapture()
            u.PostMessageW(hwnd, 0x0112, 0xF012, 0)              # WM_SYSCOMMAND, SC_MOVE | HTCAPTION


_keep: list = []                        # the window procedure must outlive this call


def _drop_caption(hwnd: int) -> None:
    """Take the caption and the top sizing frame away; keep the window otherwise as Windows
    makes it (the same as Chromium and Windows Terminal do). WM_NCCALCSIZE is answered by the
    default procedure, then the client area's top is moved back to the window's top: no title
    bar and no thick band above the page. Left, right and bottom keep Windows' own (invisible
    on Windows 11) resize borders; snapping and the maximise animation stay. Maximised, the
    top is inset by the frame Windows hangs off-screen, so the page's bar is not cut."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    u.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.CallWindowProcW.restype = LRESULT
    u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    u.SetWindowLongPtrW.restype = ctypes.c_void_p
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.DefWindowProcW.restype = LRESULT
    GWLP_WNDPROC, WM_NCCALCSIZE, WM_WINDOWPOSCHANGING, WM_SIZE = -4, 0x0083, 0x0046, 0x0005
    normal: dict = {}                   # the window's size and place while neither max nor min
    zoomed = [False]
    guard = [0.0]                       # until when a restore's follow-up resize is corrected

    class WINDOWPOS(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("after", wintypes.HWND), ("x", ctypes.c_int), ("y", ctypes.c_int),
                    ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", wintypes.UINT)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    def work(h):
        mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(MONITORINFO)
        u.GetMonitorInfoW(u.MonitorFromWindow(h, 2), ctypes.byref(mi))
        return mi.rcWork

    def remember(h):
        if not u.IsZoomed(h) and not u.IsIconic(h):
            r = wintypes.RECT(); u.GetWindowRect(h, ctypes.byref(r))
            if r.right - r.left > 100:
                normal.update(cx=r.right - r.left, cy=r.bottom - r.top)

    def proc(h, msg, wp, lp):
        # Restoring from maximised: WinForms follows Windows' restore with a resize of its own,
        # built from its idea of the client area, which the trimmed caption confuses (the window
        # grew 58 px per maximise and restore, until it was taller than the screen). For a
        # moment after a restore only, that resize is put back to the size the window had.
        # Every other move and resize is left alone: the person's, Snap, Snap Assist from
        # another window, FancyZones.
        if msg == WM_SIZE:
            if wp == 2:                                                   # SIZE_MAXIMIZED
                zoomed[0] = True
            elif wp == 0:                                                 # SIZE_RESTORED
                if zoomed[0]:
                    zoomed[0] = False
                    guard[0] = time.monotonic() + 0.7
                elif time.monotonic() > guard[0]:
                    remember(h)
        elif msg == WM_WINDOWPOSCHANGING and normal and time.monotonic() < guard[0]                 and not u.IsZoomed(h) and not u.IsIconic(h):
            pos = ctypes.cast(lp, ctypes.POINTER(WINDOWPOS)).contents
            if not pos.flags & 0x0001:                                   # a size is coming
                wa = work(h)
                pos.cx = min(normal["cx"], wa.right - wa.left)
                pos.cy = min(normal["cy"], wa.bottom - wa.top)
                if not pos.flags & 0x0002:                               # keep Windows' place, on screen
                    pos.x = max(wa.left, min(pos.x, wa.right - pos.cx))
                    pos.y = max(wa.top, min(pos.y, wa.bottom - pos.cy))
        if msg == WM_NCCALCSIZE and wp:
            rect = ctypes.cast(lp, ctypes.POINTER(wintypes.RECT)).contents
            top = rect.top
            result = call(h, msg, wp, lp)
            inset = 0
            if u.IsZoomed(h):
                inset = u.GetSystemMetrics(33) + u.GetSystemMetrics(92)   # SM_CYFRAME + SM_CXPADDEDBORDER
            rect.top = top + inset
            return result
        return call(h, msg, wp, lp)

    # Windows sends messages to the new proc while SetWindowLongPtrW is still running, before the
    # old proc is known: those go to DefWindowProcW.
    old = [None]

    def call(h, msg, wp, lp):
        return u.CallWindowProcW(old[0], h, msg, wp, lp) if old[0] else u.DefWindowProcW(h, msg, wp, lp)

    callback = WNDPROC(proc)
    old[0] = u.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p))
    _keep.append(callback)
    remember(hwnd)
    # SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED: Windows asks WM_NCCALCSIZE again.
    u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0020)


def _native_caption(window) -> None:
    """WebView2's non-client regions: the page marks its empty title bar `app-region: drag`
    (app.css) and WebView2 tells Windows it is the caption, so drag, double-click, Aero snap
    and the system menu are Windows' own. WebView2's own zoom goes off: the page zooms itself
    (Ctrl +/-, Ctrl+wheel). Set on the UI thread; a page already loaded is reloaded once so
    the setting takes hold."""
    from System import Action
    view = window.native.webview

    def apply(reload: bool):
        core = view.CoreWebView2
        if core is None:
            return
        s = core.Settings
        s.IsZoomControlEnabled = False
        if not s.IsNonClientRegionSupportEnabled:
            s.IsNonClientRegionSupportEnabled = True
            if reload and core.Source and core.Source.startswith("http"):
                core.Reload()           # a page already there: the setting holds from the next load

    def ready(sender, args):
        if args.IsSuccess:
            apply(False)                # before the first page: no reload needed
    view.CoreWebView2InitializationCompleted += ready
    view.Invoke(Action(lambda: apply(True)))


LOOKS = {"new": "/", "classic": "/classic/"}       # cuse/app/ui/look.js


def beside_url(url: str, look: str) -> str:
    """The page of a second window: the same server and token, `look`, and beside=1, so that it
    neither follows nor changes the look the app opens with."""
    from urllib.parse import urlsplit, urlunsplit
    u = urlsplit(url)
    return urlunsplit((u.scheme, u.netloc, LOOKS[look], "&".join(filter(None, [u.query, "beside=1"])), ""))


def _side_by_side(left: int, right: int) -> None:
    """The two windows on the left and right half of the first one's screen."""
    if not (WINDOWS and left and right):
        return
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    if u.IsZoomed(left) or u.IsIconic(left):
        u.ShowWindow(left, 9)                                # SW_RESTORE
        time.sleep(0.8)                                      # _drop_caption corrects a resize for 0.7 s after a restore

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]
    mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not u.GetMonitorInfoW(u.MonitorFromWindow(left, 2), ctypes.byref(mi)):
        return
    r = mi.rcWork
    half = (r.right - r.left) // 2
    for hwnd, x in ((left, r.left), (right, r.left + half)):
        u.SetWindowPos(hwnd, 0, x, r.top, half, r.bottom - r.top, 0x0040)       # SWP_SHOWWINDOW, and in front


def _make_window(api: Api, url: str):
    """One frameless cuse window for `api`; the caller starts pywebview, or it is running."""
    import webview
    window = webview.create_window(TITLE, url, width=SIZE[0], height=SIZE[1], min_size=MINIMUM,
                                   resizable=True, background_color="#0C0A0E", js_api=api)
    api._window = window

    def shown():
        if WINDOWS:
            try:
                _drop_caption(api._hwnd())
            except Exception:
                pass                    # the normal frame stays; the page's bar still works
            try:
                _native_caption(window)
            except Exception:
                pass                    # the page's own drag (Api.start_drag) stays

    def closing():
        if api._first is not None:      # the second window: the app and its runs go on
            api._first._beside = None
    window.events.shown += shown
    window.events.closing += closing
    return window


def open_window(url: str, on_close, storage: Path) -> None:
    """Show the window and block until it closes; `on_close` runs while it is closing."""
    import webview
    # pywebview's own drag moves the window from script on any press inside
    # `.pywebview-drag-region`, buttons included: clicking Settings shook the window, and it
    # fought Windows' drag (Api.start_drag). Point it at nothing; Windows does the dragging.
    webview.settings["DRAG_REGION_SELECTOR"] = ".cuse-no-script-drag"
    api = Api(url)
    window = _make_window(api, url)

    def closing():
        if api._beside is not None:     # the app ends with its first window
            try:
                api._beside._window.destroy()
            except Exception:
                pass
        try:
            on_close()
        except Exception:
            pass
    window.events.closing += closing
    storage.mkdir(parents=True, exist_ok=True)
    webview.start(private_mode=False, storage_path=str(storage))
