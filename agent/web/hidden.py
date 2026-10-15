"""A browser no one sees, for reading a page: moli's invisible reader, done
with the browsers that are here.

Started headless with a debugging port, a throwaway profile of its own (never
the person's browser, cookies or sign-ins), and no window; read through cuse's
own Page and observe.js, as any page is; stopped when the read is done. Only
the process started here is ever stopped.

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


@contextlib.contextmanager
def browser(program, start_timeout=20):
    """A CDP connection to `program` (Edge or Chrome) started headless."""
    folder = tempfile.mkdtemp(prefix="cuse-hidden-")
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
                if time.time() > deadline or process.poll() is not None:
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
