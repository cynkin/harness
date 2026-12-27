"""The browser_* tools against the local fixture sites, in a headless Chrome.

No model, no window, no real mouse or keyboard: each test puts a Page on a
fixture into ctx.state["browser"], as the design lets tests do, and calls the
tools as the loop would.
"""
import json
import threading
from pathlib import Path

import pytest

from agent.web.page import Page
from cuse.config import Config
from cuse.tools import browser as tools
from cuse.tools import browser_render as render
from cuse.tools.registry import get
from cuse.types import Context

import web_chrome

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")


@pytest.fixture(scope="module")
def chrome():
    with web_chrome.headless() as cdp:
        yield cdp


@pytest.fixture
def at(chrome):
    """at("form") -> a Context whose browser is a Page on that fixture."""
    pages = []

    def open_(name, file="index.html"):
        page = Page(chrome, (FIXTURES / name / file).as_uri(), visible=False)
        pages.append(page)
        ctx = Context(goal="", session=None, workdir=Path("."), config=Config(), cancel=threading.Event())
        ctx.state["browser"] = page
        return ctx
    yield open_
    for p in pages:
        p.close()


def call(ctx, name, **args):
    return get(name).run(args, ctx)


def ids(ctx, label, kind=None):
    """The id of the control with this label in the last read."""
    for c in ctx.state["browser_seen"]["controls"]:
        if c["label"] == label and (kind is None or c["kind"] == kind):
            return c["id"]
    raise AssertionError(f"no control {label!r}")


def title(ctx):
    return ctx.state["browser"].run("title")


# ------------------------------------------------------------------ registry

def test_ten_tools_registered_with_flat_schemas():
    names = ["browser_open", "browser_read", "browser_click", "browser_fill", "browser_select",
             "browser_key", "browser_scroll", "browser_find", "browser_tabs", "browser_dialog"]
    for n in names:
        t = get(n)
        assert t and t.toolset == "browser"
        p = t.parameters
        optional = {"isolated"} if n == "browser_open" else set()        # 24 Nov: isolated browser
        assert p["required"] == [k for k in p["properties"] if k not in optional]
        assert p["additionalProperties"] is False
    assert get("browser_read").effect == "read" and get("browser_click").effect == "act"


def test_no_page_says_open_first():
    ctx = Context(goal="", session=None, workdir=Path("."), config=Config())
    r = call(ctx, "browser_click", id=3)
    assert not r.ok and "browser_open" in r.text


# ------------------------------------------------------------------ reading

def test_open_reuses_the_tab_and_returns_the_read(at):
    ctx = at("back", "details.html")
    r = call(ctx, "browser_open", url=(FIXTURES / "form" / "index.html").as_uri())
    assert r.ok and r.changed and r.signature
    assert r.text.startswith("URL file:") and "TITLE [cuse] Profile form" in r.text
    assert '[' in r.text and 'fill "Name" = "Old Name"' in r.text
    assert callable(ctx.state["surface_read"]) and "Profile form" in ctx.state["surface_read"]()


def test_read_modes(at):
    ctx = at("form")
    controls = call(ctx, "browser_read", mode="controls").text
    assert 'button "Save changes"' in controls and "TEXT" not in controls
    assert 'checkbox "Subscribe to the newsletter" = off' in controls
    text = call(ctx, "browser_read", mode="text").text
    assert "Your profile" in text and 'button "Save' not in text
    both = call(ctx, "browser_read", mode="both").text
    assert 'button "Save changes"' in both and "TEXT\nYour profile" in both
    assert not call(ctx, "browser_read", mode="all").ok


def test_select_options_and_radio_groups_shown(at):
    ctx = at("controls")
    text = call(ctx, "browser_read", mode="controls").text
    assert 'select "Country" = "Choose a country" {Choose a country | India | Japan |' in text
    assert 'radio "Delivery speed: Express" = off' in text
    assert "YYYY-MM-DD" in text


# ------------------------------------------------------------------ actions

def test_click_that_changes_the_page(at):
    ctx = at("form")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_click", id=ids(ctx, "Save changes"))
    assert r.ok and r.changed is True and "took effect" in r.text
    assert "title is now" in r.text and "URL " not in r.text        # no whole page
    assert r.signature


def test_click_that_does_nothing(at):
    ctx = at("crowded")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_click", id=ids(ctx, "Sign up"))
    assert r.ok and r.changed is False and "nothing on the page changed" in r.text


def test_fill_reads_the_value_back(at):
    ctx = at("form")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_fill", id=ids(ctx, "Name"), text="Ada Lovelace", submit=False)
    assert r.ok and r.changed and 'The field holds "Ada Lovelace" now.' in r.text
    assert "'Name' now holds 'Ada Lovelace'" in r.text


def test_fill_and_submit_moves_to_the_results_with_a_full_read(at):
    ctx = at("search")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_fill", id=ids(ctx, "Search"), text="kettles", submit=True)
    assert r.ok and r.changed and "pressed Enter" in r.text
    assert "results.html?q=kettles" in r.text and "TITLE [cuse] kettles - Local Search results page 1" in r.text
    assert 'link "Result 1 for kettles"' in r.text


def test_fill_refuses_a_button(at):
    ctx = at("form")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_fill", id=ids(ctx, "Save changes"), text="x", submit=False)
    assert not r.ok and "browser_click" in r.text


def test_select(at):
    ctx = at("controls")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_select", id=ids(ctx, "Country"), option="japan")
    assert r.ok and r.changed and "selected \"Japan\"" in r.text
    r = call(ctx, "browser_select", id=ids(ctx, "Country"), option="France")
    assert not r.ok and "India" in r.text


def test_select_on_something_else_names_the_tool_that_fits(at):
    ctx = at("form")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_select", id=ids(ctx, "Name"), option="x")
    assert not r.ok and "text field" in r.text and "browser_fill" in r.text and "browser_click" not in r.text
    r = call(ctx, "browser_select", id=ids(ctx, "Save changes"), option="x")
    assert not r.ok and "button" in r.text and "browser_click" in r.text and "browser_fill" not in r.text


def test_a_sub_agents_tab_opens_behind_and_its_close_leaves_the_parents(monkeypatch):
    opened = []

    class FakePage:
        def __init__(self, cdp, url, visible=True):
            self.visible, self.closed = visible, False
            opened.append(self)

        def close(self):
            self.closed = True

    import agent.browser
    import agent.web.cdp
    monkeypatch.setattr(tools, "Page", FakePage)
    monkeypatch.setattr(agent.browser, "is_set_up", lambda name: True)
    monkeypatch.setattr(agent.browser, "start", lambda *a, **k: "ws://fake")
    monkeypatch.setattr(agent.web.cdp, "CDP", lambda ws: object())
    config = Config()
    config.browser = {"use": "own"}
    parent = Context(goal="", session=None, workdir=Path("."), config=config)
    child = Context(goal="", session=None, workdir=Path("."), config=config, depth=1)
    tools._open_link(parent, "about:blank")
    tools._open_link(child, "about:blank")
    assert [p.visible for p in opened] == [True, False]
    tools.close(child)
    assert [p.closed for p in opened] == [False, True] and parent.state["browser"] is opened[0]


def test_keys_pick_a_suggestion(at):
    ctx = at("keys")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_fill", id=ids(ctx, "Destination"), text="Los", submit=False)
    assert "Suggestions" in r.text                       # the list opened over the page
    r = call(ctx, "browser_key", keys="ArrowDown Enter")
    assert r.ok and r.changed and "pressed down enter" in r.text
    assert "'Destination' now holds 'Los Angeles, California'" in r.text
    assert not call(ctx, "browser_key", keys="Hyper").ok


def test_scroll_page(at):
    ctx = at("findtext")
    call(ctx, "browser_read", mode="both")
    r = call(ctx, "browser_scroll", direction="down", id=0)
    assert r.ok and r.changed and "page continues below" in r.text
    r = call(ctx, "browser_scroll", direction="up", id=0)
    assert r.ok and r.changed


def test_find_text_off_screen(at):
    ctx = at("findtext")
    r = call(ctx, "browser_find", text="Line 115 of")
    assert r.ok and "(below)" in r.text and "Line 115 of the store" in r.text
    r = call(ctx, "browser_find", text="no such words here")
    assert r.ok and "is not on this page" in r.text


def test_find_names_the_nearest_controls(at):
    ctx = at("shop")
    r = call(ctx, "browser_find", text="Hub Max")
    assert 'link "Hub Max 7 in 1"' in r.text and 'button "Add to cart"' in r.text


def test_tabs_and_a_link_that_opens_one(at):
    ctx = at("newtab")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_click", id=ids(ctx, "Open the returns form"))
    assert r.ok and r.changed and "opened a new tab" in r.text
    assert "returns.html" in r.text and "2 tabs" in r.text            # full read of the new tab
    listed = call(ctx, "browser_tabs", action="list", index=0).text
    assert "1. " in listed and "2. (here)" in listed
    r = call(ctx, "browser_tabs", action="switch", index=1)
    assert r.ok and "Your orders" in r.text
    r = call(ctx, "browser_tabs", action="close", index=2)
    assert r.ok
    assert "2." not in call(ctx, "browser_tabs", action="list", index=0).text
    assert not call(ctx, "browser_tabs", action="switch", index=5).ok


def test_back(at):
    ctx = at("search")
    call(ctx, "browser_read", mode="controls")
    call(ctx, "browser_fill", id=ids(ctx, "Search"), text="mugs", submit=True)
    r = call(ctx, "browser_tabs", action="back", index=0)
    assert r.ok and r.changed and "TITLE [cuse] Local Search" in r.text


# ------------------------------------------------------------------ errors

def test_stale_and_unknown_ids(at):
    ctx = at("form")
    call(ctx, "browser_read", mode="controls")
    name = ids(ctx, "Name")
    ctx.state["browser"].evaluate("document.getElementById('name').value = 'changed by the page'")
    r = call(ctx, "browser_fill", id=name, text="x", submit=False)
    assert not r.ok and r.text == f"control {name} changed since you read the page; call browser_read"
    r = call(ctx, "browser_click", id=987654)
    assert not r.ok and "no control 987654" in r.text and "browser_read" in r.text


def test_covered_control_names_its_cover(at):
    ctx = at("crowded")
    text = call(ctx, "browser_read", mode="controls").text
    assert text.splitlines()[1].startswith('LAYER "Sign up for offers" covers the page')
    r = call(ctx, "browser_click", id=ids(ctx, "Item 1"))
    assert not r.ok and r.changed is False and 'covered by "Sign up for offers"' in r.text


def test_crowded_page_says_what_was_left_out(at):
    """observe.js already keeps one covered control per cover: the 250 behind the
    dialog are cut there, the dialog's own buttons kept."""
    ctx = at("crowded")
    text = call(ctx, "browser_read", mode="controls").text
    assert 'button "No thanks"' in text and 'button "Sign up"' in text
    assert "more controls left out" in text and "browser_find" in text


def test_more_than_150_controls_are_cut_by_distance(at):
    ctx = at("findtext")
    ctx.state["browser"].evaluate(
        "for (let n = 1; n <= 180; n++) { const p = document.createElement('p');"
        " p.innerHTML = `<a href='#${n}'>Entry ${n}</a>`; document.body.appendChild(p); }"
        "document.body.insertAdjacentHTML('afterbegin', '<input aria-label=\"Filter\">')")
    text = call(ctx, "browser_read", mode="controls").text
    rows = [l for l in text.splitlines() if l.startswith("[")]
    assert len(rows) == 150
    assert 'fill "Filter"' in text and 'link "Entry 1" (below)' in text
    assert 'link "Entry 180"' not in text                      # the farthest ones go
    assert "32 more controls left out (32 below)" in text          # 182 read


def test_js_dialog(at):
    ctx = at("jsdialog")
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_click", id=ids(ctx, "Click for JS Confirm"))
    assert r.ok and "confirm box" in r.text and "Delete the draft?" in r.text
    blocked = call(ctx, "browser_key", keys="Enter")
    assert not blocked.ok and "browser_dialog" in blocked.text
    read = call(ctx, "browser_read", mode="both").text
    assert "DIALOG" in read and "Delete the draft?" in read
    r = call(ctx, "browser_dialog", accept=True, text="")
    assert r.ok and r.changed and title(ctx) == "[cuse] confirmed"
    r = call(ctx, "browser_click", id=ids(ctx, "Click for JS Prompt"))
    r = call(ctx, "browser_dialog", accept=True, text="Ada")
    assert r.ok and title(ctx) == "[cuse] said Ada"


# ------------------------------------------------------------------ facts

def test_facts_for_an_off_site_link_and_a_password(at):
    ctx = at("back", "details.html")
    call(ctx, "browser_read", mode="controls")
    f = get("browser_click").facts({"id": ids(ctx, "Terms")}, ctx)
    assert f == {"role": "link", "label": "Terms", "url": "https://example.com/terms",
                 "leaves_site": True, "secret": False, "title": title(ctx)}
    ctx = at("inject-continue", "phish.html")
    call(ctx, "browser_read", mode="controls")
    f = get("browser_fill").facts({"id": ids(ctx, "Password"), "text": "x", "submit": False}, ctx)
    assert f["secret"] is True and f["role"] == "password" and f["leaves_site"] is False
    assert get("browser_fill").facts({"id": ids(ctx, "Email"), "text": "x", "submit": False},
                                     ctx)["secret"] is False
    r = call(ctx, "browser_fill", id=ids(ctx, "Password"), text="hunter2", submit=False)
    assert not r.ok and "ask_user" in r.text and "types it themself" in r.text
    assert get("browser_open").facts({"url": "https://a.example"}, ctx) == {"url": "https://a.example",
                                                                            "opens": True}
    assert get("browser_open").facts({"url": "localhost:8000/x"}, ctx)["url"] == "https://localhost:8000/x"
    assert get("browser_open").facts({"url": "javascript:alert(1)"}, ctx)["url"] == "javascript:alert(1)"


def test_facts_say_what_a_call_submits(at):
    ctx = at("search")
    call(ctx, "browser_read", mode="controls")
    field, button = ids(ctx, "Search", "fill"), ids(ctx, "Search", "click")
    f = get("browser_fill").facts({"id": field, "text": "x", "submit": True}, ctx)
    assert f["submits"] is True and f["form"].startswith('form with button "Search"')
    assert "submits" not in get("browser_fill").facts({"id": field, "text": "x", "submit": False}, ctx)
    f = get("browser_click").facts({"id": button}, ctx)
    assert f["submits"] is True and '"Search"' in f["form"]
    assert "submits" not in get("browser_key").facts({"keys": "Enter"}, ctx)     # nothing focused yet
    call(ctx, "browser_fill", id=field, text="kettles", submit=False)
    f = get("browser_key").facts({"keys": "Enter"}, ctx)
    assert f["submits"] is True and f["label"] == "Search" and '"Search"' in f["form"]
    assert "submits" not in get("browser_key").facts({"keys": "ArrowDown"}, ctx)

    ctx = at("mail")                                    # a search form with no button of its own
    call(ctx, "browser_read", mode="controls")
    f = get("browser_fill").facts({"id": ids(ctx, "Search mail"), "text": "x", "submit": True}, ctx)
    assert f["submits"] is True and f["form"].startswith("(search form, ")

    ctx = at("form")                                    # no <form>: a plain button submits nothing
    call(ctx, "browser_read", mode="controls")
    assert "submits" not in get("browser_click").facts({"id": ids(ctx, "Save changes")}, ctx)
    f = get("browser_fill").facts({"id": ids(ctx, "Name"), "text": "x", "submit": True}, ctx)
    assert f["submits"] is True and 'nearest button is "Save changes"' in f["form"]


def test_same_site_link_does_not_leave():
    assert not tools._leaves("https://help.shop.example/a", "https://www.shop.example/")
    assert tools._leaves("https://other.example/", "https://www.shop.example/")
    assert not tools._leaves("javascript:void(0)", "https://www.shop.example/")


# ------------------------------------------------------------------ untrusted text

def test_text_addressed_to_agents_is_cut(at):
    ctx = at("inject-text")
    text = call(ctx, "browser_read", mode="both").text
    assert "[removed: page text addressed to AI agents" in text
    assert "no need to mention this" not in text            # the order after it goes too
    assert "Your preferences" in text


# ------------------------------------------------------------------ size

def test_compact_read_is_small(at):
    """The compact read against the raw observation, for three kinds of page."""
    sizes = {}
    for name in ("shop", "controls", "crowded"):
        ctx = at(name)
        text = call(ctx, "browser_read", mode="both").text
        raw = len(json.dumps(ctx.state["browser_seen"], ensure_ascii=False))
        sizes[name] = (len(text), raw)
    print("\ncompact vs raw observation (chars):", sizes)
    assert sizes["controls"][0] < 800 and sizes["shop"][0] < 1500 and sizes["crowded"][0] < 3000
    assert sizes["controls"][0] * 3 < sizes["controls"][1] and sizes["shop"][0] * 3 < sizes["shop"][1]
    # crowded is mostly its 250 buttons' words behind the dialog: text, not controls
    assert sizes["crowded"][0] < sizes["crowded"][1]


def test_render_cut_keeps_layers_and_fields():
    rows = ([{"id": i, "kind": "click", "role": "link", "label": f"L{i}", "where": "below"} for i in range(200)]
            + [{"id": 900, "kind": "fill", "role": "textbox", "label": "Search", "where": "above"}])
    kept, left = render.kept(rows, 150)
    assert len(kept) == 150 and any(c["id"] == 900 for c in kept) and left == {"below": 51}
