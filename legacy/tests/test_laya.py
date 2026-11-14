"""Laya's adapter: the rewriting, which is where a decision is won or lost.

None of this loads the model. What is checked is that the engine's questions
survive the trip into a 512-token window: the question still reads as the
question, a control still reads as what it looks like, and the option keys come
back unchanged so the engine can act on them.
"""
import pytest

from agent import decide
from agent import laya
from legacy.agent_engine import engine


def test_instructions_keep_the_question_and_drop_what_cannot_fit():
    q = decide.choice({"goal": "book a table", "question": "Which control is it for?",
                       "rules": engine.RULES}, {"a": "one"})
    text = laya.instructions(q["instructions"])
    assert text.startswith("Which control is it for?")
    # The rules and the goal are at the front of the state; in the head they
    # would eat the 192 tokens the options need.
    assert "Do the parts of the goal" not in text
    assert "book a table" not in text


def test_instructions_keep_what_the_question_is_about():
    text = laya.instructions({"goal": "g", "field": "Full name",
                              "question": "Which value does `goal` say to enter?"})
    assert text.startswith("Which value does `goal` say to enter?")
    assert "field: Full name" in text


def test_a_control_reads_as_what_it_looks_like():
    # A row's `kind` is the ARIA role, which the engine puts there (View._row).
    row = {"index": 3, "control": "Search", "kind": "button", "where": "below"}
    assert laya.option(row) == "Search, button, below the fold"


def test_a_role_that_runs_two_words_together_is_spelt_out():
    row = {"index": 1, "control": "Search", "kind": "searchbox", "where": "in view"}
    assert laya.option(row) == "Search, search box"


def test_a_field_says_what_it_holds_and_what_it_wants():
    row = {"index": 1, "control": "Email", "kind": "textbox", "where": "in view",
           "value": "ana@example.com", "required": True}
    text = laya.option(row)
    assert "Email" in text and "text box" in text
    assert "holding 'ana@example.com'" in text and "required" in text


def test_a_ticked_box_says_so():
    ticked = laya.option({"control": "Terms", "kind": "checkbox", "where": "in view",
                          "checked": True})
    assert "already ticked" in ticked
    assert "not ticked" in laya.option({"control": "Terms", "kind": "checkbox",
                                        "where": "in view", "checked": False})


def test_what_is_not_a_control_is_still_rendered():
    assert laya.option({"value": "Ana"}) == "value Ana"
    assert laya.option("The goal gives none of these values.") == \
        "The goal gives none of these values."


def test_option_keys_are_untouched_so_the_engine_can_act_on_the_answer():
    asked = laya.questions_for({"click_target": decide.choice(
        {"question": "Which?"},
        {0: {"control": "OK", "kind": "button", "where": "in view"},
         7: {"control": "Cancel", "kind": "button", "where": "in view"}})})
    # Laya answers with the keys it was given, so 7 comes back as 7, not "7".
    assert set(asked["click_target"]["criteria"]) == {0, 7}
    assert asked["click_target"]["criteria"][7] == "Cancel, button"


def test_a_yes_or_no_question_keeps_its_two_sides():
    asked = laya.questions_for({"finished": decide.noul(
        {"question": "Is it done?"}, yes="every part is in place", no="some part is not")})
    assert asked["finished"]["criteria"] == {"true": "every part is in place",
                                             "false": "some part is not"}


def test_an_answer_out_of_contract_is_refused_whoever_gave_it():
    questions = {"operation": decide.choice({"question": "Which?"}, {"CLICK": "a", "DONE": "b"})}
    with pytest.raises(decide.DecisionError):
        decide.check({"operation": {"choice": "SCROLL", "probabilities": {"SCROLL": 1.0}}},
                     questions)


def test_the_back_end_is_chosen_by_the_environment(monkeypatch):
    monkeypatch.delenv("CUSE_DECIDER", raising=False)
    assert decide.name() == "jev"           # the only decider (the owner, 28 Sept)
    monkeypatch.setenv("CUSE_DECIDER", "laya")
    assert decide.name() == "laya"
    monkeypatch.setenv("CUSE_DECIDER", "gpt")
    with pytest.raises(decide.DecisionError):
        decide.name()


def test_a_choice_with_one_option_is_answered_without_asking(monkeypatch):
    """The server refuses a one-option choice, and it needs no model anyway."""
    seen = {}

    def server(state, asked, questions):
        seen["asked"] = set(asked)
        return ({"operation": {"choice": "CLICK", "probabilities": {"CLICK": 0.8, "DONE": 0.2}}},
                {"model": "laya-test", "usage": {}, "seconds": 0.0})

    monkeypatch.setattr(laya, "URL", "")
    monkeypatch.setattr(laya, "_here", server)
    questions = {"operation": decide.choice({"question": "Which?"}, {"CLICK": "a", "DONE": "b"}),
                 "type_text_target": decide.choice({"question": "Which control?"},
                                                   {"3": {"control": "Name", "kind": "textbox",
                                                          "where": "in view"}})}
    answers, _ = laya.ask({"goal": "g"}, questions)
    # Only the real question travelled; the single-option one never went.
    assert seen["asked"] == {"operation"}
    assert answers["type_text_target"]["choice"] == "3"
    assert answers["type_text_target"]["probabilities"] == {"3": 1.0}


def test_json_turns_option_keys_into_strings_and_they_are_put_back():
    questions = {"click_target": decide.choice({"question": "Which?"},
                                               {0: "OK, button", 7: "Cancel, button"})}
    came_back = {"click_target": {"type": "choice", "choice": "7",
                                  "probabilities": {"0": 0.1, "7": 0.9}}}
    restored = laya.restore(came_back, questions)
    assert restored["click_target"]["choice"] == 7
    assert set(restored["click_target"]["probabilities"]) == {0, 7}
    decide.check(restored, questions)      # now the engine can act on it
