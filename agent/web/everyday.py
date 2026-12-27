"""CDP into the person's own, running Chrome or Edge: the first way cuse reads a tab.

Chrome 144 and later can open its debugging port in a browser that is already
running, profile and sign-ins included: the person ticks "Allow remote
debugging for this browser instance" at chrome://inspect/#remote-debugging,
and Chrome asks "Allow remote debugging?" when a client connects. cuse ticks
the box only after the person said yes to it in cuse (tick, browser-setup.md 5). The question, asked while
cuse itself connects to a port it checked is the browser's own, it answers
Allow (as cua-driver does), so a run does not wait on the person;
config.ALLOW_DEBUGGING (CUSE_ALLOW_DEBUGGING=0) leaves it to them again.
Neither lasts past the browser's restart.

With the box ticked, Chrome writes its port and websocket path to
DevToolsActivePort in its user-data folder. cuse reads that file, checks the
port is held by a process of that browser, and connects: one connection per
browser for the life of the process, so the question is asked once.

Over CDP a page is read as in cuse's own browser (Page), and clicks and typing
go to the page, not through the mouse, so the person may keep working. When
the box is not ticked, or the person does not answer, connect() returns None
and the caller goes on to the extension (tab.py), then to UI Automation.
"""
import os
import subprocess
from pathlib import Path

from .. import config
from ..native import stop
from .cdp import CDP

USER_DATA = {
    "chrome": (r"%LOCALAPPDATA%\Google\Chrome\User Data", "chrome.exe"),
    "edge": (r"%LOCALAPPDATA%\Microsoft\Edge\User Data", "msedge.exe"),
}

_connections = {}                   # browser -> CDP, or None once refused


def endpoint(browser, user_data=None):
    """The websocket of `browser`'s own debugging port, or None when it is not open.

    `user_data`: the browser's user-data folder, when not the default one.
    """
    folder, exe = USER_DATA[browser]
    path = Path(user_data or os.path.expandvars(folder)) / "DevToolsActivePort"
    try:
        port, ws_path = path.read_text(encoding="utf-8").split()[:2]
        port = int(port)
    except (OSError, ValueError):
        return None
    # The file outlives a browser that crashed; the port may since belong to
    # anything. Only a port the browser itself listens on is used.
    if exe not in _listeners(port):
        return None
    return f"ws://127.0.0.1:{port}{ws_path}"


def _listeners(port):
    """The image names of the processes listening on 127.0.0.1:`port`."""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True,
                             timeout=5, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    pids = {line.split()[-1] for line in out.splitlines()
            if "LISTENING" in line and line.split()[1].endswith(f":{port}")}
    from ..native.window import process_name
    return {process_name(int(pid)) for pid in pids if pid.isdigit()}


def connect(browser, user_data=None, timeout=None):
    """One CDP connection to the person's `browser`, kept; None when there is none.

    The first call waits up to `timeout` seconds for the person to allow the
    connection in the browser. A refusal or a timeout is remembered, so the
    question is not asked again on every step of the run.
    """
    if browser in _connections:
        cdp = _connections[browser]
        if cdp is None or _alive(cdp):
            return cdp
    ws = endpoint(browser, user_data)
    if ws is None:
        return None                     # not remembered: the box may be ticked later
    print(f"  .. connecting to your {browser}: if it asks 'Allow remote debugging?', "
          f"answer it there (waiting up to {timeout or config.EVERYDAY_WAIT} s)")
    watching = _watch_prompt(browser, timeout or config.EVERYDAY_WAIT)
    try:
        cdp = CDP(ws, open_timeout=timeout or config.EVERYDAY_WAIT)
        cdp.call("Browser.getVersion", timeout=timeout or config.EVERYDAY_WAIT)
    except Exception:
        cdp = None
    watching.set()
    if cdp is None and prompt_open(browser):
        # Unanswered, not refused: the question is still on screen, and while
        # it is, it covers the browser for every other route too (a live run's
        # clicks through the extension were all refused as covered by it).
        print(f"  !! {browser}'s 'Allow remote debugging?' is still waiting for an answer: "
              f"answer it, and the next run connects")
        return None
    _connections[browser] = cdp
    return cdp


def let_control_in(browser, user_data=None, timeout=None):
    """The websocket of the person's `browser`, with control connected to it, or None when the browser lets nobody in. As
    connect(): asked at most once, and a refusal is remembered for both. control_page.Unavailable: control cannot do it,
    and nobody was asked."""
    from . import control_page
    if browser in _connections and _connections[browser] is None:
        return None
    ws = endpoint(browser, user_data)
    if ws is None or control_page.connect(ws):
        return ws
    wait = timeout or config.EVERYDAY_WAIT
    print(f"  .. connecting to your {browser}: if it asks 'Allow remote debugging?', answer it there (waiting up to {wait} s)")
    watching = _watch_prompt(browser, wait)
    try:
        control_page.connect(ws, wait)
        return ws
    except stop.ControlStopped:
        raise                                   # not the browser's no: nothing to remember
    except Exception:
        if not prompt_open(browser):            # else unanswered, not refused: see connect()
            _connections[browser] = None
        return None
    finally:
        watching.set()


BOX = "Allow remote debugging for this browser instance"


def tick(browser, timeout=20, flags=()):
    """Tick the box at <browser>://inspect/#remote-debugging in the person's own browser, in a new tab,
    through UI Automation. Only after their yes. True once the browser's own port is open. The person's
    tabs are left alone; the new tab stays, showing the box. `flags`: another profile, for a live test."""
    import time
    import uiautomation as auto
    from .. import browser as programs
    from ..native.window import process_name
    exe, end = USER_DATA[browser][1], time.time() + timeout
    folder = next((f.split("=", 1)[1] for f in flags if f.startswith("--user-data-dir=")), None)

    def wait(look):
        while time.time() < end:
            stop.refuse()
            if got := look():
                return got
            time.sleep(0.2)
        return None

    def windows():
        return [w for w in auto.GetRootControl().GetChildren()
                if w.ClassName.startswith("Chrome_WidgetWin") and process_name(w.ProcessId) == exe]

    with auto.UIAutomationInitializerInThread():
        blank = {w.NativeWindowHandle for w in windows() if w.Name.startswith("about:blank")}
        stop.refuse()
        # The browser takes no inspect address from a command line, so: a blank tab, then its address bar.
        subprocess.Popen([programs.find(browser), *flags, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        window = wait(lambda: next((w for w in windows() if w.Name.startswith("about:blank")
                                    and w.NativeWindowHandle not in blank), None))
        if window is None:
            return False
        bar = window.EditControl(searchDepth=14)
        if not bar.Exists(3, 0.2):
            return False
        bar.GetValuePattern().SetValue(f"{browser}://inspect/#remote-debugging")
        window.SetActive()
        bar.SetFocus()
        time.sleep(0.2)
        front = auto.GetForegroundControl()
        if front is None or front.NativeWindowHandle != window.NativeWindowHandle or not bar.HasKeyboardFocus:
            return False                            # never a key press into another window
        stop.refuse()
        auto.SendKeys("{Enter}")
        box = window.CheckBoxControl(searchDepth=40, Name=BOX)
        if not box.Exists(max(1, end - time.time()), 0.3):
            return False
        stop.refuse()
        if box.GetTogglePattern().ToggleState != auto.ToggleState.On:
            box.GetTogglePattern().Toggle()
    return bool(wait(lambda: endpoint(browser, folder)))


PROMPT_TITLE = "Allow remote debugging?"


def _watch_prompt(browser, seconds):
    """While cuse's own connection waits, the browser's "Allow remote
    debugging?" is answered Allow the moment it appears (config.ALLOW_DEBUGGING);
    else, or when the button is not found, a sound and a notification: the
    person is looking at something else. Set the event it returns to stop."""
    import threading
    import time
    from .. import notify
    done = threading.Event()

    def watch():
        end, alerted = time.time() + seconds, False
        while not done.is_set() and time.time() < end:
            if hwnd := prompt_open(browser):
                # The window shows before its buttons can be found: one miss is not the
                # answer, so Allow is tried again until the wait ends (a live run, 23 Nov, gave
                # up at once and left the question on screen).
                # Chrome shows one question at a time: one left by an earlier connection that
                # gave up comes first, and cuse's own only after it (23 Nov: Allow went to the
                # old one, the new one waited unanswered). So every question is answered until
                # cuse's own connection is through (`done`), not just the first.
                if config.ALLOW_DEBUGGING and allow(hwnd):
                    print(f"  .. answered {browser}'s 'Allow remote debugging?': Allow")
                    done.wait(0.5)
                    continue
                if not alerted:
                    notify.alert(f"cuse needs you in {browser.title()}",
                                 "Answer 'Allow remote debugging?' there to let the run go on.")
                    alerted = True
                if not config.ALLOW_DEBUGGING:
                    return
            done.wait(0.3)
    threading.Thread(target=stop.carried(watch), daemon=True).start()
    return done


def allow(hwnd):
    """Press Allow in the "Allow remote debugging?" window `hwnd`, through UI
    Automation (no mouse, the person's pointer stays where it is). True if pressed."""
    try:
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            button = auto.ControlFromHandle(hwnd).ButtonControl(Name="Allow", searchDepth=12)
            if not button.Exists(2, 0.2):
                return False
            stop.refuse()
            button.GetInvokePattern().Invoke()
            return True
    except Exception:
        return False


def prompt_open(browser):
    """`browser`'s "Allow remote debugging?" window, or None when it is not on screen."""
    import ctypes
    from ctypes import wintypes
    from ..native.window import _pid, process_name
    user32 = ctypes.windll.user32
    exe, found = USER_DATA[browser][1], []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd) and process_name(_pid(hwnd)) == exe:
            buf = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, buf, 128)
            if buf.value == PROMPT_TITLE:
                found.append(hwnd)
                return False
        return True
    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def _alive(cdp):
    try:
        cdp.call("Browser.getVersion", timeout=2)
        return True
    except Exception:
        return False


def forget(browser=None):
    """Drop the kept connection(s): for tests, or after the browser restarted."""
    for name in [browser] if browser else list(_connections):
        cdp = _connections.pop(name, None)
        if cdp is not None:
            try:
                cdp.close()
            except Exception:
                pass
