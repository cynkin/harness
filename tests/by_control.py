"""The browser tests, unchanged, with control driving the pages (unified control, phase 6). They start headless Chrome.

    python -m pytest -p by_control tests/harness/test_browser_tools.py ...     with tests/ on PYTHONPATH

CUSE_TEST_CONTROL is the program built from experiments/unified/live_control: control's daemon with a key and groups of its
own, so the person's control and its settings stay out of it. Only the process started here is stopped.
"""
import os
import secrets
import subprocess

import pytest

from agent.web import control_page, page
from cuse.control_client import Control

_daemon = None
_port = 0
_token = secrets.token_hex(16)
driven = []                 # the pages control drove: a run that drove none proves nothing


class ByControl(control_page.ControlPage):
    """Page(cdp, url, ...) as the tests write it, in the same browser."""

    def __init__(self, cdp, url, visible=True, size=(1120, 780), load_timeout=15, shared=False):
        super().__init__(Control(_port, _token), url, ws=cdp.url, visible=visible, shared=shared, size=size, load_timeout=load_timeout)
        driven.append(url)
        self._test = cdp                    # the test's own connection to the same browser

    def call(self, method, **params):
        """A test that acts as the browser or the person (a click by script with a user's gesture, a picture with the pointer in
        it) does so on its own connection, not through control."""
        if method == "Page.captureScreenshot" or method == "Runtime.evaluate" and not params.get("returnByValue"):
            session = self._test.call("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
            try:
                return self._test.call(method, session=session, **params)
            finally:
                self._test.call("Target.detachFromTarget", sessionId=session)
        return super().call(method, **params)


class Shown(ByControl):
    """For the pointer's tests, which turn it on by hand in a tab that is not shown: control draws in a shown tab only."""

    def __init__(self, cdp, url, visible=False, **how):
        super().__init__(cdp, url, visible=True, **how)

    def _pointer_install(self):
        self.set_pointer(self.pointer)

    def _pointer(self, kind, x=None, y=None, wait=False, **more):
        self.set_pointer(self.pointer)


# They replace or time a private step of cuse's own code, so here they would pass without testing anything.
NOT_HERE = {"test_its_failure_is_silent": "control's own: UC6_U4", "test_added_time_per_action_is_capped": "control's own: UC6_U4",
            "test_set_pointer_is_off_for_a_tab_not_shown": "test_control_page.py has it for ControlPage"}


def start():
    """The daemon, for a script that is no test; `stop` ends it."""
    global _daemon, _port
    _daemon = subprocess.Popen([os.environ["CUSE_TEST_CONTROL"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                               env={**os.environ, "LIVE_TOKEN": _token}, creationflags=subprocess.CREATE_NO_WINDOW)
    _port = int(_daemon.stdout.readline())
    return Control(_port, _token)


def stop():
    _daemon.stdin.close()                   # it ends by itself, and closes what it opened
    try:
        _daemon.wait(15)
    except subprocess.TimeoutExpired:
        _daemon.kill()


def pytest_configure(config):
    start()
    control_page._client = lambda: Control(_port, _token)


def pytest_unconfigure(config):
    stop()


def pytest_collection_modifyitems(items):
    for module in {i.module for i in items}:
        if getattr(module, "Page", None) is page.Page:
            module.Page = Shown if module.__name__.endswith("test_browser_pointer") else ByControl
    for i in items:
        if i.name in NOT_HERE:
            i.add_marker(pytest.mark.skip(reason=NOT_HERE[i.name]))


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"control drove {len(driven)} pages")
