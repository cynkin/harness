"""conftest's rule: tests type only into windows whose process they started."""
import os
import subprocess
import sys
import time

import pytest
from conftest import SESSION_START, _started, opened_by_tests

from agent import primitives


def test_this_process_started_before_the_session():
    assert _started(os.getpid()) < SESSION_START


def test_a_process_started_now_counts_as_the_tests_own():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        assert _started(child.pid) >= SESSION_START - 1
    finally:
        child.kill()
        child.wait()


def test_no_such_process():
    assert _started(0) is None


def test_typing_into_a_window_the_tests_did_not_open_is_refused(monkeypatch):
    monkeypatch.setattr("conftest.opened_by_tests", lambda hwnd=None: False)
    with pytest.raises(AssertionError, match="did not open"):
        primitives.type_text("hello")
