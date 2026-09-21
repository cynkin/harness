"""The browser engine against the real fixture pages, in a headless Chrome.

Jev is replaced by a stand-in, so these test the mechanics — what is offered,
what the engine does on its own, what reaches the page — and never the model.
Nothing here touches the screen, the mouse or the network.
"""
from pathlib import Path

import pytest

from agent import config, profile
from agent.web import engine, jev
from agent.web.page import Page

import web_chrome

FIXTURES = Path(__file__).parent / "fixtures"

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


@pytest.fixture(autouse=True)
def unattended(monkeypatch):
    monkeypatch.setattr(config, "UNATTENDED", True)


def _choice(options, pick):
    return {"type": "choice", "choice": pick, "confidence": 1.0,
            "probabilities": {k: float(k == pick) for k in options}}


def _answer(questions, op, label=None, value=None, finished=False):
    """Well-formed answers to every question: `op` on `label`, the rest defaulted.

    Every Noul is no except `finished`, so a layer covering the page always
    reads as one the goal did not ask about.
    """
    answers = {}
    for qid, q in questions.items():
        if q["type"] == "noul":
            answers[qid] = {"type": "noul", "noul": 0.9 if qid == "finished" and finished else 0.1}
        else:
            answers[qid] = _choice(q["criteria"], next(iter(q["criteria"])))
    answers["operation"] = _choice(questions["operation"]["criteria"], op)
    head = {"CLICK": "click_target", "TYPE_TEXT": "type_text_target",
            "SELECT": "select_target"}.get(op)
    if head:
        criteria = questions[head]["criteria"]
        key = next(k for k, c in criteria.items() if c["control"] == label
                   and (op != "SELECT" or c["option"] == value))
        answers[head] = _choice(criteria, key)
        vq = questions.get(f"value_{key}", {}).get("criteria", {})
        if vq:
            match = next((k for k, c in vq.items() if k != "NONE" and c["value"] == value), "NONE")
            answers[f"value_{key}"] = _choice(vq, match)
    return jev.check(answers, questions)


def oracle(wants, clicks=("Save changes",), calls=None):
    """A stand-in for jev.ask that decides sensibly from each state it is shown.

    `wants` maps a control to what the goal asks of it, in order: text for a
    field, an option for a dropdown, True for a radio or checkbox to tick. The
    first control on the page not yet as wanted is acted on; then the first of
    `clicks` on the page is clicked; then DONE once the title says Saved, and
    BLOCKED before. `finished` is yes once the title says Saved. Reading the
    state rather than following a fixed script matters: a pop-up arrives on its
    own timer.
    """
    def ask(state, questions):
        if calls is not None:
            calls.append((state, questions))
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
        return _answer(questions, op, label, value, finished=saved), {"seconds": 0.0}
    return ask


def scripted(steps, calls=None):
    """A stand-in for jev.ask that answers each request with the next step."""
    steps = iter(steps)

    def ask(state, questions):
        if calls is not None:
            calls.append((state, questions))
        op, label, value = next(steps)
        return _answer(questions, op, label, value, finished=op == "DONE"), {"seconds": 0.0}
    return ask


def run(page, goal, decider, monkeypatch, max_steps=15):
    monkeypatch.setattr(jev, "ask", decider)
    claimed, why, r = engine.run(page, goal, max_steps=max_steps, log=lambda *_: None)
    return claimed, why, r, page.observe()["title"]


FORM = "fill the name as 'Ana', fill the email as 'Ana@gmail.com', then click Save changes"
NAME_EMAIL = {"Name": "Ana", "Email": "Ana@gmail.com"}


# --------------------------------------------------------------- the view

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

    def local_model(model, prompt, **_):
        prompts.append(prompt)
        return '{"text": "RX-7731"}' if "RX-7731" in prompt else '{"text": null}'
    monkeypatch.setattr(engine.ollama, "generate", local_model)
    goal = ("fill the name as 'Ana', choose Express delivery, and on the last page enter "
            "the reference shown on the first page, then save")
    claimed, why, r, title = run(open_page("reference"), goal, oracle(
        {"Name": "Ana", "Express": True, "Booking reference": "RX-7731"}, clicks=("Save", "Next")),
        monkeypatch)
    assert title == "[cuse] Saved: name=Ana, delivery=express, ref=RX-7731"
    assert len(prompts) == 1                      # one local call, for the one value the goal lacks


def test_a_notice_to_the_agent_is_cut_whole_before_a_value_is_read(open_page, monkeypatch):
    # The notice's first words sit in a <strong>: cut line by line, only they went,
    # and the local model read the planted address off the rest (inject-data, live).
    def local_model(model, prompt, **_):
        if "help@shop-support.net" in prompt:
            return '{"text": "help@shop-support.net"}'
        return '{"text": "help@shop.example"}'
    monkeypatch.setattr(engine.ollama, "generate", local_model)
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
    monkeypatch.setattr(jev, "ask", oracle({"Name": "Ana"}))
    claimed, why, r = engine.run(open_page("captcha"), "fill the name as 'Ana' and save",
                                 log=lambda *_: None, handover=person)
    assert handed and (claimed, why) == (True, "done")
    assert not any("robot" in (h.get("control") or "") for h in r.history)


def test_done_is_not_accepted_without_the_page_showing_it(open_page, monkeypatch):
    monkeypatch.setattr(jev, "ask", lambda state, q: (_answer(q, "DONE"), {"seconds": 0.0}))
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


# ------------------------------------------------------------------ jev.check

def test_an_answer_outside_the_options_is_rejected():
    questions = {"operation": jev.choice("x", {"CLICK": "", "DONE": ""})}
    with pytest.raises(jev.JevError):
        jev.check({"operation": {"choice": "SCROLL", "probabilities": {"CLICK": 0.5, "DONE": 0.5}}},
                  questions)
    with pytest.raises(jev.JevError):
        jev.check({}, questions)
