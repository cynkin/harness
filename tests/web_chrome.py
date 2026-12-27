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
from pathlib import Path

from agent.web import cdp, hidden

CHROMES = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"))


EXTENSION = Path(__file__).resolve().parents[1] / "extension"


def find():
    return next((p for p in CHROMES if os.path.exists(p)), None)


def on_profile(folder):
    """Every process started with exactly this profile folder, which is made new for each start."""
    import psutil
    return [p for p in psutil.process_iter(["cmdline"])
            if f"--user-data-dir={folder}" in [a.replace('"', "") for a in p.info["cmdline"] or ()]]


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def with_extension(*flags, show=False):
    """(a CDP connection, the extension's bridge Link) for one throwaway headless
    Chrome with extension/ loaded. CDP is used only to install the extension,
    which Chrome no longer takes from the command line; the Link never uses it.

    `show`: a real window instead, for the live bench, whose clicks need one.
    `flags`: more for Chrome's command line.
    """
    from agent.web import bridge
    b = bridge.get()                        # listening before the extension calls
    if b is None:
        raise RuntimeError(f"port {bridge.config.BRIDGE_PORT} is taken by another process")
    # The size a background Page emulates, so the two read the same viewport.
    with headless("--enable-unsafe-extension-debugging", "--window-size=1120,780", *flags,
                  show=show) as connection:
        loaded = connection.call("Extensions.loadUnpacked", path=str(EXTENSION)).get("id", "")
        # Only the Chrome started here: the person's own may be connected too,
        # so the link is the one with this extension's instance.
        mine = _instance(connection, extension=loaded)
        deadline = time.time() + 15
        while (link := next((k for k in b.all("chrome") if k.instance == mine), None)) is None:
            if time.time() > deadline:
                raise RuntimeError("the extension did not connect to the bridge")
            time.sleep(0.1)
        yield connection, link


def _instance(connection, timeout=15, extension=""):
    """The instance id the extension in this Chrome gave itself, read in its service worker.
    `extension`: its id, so another extension's background.js (Chrome 157 ships component
    extensions with one) is never the one read (gaps item 8)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        workers = [t for t in connection.call("Target.getTargets")["targetInfos"]
                   if t["type"] == "service_worker" and "background.js" in t["url"]
                   and (not extension or f"//{extension}/" in t["url"])]
        if workers:
            session = connection.call("Target.attachToTarget", targetId=workers[0]["targetId"],
                                      flatten=True)["sessionId"]
            got = connection.call("Runtime.evaluate", session=session, awaitPromise=True,
                                  returnByValue=True,
                                  expression="chrome.storage.local.get('instance').then(r => r.instance || '')")
            if value := got.get("result", {}).get("value"):
                return value
        time.sleep(0.2)
    raise RuntimeError("the extension never gave itself an instance id")


@contextlib.contextmanager
def headless(*flags, show=False, any_port=False):
    """A CDP connection to a throwaway headless Chrome (`show`: with a window).

    `any_port`: Chrome picks its own port and writes it to DevToolsActivePort,
    as the person's Chrome does when its debugging port is opened from
    chrome://inspect.
    """
    folder = tempfile.mkdtemp(prefix="cuse-chrome-")
    hidden.seed_profile(folder)     # or each test Chrome costs the person one failed Windows sign-in
    port = 0 if any_port else _free_port()
    process = subprocess.Popen(
        [find(), *([] if show else ["--headless=new"]), f"--remote-debugging-port={port}",
         f"--user-data-dir={folder}",
         "--no-first-run", "--no-default-browser-check", "--disable-background-timer-throttling",
         "--disable-renderer-backgrounding", *flags, "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 20
        while True:
            try:
                if any_port:
                    port = int((Path(folder) / "DevToolsActivePort").read_text().split()[0])
                url = cdp.browser_url(port)
                break
            except (OSError, ValueError, IndexError):
                if time.time() > deadline:
                    raise
                time.sleep(0.2)
        connection = cdp.CDP(url)
        connection.folder = folder          # its user-data folder, for DevToolsActivePort
        try:
            yield connection
        finally:
            connection.close()
    finally:
        process.kill()
        process.wait()
        # In an elevated terminal Chrome starts itself again without elevation and the first process ends:
        # killing only that one left a browser behind for every test (52 of them, 23 Dec).
        hidden._stop(on_profile(folder))
        shutil.rmtree(folder, ignore_errors=True)
