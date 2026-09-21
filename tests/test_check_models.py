"""The model checks' own logic, offline. The checks themselves need Ollama."""
import importlib.util
import pathlib

import pytest

from agent import loop, primitives

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_models",
                                               ROOT / "scripts" / "check_models.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


# --- decomposition flags: each one is a mistake a live run made ------------

def test_a_clean_plan_has_no_flags():
    assert check.flags(["The name field contains exactly 'Ana'",
                        "The form shows that it has been saved"], expect=2) == []


@pytest.mark.parametrize("step, note", [
    ("The report is being downloaded as a CSV file", "still happening"),
    ("The CSV report download has started", "still happening"),
    ("The CSV report has been saved to the device", "screen can show"),
    ("click the Save changes button", "an action"),
])
def test_the_mistakes_the_decomposer_has_made_are_flagged(step, note):
    assert any(note in f for f in check.flags([step]))


def test_one_result_split_into_two_is_flagged_by_the_expected_count():
    """The live buttons plan: one download, written as two steps."""
    notes = check.flags(["The CSV report has been downloaded and is available",
                         "The page shows that the CSV report has been downloaded"],
                        expect=1)
    assert any("expected 1" in n for n in notes)


def test_no_steps_is_flagged():
    assert check.flags([]) == ["no steps at all"]


def test_every_bench_task_has_an_expected_step_count():
    """A task added to the bench without one would be checked for nothing."""
    assert {t.name for t in check.bench.TASKS} <= set(check.EXPECT_STEPS)


def test_every_verifier_screenshot_exists():
    for name, *_ in check.VERIFIER_CASES:
        assert (check.SCREENS / name).exists(), name


# --- the simulated form ------------------------------------------------------

def test_saving_records_the_page_as_it_is_at_that_moment():
    form = check.SimForm(marketing=True)
    form.act("fill", "the Name field = Ana")
    form.act("click", "the Save changes button")
    form.act("click", "the marketing checkbox")
    assert form.saved == "name=Ana, news=no, mktg=no", "the tick came after the save"
    assert form.is_true(None, "The form shows that it has been saved")


def test_an_unknown_checkbox_lands_on_one_that_exists_and_is_gated():
    """What the gate on the real control is for, reproduced in the simulation."""
    form = check.SimForm(marketing=False)
    gate = loop.control_gate(check.GOAL)
    with pytest.raises(primitives.Refused, match="newsletter"):
        form.act("click", "the marketing checkbox", gate=gate)
    assert form.news is False, "nothing was ticked"


def test_a_named_box_is_ticked_through_the_gate():
    form = check.SimForm(marketing=True)
    form.act("click", "the 'Send me marketing emails' checkbox",
             gate=loop.control_gate(check.GOAL))
    assert form.mktg is True


def test_the_simulated_page_answers_field_checks_exactly():
    form = check.SimForm(name="Ana")
    assert form.is_true(None, "The name field contains exactly 'Ana'")
    assert not form.is_true(None, "The name field contains exactly 'Old Name'")
    assert not form.is_true(None, "The confirmation checkbox is ticked")


def test_the_simulated_page_changes_its_picture_only_when_its_state_changes():
    """So the engine's change detection is honest about a scroll that goes nowhere."""
    from agent import loop as _loop
    form = check.SimForm(marketing=True)
    first = _loop.fingerprint(form.frame())
    form.act("scroll", "down")
    assert not _loop.differs(first, _loop.fingerprint(form.frame())), "a scroll moved nothing"
    form.act("fill", "the Name field = Ana")
    assert _loop.differs(first, _loop.fingerprint(form.frame())), "a fill did"


def test_every_change_of_state_reads_as_a_change_to_the_engine():
    """Two colours can differ and still be nearly the same grey.

    The change test works in grey, so a simulated save once read as a click that
    missed, and a recovery scenario failed for a reason that could not happen
    live. Every state change in the simulation must be one the engine counts.
    """
    from agent import loop as _loop
    form = check.SimForm(marketing=True)
    before = form.frame()
    for action in [("fill", "the Name field = Ana"),
                   ("fill", "the Email field = Ana@gmail.com"),
                   ("click", "the Save changes button"),
                   ("click", "the 'Send me marketing emails' checkbox"),
                   ("click", "the Save changes button")]:
        form.act(*action)
        after = form.frame()
        assert _loop.changed(before, after), f"{action} must read as a change"
        before = after


def test_check_models_has_a_replan_section():
    """replanning.md section 2 is measured before it is built."""
    assert check.SECTIONS["replan"] is check.check_replan
    assert [c[0] for c in check.REPLAN_CASES] == ["reference", "review", "menu"]
    assert check.another_route(["The reference shown on the first page has been written down",
                                "The Booking reference field contains the reference"],
                               *check.REPLAN_CASES[0][3:])
    assert not check.another_route(["The Booking reference field contains the reference",
                                    "Go back to the first page"], *check.REPLAN_CASES[0][3:])
    assert not check.another_route(["The Booking reference field contains the reference "
                                    "shown on the first page"], *check.REPLAN_CASES[0][3:])
    assert check.another_route(["The review page is open", "The order has been saved"],
                               *check.REPLAN_CASES[1][3:])
    assert check.another_route(["The Settings window is open from the File menu"],
                               *check.REPLAN_CASES[2][3:])
    assert not check.another_route(["The theme is set to Dark"], *check.REPLAN_CASES[2][3:])


def test_check_models_has_open_goal_cases():
    """unseen-tasks.md section 3: a search, a choice under the constraint, a stop."""
    goals = [g for g, _ in check.OPEN_GOALS]
    assert goals[0] == "book me a flight to Delhi for Friday under Rs 8,000"
    flight = check.OPEN_GOALS[0][1]
    assert check.open_goal_parts(["Flights to Delhi on Friday are listed",
                                  "A flight under Rs 8,000 is selected",
                                  "The fare summary is open and nothing has been paid"],
                                 flight) == ["search", "choice", "stop"]
    assert check.open_goal_parts(["The flight to Delhi has been booked"], flight) == []
