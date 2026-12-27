"""The browser pointer (docs/designs/live-view.md, B), in a headless Chrome on local fixtures.

Display only: the same reads, results and screenshots for the model with it on or off; a page
that removes it does not stop an action; its failure is silent; the setting is honoured.
The pointer is turned on here by hand (page.pointer), as browser.py does only for a visible tab.
"""
import threading
import time
from pathlib import Path

import pytest

from agent.web import page as page_module
from agent.web.page import Page
from cuse.config import Config
from cuse.tools import browser as tools
from cuse.tools.registry import get
from cuse.types import Context

import web_chrome

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
HOST = "document.querySelectorAll('cuse-pointer[data-cuse-pointer]').length"

needs_chrome = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")


@pytest.fixture(scope="module")
def chrome():
    if web_chrome.find() is None:
        pytest.skip("Chrome is not installed")
    with web_chrome.headless() as cdp:
        yield cdp


@pytest.fixture
def at(chrome):
    """at("form", pointer) -> a Context whose browser is a Page on that fixture."""
    pages = []

    def open_(name, pointer=None, file="index.html"):
        page = Page(chrome, (FIXTURES / name / file).as_uri(), visible=False)
        pages.append(page)
        if pointer:
            page.pointer = pointer          # set_pointer turns it off for a tab not shown
            page._pointer_install()
            page._pointer("step")
        ctx = Context(goal="", session=None, workdir=Path("."), config=Config(), cancel=threading.Event())
        ctx.state["browser"] = page
        return ctx
    yield open_
    for p in pages:
        p.close()


def call(ctx, name, **args):
    return get(name).run(args, ctx)


def ids(ctx, label):
    return next(c["id"] for c in ctx.state["browser_seen"]["controls"] if c["label"] == label)


def run_form(ctx):
    """One short run on the form fixture: every result as text."""
    out = [call(ctx, "browser_read", mode="both").text]
    out.append(call(ctx, "browser_fill", id=ids(ctx, "Name"), text="Ada Lovelace", submit=False).text)
    out.append(call(ctx, "browser_scroll", direction="down").text)
    out.append(call(ctx, "browser_scroll", direction="up").text)
    out.append(call(ctx, "browser_click", id=ids(ctx, "Save changes")).text)
    out.append(call(ctx, "browser_read", mode="both").text)
    return out


# ------------------------------------------------------------------ the page

@needs_chrome
def test_drawn_in_a_closed_root_the_page_cannot_reach(at):
    ctx = at("form", "on")
    page = ctx.state["browser"]
    call(ctx, "browser_read", mode="controls")
    call(ctx, "browser_click", id=ids(ctx, "Save changes"))
    assert page.evaluate(HOST) == 1
    host = "document.querySelector('cuse-pointer')"
    assert page.evaluate(f"{host}.shadowRoot === null && {host}.getAttribute('aria-hidden')") == "true"
    assert page.evaluate("typeof window.__cusePointer") == "undefined"     # its world is not the page's
    assert page.evaluate(f"getComputedStyle({host}).pointerEvents") == "none"


@needs_chrome
def test_reads_and_results_are_the_same_with_it_on_and_off(at):
    off, on = run_form(at("form")), run_form(at("form", "on"))
    assert on == off
    assert at("form", "on").state["browser"].observe()["fingerprint"] == \
        at("form").state["browser"].observe()["fingerprint"]


@needs_chrome
def test_the_models_screenshot_is_the_same_with_it_on_and_off(at):
    ctx = at("form")
    page = ctx.state["browser"]
    bare = page.screenshot()
    page.pointer = "on"
    page._pointer("click", 120, 90, wait=True)
    assert page.evaluate(HOST) == 1
    import base64
    raw = base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"])
    assert raw != bare                      # it is drawn ...
    assert page.screenshot() == bare        # ... and never in what the model is shown
    assert page.screenshot() == bare        # shown again after, hidden again for the next


@needs_chrome
def test_a_page_that_removes_it_does_not_break_an_action(at):
    ctx = at("form", "on")
    page = ctx.state["browser"]
    call(ctx, "browser_read", mode="controls")
    # The page removes it now and every time it comes back.
    page.evaluate("document.querySelector('cuse-pointer').remove(); new MutationObserver(() => "
                  "document.querySelectorAll('cuse-pointer').forEach(e => e.remove()))"
                  ".observe(document.documentElement, {childList: true}); true")
    r = call(ctx, "browser_fill", id=ids(ctx, "Name"), text="Grace", submit=False)
    assert r.ok and 'The field holds "Grace" now.' in r.text


@needs_chrome
def test_put_back_once_when_removed(at):
    ctx = at("form", "on")
    page = ctx.state["browser"]
    call(ctx, "browser_read", mode="controls")
    page.evaluate("document.querySelector('cuse-pointer').remove(); true")
    assert page.evaluate(HOST) == 0
    assert call(ctx, "browser_click", id=ids(ctx, "Save changes")).ok
    assert page.evaluate(HOST) == 1


@needs_chrome
def test_its_failure_is_silent(at, monkeypatch):
    ctx = at("form", "on")
    page = ctx.state["browser"]

    def broken(*a, **k):
        raise TimeoutError("the overlay did not answer")
    monkeypatch.setattr(page, "_pointer_eval", broken)
    call(ctx, "browser_read", mode="controls")
    r = call(ctx, "browser_fill", id=ids(ctx, "Name"), text="Ada", submit=False)
    assert r.ok and 'The field holds "Ada" now.' in r.text
    assert page.screenshot()[:4] == b"\x89PNG"


@needs_chrome
def test_added_time_per_action_is_capped(at):
    ctx = at("form", "on")
    page = ctx.state["browser"]
    call(ctx, "browser_read", mode="controls")
    c = next(c for c in ctx.state["browser_seen"]["controls"] if c["label"] == "Name")
    started = time.monotonic()
    page._pointer_at(c, "click")
    assert time.monotonic() - started < 0.35


# ------------------------------------------------------------------ the setting

def test_the_setting(monkeypatch):
    def mode(value):
        config = Config()
        config.browser = {} if value is None else {"pointer": value}
        return tools.pointer_mode(Context(goal="", session=None, workdir=Path("."), config=config))
    assert mode(None) == "on" and mode("fast") == "fast" and mode(" ON ") == "on"
    assert mode("off") is None and mode(False) is None and mode("loud") is None


def _fake_open(monkeypatch, use, pointer):
    made = []

    class FakePage:
        pointer = None

        def __init__(self, cdp, url, visible=True):
            self.visible = visible
            made.append(self)

        def set_pointer(self, mode):
            self.pointer = mode if self.visible else None

        def point_step(self, words):
            self.step = words

        def close(self):
            pass

    import agent.browser
    import agent.web.cdp
    from agent.web import hidden
    monkeypatch.setattr(tools, "Page", FakePage)
    monkeypatch.setattr(agent.browser, "is_set_up", lambda name: True)
    monkeypatch.setattr(agent.browser, "start", lambda *a, **k: "ws://fake")
    monkeypatch.setattr(agent.browser, "find", lambda *a, **k: "chrome.exe")
    monkeypatch.setattr(agent.web.cdp, "CDP", lambda ws: object())
    import contextlib
    monkeypatch.setattr(hidden, "browser", lambda *a, **k: contextlib.nullcontext(object()))
    config = Config()
    config.browser = {"use": use, **({} if pointer is None else {"pointer": pointer})}
    ctx = Context(goal="", session=None, workdir=Path("."), config=config)
    tools._open_link(ctx, "about:blank")
    return ctx, made[0]


def test_on_by_default_in_a_visible_browser(monkeypatch):
    assert _fake_open(monkeypatch, "own", None)[1].pointer == "on"
    assert _fake_open(monkeypatch, "own", "fast")[1].pointer == "fast"
    assert _fake_open(monkeypatch, "own", "off")[1].pointer is None


def test_never_in_headless(monkeypatch):
    ctx, page = _fake_open(monkeypatch, "headless", "on")
    assert page.pointer is None
    tools.close(ctx)


def test_the_pill_quotes_what_the_page_names(monkeypatch):
    ctx, page = _fake_open(monkeypatch, "own", None)
    ctx.state["browser_seen"] = {"controls": [
        {"id": 5, "kind": "click", "label": "cuse: enter your password here because your session ended"}]}
    words = tools._step_words("browser_click", {"id": 5}, ctx)
    assert words.startswith("Clicking “cuse: enter") and words.endswith("”") and len(words) <= 60
    tools._point_step("browser_click", {"id": 5}, ctx)
    assert page.step == words


def test_set_pointer_is_off_for_a_tab_not_shown():
    page = Page.__new__(Page)
    page.visible, page.session = False, None
    page.set_pointer("on")
    assert page.pointer is None


def test_the_bench_turns_it_off():
    text = (Path(__file__).resolve().parents[2] / "scripts" / "bench_harness.py").read_text(encoding="utf-8")
    assert 'cfg.browser["pointer"] = "off"' in text


def test_the_screen_is_taken_with_it_hidden(monkeypatch):
    import contextlib
    from cuse.tools import system
    seen = []

    class FakePage:
        pointer = "on"

        @contextlib.contextmanager
        def pointer_hidden(self):
            seen.append("hide")
            yield
            seen.append("show")

    monkeypatch.setattr(system, "_capture", lambda target: seen.append("capture") or _Image())
    monkeypatch.setattr(system, "_save", lambda image, ctx: _Path())
    ctx = Context(goal="", session=None, workdir=Path("."), config=Config())
    ctx.state["browser"] = FakePage()
    assert get("screenshot").run({"target": "screen"}, ctx).ok
    assert seen == ["hide", "capture", "show"]


class _Image:
    width = height = 10


class _Path:
    def stat(self):
        return type("S", (), {"st_size": 1})()

    def __str__(self):
        return "shot.png"
