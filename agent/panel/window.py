"""The panel's window: a WebView2 page (pywebview) that is always on top.

    python -m agent.panel

One panel at a time: a second start finds the first answering and leaves.
runs/panel.json tells runs where it is (its port and token) while it is open.

What makes it an overlay and not just a window (Windows 10 2004 and later):
- WDA_EXCLUDEFROMCAPTURE: every screenshot leaves it out, so MAI-UI and OCR
  read the app under it, never the panel.
- a tool window: not in Alt+Tab or the taskbar, where cuse's own window
  switching could pick it.
- Windows 11's own rounded corners and shadow (DWM), in its dark frame.
- It hands the keyboard back: after the person answers in it, the window
  they were in before the question comes back to the front.
"""
import ctypes
import json
import os
import secrets
import sys
from ctypes import wintypes

from .. import config
from . import INFO, TITLE, _alive, _read_info, code_stamp
from .edge import Edge, state_of
from .server import Hub, serve

user32, dwmapi = ctypes.windll.user32, ctypes.windll.dwmapi
user32.GetForegroundWindow.restype = wintypes.HWND
user32.FindWindowW.restype = wintypes.HWND
# Without these, HWND_TOPMOST (-1) goes as a 32-bit int on 64-bit Windows and
# the window is neither moved nor resized, silently.
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [ctypes.c_uint]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
HWND_TOPMOST = wintypes.HWND(-1)
PILL = (360, 64)                    # the capsule, in logical pixels
MARGIN = 16


def _hwnd():
    return user32.FindWindowW(None, TITLE)


def _scale(hwnd):
    try:
        return user32.GetDpiForWindow(hwnd) / 96
    except (AttributeError, OSError):
        return 1.0


def _work_area():
    area = wintypes.RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)          # SPI_GETWORKAREA
    return area


def set_size(width, height, corner="br"):
    """Resize inside the work area. `corner` ("br", "bl", "tr", "tl"): put it in
    that corner of the work area; None: keep its own bottom-right corner where
    it is (a window the person dragged)."""
    hwnd = _hwnd()
    if not hwnd:
        return False
    s, area, r = _scale(hwnd), _work_area(), wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    w = int(width * s)
    h = min(int(height * s), area.bottom - area.top - 2 * MARGIN)
    m = int(MARGIN * s)
    if corner:
        left = area.left + m if "l" in corner else area.right - m - w
        top = area.top + m if "t" in corner else area.bottom - m - h
    else:
        left, top = r.right - w, r.bottom - h
    left = min(max(left, area.left + m), area.right - w - m)
    top = min(max(top, area.top + m), area.bottom - h - m)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, left, top, w, h, 0x0010)        # NOACTIVATE
    return True


def dress(hwnd):
    """The overlay's Win32 side: left out of captures, a dark rounded frame, a tool window."""
    user32.SetWindowDisplayAffinity(hwnd, 0x11)                             # WDA_EXCLUDEFROMCAPTURE
    for attribute, value in ((20, 1), (33, 2)):         # dark mode; DWMWCP_ROUND
        v = ctypes.c_int(value)
        dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(v), ctypes.sizeof(v))
    style = user32.GetWindowLongW(hwnd, -20)                                # GWL_EXSTYLE
    user32.ShowWindow(hwnd, 0)
    user32.SetWindowLongW(hwnd, -20, (style | 0x80) & ~0x40000)             # TOOLWINDOW, not APPWINDOW
    user32.ShowWindow(hwnd, 4)                                              # SW_SHOWNOACTIVATE
    set_size(*PILL)


class Keyboard:
    """Remembers the window in front when a question comes, to give it the
    keyboard back once the person has answered in the panel."""

    def __init__(self):
        self.before = None

    def asked(self, _request):
        front = user32.GetForegroundWindow()
        if front and front != _hwnd():
            self.before = front

    def answered(self):
        if self.before and user32.GetForegroundWindow() == _hwnd():
            user32.SetForegroundWindow(self.before)


def main():
    import webview
    if (info := _read_info()) and _alive(info):
        print(f"the cuse panel is already open ({info['url']})")
        return
    hub = Hub(secrets.token_hex(16), page_token=secrets.token_hex(16))
    server = serve(hub)
    url = f"http://127.0.0.1:{server.server_port}"
    config.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    INFO.write_text(json.dumps({"url": url, "token": hub.token, "pid": os.getpid(),
                               "code": code_stamp()}), encoding="utf-8")
    keyboard = Keyboard()
    hub.on_ask, hub.on_reply = keyboard.asked, keyboard.answered
    edge, lit = Edge(), {"state": None, "running": False}

    def on_event(event):
        if event.get("kind") == "target":
            if lit["running"] and not hub.held and event.get("box"):
                edge.target(event["box"], event.get("says") or "")
            return
        lit["state"], lit["running"] = state_of(event, lit["state"], lit["running"])
        edge.set_state(lit["state"])
    hub.on_event = on_event
    window = webview.create_window(TITLE, f"{url}/?token={hub.page_token}", width=PILL[0], height=PILL[1],
                                   frameless=True, on_top=True, resizable=False, easy_drag=False,
                                   background_color="#0E1014", shadow=True, min_size=(200, 40))

    def on_window(body):
        do = body.get("do")
        if do == "size":
            return set_size(float(body["w"]), float(body["h"]), corner=body.get("corner"))
        if do == "edge":
            edge.configure(**{k: body[k] for k in ("edge", "motion", "working", "waiting", "danger", "outline", "pointer")
                              if k in body})
            return True
        if do == "close":
            window.destroy()
            return True
        if do == "policy":
            import subprocess
            from .. import policy
            subprocess.Popen(["notepad.exe", str(policy.path())])
            return True
        return False
    hub.on_window = on_window

    before = user32.GetForegroundWindow()       # the person's window: it keeps the keyboard

    def shown():
        if (hwnd := _hwnd()):
            dress(hwnd)
            if before and user32.GetForegroundWindow() == hwnd:
                user32.SetForegroundWindow(before)
    window.events.shown += shown
    try:
        webview.start(private_mode=False, storage_path=str(config.RUNS_DIR / "panel-webview"))
    finally:
        try:
            if (_read_info() or {}).get("pid") == os.getpid():
                INFO.unlink()
        except OSError:
            pass
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
