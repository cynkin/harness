"""delegate(type=...) and delegate(background=true) (claude-code-adoption.md, section 6)."""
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
