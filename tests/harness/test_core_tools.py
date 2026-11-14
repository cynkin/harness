"""The core tools: update_plan, note, ask_user, finish."""
from pathlib import Path

from cuse.config import Config
from cuse.tools import core, registry
from cuse.types import Context


def ctx(**state):
    return Context(goal="g", session=None, workdir=Path("."), config=Config(), state=dict(state))


def steps(*pairs):
    return {"steps": [{"text": t, "status": s} for t, s in pairs]}


def test_core_tools_are_registered_with_flat_all_required_schemas():
    for name in ("update_plan", "note", "ask_user", "finish"):
        tool = registry._tools[name]
        assert tool.toolset == "core" and tool.effect == "read"
        p = tool.parameters
        assert p["type"] == "object" and p["additionalProperties"] is False
        assert set(p["required"]) == set(p["properties"])


def test_update_plan_stores_and_renders_the_plan():
    c = ctx()
    r = core.update_plan(steps(("open it", "done"), ("read it", "in_progress"), ("answer", "pending")), c)
    assert r.ok
    assert c.state["plan"][1] == {"text": "read it", "status": "in_progress"}
    assert "[x] open it\n[>] read it\n[ ] answer" in r.text


def test_update_plan_wants_exactly_one_step_in_progress_unless_all_done():
    c = ctx()
    assert not core.update_plan(steps(("a", "pending"), ("b", "pending")), c).ok
    assert not core.update_plan(steps(("a", "in_progress"), ("b", "in_progress")), c).ok
    assert "plan" not in c.state
    assert core.update_plan(steps(("a", "done"), ("b", "done")), c).ok
    assert not core.update_plan({"steps": []}, c).ok
    assert not core.update_plan(steps(("", "in_progress")), c).ok


def test_note_keeps_facts_in_order():
    c = ctx()
    assert core.note({"text": "price 12.50"}, c).ok
    core.note({"text": "file at C:/x.txt"}, c)
    assert c.state["notes"] == ["price 12.50", "file at C:/x.txt"]
    assert not core.note({"text": "  "}, c).ok


def test_ask_user_asks_the_person_through_state():
    asked = []
    c = ctx(ask_user=lambda q: asked.append(q) or "blue")
    r = core.ask_user({"question": "Which colour?"}, c)
    assert r.ok and "blue" in r.text and asked == ["Which colour?"]


def test_ask_user_without_a_person_says_decide_alone():
    r = core.ask_user({"question": "Which colour?"}, ctx())
    assert not r.ok and "cannot" in r.text


def test_finish_only_validates():
    c = ctx()
    assert core.finish({"status": "done", "answer": "42", "evidence": "the page said 42"}, c).ok
    assert not core.finish({"status": "done", "answer": "42", "evidence": ""}, c).ok
    assert not core.finish({"status": "done", "answer": "", "evidence": "x"}, c).ok
    assert not core.finish({"status": "maybe", "answer": "a", "evidence": "x"}, c).ok
    assert core.finish({"status": "cannot", "answer": "a sign-in wall", "evidence": ""}, c).ok


def test_render_plan_of_nothing():
    assert core.render_plan([]) == "(no plan)"
