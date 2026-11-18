"""The development shell: a pywebview (WebView2) window over the server.

The production shell is Tauri (docs/designs/app.md, "The shell and the server"), which starts
the server with --no-window --parent-pid. This window is for working on the app from a checkout.
Closing it stops the runs cleanly (each closes the browsers and windows it opened) and exits.

The title bar is the page's own (docs/designs/app-v3.md, "Arrangement and polish"). pywebview's
frameless window has no hit-testing (no resizing from the edges, no snapping), so the window
stays a normal resizable Windows window and only its caption is taken away (WS_CAPTION off,
WS_THICKFRAME kept): edges, snapping and the taskbar behave as before. The page drags the window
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


def _drop_caption(hwnd: int) -> None:
    """Take the caption away and keep the resizable frame."""
    import ctypes
    u = ctypes.windll.user32
    GWL_STYLE, WS_CAPTION = -16, 0x00C00000
    get = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
    put = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
    get.restype = ctypes.c_ssize_t
    style = get(hwnd, GWL_STYLE)
    put(hwnd, GWL_STYLE, ctypes.c_ssize_t(style & ~WS_CAPTION))
    # SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED
    u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0020)


def open_window(url: str, on_close, storage: Path) -> None:
    """Show the window and block until it closes; `on_close` runs while it is closing."""
    import webview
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
