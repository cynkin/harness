"""The development shell: a pywebview (WebView2) window over the server.

The production shell is Tauri (docs/designs/app.md, "The shell and the server"), which starts
the server with --no-window --parent-pid. This window is for working on the app from a checkout.
Closing it stops the runs cleanly (each closes the browsers and windows it opened) and exits.

The title bar is the page's own (docs/designs/app-v3.md, "Arrangement and polish"). pywebview's
frameless window has no hit-testing (no resizing from the edges, no snapping), so the window
stays a normal resizable Windows window and only its caption and top frame are taken away
(`_drop_caption`, WM_NCCALCSIZE): edges, snapping and the taskbar behave as before. The page drags the window
through `Api.start_drag`, which hands the drag to Windows itself (SC_MOVE | HTCAPTION), so
Aero snap and double-click work as on any title bar. Elsewhere than Windows nothing changes.
"""
from __future__ import annotations

import sys
from pathlib import Path

TITLE = "cuse"
SIZE = (1280, 820)
MINIMUM = (960, 600)
WINDOWS = sys.platform == "win32"


class Api:
    """What the page's title bar may do to its own window, and nothing else."""

    def __init__(self):
        self._window = None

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
    GWLP_WNDPROC, WM_NCCALCSIZE = -4, 0x0083

    def proc(h, msg, wp, lp):
        if msg == WM_NCCALCSIZE and wp:
            rect = ctypes.cast(lp, ctypes.POINTER(wintypes.RECT)).contents
            top = rect.top
            result = u.CallWindowProcW(old, h, msg, wp, lp)
            inset = 0
            if u.IsZoomed(h):
                inset = u.GetSystemMetrics(33) + u.GetSystemMetrics(92)   # SM_CYFRAME + SM_CXPADDEDBORDER
            rect.top = top + inset
            return result
        return u.CallWindowProcW(old, h, msg, wp, lp)

    callback = WNDPROC(proc)
    old = u.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p))
    _keep.append(callback)
    # SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED: Windows asks WM_NCCALCSIZE again.
    u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0020)


def open_window(url: str, on_close, storage: Path) -> None:
    """Show the window and block until it closes; `on_close` runs while it is closing."""
    import webview
    # pywebview's own drag moves the window from script on any press inside
    # `.pywebview-drag-region`, buttons included: clicking Settings shook the window, and it
    # fought Windows' drag (Api.start_drag). Point it at nothing; Windows does the dragging.
    webview.settings["DRAG_REGION_SELECTOR"] = ".cuse-no-script-drag"
    api = Api()
    window = webview.create_window(TITLE, url, width=SIZE[0], height=SIZE[1], min_size=MINIMUM,
                                   resizable=True, background_color="#10171E", js_api=api)
    api._window = window

    def shown():
        if WINDOWS:
            try:
                _drop_caption(api._hwnd())
            except Exception:
                pass                    # the normal frame stays; the page's bar still works

    def closing():
        try:
            on_close()
        except Exception:
            pass
    window.events.shown += shown
    window.events.closing += closing
    storage.mkdir(parents=True, exist_ok=True)
    webview.start(private_mode=False, storage_path=str(storage))
