"""The development shell: a pywebview (WebView2) window over the server.

The production shell is Tauri (docs/designs/app.md, "The shell and the server"), which starts
the server with --no-window --parent-pid. This window is for working on the app from a checkout.
Closing it stops the runs cleanly (each closes the browsers and windows it opened) and exits.

The window keeps the normal Windows frame: pywebview 6.2's frameless WinForms window has no
hit-testing, so it could not be resized from its edges or snapped (docs/designs/app-controls.md,
section 3). With no js_api, the page's own window controls stay hidden (app.js).
"""
from __future__ import annotations

from pathlib import Path

TITLE = "cuse"
SIZE = (1280, 820)
MINIMUM = (960, 600)


def open_window(url: str, on_close, storage: Path) -> None:
    """Show the window and block until it closes; `on_close` runs while it is closing."""
    import webview
    window = webview.create_window(TITLE, url, width=SIZE[0], height=SIZE[1], min_size=MINIMUM,
                                   resizable=True, background_color="#ffffff")

    def closing():
        try:
            on_close()
        except Exception:
            pass
    window.events.closing += closing
    storage.mkdir(parents=True, exist_ok=True)
    webview.start(private_mode=False, storage_path=str(storage))
