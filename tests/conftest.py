"""What every test shares (the old engine's own stand-ins are in
legacy/tests/conftest.py): no advisor, so no test ever asks a text model, and
typing only into windows the tests opened themselves.

Typing into real windows is what cuse is for, and the tests may do it; what
they may not do is type into the person's own windows, as two early tests did
("hello" into whatever had the focus). So text reaches the keyboard only when
the window in front belongs to a process started after this test session
began: a Notepad a test opened, never the terminal or an editor already open.
Anything else is refused, and the test fails saying where the text would
have gone.

A test about the advisor stands one in with monkeypatch.
"""
import ctypes
import os
import re
import time
from ctypes import wintypes

import pytest

SESSION_START = time.time()

# A cuse panel open on this PC is the person's: no test puts a question to it
# (tests/test_panel.py starts a panel server of its own).
os.environ["CUSE_PANEL"] = "0"


def _started(pid):
    """When process `pid` started, in time.time() seconds, or None."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        created, *_ = (wintypes.FILETIME() for _ in range(4))
        rest = [wintypes.FILETIME() for _ in range(3)]
        if not kernel32.GetProcessTimes(handle, ctypes.byref(created), *map(ctypes.byref, rest)):
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return ticks / 1e7 - 11644473600                     # 1601 epoch to 1970
    finally:
        kernel32.CloseHandle(handle)


def opened_by_tests(hwnd=None):
    """Whether the window in front (or `hwnd`) belongs to a process started
    after this test session began."""
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    hwnd = hwnd or user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    started = _started(pid.value) if pid.value else None
    return started is not None and started >= SESSION_START


@pytest.fixture(autouse=True)
def no_advisor(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "off")
    monkeypatch.setenv("CUSE_LEDGER", "0")      # no test writes the run ledger
    monkeypatch.setenv("CUSE_WEBSEARCH", "off")
    monkeypatch.delenv("CUSE_GUARD", raising=False)  # policy.toml [defences] decides (free-mode.md)
    for name in ("CUSE_FREE", "CUSE_POLICY_PIN"):     # nor a bench main() an earlier test ran
        monkeypatch.delenv(name, raising=False)
    # Nor this machine's .env: no model host is reached, and the local text
    # model is in the advisor's order as its tests expect (config.LOCAL_TEXT).
    from agent import config
    monkeypatch.setattr(config, "HOSTS", [])
    monkeypatch.setattr(config, "LOCAL_TEXT", True)
    # Nor the vision model's look at a stuck screen: a test that turns the
    # advisor on is about the advisor, and stands in its own look if it wants one.
    if vision := _maybe("agent.vision"):
        monkeypatch.setattr(vision, "next_move", lambda *a, **k: "NONE")
    # Nor OCR of whatever this machine's screen shows: a nameless stand-in
    # control would be labelled by it. A test about OCR reads its own image.
    if ocr := _maybe("agent.native.ocr"):
        monkeypatch.setattr(ocr, "_read", lambda image: [])
    # Nor which apps this machine has that are built on Chromium: an app a
    # test opens is a plain one unless the test says otherwise.
    if surface := _maybe("agent.surface"):
        monkeypatch.setattr(surface, "chromium_exe", lambda name: None)


def _maybe(name):
    """The module, or None off Windows where it needs uiautomation, pyautogui or windll."""
    import importlib
    try:
        return importlib.import_module(name)
    except Exception:               # off Windows pyautogui may also fail on the X display
        if os.name == "nt":
            raise
        return None


@pytest.fixture(autouse=True)
def typing_only_into_own_windows(monkeypatch):
    primitives = _maybe("agent.primitives")
    if primitives is None:
        return
    real = primitives.type_text

    def guarded(text, *a, **k):
        if not opened_by_tests():
            raise AssertionError(f"a test tried to type {text!r} into a window it did not open")
        return real(text, *a, **k)
    guarded.__wrapped__ = real
    monkeypatch.setattr(primitives, "type_text", guarded)


_primitives = _maybe("agent.primitives")
REAL_SCREEN_LOCKED = _primitives.screen_locked if _primitives else None  # for the tests of the check itself


@pytest.fixture(autouse=True)
def unlocked(monkeypatch):
    """Whether this machine's screen happens to be locked is not the test's business."""
    if os.getenv("CUSE_DESKTOP_TESTS"):
        return
    primitives = _primitives
    if primitives is None:
        return
    monkeypatch.setattr(primitives, "screen_locked", lambda: False)
    monkeypatch.setattr(primitives, "stop_asked", lambda: False)     # nor where the pointer is


@pytest.fixture(autouse=True)
def agent_not_acting():
    """The agent's input of one test does not make the next test see the agent as acting
    (agent/native/own.py busy(): the Telegram channel waits seconds after it)."""
    from agent.native import own
    own._acting.update(n=0, last=0.0)
    yield
    own._acting.update(n=0, last=0.0)


@pytest.fixture(autouse=True)
def an_ollama_host(monkeypatch):
    """A host in use, never probed: a test that stands in Ollama's replies is not
    held up (or failed) by whether wdesktop is on. test_hosts.py tests the probe."""
    from agent import ollama
    monkeypatch.setattr(ollama, "_host", {"url": "http://test-host:11434", "at": 1e18})
