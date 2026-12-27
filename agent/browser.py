"""cuse's own browser, the one the engine reads over CDP.

    python -m agent.browser [url]           cuse's Chrome
    python -m agent.browser --edge [url]    cuse's Edge

Chrome and Edge refuse a debugging port on the person's everyday profile, so
browser tasks run in one with a profile of its own (config.CHROME_PROFILE,
config.EDGE_PROFILE), each on its own port. Sign in there once; its logins are
kept between runs. Any other browser window is read like any other app, through
UI Automation.
"""
import os
from pathlib import Path
import subprocess
import sys
import time

from . import config

BROWSERS = {                   # in the order cuse takes them
    "chrome": {"exe": "chrome.exe", "name": "Google Chrome", "port": lambda: config.CDP_PORT,
               "profile": lambda: config.CHROME_PROFILE,
               "places": (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                          r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                          r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")},
    "edge": {"exe": "msedge.exe", "name": "Microsoft Edge", "port": lambda: config.EDGE_CDP_PORT,
             "profile": lambda: config.EDGE_PROFILE,
             "places": (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                        r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe")},
}


def port_for(exe):
    """The debugging port cuse's copy of this browser listens on, or None."""
    return next((b["port"]() for b in BROWSERS.values() if b["exe"] == exe), None)


def find(browser="chrome"):
    """The program of `browser`: where it is usually installed, else where Windows says it is, or None."""
    if usual := next((p for p in map(os.path.expandvars, BROWSERS[browser]["places"]) if os.path.exists(p)), None):
        return usual
    try:
        from . import surface  # Windows-only modules: without them there is nobody to ask
    except ImportError:
        return None
    return surface.browser_exe(browser)


def apart(program, features=()):
    """The switches that keep a browser of cuse's own signed out. A new Edge profile signs itself in with the
    Windows account and syncs it, passwords included, hidden or not (live, 25 Dec 2026); Chrome does not.
    `features`: more to turn off, since a browser reads only its last --disable-features."""
    edge = os.path.basename(str(program).replace("\\", "/")).lower() == BROWSERS["edge"]["exe"]
    off = [*features, *(("msImplicitSignin", "msEdgeImplicitSignin", "msForceBrowserSignIn") if edge else ())]
    return (["--disable-sync"] if edge else []) + (["--disable-features=" + ",".join(off)] if off else [])


def pick(wanted=None):
    """The browser cuse uses on this PC (designs/browser-setup.md 1): `wanted` ([browser] program) when it
    is installed, else Chrome, else Edge; None when there is neither."""
    names = ([wanted] if wanted in BROWSERS else []) + list(BROWSERS)
    return next((n for n in names if find(n)), None)


def is_set_up(browser):
    """cuse's own copy of `browser` has a profile, made after the person's yes."""
    return (Path(BROWSERS[browser]["profile"]()) / "Local State").exists()


def start(url="about:blank", browser="chrome", timeout=20):
    """Start cuse's copy of `browser`, or use it when it is already running.
    Returns its CDP address."""
    from . import surface      # here, not at the top: it needs Windows-only modules
    port = BROWSERS[browser]["port"]()
    if ws := surface.debugger(port):
        return ws
    exe = find(browser)
    if exe is None:
        raise SystemExit(f"{browser.title()} is not installed where cuse looks for it.")
    profile = Path(BROWSERS[browser]["profile"]())
    if not is_set_up(browser):                      # a new profile: seeded, or it costs a failed sign-in
        from .web import hidden
        profile.mkdir(parents=True, exist_ok=True)
        hidden.seed_profile(profile)
    subprocess.Popen([exe, f"--user-data-dir={profile}",
                      f"--remote-debugging-port={port}",
                      "--no-first-run", "--no-default-browser-check", "--start-maximized", *apart(exe), url],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ws := surface.debugger(port):
            return ws
        time.sleep(0.5)
    raise SystemExit(f"{browser.title()} did not open its debugging port ({port}).")


if __name__ == "__main__":
    args = sys.argv[1:]
    browser = "edge" if "--edge" in args else "chrome"
    args = [a for a in args if a != "--edge"]
    start(args[0] if args else "about:blank", browser)
    print(f"cuse's {browser.title()} is listening on port {BROWSERS[browser]['port']()} "
          f"(profile: {BROWSERS[browser]['profile']()})")
