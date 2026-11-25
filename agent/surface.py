"""What a run works in: a browser tab, or a Windows app over UI Automation.

front()       the window in front of the person when the run starts, as a
              surface the engine can drive
apps_named()  the installed apps the goal names, for the OPEN_APP operation
apps_mentioned()  the ones it only mentions ("into a new Notepad file"): offered
              too, and opened only with the person's yes
open_app()    start one and return its window as a surface

The person's own Chrome or Edge is read over CDP when they have opened its
debugging port at chrome://inspect/#remote-debugging (agent/web/everyday.py),
else through cuse's extension (extension/, agent/web/tab.py) when it is loaded
there: the page's DOM, as over CDP, with real clicks and typing. cuse's own copy of either browser, started with a
debugging port by `python -m agent.browser [--edge]`, is read over CDP. A
browser with neither, and a page no extension may script, is read like any
other app, through UI Automation.
"""
import ctypes
import json
import os
import re
import subprocess
import time
import sys
import urllib.request
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path

from . import config, panel, policy
from .native.window import Window, _pid, process_name
from .web.cdp import CDP
from .web.page import Page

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


def _extension_tab(hwnd, name):
    """The tab in front in browser window `hwnd`, through cuse's extension, or None.

    Every profile with the extension is its own connection; the tab is the
    active one whose title the window's title starts with, as over CDP.
    """
    browser = EXTENSION_BROWSERS.get(name)
    if not browser:
        return None
    from .web import bridge
    from .web.page import PageChanged
    from .web.tab import Tab
    bridge.link(browser, wait=config.BRIDGE_WAIT)
    title = _title(hwnd)
    for link in reversed(bridge.links(browser)):
        try:
            rows = [t for t in link.call("tabs", timeout=3)
                    if t["active"] and t["title"] and title.startswith(t["title"])]
        except Exception:
            continue
        if rows:
            try:
                return Tab(link, max(rows, key=lambda t: len(t["title"])), hwnd)
            except PageChanged:
                return None                 # a page no extension may script
    return None


EXTENSION_BROWSERS = {"chrome.exe": "chrome", "msedge.exe": "edge"}


BROWSER_PROCESSES = ("msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe")


def front_is_browser():
    """Is the window in front a web browser's?"""
    hwnd = user32.GetForegroundWindow()
    return bool(hwnd) and (process_name(_pid(hwnd)) or "").lower() in BROWSER_PROCESSES


def front():
    """The surface in front of the person: (surface, what it is), or (None, why not).

    A browser tab is read, in order of preference, through cuse's extension in
    the person's own browser, over CDP in cuse's own browser, and failing both
    through UI Automation like any other app.
    """
    hwnd = user32.GetForegroundWindow()
    if hwnd and panel.is_panel(hwnd):
        # The person just clicked the cuse panel: the window under it is the one meant.
        hwnd = next((h for h in _top_windows() if _title(h)), None)
    if not hwnd:
        return None, "no window is in front"
    pid = _pid(hwnd)
    name = process_name(pid)
    browser = "Edge" if name == "msedge.exe" else "Chrome"
    if (page := _everyday_tab(hwnd, name)) is not None:
        return page, f"the {browser} tab '{page.title()}' (over CDP, your own browser)"
    if (tab := _extension_tab(hwnd, name)) is not None:
        return tab, f"the {browser} tab '{tab.title()}' (through the cuse extension)"
    from .browser import port_for
    if (port := port_for(name)) and (ws := debugger(port)):
        if (page := _front_tab(CDP(ws), hwnd, name)) is not None:
            return page, f"the {browser} tab '{page.title()}' (over CDP)"
    return Window(pid, anchor=hwnd), f"the app '{_title(hwnd)}' ({name or 'unknown'}, over UI Automation)"


def elevated_window():
    """The topmost titled window that runs as administrator, as a Window, or None."""
    from . import primitives
    for hwnd in _top_windows():
        if _title(hwnd) and not panel.is_panel(hwnd) and primitives._elevated(_pid(hwnd)):
            return Window(_pid(hwnd), anchor=hwnd)
    return None


def _front_tab(cdp, hwnd, name):
    """The tab in front in browser window `hwnd`, over `cdp`, or None.

    "Checkout - Google Chrome", "Checkout and 2 more pages - Personal -
    Microsoft Edge": the tab in front is the one the window's title starts with.
    """
    title = _title(hwnd)
    tabs = [t for t in cdp.call("Target.getTargets")["targetInfos"] if t["type"] == "page"]
    tab = max((t for t in tabs if t["title"] and title.startswith(t["title"])),
              key=lambda t: len(t["title"]), default=tabs[0] if tabs else None)
    if tab is None:
        return None
    page = Page.existing(cdp, tab["targetId"])
    page.browser = "msedge" if name == "msedge.exe" else "chrome"
    return page


def _everyday_tab(hwnd, name):
    """The tab in front, over CDP into the person's own running browser, or None
    when its debugging port is not open (agent/web/everyday.py)."""
    browser = EXTENSION_BROWSERS.get(name)
    if not browser:
        return None
    from .web import everyday
    cdp = everyday.connect(browser)
    if cdp is None:
        return None
    try:
        return _front_tab(cdp, hwnd, name)
    except Exception:
        return None


def local_only(page):
    """The app's name when its windows must never be sent to TypeSafe, else None."""
    app = page.app()
    return app if app in config.LOCAL_ONLY_APPS else None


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


def _said(name):
    """`name` as the goal writes it, whatever the spacing.

    Not part of a longer word ("notepad" is not "notepad++"), and not part of a
    web address: "go to chatgpt.com" is a website, and a live run opened the
    ChatGPT app for it instead of going there in the browser.
    """
    words = name.lower().split()
    # The maker's name is usually left off: "open Edge" is "Microsoft Edge".
    ways = [words, words[1:]] if len(words) > 1 and words[0] in config.APP_MAKERS else [words]
    spelt = "|".join(r"\s+".join(re.escape(part) for part in way) for way in ways if way)
    return r"(?<![\w./@-])(?:" + spelt + r")(?![\w+]|\.[a-z]{2,})"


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
        said = _said(name)
        started = rf"\b(?:launch|start|run)\s+(?:the\s+)?{said}"
        opened = (rf"\bopen\s+(?:the\s+)?{said}(?:\s+(?:app|application))?"
                  rf"\s*(?:$|[,.;]|\band\b|\bthen\b|\bat\b)")
        if re.search(started, lowered) or re.search(opened, lowered):
            named[name] = app_id
    return named


def browsers_named(goal):
    """Browsers the goal says to open or work in, found by their program
    (App Paths) rather than the Start menu: {name: program}. open_app starts a
    browser by its program, so Edge opens even when the Start menu names it
    otherwise, instead of the run hunting for an icon on the desktop."""
    found = {}
    for word in BROWSER_EXE:
        if re.search(rf"\b(?:open|launch|start|in|on|using|with)\s+(?:microsoft\s+|google\s+|mozilla\s+)?"
                     rf"{word}\b(?!\.)", goal, re.I) and (program := browser_exe(word)):
            found[word.title()] = program
    return found


# Words around an app's name that say the goal goes on in it without saying to
# open it: "into a new notepad file", "in Paint", "a Word document".
_INTO = r"\b(?:in|into|to|with|using|on)\s+(?:(?:a|an|the|my)\s+)?(?:(?:new|blank|empty)\s+)?"
_THING = r"\s+(?:file|document|doc|window|note|notes|app|application|sheet|spreadsheet)\b"
# ...and the words that make it part of the page instead: "in the notes field".
_PART = r"(?!\s+(?:field|box|section|column|area|input|menu|button|tab|page|list|panel)\b)"


def apps_mentioned(goal, installed=None):
    """The installed apps the goal mentions as where the work goes on, without
    saying to open them: {name: AppID}. Not the ones apps_named() finds.

    "Paste it into a new Notepad file" means Notepad, but so might "the Notes
    field in Settings" mean nothing of the kind: these are offered to OPEN_APP
    and opened only with the person's yes (engine_graph.open_app).
    """
    installed = start_menu() if installed is None else installed
    lowered = " ".join(goal.lower().split())
    named = apps_named(goal, installed)
    found = {}
    for name, app_id in installed.items():
        words = _words(name)
        if name in named or not words or len("".join(words)) < 3:
            continue
        said = _said(name)
        if re.search(_INTO + said + _PART, lowered) or re.search(said + _THING, lowered):
            found[name] = app_id
    return found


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


# A browser started on its own opens its home page: Edge's is a feed of news and
# adverts, and a live run clicked one. Started at an address — the one the goal
# names, or a blank page — there is nothing there but the task.
BROWSER_EXE = {"edge": "msedge.exe", "chrome": "chrome.exe", "firefox": "firefox.exe",
               "brave": "brave.exe", "opera": "opera.exe", "vivaldi": "vivaldi.exe"}
BLANK = "about:blank"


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


def open_app(app_id, timeout=20, name="", url=None, cdp=False):
    """Start the app, and return the window it opens as a surface, or None.

    A browser is started at `url`, or at a blank page, rather than at whatever
    its home page shows. `cdp`: the person said yes to starting a Chromium-based
    app with its debugging port (chromium_exe); it is then read as a page.
    """
    if url and (tab := _everyday_open(name, url) or _extension_open(name, url)) is not None:
        return tab
    if url and (tab := _start_then_open(name, url)) is not None:
        return tab
    if cdp and (exe := chromium_exe(name)) and not running(exe):
        if (page := open_over_cdp(exe, timeout)) is not None:
            return page
    before = set(_top_windows())
    front_before = user32.GetForegroundWindow()
    program = browser_exe(name) if name else None
    if app_id.startswith(PATH):
        os.startfile(app_id[len(PATH):])    # its default app, as a double-click would
    elif program:
        subprocess.Popen([program, url or BLANK])
    else:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
    window = _new_window(before, front_before, timeout, expect=_expected(app_id, program))
    # A new app comes up in front; in the background the person's window is put
    # back, and the app is worked where it is (docs/designs/background-input.md).
    # A browser stays in front: the owner watches what it opens (28 Sept).
    if isinstance(window, Window) and window.background and not program and front_before:
        window._owed, window._owed_at = front_before, time.time()
        window.give_front_back()
    return window


# Apps built on Chromium (Electron: Slack, VS Code, Discord, Obsidian, Notion)
# draw their window as a web page. Started with a debugging port they are read
# like a browser tab, the DOM and not UI Automation (agent-desktop's
# `launch --cdp`). Only when the app is not running already: its port can only
# be opened at start, and cuse never closes the person's app to add one. Only
# with the person's yes: while the app is open, any program on this PC could
# reach its port too (engine_graph.open_app asks).
CDP_REASON = ("LAUNCH WITH DEBUGGING: cuse would start it with a debugging port, to read its "
              "window like a web page; while it is open, other programs on this PC can reach "
              "that port too")


@lru_cache(maxsize=64)
def chromium_exe(name):
    """The program of Start-menu app `name` when it is built on Chromium (it
    ships Chromium's resource packs), and not a browser; else None."""
    if browser_exe(name) or not name:
        return None
    script = ("$s = New-Object -ComObject WScript.Shell; "
              "Get-ChildItem @(\"$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs\", "
              "\"$env:ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\") -Recurse "
              f"-Filter '{name.replace(chr(39), '')}.lnk' -ErrorAction SilentlyContinue | "
              "ForEach-Object { $s.CreateShortcut($_.FullName).TargetPath } | Select-Object -First 1")
    try:
        target = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                                text=True, timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    path = Path(target) if target else None
    if not path or path.suffix.lower() != ".exe" or not path.is_file():
        return None
    return str(path) if (path.parent / "chrome_100_percent.pak").is_file() else None


def running(exe):
    """Is a process of program `exe` running?"""
    name = Path(exe).name.lower()
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return True                 # unknown: treated as running, so nothing is restarted
    return name in out.lower()


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def open_over_cdp(exe, timeout=20):
    """Start `exe` with a debugging port on 127.0.0.1 and return its window's page
    as a surface; None when it will not answer on it, or answers from another
    process (the port is checked to be the app's own, as everyday.py does)."""
    from .web import everyday
    port = _free_port()
    subprocess.Popen([exe, f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1"])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.5)
        if not (ws := debugger(port)):
            continue
        if Path(exe).name.lower() not in {n.lower() for n in everyday._listeners(port)}:
            return None
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
                targets = json.loads(r.read())
        except (OSError, ValueError):
            continue
        pages = [t for t in targets if t.get("type") == "page"
                 and not t.get("url", "").startswith("devtools://")]
        if not pages:
            continue
        page = Page.existing(CDP(ws), pages[0]["id"])
        page.browser = Path(exe).stem.lower()
        return page
    return None


def _expected(app_id, program=None):
    """What the window an open should bring looks like: {"exe": its process's
    file name} and/or {"aumid": the app's id}, as far as it can be known before
    it opens (cua finds an app's windows by its process, not by which is newest)."""
    if program:
        return {"exe": Path(program).name.lower()}
    if app_id.startswith(PATH):
        path = Path(app_id[len(PATH):])
        if path.is_dir():
            return {"exe": "explorer.exe"}
        exe = _default_app(path.suffix)
        return {"exe": Path(exe).name.lower()} if exe else {}
    if app_id.lower().endswith(".exe"):
        return {"exe": Path(app_id).name.lower()}
    return {"aumid": app_id.lower()}        # a Store app's id, and some desktop apps'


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


# A file or folder the goal names by its full path, opened with the app Windows
# gives it (cua's Computer.open): "open E:\notes\plan.md", "show me
# C:\Users\me\Downloads". Only what exists, and never a program or script:
# a path the goal names is opened, not run.
PATH = "path:"
PATH_IN_GOAL = re.compile(r"[A-Za-z]:\\[^\s\"'<>|?*]*")
OPENING = re.compile(r"\b(open|show|view|play|edit|look at|display)\b", re.I)
NEVER_OPENED = {".exe", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
                ".msi", ".msc", ".scr", ".com", ".lnk", ".reg", ".hta", ".cpl", ".jar", ".py"}


def paths_named(goal):
    """{name: "path:<full path>"} for existing files and folders a goal asks to
    open by their full path: offered beside apps (OPEN_APP), opened by open_app."""
    if not OPENING.search(goal):
        return {}
    quoted = [q for m in re.finditer(r"'([^']+)'|\"([^\"]+)\"", goal) for q in m.groups() if q]
    found = {}
    for raw in quoted + PATH_IN_GOAL.findall(goal):
        path = Path(raw.rstrip(".,;:!)"))
        if not path.is_absolute() or path.suffix.lower() in NEVER_OPENED:
            continue
        if path.exists():
            found[path.name or str(path)] = PATH + str(path)
    return found


def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)


# How long a new window that is not the expected app's is passed over (apps.other_window_grace),
# waiting for the app's own: a Store app's frame is ApplicationFrameHost's, not its own.
def _new_window(before, front_before, timeout, expect=None):
    """The window a start just opened, as a surface, or None.

    New windows are taken top of the z-order first, the expected app's
    (`expect`, from _expected) before any other: a notification or another
    app's window that happens to open meanwhile is not the app.
    """
    expect = expect or {}
    start = time.monotonic()
    deadline = start + timeout
    first_other = None
    while time.monotonic() < deadline:
        time.sleep(0.4)
        new = [h for h in _top_windows()        # EnumWindows lists the top window first
               if h not in before and _title(h) and _pid(h) != os.getpid()]
        found = next((h for h in new if _is_expected(h, expect)), None)
        if found is None and new:
            first_other = first_other or time.monotonic()
            if not expect or time.monotonic() - first_other >= _limit("apps.other_window_grace"):
                found = new[0]
        if found:
            time.sleep(0.8)                 # let its controls fill in
            return Window(_pid(found), anchor=found)
        # An app that was already open may answer with a new tab in its window.
        now = user32.GetForegroundWindow()
        # A Store app's frame is not its own process: taken after the grace.
        if now and now != front_before and time.monotonic() > start + 3 \
                and (not expect or _is_expected(now, expect)
                     or time.monotonic() > start + 3 + _limit("apps.other_window_grace")):
            return Window(_pid(now), anchor=now)
    return None


def _browser_named(name):
    exe = next((exe for word, exe in BROWSER_EXE.items() if word in name.lower()), None)
    return exe, EXTENSION_BROWSERS.get(exe)


def _everyday_open(name, url):
    """`url` in a new tab of the person's own browser `name` over CDP, when its
    debugging port is open; None otherwise."""
    exe, browser = _browser_named(name)
    if not browser:
        return None
    from .web import everyday
    cdp = everyday.connect(browser)
    if cdp is None:
        return None
    try:
        page = Page(cdp, url)
    except Exception as e:
        # Then Edge is started with the address instead, and worked as a window
        # through UI Automation: say why (live, 28 Sept, gemini.com, silently).
        print(f"  .. could not open {url} as a tab of your {name} ({type(e).__name__}: {str(e)[:100]}); "
              f"opening it as a window instead")
        return None
    page.browser = "msedge" if exe == "msedge.exe" else "chrome"
    # A tab opened over CDP is not brought forward on screen: the terminal the
    # run was started from stayed in front of it (the owner, 28 Sept).
    try:
        page.show()
    except Exception:
        pass
    raise_window_of(exe)
    return page


def _start_then_open(name, url, wait=12):
    """The person's browser `name` not running: started, and once its debugging
    port is up (the person ticked it once, and it stays), `url` opened in it as
    a tab read over CDP. Live, 29 Sept: Edge closed, gmail.com was started as a
    window read through UI Automation, and the page's list was never read.
    None when it is running already, is not a browser, or no port comes up."""
    exe, browser = _browser_named(name)
    if not browser or running(exe):
        return None
    from .web import everyday
    program = browser_exe(name)
    if not program:
        return None
    subprocess.Popen([program])
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if everyday.endpoint(browser) is not None:
            return _everyday_open(name, url)
        time.sleep(0.5)
    return None


def raise_window_of(exe):
    """Bring the front-most window of program `exe` in front of the others."""
    from . import primitives
    hwnd = next((h for h in _top_windows() if _title(h) and (process_name(_pid(h)) or "").lower() == exe), None)
    if hwnd:
        primitives.bring_back(hwnd)


def _extension_open(name, url):
    """`url` in a new tab of the person's own browser `name`, when cuse's
    extension is connected there; None otherwise."""
    _, browser = _browser_named(name)
    if not browser:
        return None
    from .web import bridge
    from .web.page import PageChanged
    from .web.tab import Tab
    link = bridge.link(browser, wait=config.BRIDGE_WAIT)
    if link is None:
        return None
    try:
        return Tab.open(link, url)
    except PageChanged:
        return None


# Programs whose windows are not the person's work: the shell, and the
# terminals and the Claude app a run is started from.
NOT_WORK = {"explorer.exe", "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
            "conhost.exe", "claude.exe", "textinputhost.exe", "shellexperiencehost.exe",
            "searchhost.exe", "startmenuexperiencehost.exe", "applicationframehost.exe"}


def open_apps():
    """The apps with a window open now, by program, in front-to-back order:
    {"Notepad": pid, ...}. Names only: the windows' titles can be private."""
    found = {}
    for hwnd in _top_windows():
        if not _title(hwnd):
            continue
        pid = _pid(hwnd)
        exe = (process_name(pid) or "").lower()
        if exe and exe not in NOT_WORK:
            name = re.sub(r"\d+$", "", Path(exe).stem.split(".")[0]).replace("msedge", "Edge")
            found.setdefault(name.title(), (pid, hwnd))
    return found


def window_of(app):
    """A window already open of the app named `app` ("Notepad", "notepad
    file"), as a surface, or None."""
    words = set(_words(app))
    for name, (pid, hwnd) in open_apps().items():
        if set(_words(name)) & words:
            return Window(pid, anchor=hwnd)
    return None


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
