"""browser_gesture and sideways browser_scroll (docs/designs/free-mode.md, "Step 4"), against
local fixture pages in a headless Chrome, as test_browser_tools does."""
import threading
from pathlib import Path

import pytest

from agent.web.page import Page
from cuse.config import Config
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
    pages = []

    def open_(name):
        page = Page(chrome, (FIXTURES / name / "index.html").as_uri(), visible=False)
        pages.append(page)
        ctx = Context(goal="", session=None, workdir=Path("."), config=Config(), cancel=threading.Event())
        ctx.state["browser"] = page
        get("browser_read").run({"mode": "controls"}, ctx)
        return ctx
    yield open_
    for p in pages:
        p.close()


def call(ctx, name, **args):
    return get(name).run(args, ctx)


def ids(ctx, label):
    for c in ctx.state["browser_seen"]["controls"]:
        if c["label"] == label:
            return c["id"]
    raise AssertionError(f"no control {label!r}")


def title(ctx):
    return ctx.state["browser"].run("title")


def test_registered_with_to_optional():
    t = get("browser_gesture")
    assert t.toolset == "browser" and t.effect == "act"
    assert t.parameters["required"] == ["id", "how"]


def test_double_click_and_hover(at):
    ctx = at("gestures")
    r = call(ctx, "browser_gesture", id=ids(ctx, "Notes.txt"), how="double")
    assert r.ok and "double-clicked" in r.text and title(ctx) == "Opened: Notes.txt"
    r = call(ctx, "browser_gesture", id=ids(ctx, "Products"), how="hover")
    assert r.ok and "Laptops" in r.text             # the hover menu opened and is read


def test_drag_by_drag_and_drop_and_by_mouse(at):
    ctx = at("gestures")
    r = call(ctx, "browser_gesture", id=ids(ctx, "Card: Fix login"), how="drag", to=ids(ctx, "Done column"))
    assert r.ok and title(ctx) == "Moved: Fix login to Done"
    ctx = at("gestures")
    r = call(ctx, "browser_gesture", id=ids(ctx, "Card: Update docs"), how="drag", to=ids(ctx, "Done column"))
    assert r.ok and "dragged" in r.text and title(ctx) == "Moved: Update docs to Done"


def test_drag_needs_a_target_that_is_not_itself(at):
    ctx = at("gestures")
    card = ids(ctx, "Card: Fix login")
    assert not call(ctx, "browser_gesture", id=card, how="drag").ok
    assert not call(ctx, "browser_gesture", id=card, how="drag", to=card).ok
    assert not call(ctx, "browser_gesture", id=card, how="wiggle").ok


def test_ctrl_and_shift_click_select_several(at):
    ctx = at("selectscroll")
    call(ctx, "browser_click", id=ids(ctx, "Beach"))
    call(ctx, "browser_gesture", id=ids(ctx, "Harbour"), how="ctrl")
    assert title(ctx) == "Selected: Beach, Harbour"
    call(ctx, "browser_gesture", id=ids(ctx, "Desert"), how="shift")
    assert title(ctx) == "Selected: Harbour, Desert"


def test_right_click(at):
    ctx = at("selectscroll")
    assert call(ctx, "browser_gesture", id=ids(ctx, "Photo menu"), how="right").ok
    assert title(ctx) == "Menu: photo"


def test_sideways_scroll_of_the_page_and_a_panel(at):
    ctx = at("selectscroll")
    page = ctx.state["browser"]
    assert call(ctx, "browser_scroll", direction="right", id=0).ok
    assert page.evaluate("scrollX") > 0
    strip = [p for p in ctx.state["browser_seen"]["scrollables"] if p["label"] == "Film strip"]
    assert strip and strip[0]["right"] and not strip[0]["below"]
    assert "more to the right" in call(ctx, "browser_read", mode="controls").text
    r = call(ctx, "browser_scroll", direction="right", id=strip[0]["id"])
    assert r.ok and page.evaluate("document.getElementById('strip').scrollLeft") > 0


def test_the_gate_sees_both_ends_of_a_drag(at):
    from cuse.tools.browser import gesture_facts
    ctx = at("gestures")
    f = gesture_facts({"id": ids(ctx, "Card: Fix login"), "how": "drag", "to": ids(ctx, "Done column")}, ctx)
    assert f["label"] == "Card: Fix login" and f["to_label"] == "Done column"
