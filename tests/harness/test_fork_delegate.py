"""Forked sub-agents (docs/designs/cache-forks.md, B2): the child's first request is the parent's
last request plus its task, with the parent's exact tool list; it answers like a delegate; it
cannot use parent-only tools; it carries the parent's provenance, never its permissions."""
import json

import pytest

from cuse import prompts, provenance, sandbox
from cuse.tools import agents as agents_tools
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_agents_memory import Driver, go, results, tools  # noqa: F401  (fixture)
from .test_loop import PLAN, done, reply


def fork(task="check the number", **extra):
    return ("delegate", {"task": task, "context": "fork", **extra})


def test_the_fork_starts_on_the_parent_s_last_request(tmp_path):
    made = []

    def children(role):
        made.append(Driver(reply(("echo", {"text": "x"})), reply(done("child says 7", "echo said x"))))
        return made[-1]
    out, parent, s = go(tmp_path, reply(PLAN), reply(("echo", {"text": "a"})), reply(fork()), reply(done("7")),
                        children=children)
    assert out.status == "done" and len(made) == 1
    last_parent = parent.seen[2]                    # the request whose reply forked
    first_child = made[0].seen[0]
    sent = first_child["messages"]
    assert sent[:-1] == last_parent["messages"]
    assert sent[-1]["role"] == "user" and sent[-1]["content"] == prompts.FORK_TASK.format(task="check the number")
    assert json.dumps(first_child["tools"]) == json.dumps(last_parent["tools"])
    text = results(s)[2]["content"]
    assert "Sub-agent 1 (fork): done" in text and "child says 7" in text


def test_the_fork_task_is_not_the_person_s_words(tmp_path):
    def children(role):
        return Driver(reply(done("ok", "nothing to do")))
    out, _, s = go(tmp_path, reply(PLAN), reply(fork()), reply(done()), children=children)
    child_id = next(e["session"] for e in s.events() if e["type"] == "child")
    from cuse.session import Session
    child = Session.load(child_id, root=s.dir.parent)
    task = [e for e in child.events() if e["type"] == "user" and e.get("fork_task")]
    assert len(task) == 1 and task[0]["from_person"] is False
    start = child.events()[0]
    assert start["parent"] == s.id and start["kind"] == "fork"


def test_a_fork_refuses_another_model_or_an_agent(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN), reply(fork(model="helper")), reply(fork(agent="x")), reply(done()))
    r = results(s)
    assert not r[1]["ok"] and "use context \"fresh\"" in r[1]["content"]
    assert not r[2]["ok"] and "use context \"fresh\"" in r[2]["content"]


def test_a_fork_cannot_use_parent_only_tools(tmp_path):
    seen = []

    def children(role):
        seen.append(Driver(reply(("delegate", {"task": "deeper", "context": "fork"})), reply(done("no", "refused"))))
        return seen[-1]
    out, _, s = go(tmp_path, reply(PLAN), reply(fork()), reply(done()), children=children)
    told = seen[0].seen[1]["messages"]
    refusal = next(m["content"] for m in reversed(told) if m["role"] == "tool")
    assert "A sub-agent cannot use delegate" in refusal


def test_the_fork_carries_provenance_but_not_permissions():
    from types import SimpleNamespace
    store = provenance.Store()
    store.saw("outside", "s3cr3t-Value-99 from the page", where="https://example.test/login")
    state = {"provenance": store, "gate_secret_hosts": {"example.test"}, "gate_session": {"shell_run"},
             "gate_folders": {"c:/elsewhere"}, "family": {"run": object()}}
    ctx = SimpleNamespace(depth=0, state=state, session=None)
    seed = {k: v for k, v in state.items() if k in agents_tools.FORK_CARRIES}
    assert set(seed) == {"provenance", "gate_secret_hosts"}
    assert "gate_session" not in agents_tools.FORK_CARRIES and "gate_folders" not in agents_tools.FORK_CARRIES
    assert ctx.depth == 0


def test_a_fork_s_provenance_is_a_copy(tmp_path):
    captured = {}

    def children(role):
        return Driver(reply(done("ok", "nothing")))
    real = agents_tools.prepare_fork

    def spy(args, ctx, limits=None):
        ctx.state.setdefault("provenance", provenance.Store()).saw("outside", "Page-Token-12345 here", where="p")
        out = real(args, ctx, limits)
        captured["parent"] = ctx.state["provenance"]
        captured["child"] = out["kwargs"]["state"]["provenance"]
        captured["kin"] = out["kwargs"]["state"]["gate_kin"] is ctx.state["gate_kin"]
        return out
    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(agents_tools, "prepare_fork", spy)
    try:
        go(tmp_path, reply(PLAN), reply(fork()), reply(done()), children=children)
    finally:
        mp.undo()
    assert captured["child"] is not captured["parent"]
    assert "gate_copied" in agents_tools.FORK_CARRIES
    assert captured["kin"]              # but what either copies, both know (files given to a page)
    seen = dict(captured["child"].seen["outside"])
    assert seen and all(captured["parent"].origin(p)[0] == "outside" for p in seen)
    assert all(captured["child"].origin(p)[0] == "outside" for p in seen)


@pytest.mark.parametrize("how, isolate", [("fresh", False), ("fork", False), ("fresh", True), ("fork", True)])
def test_a_child_has_the_parents_container_only_in_the_parents_folder(tmp_path, monkeypatch, how, isolate):
    """Open issue 60: in the same folder they share files moved out of temp; a worktree is its own."""
    boxes = []
    registry.register(Tool(name="echo", description="echo", parameters=params({"text": {"type": "string"}}),
                           run=lambda a, c: boxes.append(sandbox.box(c)) or ToolResult("ok"), toolset="files"))
    folder = tmp_path / "worktree"
    folder.mkdir()
    monkeypatch.setattr(agents_tools, "worktree", lambda *a, **k: (str(folder), "cuse/sub-1"))
    call = ("delegate", {"task": "t", "toolsets": ["files"], "model": "helper" if how == "fresh" else "driver",
                         "context": how, "isolate": isolate})
    out, _, s = go(tmp_path, reply(PLAN), reply(("echo", {"text": "a"})), reply(call), reply(done()),
                   children=lambda role: Driver(reply(PLAN), reply(("echo", {"text": "x"})), reply(done("ok", "echo"))))
    assert len(boxes) == 2, results(s)[-1]["content"]
    assert (boxes[0] is boxes[1]) is not isolate
