"""The person's own browser through extension/: the bridge, the tab, the extension.

The live half runs a throwaway headless Chrome with the extension loaded and
reads every fixture through it, next to the same page read over CDP. Nothing
here clicks or types: a Tab's input is real input, which only the live bench
sends. Nothing touches the screen, the mouse or the network.
"""
import base64
import hashlib
import json
import re
from pathlib import Path

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from agent import config
from agent.web import bridge
from agent.web.page import Page
from agent.web.tab import SCRIPT, Tab, content_script, viewport_on_screen

import web_chrome

FIXTURES = Path(__file__).parent / "fixtures"
EXTENSION = web_chrome.EXTENSION


# ------------------------------------------------------------ offline

def test_page_js_is_built_from_the_scripts_the_cdp_page_runs():
    assert SCRIPT.read_text(encoding="utf-8") == content_script(), \
        "extension/page.js is behind agent/web/page.py: run `python -m agent.web.tab`"


def test_the_pinned_id_is_the_one_the_manifest_key_gives():
    key = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))["key"]
    digest = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
    assert "".join(chr(ord("a") + int(c, 16)) for c in digest) == bridge.EXTENSION_ID


def test_the_extension_calls_the_port_cuse_listens_on():
    port = re.search(r"const PORT = (\d+);", (EXTENSION / "offscreen.js").read_text(encoding="utf-8"))
    assert int(port.group(1)) == config.BRIDGE_PORT


def test_the_viewport_is_the_pane_its_size():
    # A 1600x900 page at 150%: the page's pane, and a side panel beside it.
    panes = [(0, 200, 2400, 1550), (2400, 200, 2900, 1550)]
    assert viewport_on_screen(panes, (0, 100, 2900, 1550), (1600, 900), 1.5) == (0, 200, 1.5)


def test_a_zoomed_page_is_scaled_by_its_pane():
    # At 200% browser zoom on a 100% screen the page has half the CSS pixels.
    left, top, scale = viewport_on_screen([(8, 90, 1208, 890)], (8, 0, 1208, 890), (600, 400), 2.0)
    assert (left, top, scale) == (8, 90, 2.0)


def test_without_a_pane_the_viewport_sits_at_the_bottom_of_the_window():
    assert viewport_on_screen([], (0, 0, 1200, 900), (1200, 800), 1.0) == (0, 100, 1.0)


def test_a_web_page_cannot_pretend_to_be_the_extension():
    b = bridge.get()
    assert b is not None, "the bridge's port is taken by another process"
    with pytest.raises(InvalidStatus):
        connect(f"ws://127.0.0.1:{config.BRIDGE_PORT}/", origin="https://example.com", open_timeout=5)
    with pytest.raises(InvalidStatus):
        connect(f"ws://127.0.0.1:{config.BRIDGE_PORT}/", open_timeout=5)


# ------------------------------------------------------------ live, headless

live = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")


@pytest.fixture(scope="module")
def chrome():
    with web_chrome.with_extension() as (cdp, link):
        yield cdp, link


# Pages two reads cannot agree on: one longer than a screen (what is in view
# depends on the window's size, which a Tab and a headless Page do not share),
# and one with a clock that ticks between the reads. moreclicks' and terms' panels show
# as many of its lines as the window is tall. shop's header is wider than a
# window, so how much of it is in view depends on the window's width too.
NOT_COMPARABLE = {"findtext", "waitfor", "moreclicks", "terms", "shop"}


def _fixtures():
    return sorted(p.parent.name for p in FIXTURES.glob("*/index.html")
                  if p.parent.name not in NOT_COMPARABLE)


def _comparable(state):
    """A state without what differs between two reads of one page by design:
    node ids and guards are per reader, and `busy` catches a page mid-load."""
    controls = [{k: v for k, v in c.items() if k not in ("id", "guard")} for c in state["controls"]]
    blocks = [b["text"] for b in state["blocks"]]
    panels = [{k: v for k, v in p.items() if k != "id"} for p in state.get("scrollables") or ()]
    rest = {k: v for k, v in state.items()
            if k not in ("controls", "blocks", "fingerprint", "busy", "scrollables")}
    return {**rest, "controls": controls, "blocks": blocks, "scrollables": panels}


@live
@pytest.mark.parametrize("name", _fixtures())
def test_a_tab_reads_every_fixture_as_the_cdp_page_does(chrome, name):
    cdp, link = chrome
    url = (FIXTURES / name / "index.html").as_uri()
    tab, page = Tab.open(link, url), Page(cdp, url, visible=False)
    try:
        assert _comparable(tab.observe()) == _comparable(page.observe())
    finally:
        tab.close()
        page.close()


@live
def test_a_dropdown_and_a_date_are_set_in_the_page(chrome):
    """The two inputs a Tab makes through the DOM, as a Page does: a native
    select's list is drawn outside the page, and a date's segments depend on
    the locale. Everything else is a real click, for the live bench."""
    _, link = chrome
    tab = Tab.open(link, (FIXTURES / "controls" / "index.html").as_uri())
    try:
        controls = tab.observe()["controls"]
        select = next(c for c in controls if c["kind"] == "select")
        option = select["options"][-1]
        ok, detail = tab.act(select, option=option)
        assert ok and detail["value"] == option["label"]
        date = next((c for c in tab.observe()["controls"] if c.get("format") == "YYYY-MM-DD"), None)
        if date is not None:
            ok, detail = tab.act(date, text="2026-10-01")
            assert ok and detail["value"] == "2026-10-01"
    finally:
        tab.close()


@live
def test_a_changed_control_is_refused_before_any_input(chrome):
    _, link = chrome
    tab = Tab.open(link, (FIXTURES / "controls" / "index.html").as_uri())
    try:
        select = next(c for c in tab.observe()["controls"] if c["kind"] == "select")
        stale = {**select, "guard": "not what the page holds"}
        assert tab.act(stale, option=select["options"][0]) == (False, {"ok": False, "why": "changed"})
    finally:
        tab.close()


@live
def test_a_new_tab_the_page_opens_is_followed_and_closed_with_it(chrome):
    _, link = chrome
    tab = Tab.open(link, (FIXTURES / "newtab" / "index.html").as_uri())
    try:
        before = {t["id"] for t in link.call("tabs")}
        link.call("run", tab=tab.tab, fn="href")           # the page is scripted
        opened = link.call("open", url=(FIXTURES / "form" / "index.html").as_uri())
        # A tab opened from outside the page is in the same window, so it is taken
        # when nothing names this tab as its opener.
        assert tab.follow_new_tab()
        assert tab.tab == opened["id"] and "Profile form" in tab.observe()["title"]
    finally:
        tab.close()
    assert {t["id"] for t in link.call("tabs")} <= before


@live
def test_a_run_switches_between_its_tabs_and_closes_only_its_own(chrome):
    _, link = chrome
    tab = Tab.open(link, (FIXTURES / "tabswitch" / "index.html").as_uri())
    try:
        link.call("open", url=(FIXTURES / "tabswitch" / "guide.html").as_uri())
        assert tab.follow_new_tab()
        assert [(t["title"], t["here"]) for t in tab.open_tabs()] == \
            [("Order A-1042", False), ("Size guide", True)]
        first = tab.open_tabs()[0]["id"]
        assert tab.switch_tab(first) and tab.observe()["title"] == "Order A-1042"
        assert tab.switch_tab(tab.open_tabs()[1]["id"])
        assert tab.close_tab() and tab.tab == first
        assert [t["title"] for t in tab.open_tabs()] == ["Order A-1042"]
        tab.opened.remove(first)            # as the person's own: never closed
        assert not tab.close_tab()
        tab.opened.append(first)
    finally:
        tab.close()
