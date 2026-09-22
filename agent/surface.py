"""What a run works in: a Chrome tab over CDP, or a Windows app over UI Automation.

front()       the window in front of the person when the run starts, as a
              surface the engine can drive
apps_named()  the installed apps the goal names, for the OPEN_APP operation
open_app()    start one and return its window as a surface

Chrome is read over CDP when it was started with a debugging port
(config.CDP_PORT): `python -m agent.browser` starts cuse's own Chrome that way.
Chrome refuses a debugging port on the person's everyday profile, so their
usual Chrome is read like any other app, through UI Automation.
"""
import ctypes
import json
import re
import subprocess
import time
import urllib.request
from ctypes import wintypes
from functools import lru_cache

from . import config
from .native.window import Window, _pid
from .web.cdp import CDP
from .web.page import Page

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.GetForegroundWindow.restype = wintypes.HWND


def process_name(pid):
    """The executable's file name for process `pid`, lower case, or ""."""
    handle = kernel32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _title(hwnd):
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def debugger(port=None):
    """The browser's CDP address when Chrome listens on `port`, else None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port or config.CDP_PORT}/json/version",
                                    timeout=1) as r:
            return json.loads(r.read())["webSocketDebuggerUrl"]
    except (OSError, ValueError, KeyError):
        return None


def front():
    """The surface in front of the person: (surface, what it is), or (None, why not)."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None, "no window is in front"
    pid = _pid(hwnd)
    name = process_name(pid)
    if name == "chrome.exe" and (ws := debugger()):
        cdp = CDP(ws)
        title = _title(hwnd).rsplit(" - ", 1)[0]
        tabs = [t for t in cdp.call("Target.getTargets")["targetInfos"] if t["type"] == "page"]
        tab = next((t for t in tabs if t["title"] == title), tabs[0] if tabs else None)
        if tab is not None:
            return Page.existing(cdp, tab["targetId"]), f"the Chrome tab '{tab['title']}' (over CDP)"
    return Window(pid), f"the app '{_title(hwnd)}' ({name or 'unknown'}, over UI Automation)"


@lru_cache(maxsize=1)
def start_menu():
    """Every app in the Start menu: {name: AppID}. Read once; about a second."""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-StartApps | ConvertTo-Json -Compress"],
                         capture_output=True, text=True, timeout=30).stdout
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        return {}
    rows = [rows] if isinstance(rows, dict) else rows
    return {r["Name"]: r["AppID"] for r in rows if r.get("Name") and r.get("AppID")}


def _words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def apps_named(goal, installed=None):
    """The installed apps the goal says to open: {name: AppID}.

    Named as something to start: "launch notepad", "start Paint", "open notepad
    and type ...". Not "open Settings from the File menu", where Settings is a
    menu item and Windows' Settings app only shares its name. Only these are
    offered to OPEN_APP, so the agent never opens an app the person did not ask
    for (the launch gate, loop.needs_approval, for the same reason).
    """
    installed = start_menu() if installed is None else installed
    lowered = " ".join(goal.lower().split())
    named = {}
    for name, app_id in installed.items():
        words = _words(name)
        if not words or len("".join(words)) < 3:
            continue
        # The name as written, any spacing: "notepad" is not "notepad++".
        said = r"\s+".join(re.escape(part) for part in name.lower().split()) + r"(?![\w+])"
        started = rf"\b(?:launch|start|run)\s+(?:the\s+)?{said}"
        opened = (rf"\bopen\s+(?:the\s+)?{said}(?:\s+(?:app|application))?"
                  rf"\s*(?:$|[,.;]|\band\b|\bthen\b)")
        if re.search(started, lowered) or re.search(opened, lowered):
            named[name] = app_id
    return named


def open_app(app_id, timeout=20):
    """Start the app, and return the window it opens as a surface, or None."""
    before = set(_top_windows())
    front_before = user32.GetForegroundWindow()
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.4)
        new = [h for h in _top_windows() if h not in before and _title(h)]
        if new:
            time.sleep(0.8)                 # let its controls fill in
            return Window(_pid(new[0]))
        # An app that was already open may answer with a new tab in its window.
        now = user32.GetForegroundWindow()
        if now and now != front_before and time.monotonic() > deadline - timeout + 3:
            return Window(_pid(now))
    return None


def _top_windows():
    found = []
    each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def collect(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):   # GW_OWNER: none
            found.append(hwnd)
        return True
    user32.EnumWindows(each(collect), 0)
    return found
