"""Delegated work is its own conversation (docs/designs/child-sessions.md)."""
from cuse.app.runs import Hub, Runs
from cuse.config import Config
from cuse.session import Session
from tests.harness.test_agents_memory import child_script, delegate, go, tools  # noqa: F401  (fixture)
from tests.harness.test_loop import PLAN, Driver, done, reply


def _children(s):
    return [e for e in s.events() if e["type"] == "child"]


def test_two_delegates_are_two_sessions_linked_to_the_parent(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN), reply(delegate("part a"), delegate("part b")), reply(done()),
                   children=lambda role: Driver(*child_script()))
    assert out.status == "done"
    kids = _children(s)
    assert [k["goal"] for k in sorted(kids, key=lambda k: k["n"])] == ["part a", "part b"]
    root = tmp_path / "runs" / "sessions"
    for k in kids:
        child = Session.load(k["session"], root=root)
        start = child.events()[0]
        assert start["parent"] == s.id and start["kind"] == "delegate"
        assert start["workdir"] == str(tmp_path.resolve())                 # the same workspace
        assert [e["status"] for e in child.events() if e["type"] == "end"] == ["done"]
    runs = Runs(Hub(), config=lambda: Config(root=tmp_path))
    rows = {r["id"]: r for r in runs.list()}
    assert set(rows) == {s.id, *(k["session"] for k in kids)}             # every one is listed
    assert rows[s.id]["parent"] is None and set(rows[s.id]["children"]) == {k["session"] for k in kids}
    assert all(rows[k["session"]]["parent"] == s.id for k in kids)
    assert all(rows[k["session"]]["status"] == "done" for k in kids)


def test_a_board_task_is_a_session_too(tmp_path):
    start = ("task_start", {"task": "look it up", "toolsets": ["files"], "model": "helper",
                            "background": False, "claims": ["out/*.txt"]})
    out, _, s = go(tmp_path, reply(PLAN), reply(start), reply(done("7")),
                   children=lambda role: Driver(*child_script("child found 7")))
    [k] = _children(s)
    child = Session.load(k["session"], root=tmp_path / "runs" / "sessions")
    assert k["kind"] == "task" and child.events()[0]["parent"] == s.id


def test_no_skill_is_proposed_from_a_child(tmp_path):
    from cuse import proposals
    out, _, s = go(tmp_path, reply(PLAN), reply(delegate()), reply(done()),
                   children=lambda role: Driver(*child_script()))
    child = Session.load(_children(s)[0]["session"], root=tmp_path / "runs" / "sessions")
    assert not proposals.worth_proposing(child)
