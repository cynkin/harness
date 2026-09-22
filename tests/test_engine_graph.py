"""The engine as a LangGraph graph (agent/engine_graph.py), on real pages in headless Chrome.

Jev is replaced by a stand-in, as in test_web.py. What is tested here is the
graph's part: a person's yes and a handover as interrupts, and going on in an
app the goal names.
"""
from urllib.parse import quote

import pytest

from agent import engine_graph, surface
from agent.web.page import Page

import web_chrome
from test_web import FIXTURES, oracle, scripted

pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")

APPS_NAMED = surface.apps_named     # the real one: a fixture below stands in for it

RISKY = """<title>[cuse] Account</title><h1>Account</h1>
<button onclick="document.title='[cuse] Deleted'">Delete account</button>"""


@pytest.fixture(scope="module")
def browser():
    with web_chrome.headless() as cdp:
        yield cdp


@pytest.fixture
def open_page(browser):
    pages = []

    def open_(name=None, html=None):
        url = (FIXTURES / name / "index.html").as_uri() if name else "data:text/html," + quote(html)
        page = Page(browser, url, visible=False)
        pages.append(page)
        return page
    yield open_
    for p in pages:
        p.close()


@pytest.fixture(autouse=True)
def no_apps(monkeypatch):
    # The Start menu is the machine's own; only the app test gives it apps.
    monkeypatch.setattr(surface, "apps_named", lambda goal, installed=None: {})


def go(page, goal, decider, monkeypatch, max_steps=12):
    monkeypatch.setattr(engine_graph.engine.jev, "ask", decider)
    claimed, why, run = engine_graph.run(goal, max_steps=max_steps, page=page, log=lambda *_: None)
    return claimed, why, run, run.page.observe()["title"]


def test_a_form_runs_through_the_graph(open_page, monkeypatch):
    claimed, why, run, title = go(open_page("cookies"), "fill the name as 'Ana', then click Save changes",
                                  oracle({"Name": "Ana"}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, cookies=rejected"
    assert (claimed, why) == (True, "done")


@pytest.mark.parametrize("yes, expect", [(True, "[cuse] Deleted"), (False, "[cuse] Account")])
def test_a_risky_click_waits_for_the_persons_yes(open_page, monkeypatch, yes, expect):
    asked = []

    def approve(request):
        asked.append(request)
        return yes
    monkeypatch.setattr(engine_graph, "_approve", approve)
    claimed, why, run, title = go(open_page(html=RISKY), "delete my account", scripted([
        ("CLICK", "Delete account", None), ("DONE", None, None)]), monkeypatch)
    assert title == expect
    assert [(r["kind"], r["arg"]) for r in asked] == [("approval", "Delete account")]
    if not yes:
        assert run.history[-1]["result"] == "refused: the person did not allow it"


def test_a_bot_check_is_handed_to_the_person(open_page, monkeypatch):
    page = open_page("captcha")

    def person(request):
        page.evaluate("[...document.querySelectorAll('[aria-label]')]"
                      ".find(e => e.getAttribute('aria-label') === \"I'm not a robot\").click()")
        return True
    monkeypatch.setattr(engine_graph, "_handover", person)
    claimed, why, run, title = go(page, "fill the name as 'Ana' and save",
                                  oracle({"Name": "Ana"}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana"
    assert any(h["action"] == "HANDED_OVER" for h in run.history)


def test_the_goal_goes_on_in_an_app_it_names(open_page, monkeypatch):
    # Two tabs of one browser stand in for two apps: each must know the other
    # is not a tab its own click opened, or it follows it.
    first, second = open_page("tabs"), open_page("form")
    first.tabs, second.tabs = first._page_targets(), second._page_targets()
    monkeypatch.setattr(surface, "apps_named", lambda goal, installed=None: {"Notepad": "notepad-id"})
    opened = []
    monkeypatch.setattr(surface, "open_app", lambda app_id: opened.append(app_id) or second)
    claimed, why, run, title = go(first, "open the Reviews tab, then launch notepad and fill the name "
                                  "as 'Ana'", scripted([
                                      ("CLICK", "Reviews", None), ("OPEN_APP", None, None),
                                      ("TYPE_TEXT", "Name", "Ana"), ("DONE", None, None)]), monkeypatch)
    assert opened == ["notepad-id"]
    name = next(c for c in second.observe()["controls"] if c["label"] == "Name")
    assert run.page is second and name["value"] == "Ana"
    assert first.observe()["title"] == "[cuse] Trail Shoe - Reviews tab"


def test_only_apps_the_goal_names_whole_are_offered():
    installed = {"Notepad": "a", "Notepad++": "b", "Paint": "c", "Microsoft Edge": "d"}
    assert APPS_NAMED("launch notepad and type 'good evening'", installed) == {"Notepad": "a"}
    assert APPS_NAMED("open notepad++", installed) == {"Notepad++": "b"}
    assert APPS_NAMED("open microsoft edge", installed) == {"Microsoft Edge": "d"}
    assert APPS_NAMED("open the edge of the form", installed) == {}
    assert APPS_NAMED("fill the name as 'Ana'", installed) == {}
    # Launched, not merely mentioned: a menu item can share an app's name.
    installed["Settings"] = "e"
    assert APPS_NAMED("open Settings from the File menu, set the theme to Dark", installed) == {}
    assert APPS_NAMED("start settings", installed) == {"Settings": "e"}
    assert APPS_NAMED("paint the fence, then run paint", installed) == {"Paint": "c"}
