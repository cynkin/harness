"""The development shell: a pywebview (WebView2) window over the server.

The production shell is Tauri (docs/designs/app.md, "The shell and the server"), which starts
the server with --no-window --parent-pid. This window is for working on the app from a checkout.
Closing it stops the runs cleanly (each closes the browsers and windows it opened) and exits.
"""
from __future__ import annotations

from pathlib import Path

TITLE = "cuse"
SIZE = (1280, 820)
MINIMUM = (960, 600)


class WindowControls:
    """The development shell's small, local bridge for custom window controls."""

    def __init__(self) -> None:
        self._window = None
        self._maximized = False

    def _attach(self, window) -> None:
        self._window = window
        window.events.maximized += self._mark_maximized
        window.events.restored += self._mark_restored

    def _mark_maximized(self) -> None:
        self._maximized = True

    def _mark_restored(self) -> None:
        self._maximized = False

    def minimize(self) -> None:
        self._window.minimize()

    def toggle_maximize(self) -> None:
        if self._maximized:
            self._window.restore()
        else:
            self._window.maximize()

    def close(self) -> None:
        self._window.destroy()


def open_window(url: str, on_close, storage: Path) -> None:
    """Show the window and block until it closes; `on_close` runs while it is closing."""
    import webview
    # Drag only from the bar itself, so a press on one of its buttons never starts a window drag.
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
    controls = WindowControls()
    window = webview.create_window(TITLE, url, width=SIZE[0], height=SIZE[1], min_size=MINIMUM,
                                   frameless=True, easy_drag=False, background_color="#1b1b1f", js_api=controls)
    controls._attach(window)

    def closing():
        try:
            on_close()
        except Exception:
            pass
    window.events.closing += closing
    storage.mkdir(parents=True, exist_ok=True)
    webview.start(private_mode=False, storage_path=str(storage))
