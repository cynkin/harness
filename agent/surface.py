"""What the app tools ask Windows about apps: the Start menu's list, a browser's program, the
program a file opens with, the windows open now, whether a window is the one an open should
bring, and whether opening an app needs the person's yes. Also the address of a browser that
listens on a debugging port (agent/browser.py).
"""
import ctypes
import json
import re
import subprocess
import sys
import urllib.request
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path

from . import config, panel, policy
from .native.window import _pid, process_name

if sys.platform == "win32":
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
else:                           # off Windows nothing here is called; the module only imports
    user32 = None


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


def on_risky_list(name):
    """Is app `name` on policy.toml's ask_before_opening list?"""
    lowered = " ".join(name.lower().split())
    return any(re.search(r"(?<![\w])" + re.escape(risky) + r"(?![\w])", lowered)
               for risky in config.ASK_BEFORE_OPENING)


def ask_before_opening(name):
    """Why opening app `name` needs the person's yes, or None to open it unasked:
    [approval] risky_apps for an app on the list, apps for any other."""
    risky = on_risky_list(name)
    if policy.launch(risky) == "allow":
        return None
    return (f"LAUNCH: {name} is on the list of apps opened only with your yes" if risky
            else f"LAUNCH: [approval] apps asks before opening any app")


def launch_blocked(name):
    """Is opening app `name` set to "block" in [approval]?"""
    return policy.launch(on_risky_list(name)) == "block"


BROWSER_EXE = {"edge": "msedge.exe", "chrome": "chrome.exe", "firefox": "firefox.exe",
               "brave": "brave.exe", "opera": "opera.exe", "vivaldi": "vivaldi.exe"}


def browser_exe(name):
    """The browser `name`'s program, from Windows' own App Paths, or None."""
    exe = next((exe for word, exe in BROWSER_EXE.items() if word in name.lower()), None)
    if not exe:
        return None
    try:
        import winreg
    except ImportError:         # not Windows: there are no App Paths
        return None
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion"
                                      rf"\App Paths\{exe}") as key:
                path = winreg.QueryValueEx(key, "")[0]
                if path and Path(path).exists():
                    return path
        except OSError:
            continue
    return None


def _default_app(suffix):
    """The program Windows opens files ending in `suffix` with, or None."""
    size = wintypes.DWORD(260)
    buf = ctypes.create_unicode_buffer(size.value)
    # ASSOCF_NONE, ASSOCSTR_EXECUTABLE
    if ctypes.windll.shlwapi.AssocQueryStringW(0, 2, suffix, "open", buf, ctypes.byref(size)) != 0:
        return None
    return buf.value or None


def _app_id_of(pid):
    """The app id (AUMID) of a packaged app's process, or ""."""
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetApplicationUserModelId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.UINT),
                                                   wintypes.LPWSTR]
    handle = kernel32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.UINT(256)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.GetApplicationUserModelId(handle, ctypes.byref(size), buf) != 0:
            return ""
        return buf.value
    finally:
        kernel32.CloseHandle(handle)


def _is_expected(hwnd, expect):
    pid = _pid(hwnd)
    if expect.get("exe") and (process_name(pid) or "").lower() == expect["exe"]:
        return True
    return bool(expect.get("aumid")) and _app_id_of(pid).lower() == expect["aumid"]


def _top_windows():
    found = []
    each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def collect(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4) \
                and not panel.is_panel(hwnd):                               # GW_OWNER: none
            found.append(hwnd)
        return True
    user32.EnumWindows(each(collect), 0)
    return found
