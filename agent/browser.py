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

BROWSERS = {
    "chrome": {"exe": "chrome.exe", "port": lambda: config.CDP_PORT,
               "profile": lambda: config.CHROME_PROFILE,
               "places": (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                          r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                          r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")},
    "edge": {"exe": "msedge.exe", "port": lambda: config.EDGE_CDP_PORT,
             "profile": lambda: config.EDGE_PROFILE,
             "places": (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                        r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe")},
}


def port_for(exe):
    """The debugging port cuse's copy of this browser listens on, or None."""
    return next((b["port"]() for b in BROWSERS.values() if b["exe"] == exe), None)


def find(browser="chrome"):
    return next((p for p in map(os.path.expandvars, BROWSERS[browser]["places"])
                 if os.path.exists(p)), None)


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
    if not (profile / "Local State").exists():      # a new profile: seeded, or it costs a failed sign-in
        from .web import hidden
        profile.mkdir(parents=True, exist_ok=True)
        hidden.seed_profile(profile)
    subprocess.Popen([exe, f"--user-data-dir={profile}",
                      f"--remote-debugging-port={port}",
                      "--no-first-run", "--no-default-browser-check", "--start-maximized", url],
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
