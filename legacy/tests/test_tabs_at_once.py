"""Several tabs open at once (8 Oct): each site a plan opens stays in its own
tab, and a later step goes back to one as it was left, with no reload and no
search again. The tab is told by the words of its title and address; the text
model reads the step only when the words cannot tell the tabs apart."""
import json

import pytest

from legacy.agent_engine import advisor, planner

OPEN_FIRST = planner.open_first


class Shop:
    """A browser page of the run's: one tab, as Page and Tab list theirs."""
    def __init__(self, tab, title, url, open=True):
        self.tab, self.title, self.url, self.open, self.went = tab, title, url, open, []

    def is_open(self):
        return self.open

    def open_tabs(self):
        return [{"id": self.tab, "title": self.title, "url": self.url, "here": True, "ours": True}]

    def switch_tab(self, tab):
        self.went.append(tab)
        return True


def shops():
    return (Shop("t1", "Amazon.in : airpods pro 2", "https://www.amazon.in/s?k=airpods+pro+2"),
            Shop("t2", "Airpods Pro 2 - Buy Products Online at Best Price in India - Flipkart",
                 "https://www.flipkart.com/search?q=airpods+pro+2"))


@pytest.fixture
def asked(monkeypatch):
    """The text model, stood in: what it was asked, and its reply."""
    calls = {"prompts": [], "reply": None}

    def ask(model, prompt, schema, purpose, **k):
        calls["prompts"].append(prompt)
        if calls["reply"] is None:
            raise AssertionError("the model was asked, and the words should have told")
        return json.dumps(calls["reply"])
    monkeypatch.setattr(advisor, "_ask", ask)
    monkeypatch.setattr(planner, "open_first", OPEN_FIRST)
    monkeypatch.setattr(planner.surface, "browser_exe", lambda name: None)
    return calls


def test_a_step_goes_back_to_the_tab_its_words_name(asked):
    amazon, flipkart = shops()
    page, rest = planner.open_first("Go back to the amazon.in tab and add it to the cart",
                                    lambda *_: None, tabs=[amazon, flipkart])
    assert page is amazon and amazon.went == ["t1"] and flipkart.went == []
    assert rest == "add it to the cart"
    assert asked["prompts"] == []


def test_words_every_tab_shares_tell_none_of_them_apart(asked):
    # Both tabs are titled "airpods pro 2": "airpods" names neither.
    amazon, flipkart = shops()
    asked["reply"] = {"tab": 2, "then": ""}
    page, rest = planner.open_first("Go back to the airpods tab", lambda *_: None, tabs=[amazon, flipkart])
    assert len(asked["prompts"]) == 1 and page is flipkart and rest == ""


def test_a_choice_between_two_named_tabs_is_read_by_the_model(asked):
    amazon, flipkart = shops()
    asked["reply"] = {"tab": 2, "then": "add the item to the cart"}
    step = ("Go back to the tab with the lower price, amazon.in at ₹24,900 or flipkart.com at "
            "₹23,999, and add the item to the cart")
    page, rest = planner.open_first(step, lambda *_: None, tabs=[amazon, flipkart])
    assert page is flipkart and flipkart.went == ["t2"] and amazon.went == []
    assert rest == "add the item to the cart"
    assert "1. Amazon.in" in asked["prompts"][0] and "(www.flipkart.com)" in asked["prompts"][0]


def test_an_app_is_not_taken_for_a_tab(asked, monkeypatch):
    monkeypatch.setattr(planner.surface, "window_of", lambda app: None)
    monkeypatch.setattr(planner.surface, "apps_named", lambda goal: {})
    page, rest = planner.open_first("Switch to Notepad and type 'hi'", lambda *_: None, tabs=list(shops()))
    assert page is None and asked["prompts"] == []


def test_a_closed_tab_is_not_gone_back_to(asked):
    amazon, flipkart = shops()
    amazon.open = False
    page, _ = planner.open_first("Go back to the amazon.in tab", lambda *_: None, tabs=[amazon, flipkart])
    assert page is planner.NO_TAB and amazon.went == [] and asked["prompts"] == []


def test_a_tab_the_model_says_is_none_of_them_is_no_tab(asked):
    asked["reply"] = {"tab": 0, "then": ""}
    page, _ = planner.open_first("Go back to the youtube tab", lambda *_: None, tabs=list(shops()))
    assert page is planner.NO_TAB


def test_the_plan_hands_each_step_the_tabs_of_the_steps_before(monkeypatch):
    from legacy.agent_engine import engine_graph
    amazon, flipkart = shops()
    handed = []

    def open_first(text, log=print, tabs=()):
        handed.append(list(tabs))
        if "amazon" in text and "Open" in text:
            return amazon, ""
        if "flipkart" in text and "Open" in text:
            return flipkart, ""
        return tabs[0], "add it to the cart"
    monkeypatch.setattr(planner, "open_first", open_first)
    monkeypatch.setattr(planner, "admin_in_front", lambda: None)

    class Work:
        page, carried, read, found = None, None, [], None
    monkeypatch.setattr(engine_graph, "run", lambda *a, **k: (True, "done", Work()))
    found = {"steps": [planner_step("Open Edge at amazon.in and search for 'airpods pro 2'"),
                       planner_step("Open Edge at flipkart.com and search for 'airpods pro 2'"),
                       planner_step("Go back to the amazon.in tab and add it to the cart")], "answer": None}
    claimed, why, _ = planner.carry_out(found, "goal", None, 5, lambda *_: None)
    assert claimed, why
    assert handed == [[], [amazon], [amazon, flipkart]]


def test_a_step_going_back_to_a_tab_that_is_gone_is_replanned(monkeypatch):
    monkeypatch.setattr(planner, "open_first", lambda text, log=print, tabs=(): (planner.NO_TAB, text))
    replanned = []
    monkeypatch.setattr(planner, "replan", lambda goal, found, n, why, *a, **k: (replanned.append(why), (None, None))[1])
    found = {"steps": [planner_step("Go back to the amazon.in tab and add it to the cart")], "answer": None}
    claimed, why, _ = planner.carry_out(found, "goal", None, 5, lambda *_: None)
    assert not claimed and "no tab this run opened" in replanned[0]


def planner_step(do):
    return {"tool": "app", "do": do, "keep": None, "file": None}


def test_a_site_searched_again_for_the_same_thing_is_a_problem():
    def plan(last):
        return {"steps": [planner_step("Open Edge at amazon.in and search for 'airpods pro 2'"),
                          {"tool": "read", "do": "the price, as a number only", "keep": "price", "file": None},
                          planner_step(last)], "answer": "It costs {price}."}
    goal = "check the price of airpods pro 2 on amazon.in and add it to my cart"
    again = planner.problems(plan("Open Edge at amazon.in and search for 'airpods pro 2', and add it to the cart"), goal)
    assert any("again" in p and "Go back to the amazon.in tab" in p for p in again)
    back = planner.problems(plan("Go back to the amazon.in tab and add it to the cart"), goal)
    assert not any("again" in p for p in back)
    other = planner.problems(plan("Open Edge at amazon.in and search for 'airpods max', and add it to the cart"), goal)
    assert not any("again" in p for p in other)

def test_two_tabs_of_one_site_are_told_apart_by_what_they_show(asked):
    hub = Shop("t1", "Amazon.in : usb c hub", "https://www.amazon.in/s?k=usb+c+hub")
    cable = Shop("t2", "Amazon.in : hdmi cable", "https://www.amazon.in/s?k=hdmi+cable")
    page, rest = planner.open_first("Go back to the amazon.in tab with the usb c hub results and open the "
                                    "cheapest usb c hub", lambda *_: None, tabs=[hub, cable])
    assert page is hub and cable.went == [] and rest == "open the cheapest usb c hub"
    assert asked["prompts"] == []


class Browser:
    """Chrome over CDP, stood in: its page targets, and who opened each."""
    def __init__(self, *targets):
        self.targets = {t: None for t in targets}

    def call(self, method, **params):
        if method == "Target.getTargets":
            return {"targetInfos": [{"targetId": t, "type": "page", "title": t, "url": f"https://{t}.example/",
                                     **({"openerId": o} if o else {})} for t, o in self.targets.items()]}
        if method == "Target.attachToTarget":
            return {"sessionId": "s-" + params["targetId"]}
        return {}


def test_a_tab_a_later_step_opened_is_not_taken_for_one_a_click_opened(monkeypatch):
    # Live, 8 Oct: back in the usb c hub tab, the first click "opened" the hdmi
    # cable tab step 2 had opened, and the run worked there.
    from agent.web.page import Page
    monkeypatch.setattr(Page, "call", lambda self, method, **k: {})
    monkeypatch.setattr(Page, "settle", lambda self, *a, **k: None)
    monkeypatch.setattr(Page, "_wait_loaded", lambda self, timeout: None)
    browser = Browser("hub")
    hub = Page.__new__(Page)
    hub.cdp, hub.visible, hub.size, hub.frames = browser, True, (1120, 780), {}
    hub.tabs, hub.opened, hub.worked = {"hub"}, [], []
    hub._attach("hub")
    browser.targets["cable"] = None                  # step 2's own page, another Page
    assert hub.switch_tab("hub")                     # step 3 goes back
    assert not hub.follow_new_tab()                  # a click that opened nothing
    browser.targets["offer"] = "hub"                 # a link that does open one
    assert hub.follow_new_tab() and hub.target == "offer"


def test_a_replan_may_search_a_site_again():
    # Its tab was the step that failed: opening the site again is the way on.
    steps = [planner_step("Open Edge at amazon.in and search for 'airpods pro 2'"),
             planner_step("Open Edge at amazon.in and search for 'airpods pro 2', and open the first result")]
    found = {"steps": steps, "answer": None}
    assert not any("again" in p for p in planner.problems(found, "open airpods pro 2 on amazon.in", again=True))


def test_a_read_on_a_site_the_goal_names_is_not_looked_up_on_the_web(monkeypatch):
    # Live, 8 Oct: neither shop showed the AirPods Pro 2, and a web search gave
    # one ₹21,989 for amazon.in and for flipkart.
    from legacy.agent_engine import engine_graph
    monkeypatch.setattr(planner, "open_first", lambda text, log=print, tabs=(): (None, text))
    monkeypatch.setattr(planner, "admin_in_front", lambda: None)
    monkeypatch.setattr(planner, "wait_while_busy", lambda page, most=None: None)
    monkeypatch.setattr(planner, "screen_text", lambda page: "ZENCY Airpox pro 2 Earbuds ₹348")
    monkeypatch.setattr(planner, "read_value", lambda what, pages, goal: None)
    looked_up = []
    monkeypatch.setattr(planner, "read_off_the_web", lambda what, goal, log=print: looked_up.append(what))

    class Work:
        page, carried, read, found = "page", None, [], None
    monkeypatch.setattr(engine_graph, "run", lambda *a, **k: (True, "done", Work()))
    found = {"steps": [planner_step("Open Edge at flipkart.com and search for 'airpods pro 2'"),
                       {"tool": "read", "do": "the price of the AirPods Pro 2", "keep": "price", "file": None}],
             "answer": None}
    monkeypatch.setattr(planner, "replan", lambda *a, **k: (None, None))
    planner.carry_out(found, "check the price of airpods pro 2 on flipkart", None, 5, lambda *_: None)
    assert looked_up == []


def test_a_page_that_does_not_answer_is_read_again_not_the_end_of_the_run():
    # Live, 8 Oct: after amazon.in's search, a CDP call timed out and the run
    # ended in a traceback.
    from agent.web.page import Page, PageChanged

    class Silent:
        dialogs = {}

        def call(self, method, session=None, **params):
            raise TimeoutError(f"{method}: no answer in 15s")
    page = Page.__new__(Page)
    page.cdp, page.session = Silent(), "s"
    import pytest
    with pytest.raises(PageChanged, match="did not answer"):
        page.call("Runtime.evaluate", expression="1")


def test_a_step_on_a_browser_tab_goes_on_behind_a_locked_screen(monkeypatch):
    # Live, 8 Oct: "Sort the results by price" was handed over as an
    # administrator prompt because the screen had locked; a tab over CDP
    # takes no input from the OS.
    from legacy.agent_engine import engine_graph
    handed = []
    monkeypatch.setattr(planner, "open_first", lambda text, log=print, tabs=(): (None, text))
    monkeypatch.setattr(planner, "admin_in_front", lambda: "the screen is locked")
    monkeypatch.setattr(engine_graph, "_handover", lambda request: handed.append(request) or False)

    class Tab:
        os_input = False
    worked = []

    class Work:
        page, carried, read, found = None, None, [], None
    monkeypatch.setattr(engine_graph, "run", lambda *a, **k: worked.append(a[0]) or (True, "done", Work()))
    found = {"steps": [planner_step("Sort the results by price, low to high")], "answer": None}
    claimed, why, _ = planner.carry_out(found, "goal", Tab(), 5, lambda *_: None)
    assert claimed and handed == [] and worked == ["Sort the results by price, low to high"]
