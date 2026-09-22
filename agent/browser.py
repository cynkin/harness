"""cuse's own Chrome, the one the engine reads over CDP.

    python -m agent.browser [url]

Chrome refuses a debugging port on the person's everyday profile, so browser
tasks run in a Chrome with a profile of its own (config.CHROME_PROFILE). Sign in
there once; its logins are kept between runs. Any other Chrome window is read
like any other app, through UI Automation.
"""
import os
import subprocess
import sys
import time

from . import config, surface

PLACES = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
          os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"))


def find():
    return next((p for p in PLACES if os.path.exists(p)), None)


def start(url="about:blank", timeout=20):
    """Start cuse's Chrome, or use it when it is already running. Returns its CDP address."""
    if ws := surface.debugger():
        return ws
    chrome = find()
    if chrome is None:
        raise SystemExit("Chrome is not installed where cuse looks for it.")
    subprocess.Popen([chrome, f"--user-data-dir={config.CHROME_PROFILE}",
                      f"--remote-debugging-port={config.CDP_PORT}",
                      "--no-first-run", "--no-default-browser-check", "--start-maximized", url],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ws := surface.debugger():
            return ws
        time.sleep(0.5)
    raise SystemExit(f"Chrome did not open its debugging port ({config.CDP_PORT}).")


if __name__ == "__main__":
    start(sys.argv[1] if len(sys.argv) > 1 else "about:blank")
    print(f"cuse's Chrome is listening on port {config.CDP_PORT} "
          f"(profile: {config.CHROME_PROFILE})")
