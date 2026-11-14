"""What every test shares: no advisor, so no test ever asks a text model, and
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
import sys
import time
from pathlib import Path
from ctypes import wintypes

import pytest

SESSION_START = time.time()

# The old engine's tests moved here from tests/ (14 Nov 2026). They still import
# tests/web_chrome.py (seeded browser profiles) and the old engine's scripts.
_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "tests", _ROOT / "legacy" / "scripts", _ROOT):
    if str(_p) not in sys.path:
        sys.path.append(str(_p))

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
    monkeypatch.setenv("CUSE_GUARD", "0")           # its tests turn it on
    # Nor this machine's .env: no model host is reached, and the local text
    # model is in the advisor's order as its tests expect (config.LOCAL_TEXT).
    from agent import config
    monkeypatch.setattr(config, "HOSTS", [])
    monkeypatch.setattr(config, "LOCAL_TEXT", True)
    # Nor the vision model's look at a stuck screen: a test that turns the
    # advisor on is about the advisor, and stands in its own look if it wants one.
    from agent import vision
    monkeypatch.setattr(vision, "next_move", lambda *a, **k: "NONE")
    # Nor OCR of whatever this machine's screen shows: a nameless stand-in
    # control would be labelled by it. A test about OCR reads its own image.
    from agent.native import ocr
    monkeypatch.setattr(ocr, "_read", lambda image: [])
    # Nor which apps this machine has that are built on Chromium: an app a
    # test opens is a plain one unless the test says otherwise.
    from agent import surface
    monkeypatch.setattr(surface, "chromium_exe", lambda name: None)
    # Nor Jev, for what a goal is (engine.goal_traits): a stand-in that reads
    # the goal's words, as a test's model may. cuse itself asks Jev; the words
    # are the test's, so a fixture's goal reads as it always has.
    from legacy.agent_engine import engine
    monkeypatch.setattr(engine, "goal_traits", read_goal)


# The stand-in's reading of a goal. Tests only: in cuse a model judges these.
_WORDS = {
    "keyboard_only": re.compile(r"\bwithout (clicking(?!\s+(on\s+)?(the|a|an|those|these|other|unrelated)\b)"
                                r"|the mouse|using the mouse)|\b(with|using|by) the keyboard( only)?\b"
                                r"|\bkeyboard only\b", re.I),
    "saves_file": re.compile(r"\bsav(e|ed|ing)\b", re.I),
    "types_shown_text": re.compile(r"\btyp(e|es|ing) (test|the (words|text) (shown|on))|typing test", re.I),
    "asks_to_know": re.compile(r"\b(find|what|which|who|when|where|how (many|much|long|far)|look up|"
                               r"check|tell me|number of|price of|list|summari[sz]e|sum up)\b", re.I),
    "wants_rows": re.compile(r"\b(list|table|spreadsheet|csv|json|rows?|each of|every|all the|"
                             r"top \d+|\d+ (cheapest|best|first|latest|newest|highest|lowest))\b", re.I),
    "moves_text": re.compile(r"\b(cop(y|ies|ied)|paste[sd]?|clipboard)\b", re.I),
}


def read_goal(goal):
    return {k: bool(w.search(goal)) for k, w in _WORDS.items()}


@pytest.fixture(autouse=True)
def typing_only_into_own_windows(monkeypatch):
    from agent import primitives
    real = primitives.type_text

    def guarded(text, *a, **k):
        if not opened_by_tests():
            raise AssertionError(f"a test tried to type {text!r} into a window it did not open")
        return real(text, *a, **k)
    guarded.__wrapped__ = real
    monkeypatch.setattr(primitives, "type_text", guarded)


from agent import primitives as _primitives
REAL_SCREEN_LOCKED = _primitives.screen_locked      # for the tests of the check itself


@pytest.fixture(autouse=True)
def unlocked(monkeypatch):
    """Whether this machine's screen happens to be locked is not the test's business."""
    if os.getenv("CUSE_DESKTOP_TESTS"):
        return
    from agent import primitives
    monkeypatch.setattr(primitives, "screen_locked", lambda: False)
    monkeypatch.setattr(primitives, "stop_asked", lambda: False)     # nor where the pointer is
    # Nor what runs as administrator here, or a UAC prompt (planner.admin_in_front).
    from legacy.agent_engine import planner
    monkeypatch.setattr(planner, "admin_in_front", lambda: None)


from legacy.agent_engine import engine as _engine
REAL_UNASKED_CHANGE = _engine.Run.unasked_change


@pytest.fixture(autouse=True)
def no_button_judged(monkeypatch):
    """Jev's judgement of a button for a change the goal does not ask for is a
    request of its own; the stand-in deciders script the move requests only.
    tests/test_unasked_change.py tests it."""
    monkeypatch.setattr(_engine.Run, "unasked_change", lambda self, view, index, control: None)


@pytest.fixture(autouse=True)
def no_browser_opened_for_a_site(monkeypatch):
    """A goal naming a website opens Edge when no browser is in front
    (engine_graph._open_named_site): never from a test, whatever is in front here."""
    from legacy.agent_engine import engine_graph
    monkeypatch.setattr(engine_graph, "OPEN_NAMED_SITES", False)



@pytest.fixture(autouse=True)
def an_ollama_host(monkeypatch):
    """A host in use, never probed: a test that stands in Ollama's replies is not
    held up (or failed) by whether wdesktop is on. test_hosts.py tests the probe."""
    from agent import ollama
    monkeypatch.setattr(ollama, "_host", {"url": "http://test-host:11434", "at": 1e18})
