"""A headless Chrome for tests: no window, no mouse, nothing on the screen.

Imported by the tests that read fixture pages through agent/web. Skipped when
Chrome is not installed. Only the process started here is ever stopped.
"""
import contextlib
import os
import shutil
import socket
import subprocess
import tempfile
import time

from agent.web import cdp

CHROMES = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"))


def find():
    return next((p for p in CHROMES if os.path.exists(p)), None)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def headless():
    """A CDP connection to a throwaway headless Chrome."""
    folder = tempfile.mkdtemp(prefix="cuse-chrome-")
    port = _free_port()
    process = subprocess.Popen(
        [find(), "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={folder}",
         "--no-first-run", "--no-default-browser-check", "--disable-background-timer-throttling",
         "--disable-renderer-backgrounding", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 20
        while True:
            try:
                url = cdp.browser_url(port)
                break
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.2)
        connection = cdp.CDP(url)
        try:
            yield connection
        finally:
            connection.close()
    finally:
        process.kill()
        process.wait()
        shutil.rmtree(folder, ignore_errors=True)
