"""Vision clicking (docs/designs/vision-click.md) and the everyday Chrome chain
(docs/designs/everyday-chrome.md)."""
from types import SimpleNamespace as NS

import pytest

from agent.native import posted
from cuse.tools import browser, own_desktop, screen


def test_lparam_packs_client_coordinates():
    assert posted.lparam(10, 20) == (20 << 16) | 10
    assert posted.lparam(-1, 0) == 0xFFFF            # negative x stays in the low word


def test_one_rung_only_uia_first(monkeypatch):
    calls = []
    el = NS(GetInvokePattern=lambda: NS(Invoke=lambda waitTime=0.5: calls.append("invoke")))
    monkeypatch.setattr(posted, "uia_at", lambda x, y: (el, "invoke"))
    monkeypatch.setattr(posted, "post_click", lambda *a: calls.append("post") or 1)
    assert posted.click(5, 5) == "uia" and calls == ["invoke"]


def test_posted_when_nothing_takes_a_pattern(monkeypatch):
    monkeypatch.setattr(posted, "uia_at", lambda x, y: (None, ""))
    monkeypatch.setattr(posted, "post_click", lambda *a: 77)
    assert posted.click(5, 5) == "posted"
    assert posted.click(5, 5, "right") == "posted"


def test_real_input_tools_refused_on_own_desktop(monkeypatch):
    monkeypatch.setattr(own_desktop, "_active", ("real", NS(call=lambda fn, *a, **k: fn(*a, **k))))
    ctx = NS(state={}, config=None)
    for tool, args in ((screen.screen_type, {"text": "x"}), (screen.screen_key, {"keys": "enter"}),
                       (screen.screen_drag, {"from": "a", "to": "b"}), (screen.screen_scroll, {"target": "a"})):
        r = tool(args, ctx)
        assert not r.ok and "own desktop" in r.text


def test_everyday_order_cdp_then_extension_then_refusal(monkeypatch):
    from agent.web import everyday
    import agent.web.tab as tab
    ctx = NS(state={})
    monkeypatch.setattr(everyday, "connect", lambda b: None)
    monkeypatch.setattr(browser, "_extension_link", lambda *a: None)
    with pytest.raises(RuntimeError, match="chrome://inspect"):
        browser._everyday_page(ctx, "http://x", True)
    assert ctx.state["browser_route"] == "uia"

    monkeypatch.setattr(browser, "_extension_link", lambda *a: "link")
    monkeypatch.setattr(tab.Tab, "open", classmethod(lambda cls, link, url: NS(opened=[3], link=link)))
    page = browser._everyday_page(ctx, "http://x", True)
    assert ctx.state["browser_route"] == "extension" and isinstance(page, browser.ExtensionPage)
    assert page.dialog() is None and page.evaluate("1") is None and page.opened == [3] and page.link == "link"

    monkeypatch.setattr(everyday, "connect", lambda b: "cdp")
    monkeypatch.setattr(browser, "Page", lambda cdp, url, **k: ("page", cdp, k.get("shared")))
    assert browser._everyday_page(ctx, "http://x", True) == ("page", "cdp", True)
    assert ctx.state["browser_route"] == "cdp"


def test_every_debugging_question_is_answered_while_cuse_waits(monkeypatch):
    """Chrome shows one question at a time; a stale one comes before cuse's own (live, 23 Nov)."""
    import time
    from agent import config
    from agent.web import everyday
    shown, pressed = [11, 22], []
    monkeypatch.setattr(config, "ALLOW_DEBUGGING", True)
    monkeypatch.setattr(everyday, "prompt_open", lambda b: shown[0] if shown else None)
    monkeypatch.setattr(everyday, "allow", lambda h: (pressed.append(h), shown.pop(0)) and True)
    done = everyday._watch_prompt("chrome", 5)
    end = time.time() + 4
    while shown and time.time() < end:
        time.sleep(0.05)
    done.set()
    assert pressed == [11, 22]
