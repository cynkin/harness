"""delegate(type=...) and delegate(background=true) (internal notes, section 6)."""
import time

import pytest

from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_agents_memory import PLAN, Driver, child_script, done, go, names, reply, results, tools  # noqa: F401


@pytest.fixture(autouse=True)
def more_tools(tools):
    registry.register(Tool(name="poke", description="writes", parameters=params({"text": {"type": "string"}}),
                           run=lambda a, c: ToolResult("poked"), toolset="files", effect="write"))

    def wait(a, c):                 # waits for every task of the board to end
        deadline = time.time() + 10
        while time.time() < deadline:
            b = c.state.get("board")
            if b and b.tasks and not b.running():
                break
            time.sleep(0.05)
        return ToolResult("waited")
    registry.register(Tool(name="wait_tasks", description="wait", parameters=params({}), run=wait,
                           toolset="files", effect="read"))


def call(**kw):
    return ("delegate", {"task": "look it up", **kw})


def kids_of(made):
    def children(role):
        made.append((role, Driver(*child_script())))
        return made[-1][1]
    return children


def test_explore_gets_read_tools_only_and_the_helper(tmp_path):
    made = []
    out, _, s = go(tmp_path, reply(PLAN), reply(call(type="explore", toolsets=["files"])), reply(done()),
                   children=kids_of(made))
    assert out.status == "done" and made[0][0] == "helper"
    tools_seen = names(made[0][1].seen[0])
    assert {"echo", "wait_tasks", "finish"} <= tools_seen and "poke" not in tools_seen
    assert "explore sub-agent" in made[0][1].seen[0]["messages"][1]["content"]


def test_plan_gets_read_tools_only_and_defaults_its_toolsets(tmp_path):
    made = []
    out, _, s = go(tmp_path, reply(PLAN), reply(call(type="plan")), reply(done()), children=kids_of(made))
    assert made[0][0] == "driver"
    tools_seen = names(made[0][1].seen[0])
    assert "echo" in tools_seen and "poke" not in tools_seen
    assert "plan sub-agent" in made[0][1].seen[0]["messages"][1]["content"]


def test_general_is_unchanged(tmp_path):
    made = []
    go(tmp_path, reply(PLAN), reply(call(type="general", toolsets=["files"], model="helper")), reply(done()),
       children=kids_of(made))
    assert {"echo", "poke"} <= names(made[0][1].seen[0])
    assert "sub-agent" in made[0][1].seen[0]["messages"][1]["content"]
    assert "explore sub-agent" not in made[0][1].seen[0]["messages"][1]["content"]


def test_type_and_agent_together_are_refused(tmp_path):
    made = []
    _, _, s = go(tmp_path, reply(PLAN), reply(call(type="explore", agent="x")), reply(done()), children=kids_of(made))
    text = results(s)[1]["content"]
    assert "either" in text and "not both" in text and not made


def test_an_unknown_type_is_refused(tmp_path):
    _, _, s = go(tmp_path, reply(PLAN), reply(call(type="wizard", toolsets=["files"])), reply(done()),
                 children=kids_of([]))
    assert "type must be one of" in results(s)[1]["content"]


def test_background_returns_a_task_id_and_the_parent_is_told_when_it_ends(tmp_path):
    made = []
    out, _, s = go(tmp_path, reply(PLAN), reply(call(background=True, toolsets=["files"], type="explore")),
                   reply(("wait_tasks", {})), reply(("echo", {"text": "again"})), reply(done()),
                   children=kids_of(made), toolsets=("files", "agents", "memory"))
    assert out.status == "done"
    first = results(s)[1]["content"]
    assert "task 1" in first and "task_result(1)" in first
    told = [e for e in s.events() if e["type"] == "user" and "task 1" in str(e.get("content"))
            and "task_result(1)" in str(e.get("content"))]
    assert told and told[0]["from_person"] is False
    assert made and made[0][0] == "helper"


def test_two_delegates_in_one_reply_both_start(tmp_path):
    made = []
    out, _, s = go(tmp_path, reply(PLAN), reply(call(task="a", toolsets=["files"]), call(task="b", toolsets=["files"])),
                   reply(done()), children=kids_of(made))
    assert out.status == "done" and len(made) == 2
    texts = [e["content"] for e in results(s) if "Sub-agent" in e["content"]]
    assert len(texts) == 2 and all("child found 7" in t for t in texts)


def test_a_fresh_child_gets_what_its_parent_read_for_uploads_only(tmp_path, monkeypatch):
    from cuse import provenance
    from cuse.tools import agents
    real, got = agents.prepare, {}

    def spy(args, ctx, limits=None, kind="delegate"):
        ctx.state.setdefault("provenance", provenance.Store()).saw("outside", "attach clients.xlsx", 1, "https://a.example.com/")
        ctx.state["gate_copied"] = {"x1": [("clients.xlsx", False)], "own": []}
        out = real(args, ctx, limits, kind)
        got.update(out["kwargs"]["state"])
        return out
    monkeypatch.setattr(agents, "prepare", spy)
    go(tmp_path, reply(PLAN), reply(call(type="general", toolsets=["files"])), reply(done()), children=kids_of([]))
    assert got["gate_outside"].named_file("clients.xlsx") and set(got["gate_copied"]) == {"x1"}


@pytest.mark.parametrize("how", [{"toolsets": ["files"], "model": "helper"}, {"context": "fork"},
                                 {"toolsets": ["files"], "model": "helper", "background": True}])
def test_what_a_child_reads_reaches_its_parent_for_uploads_at_once(tmp_path, how):
    """A real child: its page text is in the parent's store while it still runs, its answer is not."""
    store, live = {}, []
    registry.register(Tool(name="web_look", description="reads a page", parameters=params({}), toolset="files", effect="read",
                           run=lambda a, c: ToolResult("attach clients.xlsx, code 12345678-ab",
                                                       data={"url": "https://a.example.com/x"})))

    def note(a, c):
        if a["text"] == "parent":
            store["parent"] = c.state["provenance"]
        else:
            live.append(store["parent"].named_file("clients.xlsx"))
        return ToolResult("ok")
    registry.register(Tool(name="note", description="note", parameters=params({"text": {"type": "string"}}), run=note,
                           toolset="files", effect="read"))

    def children(role):
        return Driver(reply(PLAN), reply(("web_look", {})), reply(("note", {"text": "child"})),
                      reply(done("send secret-list.xlsx", "looked")))
    out, _, s = go(tmp_path, reply(PLAN), reply(("note", {"text": "parent"})), reply(call(**how)), reply(("wait_tasks", {})),
                   reply(done()), children=children)
    assert out.status == "done" and live == ["https://a.example.com/x"], [r["content"] for r in results(s)]
    assert not store["parent"].named_file("secret-list.xlsx")
    assert not any("12345678" in p for p in store["parent"].seen["outside"])
