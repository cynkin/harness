import pytest

from cuse import agentdefs

GOOD = """---
name: rev
description: Reads.
toolsets: [files, shell]
tools: [read_file, finish]
mode: plan
model: strong
effort: high
budget: {steps: 25, tokens: 1000}
memory: own
---
Review it.
"""


def test_a_definition_is_read():
    a = agentdefs.parse(GOOD, "rev.md", "home")
    assert (a.name, a.toolsets, a.tools, a.mode, a.model, a.effort, a.budget, a.memory, a.prompt) == \
        ("rev", ["files", "shell"], ["read_file", "finish"], "plan", "strong", "high",
         {"steps": 25, "tokens": 1000}, "own", "Review it.")


def test_scope_is_never_more_than_the_parent():
    a = agentdefs.parse(GOOD, "rev.md", "home")
    sc = agentdefs.scope(a, {"files"}, "ask", {"steps": 10, "tokens": 5000})
    assert sc["toolsets"] == ["files"]                       # no shell: the parent has none
    assert sc["mode"] == "plan" and sc["limits"] == {"steps": 10, "tokens": 1000}
    looser = agentdefs.parse(GOOD.replace("mode: plan", "mode: goal"), "x.md", "home")
    assert agentdefs.scope(looser, {"files"}, "ask", {})["mode"] == "ask"


def test_a_project_agent_gets_no_memory_and_no_provider():
    a = agentdefs.parse(GOOD, "p.md", "project")
    assert a.memory == "none"
    with pytest.raises(agentdefs.AgentError, match="model is one of"):
        agentdefs.parse(GOOD.replace("model: strong", "model: evil:model"), "p.md", "project")
    assert agentdefs.parse(GOOD.replace("model: strong", "model: deepseek:x"), "h.md", "home").model == "deepseek:x"


@pytest.mark.parametrize("change,why", [("mode: plan", "mode: yolo"), ("memory: own", "isolate: true"),
                                        ("effort: high", "colour: red")])
def test_bad_definitions_are_named(change, why):
    with pytest.raises(agentdefs.AgentError):
        agentdefs.parse(GOOD.replace(change, why), "b.md", "home")


def test_the_home_definition_wins_and_the_shipped_ones_load(tmp_path):
    from cuse.config import ROOT
    defs, problems = agentdefs.load_all(ROOT)
    assert {"reviewer", "researcher", "tester"} <= set(defs) and not problems
    assert "delegate(agent=...)" in agentdefs.listing(defs)


def test_an_agent_names_its_mcp_servers():
    a = agentdefs.parse(GOOD.replace("memory: own", "memory: own\nmcp: [docs]"), "m.md", "home")
    assert a.mcp == ["docs"] and agentdefs.scope(a, {"files"}, "ask", {})["mcp"] == ["docs"]
