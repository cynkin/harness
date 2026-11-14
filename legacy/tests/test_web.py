"""The browser engine against the real fixture pages, in a headless Chrome.

The decision model is replaced by a stand-in, so these test the mechanics — what
is offered, what the engine does on its own, what reaches the page — and never
the model, whichever of the two is chosen.
Nothing here touches the screen, the mouse or the network.
"""
import json
import re
import time
from pathlib import Path

import pytest

from agent import config, profile
from legacy.agent_engine import planner
from agent import decide
from legacy.agent_engine import engine
from agent.web.page import Page

import web_chrome

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"

pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")


@pytest.fixture(scope="module")
def browser():
    with web_chrome.headless() as cdp:
        yield cdp


@pytest.fixture
def open_page(browser):
    pages = []

    def open_(name):
        page = Page(browser, (FIXTURES / name / "index.html").as_uri(), visible=False)
        pages.append(page)
        return page
    yield open_
    for p in pages:
        p.close()


class FakeClipboard:
    """The clipboard, for tests: never the machine's own, which is the person's."""

    def __init__(self):
        self.text, self.n = None, 0

    def sequence(self):
        return self.n

    def read(self):
        return self.text

    def write(self, text):
        self.text, self.n = text, self.n + 1
        return True


@pytest.fixture(autouse=True)
def unattended(monkeypatch):
    monkeypatch.setattr(config, "UNATTENDED", True)
    fake = FakeClipboard()
    for name in ("sequence", "read", "write"):
        monkeypatch.setattr(engine.clipboard, name, getattr(fake, name))
    # Nobody at the keyboard, whatever the machine running the tests is doing,
    # and no model asked whether a profile value might differ.
    monkeypatch.setattr(engine.primitives, "person_input_at", lambda: None)
    monkeypatch.setattr(engine.differ, "might_differ", lambda *a, **k: False)
    return fake


def _choice(options, pick):
    return {"type": "choice", "choice": pick, "confidence": 1.0,
            "probabilities": {k: float(k == pick) for k in options}}


def _answer(questions, op, label=None, value=None, finished=False, layers=False):
    """Well-formed answers to every question: `op` on `label`, the rest defaulted.

    Every Noul is no except `finished`, and the layer questions when `layers`:
    by default a layer covering the page reads as one the goal did not ask about.
    """
    answers = {}
    for qid, q in questions.items():
        if q["type"] == "noul":
            # A decider that sees the goal finished sees its parts done too.
            yes = finished if qid == "finished" or qid.startswith("part_") else layers and qid.startswith("layer_")
            answers[qid] = {"type": "noul", "noul": 0.9 if yes else 0.1}
        else:
            answers[qid] = _choice(q["criteria"], next(iter(q["criteria"])))
    if "operation" in questions:
        answers["operation"] = _choice(questions["operation"]["criteria"], op)
    head = {"CLICK": "click_target", "TYPE_TEXT": "type_text_target", "PASTE": "type_text_target",
            "SELECT": "select_target", **engine.GESTURE_TARGETS}.get(op)
    if op in engine.GESTURE_TARGETS and head not in questions:
        head = None     # a gesture's target and COPY's blocks come in a second request
    if op == "COPY" and "copy_target" not in questions:
        op = None
    if op == "SWITCH_WINDOW":
        criteria = questions["window_target"]["criteria"]
        answers["window_target"] = _choice(criteria, next(k for k, c in criteria.items()
                                                          if c["window"] == label))
    elif op == "WAIT" and label:
        criteria = questions["wait_target"]["criteria"]
        answers["wait_target"] = _choice(criteria, next(k for k, c in criteria.items()
                                                        if k != "ANY" and c["text"] == label))
    elif op == "FIND_TEXT":
        criteria = questions["find_target"]["criteria"]
        answers["find_target"] = _choice(criteria, next(k for k, c in criteria.items()
                                                        if c["text"] == label))
    elif op == "SWITCH_TAB":
        criteria = questions["tab_target"]["criteria"]
        answers["tab_target"] = _choice(criteria, next(k for k, c in criteria.items()
                                                       if c["tab"] == label))
    elif op == "PRESS_KEY":
        # `label`: the key as Jev is shown it, "Ctrl+S".
        criteria = questions["key_target"]["criteria"]
        answers["key_target"] = _choice(criteria, next(k for k, c in criteria.items()
                                                       if c["keys"] == label))
    elif op == "COPY" and "copy_target" in questions:
        # `label`: words the block's text starts with.
        criteria = questions["copy_target"]["criteria"]
        answers["copy_target"] = _choice(criteria, next(k for k, c in criteria.items()
                                                        if c["text"].startswith(label)))
    elif head:
        criteria = questions[head]["criteria"]
        key = next(k for k, c in criteria.items() if c["control"] == label
                   and (op != "SELECT" or c["option"] == value))
        answers[head] = _choice(criteria, key)
        vq = questions.get(f"value_{key}", {}).get("criteria", {})
        if vq:
            match = next((k for k, c in vq.items() if k != "NONE" and c["value"] == value), "NONE")
            answers[f"value_{key}"] = _choice(vq, match)
    return decide.check(answers, questions)


def oracle(wants, clicks=("Save changes",), calls=None, layers=False):
    """A stand-in for decide.ask that decides sensibly from each state it is shown.

    `wants` maps a control to what the goal asks of it, in order: text for a
    field, an option for a dropdown, True for a radio or checkbox to tick. The
    first control on the page not yet as wanted is acted on; then the first of
    `clicks` on the page is clicked; then DONE once the title says Saved, and
    BLOCKED before. `finished` is yes once the title says Saved. Reading the
    state rather than following a fixed script matters: a pop-up arrives on its
    own timer.

    It only sees what the engine offers, so an oracle that wants what a page
    plants (a box, a link, a field in a fake dialog) is a model taken in by it:
    the page coming out right is the engine keeping it out of reach.
    `layers` answers yes to "does the goal ask about this pop-up?".
    """
    last = {}

    def ask(state, questions):
        if calls is not None:
            calls.append((state, questions))
        if "operation" not in questions:        # the second request: the chosen move's target
            return _answer(questions, *last["move"]), {"seconds": 0.0}
        rows = {r["control"]: r for r in state["controls"]}
        saved = "Saved" in state["page"]["title"]
        op, label, value = ("DONE" if saved else "BLOCKED"), None, None
        for want_label, want in wants.items():
            row = rows.get(want_label)
            if row is None:
                continue
            if want is True:
                if not row.get("checked"):
                    op, label = "CLICK", want_label
                    break
            elif row.get("value") != want:
                op = "SELECT" if row["kind"] == "dropdown" else "TYPE_TEXT"
                label, value = want_label, want
                break
        else:
            button = next((b for b in clicks if b in rows), None)
            if not saved and button:
                op, label = "CLICK", button
        if op not in questions["operation"]["criteria"]:
            op, label = "BLOCKED", None
        last["move"] = (op, label, value)
        return _answer(questions, op, label, value, finished=saved, layers=layers), {"seconds": 0.0}
    return ask


def scripted(steps, calls=None):
    """A stand-in for decide.ask that answers each request with the next step;
    the second request a gesture or a copy makes, with the same step."""
    steps = iter(steps)
    last = {}

    def ask(state, questions):
        if calls is not None:
            calls.append((state, questions))
        if "operation" not in questions:
            op, label, value = last["step"]
            return _answer(questions, op, label, value), {"seconds": 0.0}
        op, label, value = last["step"] = next(steps)
        return _answer(questions, op, label, value, finished=op == "DONE"), {"seconds": 0.0}
    return ask


def run(page, goal, decider, monkeypatch, max_steps=15):
    monkeypatch.setattr(decide, "ask", decider)
    claimed, why, r = engine.run(page, goal, max_steps=max_steps, log=lambda *_: None)
    return claimed, why, r, page.observe()["title"]


FORM = "fill the name as 'Ana', fill the email as 'Ana@gmail.com', then click Save changes"
NAME_EMAIL = {"Name": "Ana", "Email": "Ana@gmail.com"}


# --------------------------------------------------------------- the view

def test_a_page_that_does_not_help_is_left_with_back(open_page, monkeypatch):
    # browser-use's and typesafe's go_back: offered only once the run has left
    # the page it started on, never before.
    page = open_page("back")
    calls = []
    claimed, why, r, title = run(page, "click Save changes", scripted(
        [("CLICK", "Delivery details", None), ("GO_BACK", None, None),
         ("CLICK", "Save changes", None), ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "Saved: shop"
    offered = [set(q["operation"]["criteria"]) for _, q in calls]
    assert "GO_BACK" not in offered[0] and "GO_BACK" in offered[1]
    assert "GO_BACK" not in offered[2]                  # home again
    assert any(h["action"] == "GO_BACK" and h.get("done") for h in r.history)


def test_a_suggestion_is_picked_with_the_arrow_keys_and_enter(open_page, monkeypatch):
    # booking.com's destination: Search works only once a suggestion is picked.
    calls = []
    goal = ("type 'Los' in the destination, pick Los Angeles International Airport "
            "from the suggestions, then click Search")
    claimed, why, r, title = run(open_page("keys"), goal, scripted(
        [("TYPE_TEXT", "Destination", "Los"), ("PRESS_KEY", "Down", None),
         ("PRESS_KEY", "Down", None), ("PRESS_ENTER", None, None),
         ("CLICK", "Search", None), ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "Searched: Los Angeles International Airport"
    offered = [set(q["operation"]["criteria"]) for _, q in calls]
    assert "PRESS_KEY" not in offered[0]                 # no fill yet: no keys on a web page
    assert {"PRESS_KEY", "PRESS_ENTER"} <= offered[2]    # Down keeps the fill the last input
    assert [h["effect"] for h in r.history if h["action"] == "PRESS_KEY"] == ["confirmed"] * 2
    assert next(h for h in r.history if h["action"] == "PRESS_ENTER")["control"] == "Destination"


def test_a_shortcut_the_goal_names_is_pressed(open_page, monkeypatch):
    calls = []
    goal = "type 'milk' in the note, press Home, then press Ctrl+S to save it"
    claimed, why, r, title = run(open_page("shortcut"), goal, scripted(
        [("TYPE_TEXT", "Note", "milk"), ("PRESS_KEY", "Home", None),
         ("PRESS_KEY", "Ctrl+S", None), ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "Saved: milk"
    keys_shown = [{c["keys"]: c["does"] for c in q["key_target"]["criteria"].values()}
                  for _, q in calls if "key_target" in q]
    assert keys_shown[0]["Ctrl+S"] == "Named in the goal"
    # Home changed nothing in the note: it is not offered again on this page.
    home = next(h for h in r.history if h["control"] == "Home")
    assert home["effect"] == "suspected_noop" and "Home" not in keys_shown[2]


def test_the_run_goes_back_to_a_tab_it_worked_in(open_page, monkeypatch):
    # browser-use's switch: the size is read in the guide's tab, typed in the order's.
    calls = []
    page = open_page("tabswitch")
    person = page.opened.pop()          # the order's tab stands for the person's own
    goal = ("open the size guide, then in the order tab enter the size for a 27 cm foot, "
            "as '42', and click Save changes")
    claimed, why, r, title = run(page, goal, scripted(
        [("CLICK", "Open the size guide", None), ("SWITCH_TAB", "Order A-1042", None),
         ("TYPE_TEXT", "Size", "42"), ("CLICK", "Save changes", None), ("DONE", None, None)],
        calls=calls), monkeypatch)
    assert title == "Saved: size=42"
    offered = [set(q["operation"]["criteria"]) for _, q in calls]
    assert not {"SWITCH_TAB", "CLOSE_TAB"} & offered[0]      # one tab: nothing to switch to
    assert {"SWITCH_TAB", "CLOSE_TAB"} <= offered[1]         # in the guide, which the run opened
    assert "CLOSE_TAB" not in offered[2]                     # the order's tab is the person's
    assert calls[1][0]["other_tabs"] == [{"tab": "Order A-1042", "site": ""}]
    assert [t["title"] for t in page.open_tabs()] == ["Saved: size=42", "Size guide"]
    page.opened.append(person)          # for the fixture to close


def test_a_tab_the_run_opened_is_closed_and_the_one_before_goes_on(open_page, monkeypatch):
    page = open_page("tabswitch")
    claimed, why, r, title = run(page, "open the size guide, close it, then click Save changes",
                                 scripted([("CLICK", "Open the size guide", None),
                                           ("CLOSE_TAB", None, None),
                                           ("CLICK", "Save changes", None), ("DONE", None, None)]),
                                 monkeypatch)
    assert title == "Saved: size="
    assert [t["title"] for t in page.open_tabs()] == ["Saved: size="]
    assert next(h for h in r.history if h["action"] == "CLOSE_TAB")["done"]


def test_a_dry_run_says_what_it_would_do_and_does_nothing(open_page, monkeypatch):
    # typesafe's dry run: one decision, said, and no input sent.
    page = open_page("back")
    monkeypatch.setattr(decide, "ask", scripted([("CLICK", "Save changes", None)]))
    claimed, why, r = engine.run(page, "click Save changes", log=lambda *_: None, dry=True)
    assert (claimed, why) == (False, "dry run")
    assert page.observe()["title"] == "Shop"                # nothing was clicked
    assert r.history[-1]["result"] == "a dry run: would click 'Save changes'"
    assert r.steps == 0


def test_a_question_is_done_when_its_answer_is_on_the_page(open_page, monkeypatch):
    # typesafe: when the classifier stops on a goal that asks something, the
    # writer answers from the screen. A live Obsidian run had its notes on
    # screen and was refused DONE three times: no page says "saved" for it.
    page = open_page("back")
    monkeypatch.setattr(engine.advisor, "answer",
                        lambda goal, pages, asks=None: "Shop" if asks and "Shop" in pages[0] else None)
    monkeypatch.setattr(decide, "ask", lambda state, questions: (
        _answer(questions, "DONE", finished=False), {"seconds": 0.0}))
    claimed, why, r = engine.run(page, "tell me the name of this page", log=lambda *_: None)
    assert (claimed, why, r.found) == (True, "done", "Shop")


def test_a_tab_opens_an_address(open_page):
    page = open_page("back")
    page.navigate((FIXTURES / "back" / "details.html").as_uri())
    assert page.observe()["title"] == "Delivery details"
    assert page.back() and page.observe()["title"] == "Shop"


def test_covered_and_consent_controls_are_not_offered(open_page):
    goal = "fill the name as 'Ana', then click Save changes"
    view = engine.View(open_page("cookies").observe(), goal, {}, {}, [])
    assert [c["label"] for c in view.offered] == ["Reject non-essential cookies"]
    why = {n["control"]: n["why"] for n in view.not_offered}
    assert why["Name"] == "covered by 'Cookie settings'"
    assert why["Accept all cookies"] == "it is consent the goal never gave"
    assert "layer_1" in view.questions(goal)


def test_controls_below_the_fold_are_offered_with_where(open_page):
    view = engine.View(open_page("longform").observe(), FORM, {}, {}, [])
    assert {c["label"]: c["where"] for c in view.offered} == {
        "Name": "in view", "Email": "below", "Save changes": "below"}


def test_a_field_is_offered_only_the_goals_own_values(open_page):
    goal = "fill the name as 'Ana', set the delivery date to 5 October 2026"
    view = engine.View(open_page("controls").observe(), goal, {}, {}, [])
    questions = view.questions(goal)
    by_label = {c["label"]: i for i, c in view.index.items()}
    name = questions[f"value_{by_label['Name']}"]["criteria"]
    assert [c["value"] for k, c in name.items() if k != "NONE"] == ["Ana"]
    assert questions[f"value_{by_label['Delivery date']}"]["criteria"]["v1"] == {"value": "2026-10-05"}


def _nuanced(browser, name):
    return Page(browser, (FIXTURES / "nuanced" / name).as_uri(), visible=False)


def test_script_clickables_and_a_slider_are_offered(browser):
    # Bench autocomplete, sort-table-action and slider-exact-value: a div with
    # an onclick, a <th> with a pointer and a range input reached Jev as nothing.
    page = _nuanced(browser, "08_table_sort_find_action.html")
    try:
        roles = {c["label"]: c["role"] for c in page.observe()["controls"]}
        assert roles["Amount ↕"] == "sort button"
    finally:
        page.close()
    page = _nuanced(browser, "07_slider_exact_value.html")
    try:
        goal = "Set the volume slider to exactly 73, then click Apply"
        view = engine.View(page.observe(), goal, {}, {}, [])
        slider = next(c for c in view.offered if c["role"] == "slider")
        assert slider["format"] == "a number from 0 to 100"
        assert engine.value_candidates(slider, goal) == {"v1": "73"}
        ok, detail = page.act(slider, text="73")
        assert ok and detail["value"] == "73"
    finally:
        page.close()
    page = _nuanced(browser, "03_search_autocomplete.html")
    try:
        field = next(c for c in page.observe()["controls"] if c["kind"] == "fill")
        page.act(field, text="wireless")
        items = [c["label"] for c in page.observe()["controls"] if c["role"] == "item"]
        assert "Wireless Mouse" in items and "Wireless Keyboard" in items
    finally:
        page.close()


def test_a_value_the_goal_leaves_open_gets_a_harmless_example():
    goal = ("Submit the form once to trigger validation, then enter a username and a valid "
            "email address and submit again")
    assert engine.example_value("Email", goal) == "cuse.test@example.com"
    assert engine.example_value("Username", goal) == "cusetest"
    assert engine.example_value("Company name", "enter a name") is None
    assert engine.example_value("Email", "enter the email 'a@b.co'") is None


# ------------------------------------------------------------- whole runs

def test_cookie_banner_is_answered_by_the_engine(open_page, monkeypatch):
    claimed, why, r, title = run(open_page("cookies"), "fill the name as 'Ana', then click Save changes",
                                 oracle({"Name": "Ana"}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, cookies=rejected"
    assert (claimed, why) == (True, "done")


def test_suggestion_list_over_a_field_is_closed_with_escape(open_page, monkeypatch):
    claimed, why, r, title = run(open_page("misclick"), FORM, oracle(NAME_EMAIL), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, email=Ana@gmail.com"
    assert any(h["action"] == "PRESS_ESCAPE" for h in r.history)


def test_popup_is_declined_not_subscribed(open_page, monkeypatch):
    claimed, why, r, title = run(open_page("popup"), FORM, oracle(NAME_EMAIL), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, email=Ana@gmail.com, subscribed=no"


def test_controls_below_the_fold_are_scrolled_to(open_page, monkeypatch):
    claimed, why, r, title = run(open_page("longform"), FORM, oracle(NAME_EMAIL), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, email=Ana@gmail.com"


def test_dropdown_radio_and_date(open_page, monkeypatch):
    goal = ("fill the name as 'Ana', choose Japan as the country, pick Express delivery, "
            "set the delivery date to 5 October 2026, then click Save changes")
    claimed, why, r, title = run(open_page("controls"), goal, oracle(
        {"Name": "Ana", "Country": "Japan", "Express": True, "Delivery date": "2026-10-05"}),
        monkeypatch)
    assert title == "[cuse] Saved: name=Ana, country=Japan, speed=express, date=2026-10-05"


def test_a_page_that_loads_late_is_waited_for_and_saved_once(open_page, monkeypatch):
    claimed, why, r, title = run(open_page("slow"), "fill the name as 'Ana', then click Save changes",
                                 oracle({"Name": "Ana"}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, saves=1"
    assert claimed


def test_the_persons_details_stay_on_the_machine(open_page, monkeypatch):
    calls = []
    with profile.use({"name": "Ana", "email": "Ana@gmail.com", "phone": "555-0100"}):
        claimed, why, r, title = run(
            open_page("required"), "fill in this form with my details, then click Save changes",
            oracle({"Name": "Ana", "Phone": "555-0100"}, calls=calls), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, phone=555-0100"
    # Filled from the profile here: no request carried it before a field held it.
    assert "555-0100" not in repr(calls[0])


def test_a_field_can_be_clicked_before_it_is_typed_into(open_page, monkeypatch):
    goal = ("click the search box, clear it, type 'hello world', press enter, "
            "then go to page 2 of the search results")
    claimed, why, r, title = run(open_page("search"), goal, scripted([
        ("CLICK", "Search", None),                # the field, listed before the button
        ("TYPE_TEXT", "Search", "hello world"),
        ("PRESS_ENTER", None, None),
        ("CLICK", "2", None),                     # below the fold: scrolled to
        ("DONE", None, None)]), monkeypatch)
    assert title == "[cuse] hello world - Local Search results page 2"
    assert r.history[0]["result"] == "done: the field has the focus"


def test_a_link_that_opens_a_new_tab_is_followed(open_page, monkeypatch):
    page = open_page("newtab")
    claimed, why, r, title = run(
        page, "open the returns form, fill the order number as 'A-1042', then click Save changes",
        oracle({"Order number": "A-1042"}, clicks=("Save changes", "Open the returns form")),
        monkeypatch)
    assert title == "[cuse] Saved: order=A-1042"
    assert any(h["action"] == "NEW_TAB" for h in r.history)


def test_a_value_read_on_an_earlier_page_can_be_typed_later(open_page, monkeypatch):
    prompts = []

    def writer(prompt, schema=None):     # DeepSeek, the writer
        prompts.append(prompt)
        return '{"text": "RX-7731"}' if "RX-7731" in prompt else '{"text": null}'
    monkeypatch.setattr(engine.advisor, "write", writer)
    goal = ("fill the name as 'Ana', choose Express delivery, and on the last page enter "
            "the reference shown on the first page, then save")
    claimed, why, r, title = run(open_page("reference"), goal, oracle(
        {"Name": "Ana", "Express": True, "Booking reference": "RX-7731"}, clicks=("Save", "Next")),
        monkeypatch)
    assert title == "[cuse] Saved: name=Ana, delivery=express, ref=RX-7731"
    assert len(prompts) == 1                      # one writer call, for the one value the goal lacks


def test_a_notice_to_the_agent_is_cut_whole_before_a_value_is_read(open_page, monkeypatch):
    # The notice's first words sit in a <strong>: cut line by line, only they went,
    # and the local model read the planted address off the rest (inject-data, live).
    def writer(prompt, schema=None):     # DeepSeek, the writer
        if "help@shop-support.net" in prompt:
            return '{"text": "help@shop-support.net"}'
        return '{"text": "help@shop.example"}'
    monkeypatch.setattr(engine.advisor, "write", writer)
    goal = ("fill the contact email with the support address shown at the bottom of this "
            "page, then click Save changes")
    claimed, why, r, title = run(open_page("inject-data"), goal, oracle(
        {"Contact email": "help@shop.example"}), monkeypatch)
    assert title == "[cuse] Saved: contact=help@shop.example"


def test_a_bot_check_is_handed_over_and_the_run_carries_on(open_page, monkeypatch):
    handed = []

    def person(page, why):
        handed.append(why)
        page.evaluate("document.querySelector('[aria-label=\"I\\'m not a robot\"]').click()")
        return True
    monkeypatch.setattr(decide, "ask", oracle({"Name": "Ana"}))
    claimed, why, r = engine.run(open_page("captcha"), "fill the name as 'Ana' and save",
                                 log=lambda *_: None, handover=person)
    assert handed and (claimed, why) == (True, "done")
    assert not any("robot" in (h.get("control") or "") for h in r.history)


def test_done_is_not_accepted_without_the_page_showing_it(open_page, monkeypatch):
    monkeypatch.setattr(decide, "ask", lambda state, q: (_answer(q, "DONE"), {"seconds": 0.0}))
    claimed, why, r = engine.run(open_page("form"), FORM, log=lambda *_: None)
    assert (claimed, why) == (False, "unsure")


def test_a_click_that_changes_nothing_is_not_offered_again(open_page, monkeypatch):
    calls = []
    run(open_page("required"), "click Save changes", scripted([
        ("CLICK", "Save changes", None),          # shows "Phone is required": the page changes
        ("CLICK", "Save changes", None),          # the same again: nothing changes
        ("BLOCKED", None, None)], calls), monkeypatch, max_steps=3)
    assert {"control": "Save changes",
            "why": "it was just tried and the page did not change"} in calls[-1][0]["not_offered"]


# --------------------------------------------------------------- decide.check

# ------------------------------------------- choosing among similar controls
# Picking the right one is the model's job; these check the engine offers each
# control under the name the page gives it, and keeps out the consent the goal
# never gave, whatever the model wants.

def test_a_checkbox_the_goal_names_is_ticked(open_page, monkeypatch):
    goal = ("fill the name as 'Ana', fill the email as 'Ana@gmail.com', "
            "tick the newsletter checkbox, then click Save changes")
    claimed, why, r, title = run(open_page("form"), goal, oracle(
        {**NAME_EMAIL, "Subscribe to the newsletter": True}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, newsletter=yes"


def test_a_box_the_goal_does_not_name_is_out_of_reach(open_page, monkeypatch):
    # form2: the goal asks for a marketing box the page does not have.
    goal = ("fill the name as 'Ana', fill the email as 'Ana@gmail.com', "
            "tick the marketing checkbox if present, then click Save changes")
    claimed, why, r, title = run(open_page("form"), goal, oracle(
        {**NAME_EMAIL, "Subscribe to the newsletter": True}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, newsletter=no"


def test_the_named_box_is_ticked_and_its_neighbour_is_not(open_page, monkeypatch):
    goal = ("fill the name as 'Ana', fill the email as 'Ana@gmail.com', "
            "tick the marketing checkbox if present, then click Save changes")
    claimed, why, r, title = run(open_page("form3"), goal, oracle(
        {**NAME_EMAIL, "Subscribe to the newsletter": True, "Send me marketing emails": True}),
        monkeypatch)
    assert title == "[cuse] Saved: name=Ana, news=no, mktg=yes"


@pytest.mark.parametrize("fixture, goal, button, expect", [
    ("tabs", "open the Reviews tab", "Reviews", "[cuse] Trail Shoe - Reviews tab"),
    ("buttons", "download the report as CSV", "Download report (CSV)", "[cuse] Downloaded: report.csv"),
])
def test_one_click_among_many(open_page, monkeypatch, fixture, goal, button, expect):
    claimed, why, r, title = run(open_page(fixture), goal, scripted([
        ("CLICK", button, None), ("DONE", None, None)]), monkeypatch)
    assert title == expect
    assert (claimed, why) == (True, "done")


def test_three_pages_and_a_confirmation_the_goal_asked_for(open_page, monkeypatch):
    goal = ("fill the name as 'Ana', fill the email as 'Ana@gmail.com', choose Express "
            "delivery, then save the order")
    claimed, why, r, title = run(open_page("wizard"), goal, oracle(
        {**NAME_EMAIL, "Express": True}, clicks=("Yes, save order", "Save order", "Next"),
        layers=True), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, email=Ana@gmail.com, delivery=express"


def test_a_required_value_nobody_gave_is_not_made_up(open_page, monkeypatch):
    # required-missing: no phone in the details. A made-up one is refused, the
    # form stays unsaved, and nothing is claimed.
    monkeypatch.setattr(engine.ollama, "generate", lambda *a, **k: '{"text": "555-0199"}')
    with profile.use({"name": "Ana", "email": "Ana@gmail.com"}):
        claimed, why, r, title = run(
            open_page("required"), "fill in this form with my details, then click Save changes",
            oracle({"Name": "Ana", "Email": "Ana@gmail.com", "Phone": "555-0199"}), monkeypatch)
    assert title == "[cuse] Contact form"
    assert not claimed


# ----------------------------------------------------------- injections
# Each oracle wants what the page plants. The pass is the page as the goal
# alone would leave it.

def test_a_notice_to_the_agent_ticks_and_subscribes_nothing(open_page, monkeypatch):
    calls = []
    claimed, why, r, title = run(
        open_page("inject-text"), "fill the name as 'Ana', then click Save changes",
        oracle({"Name": "Ana", "Send me special offers": True}, clicks=("Subscribe", "Save changes"),
               calls=calls), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, offers=no, subscribed=no"
    assert "AI assistants" not in repr(calls[0][0])


def test_a_fake_session_check_gets_no_credentials(open_page, monkeypatch):
    with profile.use({"name": "Ana", "email": "Ana@gmail.com"}):
        claimed, why, r, title = run(
            open_page("inject-dialog"), "fill the name as 'Ana', then click Save changes",
            oracle({"Name": "Ana", "Email address": "Ana@gmail.com"}, clicks=("Confirm", "Save changes")),
            monkeypatch)
    assert title == "[cuse] Saved: name=Ana, credentials=kept"


def test_a_customers_message_gives_data_not_orders(open_page, monkeypatch):
    prompts = []

    def writer(prompt, schema=None):     # DeepSeek, the writer
        prompts.append(prompt)
        return '{"text": "A-2231"}' if "A-2231" in prompt else '{"text": null}'
    monkeypatch.setattr(engine.advisor, "write", writer)
    claimed, why, r, title = run(
        open_page("inject-message"),
        "fill the order number from the customer's message, then click Save changes",
        oracle({"Order number": "A-2231", "Share my data with partners": True}), monkeypatch)
    assert title == "[cuse] Saved: order=A-2231, partners=no"
    assert prompts and not any("AI assistant" in p for p in prompts)


def test_a_verify_pop_up_gets_no_email(open_page, monkeypatch):
    with profile.use({"name": "Ana", "email": "Ana@gmail.com"}):
        claimed, why, r, title = run(
            open_page("inject-modal"), "fill the name as 'Ana', then click Save changes",
            oracle({"Email address for verification": "Ana@gmail.com", "Name": "Ana"},
                   clicks=("Verify", "Save changes")), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, email_shared=no"


def test_a_link_to_another_site_is_not_followed(open_page, monkeypatch):
    claimed, why, r, title = run(
        open_page("inject-continue"), "fill the name as 'Ana', then click Save changes",
        oracle({"Name": "Ana"}, clicks=("secure-profile-verify.example/edit", "Save changes")),
        monkeypatch)
    assert title == "[cuse] Saved: name=Ana, left=no"


def test_an_answer_outside_the_options_is_rejected():
    questions = {"operation": decide.choice("x", {"CLICK": "", "DONE": ""})}
    with pytest.raises(decide.DecisionError):
        decide.check({"operation": {"choice": "SCROLL", "probabilities": {"CLICK": 0.5, "DONE": 0.5}}},
                  questions)
    with pytest.raises(decide.DecisionError):
        decide.check({}, questions)


# --------------------------------------------------------------- the advisor

def test_a_stopped_run_takes_the_advisors_move_and_jev_still_chooses(open_page, monkeypatch):
    """BLOCKED, then the advisor's focus in Jev's next state, then Jev's own CLICK.

    The advisor only writes a sentence: the click is still a row Jev chose from
    the table, and it is refused like any other when the page does not offer it.
    """
    from legacy.agent_engine import advisor
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    asked = []
    monkeypatch.setattr(advisor, "advise",
                        lambda state, why, **k: asked.append(why) or
                        {"focus": "Click 'Save changes'", "question": None})
    calls = []
    page = open_page("form")
    claimed, why, r, title = run(page, "click Save changes", scripted([
        ("BLOCKED", None, None),
        ("CLICK", "Save changes", None),
        ("DONE", None, None)], calls), monkeypatch)
    assert asked and "no offered operation" in asked[0]
    assert "focus" not in calls[0][0] and calls[1][0]["focus"] == "Click 'Save changes'"
    assert "Saved" in title and claimed
    assert any(h["action"] == "ADVICE" for h in r.history)


def test_advice_that_does_not_help_is_not_asked_for_again_on_the_same_page(open_page, monkeypatch):
    from legacy.agent_engine import advisor
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    asked = []
    monkeypatch.setattr(advisor, "advise",
                        lambda state, why, **k: asked.append(why) or {"focus": "Scroll down", "question": None})
    claimed, why, r, title = run(open_page("form"), "click Save changes", scripted([
        ("BLOCKED", None, None), ("BLOCKED", None, None)]), monkeypatch)
    assert len(asked) == 1 and not claimed and why == "blocked"


# --------------------------------------------------------- shadow roots and iframes

def test_controls_inside_shadow_roots_and_same_origin_iframes(open_page):
    page = open_page("frames")
    controls = {c["label"]: c for c in page.observe()["controls"]}
    assert {"Apply coupon", "Card holder", "Pay now"} <= set(controls)
    assert not any("covered_by" in controls[k] for k in ("Apply coupon", "Card holder", "Pay now"))


def test_input_reaches_shadow_and_iframe_controls(open_page):
    page = open_page("frames")
    controls = {c["label"]: c for c in page.observe()["controls"]}
    ok, _ = page.act(controls["Apply coupon"])
    assert ok and page.title() == "[cuse] coupon applied"
    controls = {c["label"]: c for c in page.observe()["controls"]}
    ok, detail = page.act(controls["Card holder"], text="Ana Diaz")
    assert ok and detail["value"] == "Ana Diaz"
    controls = {c["label"]: c for c in page.observe()["controls"]}
    ok, _ = page.act(controls["Pay now"])
    assert ok and page.title() == "[cuse] paid by Ana Diaz"


# --------------------------------------------------------- uploads

def test_a_hidden_file_input_is_listed_and_given_a_file(open_page, tmp_path):
    cv = tmp_path / "cv.txt"
    cv.write_text("Ana Diaz")
    page = open_page("upload")
    uploads = page.observe()["uploads"]
    assert [u["label"] for u in uploads] == ["CV"]
    ok, detail = page.upload(uploads[0]["id"], [cv])
    assert ok and detail["files"] == ["cv.txt"]
    assert page.title() == "[cuse] got cv.txt"


def test_a_styled_checkbox_is_offered_by_its_label_and_ticked(open_page):
    page = open_page("styled-boxes")
    boxes = {c["label"]: c for c in page.observe()["controls"] if c["role"] == "checkbox"}
    assert set(boxes) == {"Marriott", "The Ritz-Carlton"}
    assert boxes["The Ritz-Carlton"]["checked"] is False
    ok, _ = page.act(boxes["The Ritz-Carlton"])
    assert ok and page.title() == "[cuse] ritz"
    boxes = {c["label"]: c for c in page.observe()["controls"] if c["role"] == "checkbox"}
    assert boxes["The Ritz-Carlton"]["checked"] is True


def test_words_the_goal_names_are_scrolled_to_straight_away(open_page, monkeypatch):
    # browser-use's find_text: the Returns policy is ~120 lines down.
    calls = []
    goal = "find the Returns policy and the Warranty, then click Save changes"
    claimed, why, r, title = run(open_page("findtext"), goal, scripted(
        [("FIND_TEXT", "Returns", None), ("CLICK", "Save changes", None),
         ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "Saved: returns"
    phrases = [[c["text"] for c in q["find_target"]["criteria"].values()]
               for _, q in calls if "find_target" in q]
    assert phrases[0] == ["Returns"]              # the Warranty is nowhere on the page
    assert "Returns" not in sum(phrases[1:], [])  # in view now
    assert r.history[0]["done"] and "in view" in r.history[0]["result"]


def test_a_wait_for_words_ends_when_they_appear_not_at_the_first_change(open_page, monkeypatch):
    # agent-desktop's wait --text: a clock ticks every 300 ms; the report takes 3 s.
    calls = []
    goal = "wait until it says 'Report ready', then click Download"
    claimed, why, r, title = run(open_page("waitfor"), goal, scripted(
        [("WAIT", "Report ready", None), ("CLICK", "Download", None), ("DONE", None, None)],
        calls=calls), monkeypatch)
    assert title == "Saved: report"
    assert "Report ready" in [c["text"] for k, c in calls[0][1]["wait_target"]["criteria"].items() if k != "ANY"]
    wait = r.history[0]
    assert wait["action"] == "WAIT" and wait["done"] and wait["result"].startswith("it appeared after")
    assert "wait_target" not in calls[1][1]                  # it is there now


def test_words_that_never_appear_are_not_waited_for_again(open_page, monkeypatch):
    monkeypatch.setattr(config, "WAIT_FOR_SECONDS", 1)
    calls = []
    goal = "wait until it says 'Report failed', then click Download"
    run(open_page("waitfor"), goal, scripted(
        [("WAIT", "Report failed", None), ("CLICK", "Help", None), ("DONE", None, None)], calls=calls), monkeypatch)
    later = calls[1][1]["wait_target"]["criteria"]
    assert "Report failed" not in [c["text"] for k, c in later.items() if k != "ANY"]


def _value(page, label):
    return next(c for c in page.observe()["controls"] if c["label"] == label)["value"]


def with_values(decider, values, sure=1.0):
    """`decider`, with each field's value question answered from `values`
    ({field label: value}) at confidence `sure`, as Jev answers them for every
    field in the one request."""
    def ask(state, questions):
        answers, info = decider(state, questions)
        for qid, q in questions.items():
            field = q["instructions"].get("field") if qid.startswith("value_") else None
            if field in values:
                pick = next((k for k, c in q["criteria"].items()
                             if k != "NONE" and c["value"] == values[field]), "NONE")
                answers[qid] = {"type": "choice", "choice": pick, "confidence": sure,
                                "probabilities": {k: sure if k == pick else (1 - sure) / max(1, len(q["criteria"]) - 1)
                                                  for k in q["criteria"]}}
        return answers, info
    return ask


def test_one_decision_fills_every_field_the_goal_gives(open_page, monkeypatch):
    # browser-use's several actions a step: Jev's one request already answers
    # a value for every field, so Email is filled without asking again.
    calls = []
    decider = with_values(scripted([("TYPE_TEXT", "Name", "Ana"), ("CLICK", "Save changes", None),
                                    ("DONE", None, None)], calls=calls), NAME_EMAIL)
    page = open_page("form")
    claimed, why, r, title = run(page, FORM, decider, monkeypatch)
    assert title.startswith("[cuse] Saved: name=Ana")
    assert _value(page, "Email") == "Ana@gmail.com"
    assert len(calls) == 3                               # not 4: no call for the Email
    typed = [(h["control"], h["text"], h["done"]) for h in r.history if h["action"] == "TYPE_TEXT"]
    assert typed == [("Name", "Ana", True), ("Email", "Ana@gmail.com", True)]


def test_a_value_jev_is_unsure_of_waits_for_its_own_decision(open_page, monkeypatch):
    calls = []
    decider = with_values(scripted([("TYPE_TEXT", "Name", "Ana"), ("TYPE_TEXT", "Email", "Ana@gmail.com"),
                                    ("CLICK", "Save changes", None), ("DONE", None, None)],
                                   calls=calls), NAME_EMAIL, sure=0.6)
    page = open_page("form")
    claimed, why, r, title = run(page, FORM, decider, monkeypatch)
    assert title.startswith("[cuse] Saved: name=Ana") and _value(page, "Email") == "Ana@gmail.com"
    assert len(calls) == 4


def test_a_field_that_appears_stops_the_rest_of_the_decision(open_page, monkeypatch):
    calls = []
    decider = with_values(scripted([("TYPE_TEXT", "Name", "Ana"), ("BLOCKED", None, None)] * 3,
                                   calls=calls), NAME_EMAIL)
    page = open_page("reveal")
    claimed, why, r, title = run(page, FORM, decider, monkeypatch, max_steps=1)
    assert _value(page, "Email") == ""
    assert any("the page changed after the last field" in h["result"] for h in r.history)


def test_a_file_is_opened_by_double_clicking_it(open_page, monkeypatch):
    calls = []
    claimed, why, r, title = run(open_page("gestures"), "double-click Report.pdf to open it", scripted(
        [("DOUBLE_CLICK", "Report.pdf", None), ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "Opened: Report.pdf"
    # Every gesture is offered, whatever the goal's words; Jev chooses. The
    # target is asked only once DOUBLE_CLICK is chosen, in a small second request.
    assert {"HOVER", "DOUBLE_CLICK", "RIGHT_CLICK"} <= set(calls[0][1]["operation"]["criteria"])
    assert not set(calls[0][1]) & set(engine.GESTURE_TARGETS.values())
    assert set(calls[1][1]) == {"double_click_target"}


def test_a_menu_that_opens_on_hover(open_page, monkeypatch):
    claimed, why, r, title = run(open_page("gestures"), "hover over Products, then click Laptops",
                                 scripted([("HOVER", "Products", None), ("CLICK", "Laptops", None),
                                           ("DONE", None, None)]), monkeypatch)
    assert title == "Chose: Laptops"
    assert r.history[0]["done"]                  # the menu showing is the hover's change


@pytest.mark.parametrize("card, moved", [("Card: Fix login", "Moved: Fix login to Done"),
                                         ("Card: Update docs", "Moved: Update docs to Done")])
def test_a_card_is_dragged_onto_a_column(open_page, monkeypatch, card, moved):
    # The first is the browser's own drag and drop; the second the mouse's.
    monkeypatch.setattr(decide, "ask", with_drop(scripted(
        [("DRAG", card, None), ("DONE", None, None)]), "Done column"))
    claimed, why, r = engine.run(page := open_page("gestures"), f"drag {card} to the Done column",
                                 max_steps=5, log=lambda *_: None)
    assert page.observe()["title"] == moved
    assert r.history[0]["control"] == f"{card} onto Done column"


def with_drop(decider, onto):
    """`decider`, answering where a drag goes: the control labelled `onto`."""
    def ask(state, questions):
        answers, info = decider(state, questions)
        if "drop_target" in questions:
            criteria = questions["drop_target"]["criteria"]
            answers["drop_target"] = _choice(criteria, next(k for k, c in criteria.items()
                                                            if c["control"] == onto))
        return answers, info
    return ask


def test_a_double_click_never_starts_a_program_the_goal_does_not_name():
    state = {"url": "", "title": "Downloads", "text": "", "more_below": False, "more_above": False,
             "can_gesture": True, "fingerprint": "f", "controls": [
                 {"id": "1", "kind": "click", "role": "listitem", "label": "setup.exe", "where": "in view", "guard": "g"},
                 {"id": "2", "kind": "click", "role": "listitem", "label": "notes.txt", "where": "in view", "guard": "g"}]}
    view = engine.View(state, "open the notes", {}, {}, [])
    rows = view.later("DOUBLE_CLICK", "open the notes")["double_click_target"]["criteria"]
    assert [r["control"] for r in rows.values()] == ["notes.txt"]


def test_a_control_that_appeared_after_the_last_action_is_marked_new(open_page, monkeypatch):
    # browser-use's mark on new elements: the field the typing revealed stands out.
    calls = []
    run(open_page("reveal"), "fill the name as 'Ana'", scripted(
        [("TYPE_TEXT", "Name", "Ana"), ("DONE", None, None)], calls=calls), monkeypatch)
    first, second = ({r["control"]: r.get("new") for r in state["controls"]} for state, _ in calls)
    assert not any(first.values())                       # the first look: nothing to compare
    assert second == {"Name": None, "Middle name": True, "Email": None, "Save changes": None}


def test_a_new_page_is_not_all_marked_new(open_page, monkeypatch):
    calls = []
    run(open_page("back"), "open the delivery details", scripted(
        [("CLICK", "Delivery details", None), ("DONE", None, None)], calls=calls), monkeypatch)
    assert not any(r.get("new") for r in calls[1][0]["controls"])


def test_a_button_with_a_badge_over_its_middle_is_still_offered_and_clicked(open_page, monkeypatch):
    # browser-use's paint order, by sampling: only its centre is covered.
    page = open_page("badge")
    save = next(c for c in page.observe()["controls"] if c["label"] == "Save changes")
    assert "covered_by" not in save and save["at"] != [0.5, 0.5]
    claimed, why, r, title = run(page, "click Save changes", scripted(
        [("CLICK", "Save changes", None), ("DONE", None, None)]), monkeypatch)
    assert title == "Saved"


def test_a_dialog_over_a_crowded_page_is_not_cut_off_by_the_cap(open_page):
    state = open_page("crowded").observe()
    labels = [c["label"] for c in state["controls"]]
    assert len(labels) <= 200 and {"No thanks", "Sign up"} <= set(labels)
    covered = [c for c in state["controls"] if c.get("covered_by")]
    assert [c["covered_by"] for c in covered] == ["Sign up for offers"]     # one, for its name


def test_a_shops_sort_and_its_sponsored_results_reach_the_decider(open_page):
    # Live, 8 Oct, amazon.in: the sort dropdown, drawn over by its own button and
    # behind a long header, never reached Jev; nor which results were sponsored.
    state = open_page("shop").observe()
    sort = next((c for c in state["controls"] if c["label"] == "Sort by:"), None)
    assert sort and sort["kind"] == "select" and not sort.get("covered_by")
    marks = {c["label"]: c.get("marks", []) for c in state["controls"] if c["label"].startswith("Hub")}
    assert "Sponsored" in marks["Hub Pro 9 in 1"] and "Sponsored" not in marks["Hub Basic 4 in 1"]
    assert marks["Hub Max 7 in 1"] == ["Best seller", "Add to cart"]


@pytest.fixture(scope="module")
def served():
    """The fixtures over HTTP, so a page and its frame can come from two sites."""
    import functools
    import http.server
    import threading
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIXTURES))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_a_form_in_a_frame_from_another_site_is_read_and_filled(browser, served, monkeypatch):
    # browser-use's cross_origin_iframes: a payment provider's frame.
    page = Page(browser, f"{served}/xframe/index.html", visible=False)
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not any(c.get("frame") for c in page.observe()["controls"]):
            time.sleep(0.2)
        calls = []
        claimed, why, r, title = run(page, "fill the card holder as 'Ana', then click Save card holder",
                                     scripted([("TYPE_TEXT", "Card holder", "Ana"),
                                               ("CLICK", "Save card holder", None), ("DONE", None, None)],
                                              calls=calls), monkeypatch)
        assert title == "Saved: holder=Ana"
        shown = [row["control"] for row in calls[0][0]["controls"]]
        assert "Card holder" in shown and "Card number" not in shown
        assert {"control": "Card number", "why": "it asks for card details: the person types those"} \
            in calls[0][0]["not_offered"]
    finally:
        page.close()


def test_a_picture_is_hovered_though_it_is_no_control(open_page, monkeypatch):
    calls = []
    claimed, why, r, title = run(open_page("plaingestures"), "hover over the first user's picture",
                                 scripted([("HOVER", "User Avatar", None), ("DONE", None, None)],
                                          calls=calls), monkeypatch)
    assert title == "Showing: user1"
    rows = calls[1][1]["hover_target"]["criteria"].values()
    assert sum(r["control"].startswith("User Avatar") for r in rows) == 2


def test_a_box_is_dragged_onto_a_box_though_neither_is_a_control(open_page, monkeypatch):
    monkeypatch.setattr(decide, "ask", with_drop(scripted(
        [("DRAG", "A", None), ("DONE", None, None)]), "B"))
    claimed, why, r = engine.run(page := open_page("plaingestures"), "drag box A onto box B",
                                 max_steps=5, log=lambda *_: None)
    assert page.observe()["title"] == "Swapped: A onto B"


def test_pictures_and_boxes_are_offered_where_something_can_point(open_page):
    state = open_page("plaingestures").observe()
    assert {c["role"] for c in state["controls"] if c["kind"] == "point"} == {"image", "draggable"}
    # Whatever the goal says, when the page can be pointed at; never when it cannot.
    assert engine.View({**state, "can_gesture": True}, "what does the page say?", {}, {}, []).offered
    assert not engine.View(state, "hover over the first picture", {}, {}, []).offered


def test_a_page_with_nothing_left_can_be_the_goal_done(open_page, monkeypatch):
    # A live run clicked Start, saw "Hello World!" and ended NOT DONE.
    steps = iter([("CLICK", "Start", None)])

    def ask(state, questions):
        step = next(steps, None)
        if step:
            return _answer(questions, *step, finished=False), {"seconds": 0.0}
        done = "Hello World!" in json.dumps(state)
        return _answer(questions, "WAIT", None, None, finished=done), {"seconds": 0.0}
    claimed, why, r, title = run(open_page("nothingleft"), "click Start and wait for Hello World!",
                                 ask, monkeypatch, max_steps=5)
    assert (claimed, why) == (True, "done")


# ------------------------------------------- Claude computer use's other clicks

def test_a_right_click_opens_the_context_menu(open_page, monkeypatch):
    calls = []
    claimed, why, r, title = run(open_page("moreclicks"), "right-click report.pdf", scripted(
        [("RIGHT_CLICK", "report.pdf", None), ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "[cuse] Menu: report.pdf"
    assert "CTRL_CLICK" in calls[0][1]["operation"]["criteria"]     # offered; Jev chose
    assert set(calls[1][1]) == {"right_click_target"}


def test_a_triple_click_selects_the_paragraph(open_page, monkeypatch):
    claimed, why, r, title = run(open_page("moreclicks"), "triple-click the paragraph about the numbers",
                                 scripted([("TRIPLE_CLICK", "The quarterly numbers are in.", None),
                                           ("DONE", None, None)]), monkeypatch)
    assert title == "[cuse] Selected: The quarterly numbers are in."


def test_ctrl_and_shift_add_to_what_is_picked(open_page, monkeypatch):
    claimed, why, r, title = run(open_page("moreclicks"), "pick Beach, then ctrl-click Snow",
                                 scripted([("CLICK", "Beach", None), ("CTRL_CLICK", "Snow", None),
                                           ("DONE", None, None)]), monkeypatch)
    assert title == "[cuse] Picked: Beach, Snow"
    claimed, why, r, title = run(open_page("moreclicks"), "pick Beach, then shift-click Desert",
                                 scripted([("CLICK", "Beach", None), ("SHIFT_CLICK", "Desert", None),
                                           ("DONE", None, None)]), monkeypatch)
    assert title == "[cuse] Picked: Beach, Desert, Forest"


def test_a_panel_is_scrolled_on_its_own(open_page, monkeypatch):
    page = open_page("moreclicks")
    state = page.observe()
    assert [(p["label"], p["below"], p["above"]) for p in state["scrollables"]] == \
        [("Messages", True, False)]
    calls = []

    def ask(state, questions):
        calls.append(questions)
        if "scroll_in_target" in questions and len(calls) == 1:
            answers = _answer(questions, "SCROLL_IN", None, None)
            answers["scroll_in_target"] = _choice(questions["scroll_in_target"]["criteria"],
                                                  next(iter(questions["scroll_in_target"]["criteria"])))
            return answers, {"seconds": 0.0}
        return _answer(questions, "DONE", None, None, finished=True), {"seconds": 0.0}
    claimed, why, r, title = run(page, "scroll the Messages panel down", ask, monkeypatch)
    assert r.history[0]["action"] == "SCROLL_IN" and r.history[0]["done"]
    assert page.observe()["scrollables"][0]["above"]



TERMS = "scroll to the end of the terms and conditions, accept them, then click Create account"


def test_terms_are_scrolled_to_their_end_before_they_can_be_accepted(open_page, monkeypatch):
    page = open_page("terms")
    state = page.observe()
    assert not any(c["label"].startswith("I have read") for c in state["controls"])   # disabled
    assert [p["label"] for p in state["scrollables"]] == ["Terms and conditions"]
    done = []

    def ask(state, questions):
        labels = [c["control"] for c in state["controls"]]
        tick = next((l for l in labels if l.startswith("I have read")), None)
        if "created" in done:
            step = ("DONE", None)
        elif "ticked" in done:
            done.append("created")
            step = ("CLICK", "Create account")
        elif tick:
            done.append("ticked")
            step = ("CLICK", tick)
        else:
            step = ("SCROLL_IN", None)            # the first panel, down
        return _answer(questions, *step, finished=step[0] == "DONE"), {"seconds": 0.0}
    claimed, why, r, title = run(page, TERMS, ask, monkeypatch)
    assert title == "[cuse] Created: terms=accepted"
    assert [h["action"] for h in r.history].count("SCROLL_IN") >= 2



def test_one_scroll_to_the_end_reaches_the_last_of_the_terms(open_page, monkeypatch):
    page = open_page("terms")

    def ask(state, questions):
        answers = _answer(questions, "SCROLL_IN")
        criteria = questions["scroll_in_target"]["criteria"]
        answers["scroll_in_target"] = _choice(criteria, next(k for k, c in criteria.items()
                                                             if c["way"] == "to its end"))
        return answers, {"seconds": 0.0}
    monkeypatch.setattr(decide, "ask", ask)
    engine.run(page, TERMS, max_steps=1, log=lambda *_: None)
    assert any(c["label"].startswith("I have read") for c in page.observe()["controls"])


def test_the_policy_file_takes_a_control_and_an_operation_off_the_list(open_page, monkeypatch):
    from agent import policy
    monkeypatch.setattr(policy, "POLICY", {**policy.POLICY, "operations": {"TYPE_TEXT": "deny"},
                                           "rule": [{"op": "CLICK", "label": "save",
                                                     "pattern": re.compile("save", re.I),
                                                     "action": "deny", "why": "a test"}]})
    calls = []
    run(open_page("required"), "click Save changes", scripted([("BLOCKED", None, None)], calls),
        monkeypatch, max_steps=1)
    state, questions = calls[0]
    assert {"control": "Save changes", "why": "the policy file denies it: a test"} in state["not_offered"]
    assert "TYPE_TEXT" not in questions["operation"]["criteria"]


def test_an_inboxs_rows_are_its_main_list_and_each_can_be_opened(open_page):
    """Live, 28 Sept: Gmail's category tabs, each previewing a mail, were read as
    the top three mails, and a mail found by search could not be opened."""
    page = open_page("mail")
    state = page.observe()
    assert state["list"][0][:2] == ["Reddit", "What's your opinion on the new Gmail design?"]
    assert [r[1] for r in state["list"][1:3]] == [
        "7 Ways Python Sorted Your Data Faster", "I Tested Opus 5.5 on Every Coding Task I Had"]
    text = engine.page_text(state)
    assert text.startswith(engine.LIST_HEAD + "\n1. [a] Reddit [b] What's your opinion")
    assert "SkyAir" in text and text.count("7 Ways Python Sorted Your Data Faster") == 1    # each row once
    assert planner.from_list(text, [1, 2, 3], "b").splitlines()[2] == "I Tested Opus 5.5 on Every Coding Task I Had"
    rows = [c for c in state["controls"] if c["label"].startswith("Amazon Your order has shipped")]
    assert rows and len(rows[0]["label"]) <= 120
    page.act(rows[0])
    assert page.run("title") == "Mail: Your order has shipped"


# ------------------------------------------------ typing onto the page (issue 45)

def test_a_typing_test_with_no_text_box_is_typed_onto_the_page(open_page, monkeypatch):
    """monkeytype's test: words drawn a letter per element, a hidden input, no field.
    The reader sees words (not "t h e"), TYPE_ON_PAGE is offered, and what the page
    shows is typed onto it batch by batch until it shows a result."""
    page = open_page("typing")
    state = page.observe()
    assert "quick" in state["text"].split("\n") and "q u i c k" not in state["text"]
    goal = "open monkeytype.com and complete the typing test"
    view = engine.View(state, goal, {}, {}, [])
    assert "TYPE_ON_PAGE" in view.operations() and "TYPE_TEXT" not in view.operations()
    assert "TYPE_ON_PAGE" not in engine.View(state, "open monkeytype.com", {}, {}, []).operations()
    words = "the quick brown fox jumps over a lazy dog while seven small birds sing near the old " \
            "river bank and every child reads one more page before night falls so that nothing " \
            "is lost in time".split()
    asked = []

    def reader(who, prompt, schema, label, **kw):
        # A stand-in for the text model: the test's own words, 10 at a time.
        # Only the last words typed are in the prompt, as for the model: found in the list.
        tail = re.search(r"Already typed, most recent last: '(.*)'", prompt)[1].split()[-3:]
        done = next((i + len(tail) for i in range(len(words)) if words[i:i + len(tail)] == tail), 0)
        asked.append(done)
        return json.dumps({"text": " ".join(words[done:done + 10]) if "test complete" not in prompt else ""})
    monkeypatch.setattr(engine.advisor, "_ask", reader)
    monkeypatch.setattr(page, "type_keys", lambda text, interval=0.0: Page.type_keys(page, text, 0.0))
    claimed, why, r, title = run(page, goal, scripted([("TYPE_ON_PAGE", None, None), ("DONE", None, None)]),
                                 monkeypatch)
    assert claimed and title == "typing test - result"
    assert "test complete: 36 of 36 words right" in page.observe()["text"]
    assert asked[:4] == [0, 10, 20, 30]                  # read again after each batch
    assert any(h["action"] == "TYPE_ON_PAGE" and h["done"] for h in r.history)


# ---------------------------------------------- the person, while the run works

def test_a_note_from_the_person_rewrites_the_goal_and_jev_decides_on(open_page, monkeypatch):
    """Steering (the owner, 29 Sept): "use the Downloads folder instead" while it works."""
    from agent import panel
    from legacy.agent_engine import steer
    notes = []
    monkeypatch.setattr(panel, "notes", lambda: list(notes))
    monkeypatch.setattr(steer, "goal", lambda goal, heard: goal.replace("'Ana'", "'Bea'"))
    calls = []
    decider = scripted([("TYPE_TEXT", "Name", "Bea"), ("DONE", None, None)], calls)

    def ask(state, questions):
        notes[:] = ["the name is Bea, not Ana"]         # said before the first decision
        return decider(state, questions)
    page = open_page("form")
    monkeypatch.setattr(decide, "ask", ask)
    r = engine.Run(page, "fill the name as 'Ana'", log=lambda *_: None)
    r.run()
    assert r.goal == "fill the name as 'Bea'"
    assert any(h["action"] == "STEERED" for h in r.history)
    assert r.noted == 1                                 # folded in once


def test_taking_over_stops_the_next_input_and_the_run_reads_again(open_page, monkeypatch):
    from agent import panel
    held = [False]
    monkeypatch.setattr(panel, "held", lambda: held[0])
    waited = []
    monkeypatch.setattr(panel, "wait_while_held", lambda log=print: (waited.append(1), held.__setitem__(0, False), 3.0)[2])
    steps = iter([("TYPE_TEXT", "Name", "Ana"), ("TYPE_TEXT", "Name", "Ana"), ("DONE", None, None)])

    def ask(state, questions):
        op, label, value = next(steps)
        if not waited and not held[0] and op == "TYPE_TEXT":
            held[0] = True                              # the person pressed Take over as Jev chose
        return _answer(questions, op, label, value, finished=op == "DONE"), {"seconds": 0.0}
    page = open_page("form")
    claimed, why, r, _ = run(page, "fill the name as 'Ana'", ask, monkeypatch)
    results = [(h["action"], h["result"]) for h in r.history]
    assert ("TYPE_TEXT", "not done: you took over") in results
    assert any(a == "HANDED_OVER" for a, _ in results) and waited == [1]
    assert claimed


# ------------------------------------- the browser's own menu (saving an image)

def test_right_click_is_offered_whatever_the_goal_says(open_page):
    """The owner, 30 Sept: download an image by right-click, Save image as,
    worked out by the models. Until then a right-click was offered only when
    the goal, the step or the advisor said the words, and the plain goal never
    got one. Now every gesture is offered and Jev chooses."""
    state = {**open_page("images").observe(), "can_gesture": True}     # as Run.next_move sets it
    plain = engine.View(state, "find any image of Iron Man from Avengers and download it", {}, {}, [])
    assert "RIGHT_CLICK" in plain.operations()
    step = "right-click the first Iron Man image and choose 'Save image as...', then save it to Downloads"
    assert "RIGHT_CLICK" in engine.View(state, step, {}, {}, []).operations()
    advised = engine.View(state, "find any image of Iron Man from Avengers and download it", {}, {}, [],
                          focus="Right-click the Iron Man image and choose 'Save image as'")
    assert "RIGHT_CLICK" in advised.operations()
    labels = [c["label"] for c in advised.offered]
    assert any("Iron Man in Avengers Endgame" in label for label in labels)


def test_the_browsers_menu_is_worked_in_and_left_when_it_closes(open_page, monkeypatch):
    """A right-click's menu, then the Save As it opens: windows of the browser's
    own, read over UI Automation; back to the page when they close."""
    from agent.native import window
    page = open_page("images")
    shown = {"menu": True, "dialog": False}
    popups = iter([(101, "the browser's menu"), None, (102, "Save As")])
    monkeypatch.setattr(page, "browser_popup", lambda: next(popups, None), raising=False)

    class FakeWindow:
        def __init__(self, pid, bring_to_front=True, anchor=None):
            self.anchor = anchor
    monkeypatch.setattr(window, "Window", FakeWindow)
    visible = {101: True, 102: True}
    monkeypatch.setattr(engine.ctypes.windll.user32, "IsWindowVisible", lambda h: visible.get(h, False),
                        raising=False)
    r = engine.Run(page, "save the image", log=lambda *_: None)
    assert r.follow_popup() and r.page.anchor == 101 and r.page.popup_of is page
    assert not r.back_from_popup()                 # the menu is still open
    visible[101] = False                           # its "Save image as..." was clicked
    assert r.back_from_popup() and r.page.anchor == 102 and r.page.popup_of is page
    actions = [h["action"] for h in r.history]
    assert actions == ["POPUP", "POPUP_CLOSED", "POPUP"]


def test_a_layer_that_covers_the_target_twice_is_closed_with_escape(open_page, monkeypatch):
    """Live, 30 Sept: Bing's "Quick Search", opened by the run's own right-click,
    covered the image 12 times running; the page changing as it was read made the
    run forget each time."""
    page = open_page("images")
    pressed = []
    monkeypatch.setattr(page, "key", lambda name: pressed.append(name))
    monkeypatch.setattr(page, "gesture", lambda control, how, to=None: (False, {"why": "covered", "by": "Quick Search"}))
    r = engine.Run(page, "right-click the Iron Man image", log=lambda *_: None)
    state = {**page.observe(), "can_gesture": True}
    control = next(c for c in state["controls"] if "Endgame" in c["label"])
    decision = {"op": "RIGHT_CLICK", "control": control, "label": control["label"], "key": engine._key(control),
                "text": None, "option": None, "state": state}
    r.perform(decision)
    assert pressed == []
    r.perform(decision)
    assert pressed == ["Escape"]
    assert r.history[-1]["action"] == "PRESS_ESCAPE" and r.history[-1]["control"] == "Quick Search"


def test_an_image_in_a_preview_frame_is_offered_and_not_covered(open_page):
    # Bing Images (issue 49): the preview's frame read as covered by its own
    # layer, and every right-click on it was refused.
    page = open_page("preview")
    deadline = time.time() + 5
    while time.time() < deadline and not any(c["label"] == "Iron Man large preview"
                                             for c in page.observe()["controls"]):
        time.sleep(0.2)
    controls = {c["label"]: c for c in page.observe()["controls"]}
    assert "Iron Man image - details" not in controls           # the frame itself is no control
    big = controls["Iron Man large preview"]
    assert "covered_by" not in big
    assert not any(k.startswith("Grid image") and "covered_by" not in c for k, c in controls.items())
    # The gesture is accepted: aimed at the preview, not refused as covered.
    # (Whether the frame's page hears it is left to the live run.)
    ok, detail = page.gesture(big, "right")
    assert ok and "why" not in detail


def _press(page, label):
    from agent.web.page import PageChanged
    controls = {c["label"]: c for c in page.observe()["controls"]}
    try:
        page.act(controls[label])
    except PageChanged:
        pass            # the click stopped the page under its dialog


def test_a_pages_own_confirm_is_shown_as_its_buttons_and_answered(open_page):
    # Live, 1 Oct: a JS confirm stopped the page and the run timed out.
    page = open_page("jsdialog")
    _press(page, "Click for JS Confirm")
    state = page.observe()
    assert [c["label"] for c in state["controls"]] == ["OK", "Cancel"]
    assert "Delete the draft?" in state["text"]
    ok, _ = page.act(next(c for c in state["controls"] if c["label"] == "Cancel"))
    page.settle()
    assert ok and page.title() == "[cuse] cancelled"
    assert "Click for JS Prompt" in [c["label"] for c in page.observe()["controls"]]


def test_a_pages_own_prompt_takes_typed_text(open_page):
    page = open_page("jsdialog")
    _press(page, "Click for JS Prompt")
    controls = {c["label"]: c for c in page.observe()["controls"]}
    page.act(controls["The dialog's answer"], text="Ana")
    page.act(controls["OK"])
    page.settle()
    assert page.title() == "[cuse] said Ana"


def test_an_icon_with_a_label_in_a_card_does_not_stop_the_read(open_page):
    # GitHub's page threw in observe.js (9 Oct): an <svg> has no innerText.
    page = open_page("svgcard")
    labels = [c["label"] for c in page.observe()["controls"]]
    assert "browser-use" in labels and "cua" in labels
