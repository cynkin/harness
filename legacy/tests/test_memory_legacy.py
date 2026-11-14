"""Tests of the retired engine, moved out of tests/test_memory.py on 25 Sept 2026 (legacy/README.md). Not run."""
"""Memory across runs: which site a page is, what is kept, and what never is."""
from agent import config, loop
from legacy.agent_engine import memory


def test_the_planner_is_shown_lessons_only_when_there_are_some():
    with_lessons = loop.plan_prompt("goal", "screen", [], ["Click No thanks on the pop-up."])
    assert "LEARNED IN EARLIER RUNS ON THIS SITE" in with_lessons
    assert "- Click No thanks on the pop-up." in with_lessons
    assert "LEARNED IN EARLIER RUNS" not in loop.plan_prompt("goal", "screen", [])
