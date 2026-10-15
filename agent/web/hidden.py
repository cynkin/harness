"""A browser no one sees, for reading a page: moli's invisible reader, done
with the browsers that are here.

Started headless with a debugging port, a throwaway profile of its own (never
the person's browser, cookies or sign-ins), and no window; read through cuse's
own Page and observe.js, as any page is; stopped when the read is done, every
process with its throwaway profile. Only processes with a cuse-hidden profile
are ever stopped.

Edge's `--dump-dom` stopped printing anything on this machine (9 Oct), which
left the shell's `fetch` and the reader with no rendered page: a page read
over CDP does not depend on it.
"""
import contextlib
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import cdp

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class NotStarted(RuntimeError):
    """The browser would not start headless."""


PREFIX = "cuse-hidden-"
STALE = 15 * 60         # a hidden browser this old is a leftover: no read takes so long


def _ours(folder):
    """Every process started with profile `folder`: the one started here, the
    copy Edge hands itself over to, and their renderers, GPU and utility
    processes. The folder is made new for each start, so nothing else has it."""
    import psutil
    return [p for p in psutil.process_iter(["cmdline"]) if _profile(p) and folder in _profile(p)]


def _profile(p):
    """The cuse-hidden profile a browser process was started with, or "": only
    its --user-data-dir argument, never a mention elsewhere (a shell searching
    for "cuse-hidden" is not a browser), and never this process."""
    import os
    import psutil
    try:
        if p.pid == os.getpid():
            return ""
        return next((part for part in p.info["cmdline"] or ()
                     if part.startswith("--user-data-dir=") and PREFIX in part), "")
    except (psutil.Error, TypeError):
        return ""


def _stop(processes):
    import psutil
    for p in processes:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(processes, timeout=5)


def sweep():
    """Stop hidden browsers left by a run that ended without stopping them, and
    remove their profiles: only cuse's own (a cuse-hidden- profile) and only
    older than STALE, so another run's browser in the middle of a read is left."""
    import psutil
    now, old = time.time(), []
    for p in psutil.process_iter(["cmdline", "create_time"]):
        try:
            if _profile(p) and now - p.info["create_time"] > STALE:
                old.append(p)
        except (psutil.Error, TypeError):
            pass
    _stop(old)
    for folder in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        try:
            if now - folder.stat().st_mtime > STALE:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass
    return len(old)


@contextlib.contextmanager
def browser(program, start_timeout=20):
    """A CDP connection to `program` (Edge or Chrome) started headless.

    Stopped whole when done, every process that has its profile: Edge hands
    itself to a second process and exits, and killing only the one started
    left that copy running, headless and unseen, with its renderers, once for
    every run that tried Edge (live, 15 Oct: the laptop ran out of memory)."""
    sweep()
    folder = tempfile.mkdtemp(prefix=PREFIX)
    process = subprocess.Popen(
        [program, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={folder}",
         "--no-first-run", "--no-default-browser-check", "--disable-gpu", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        deadline = time.time() + start_timeout
        while True:
            try:
                port = int((Path(folder) / "DevToolsActivePort").read_text().split()[0])
                url = cdp.browser_url(port)
                break
            except (OSError, ValueError, IndexError):
                # The one started may exit having handed over to a copy: only
                # the time, or no process with the profile at all, ends the wait.
                if time.time() > deadline or (process.poll() is not None and not _ours(folder)):
                    raise NotStarted(f"{Path(program).name} did not start headless") from None
                time.sleep(0.2)
        connection = cdp.CDP(url)
        try:
            yield connection
        finally:
            connection.close()
    finally:
        process.kill()
        process.wait()
        _stop(_ours(folder))
        shutil.rmtree(folder, ignore_errors=True)


@contextlib.contextmanager
def page(url, program, timeout=30):
    """cuse's Page at `url` once its scripts ran, in a hidden `program`."""
    from .page import Page
    with browser(program) as connection:
        found = Page(connection, url, visible=False, load_timeout=timeout)
        try:
            yield found
        finally:
            found.close()


def read(url, program, timeout=30):
    """(title, text, html) of `url` once its scripts ran, in a hidden `program`."""
    from .. import engine
    with page(url, program, timeout) as found:
        state = found.observe()
        html = found.evaluate("document.documentElement.outerHTML") or ""
        return state.get("title") or "", whole_text(found) or engine.page_text(state), html


def whole_text(found):
    """All of a page's text: what observe() gives the engine is cut to what
    it acts on (2962 of docs.python.org's 81462 characters, live 9 Oct), and a
    reader wants the rest."""
    try:
        return found.evaluate("document.body ? document.body.innerText : ''") or ""
    except Exception:
        return ""
