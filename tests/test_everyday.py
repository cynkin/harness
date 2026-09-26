"""agent/web/everyday.py: CDP into a running browser found by its DevToolsActivePort.

A headless Chrome started with a debugging port writes the same file the
person's Chrome writes when they tick the box at chrome://inspect, so it
stands in for theirs. Nothing here touches the person's own browser.
"""
import socket

import pytest

from agent.web import everyday
from agent.web.page import Page

import web_chrome

needs_chrome = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")


@pytest.fixture(autouse=True)
def fresh():
    everyday.forget()
    yield
    everyday.forget()


def test_no_file_means_no_endpoint(tmp_path):
    assert everyday.endpoint("chrome", tmp_path) is None
    assert everyday.connect("chrome", tmp_path) is None


def test_a_stale_file_is_not_trusted(tmp_path):
    # A crashed browser leaves the file behind; its port now belongs to
    # something else, here a socket of this test's own.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        (tmp_path / "DevToolsActivePort").write_text(f"{port}\n/devtools/browser/x\n")
        assert everyday.endpoint("chrome", tmp_path) is None


def test_garbage_in_the_file(tmp_path):
    (tmp_path / "DevToolsActivePort").write_text("not a port\n")
    assert everyday.endpoint("chrome", tmp_path) is None


@needs_chrome
def test_reads_a_running_chrome_through_its_file():
    with web_chrome.headless(any_port=True) as own:
        ws = everyday.endpoint("chrome", own.folder)
        assert ws and ws.startswith("ws://127.0.0.1:")
        cdp = everyday.connect("chrome", own.folder, timeout=5)
        assert cdp is not None
        assert everyday.connect("chrome", own.folder) is cdp        # kept, asked once
        page = Page(cdp, "data:text/html,<title>Hi</title><button>Go</button>", visible=False)
        try:
            assert page.title() == "Hi"
            assert "Go" in str(page.observe()["controls"])
        finally:
            page.close()


@needs_chrome
def test_edge_tab_says_it_is_edge():
    with web_chrome.headless(any_port=True) as own:
        cdp = everyday.connect("chrome", own.folder, timeout=5)
        page = Page(cdp, "about:blank", visible=False)
        page.browser = "msedge"
        try:
            assert page.app() == "msedge"
        finally:
            page.close()


def test_an_unanswered_prompt_is_not_taken_for_a_refusal(monkeypatch):
    # A live run timed out while Chrome's "Allow remote debugging?" was still on
    # screen, remembered no, and that question then covered every click.
    from agent.web import everyday
    everyday.forget()
    monkeypatch.setattr(everyday, "endpoint", lambda browser, user_data=None: "ws://127.0.0.1:1/x")

    def refused(*a, **k):
        raise TimeoutError("no answer")
    monkeypatch.setattr(everyday, "CDP", refused)
    monkeypatch.setattr(everyday, "prompt_open", lambda browser: True)
    assert everyday.connect("chrome", timeout=0.1) is None
    assert "chrome" not in everyday._connections          # asked again next time
    monkeypatch.setattr(everyday, "prompt_open", lambda browser: False)
    assert everyday.connect("chrome", timeout=0.1) is None
    assert everyday._connections["chrome"] is None          # a real no is remembered
    everyday.forget()


def test_the_person_hears_when_chrome_asks_to_allow_debugging(monkeypatch):
    import time
    from agent import notify
    alerts = []
    shown = iter([False, False, True])
    monkeypatch.setattr(everyday, "prompt_open", lambda browser: next(shown, True))
    monkeypatch.setattr(notify, "alert", lambda title, text: alerts.append(title))
    monkeypatch.setattr(everyday.config, "ALLOW_DEBUGGING", False)
    everyday._watch_prompt("chrome", 5)
    for _ in range(50):
        if alerts:
            break
        time.sleep(0.1)
    assert alerts == ["cuse needs you in Chrome"]


def test_cuse_answers_allow_itself_and_nobody_is_called(monkeypatch):
    import time
    from agent import notify
    pressed = []
    monkeypatch.setattr(everyday, "prompt_open", lambda browser: 1234)
    monkeypatch.setattr(everyday, "allow", lambda hwnd: pressed.append(hwnd) or True)
    monkeypatch.setattr(notify, "alert", lambda *a: pytest.fail("alerted though cuse answered"))
    monkeypatch.setattr(everyday.config, "ALLOW_DEBUGGING", True)
    everyday._watch_prompt("chrome", 5)
    for _ in range(50):
        if pressed:
            break
        time.sleep(0.1)
    assert pressed == [1234]


def test_the_person_is_called_when_allow_is_not_found(monkeypatch):
    import time
    from agent import notify
    alerts = []
    monkeypatch.setattr(everyday, "prompt_open", lambda browser: 1234)
    monkeypatch.setattr(everyday, "allow", lambda hwnd: False)
    monkeypatch.setattr(notify, "alert", lambda title, text: alerts.append(title))
    monkeypatch.setattr(everyday.config, "ALLOW_DEBUGGING", True)
    everyday._watch_prompt("chrome", 5)
    for _ in range(50):
        if alerts:
            break
        time.sleep(0.1)
    assert alerts == ["cuse needs you in Chrome"]


def test_no_prompt_no_sound(monkeypatch):
    from agent import notify
    monkeypatch.setattr(everyday, "prompt_open", lambda browser: False)
    monkeypatch.setattr(notify, "alert", lambda *a: pytest.fail("an alert with no prompt"))
    stop = everyday._watch_prompt("chrome", 5)
    stop.set()
