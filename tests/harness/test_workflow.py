"""workflow: stages of sub-agents (internal notes section 6). delegate is faked."""
import threading
import time
from types import SimpleNamespace as NS

from cuse.config import Config
from cuse.tools import workflow as wf
from cuse.types import ToolResult


def ctx(tmp_path):
    return NS(config=Config(root=tmp_path), cancel=threading.Event(), state={})


def fake(monkeypatch, fail=(), delay=0.0):
    seen, live, most = [], [0], [0]
    lock = threading.Lock()

    def delegate(args, c):
        with lock:
            seen.append(args)
            live[0] += 1
            most[0] = max(most[0], live[0])
        time.sleep(delay)
        with lock:
            live[0] -= 1
        ok = not any(f in args["task"] for f in fail)
        return ToolResult(f"Sub-agent 1: done, 2 steps. Its log: x\nAnswer:\nANSWER<{args['task']}>", ok=ok,
                          data={"status": "done" if ok else "failed", "session": "x"})
    monkeypatch.setattr(wf, "delegate", delegate)
    return seen, most


def test_fan_out_runs_together_and_the_join_sees_the_answers(tmp_path, monkeypatch):
    seen, most = fake(monkeypatch, delay=0.2)
    r = wf.workflow({"stages": [
        {"name": "look", "for_each": ["a.com", "b.com", "c.com"], "task": {"task": "price at {item}", "model": "helper"}},
        {"name": "join", "tasks": [{"task": "compare:\n{look}\nfirst was {look[1]}"}]}]}, ctx(tmp_path))
    assert r.ok and r.data["complete"]
    assert most[0] == 3                                   # the three ran at the same time
    join = seen[-1]["task"]
    assert "ANSWER<price at a.com>" in join and "[look 3] ANSWER<price at c.com>" in join
    assert "first was ANSWER<price at a.com>" in join
    assert seen[0]["model"] == "helper"
    assert "Answers of the last stage (join)" in r.text


def test_bad_shapes_and_caps_are_refused(tmp_path, monkeypatch):
    fake(monkeypatch)
    c = ctx(tmp_path)
    bad = [
        {},
        {"stages": []},
        {"stages": [{"name": "A!", "tasks": [{"task": "x"}]}]},
        {"stages": [{"name": "a", "tasks": [{"task": "{later}"}]}, {"name": "later", "tasks": [{"task": "y"}]}]},
        {"stages": [{"name": "a", "for_each": ["x"], "task": {"task": "no placeholder"}}]},
        {"stages": [{"name": "a", "tasks": [{"task": "x", "toolsets": ["root"]}]}]},
        {"stages": [{"name": "a", "tasks": [{"task": "x"}]}, {"name": "a", "tasks": [{"task": "y"}]}]},
        {"stages": [{"name": "a", "for_each": list(range(25)), "task": {"task": "{item}"}}]},
        {"stages": [{"name": f"s{i}", "tasks": [{"task": "x"}]} for i in range(9)]},
    ]
    for args in bad:
        r = wf.workflow(args, c)
        assert not r.ok, args


def test_stop_on_failure_and_a_stop_between_stages(tmp_path, monkeypatch):
    seen, _ = fake(monkeypatch, fail=("boom",))
    r = wf.workflow({"stages": [{"name": "a", "tasks": [{"task": "boom"}, {"task": "fine"}], "stop_on_failure": True},
                                {"name": "b", "tasks": [{"task": "never"}]}]}, ctx(tmp_path))
    assert not r.ok and "Stopped after stage a" in r.text and all(s["task"] != "never" for s in seen)
    before = len(seen)
    c = ctx(tmp_path)
    c.cancel.set()
    r = wf.workflow({"stages": [{"name": "a", "tasks": [{"task": "x"}]}]}, c)
    assert "not run" in r.text and len(seen) == before


def test_a_failed_task_without_stop_carries_on(tmp_path, monkeypatch):
    seen, _ = fake(monkeypatch, fail=("boom",))
    r = wf.workflow({"stages": [{"name": "a", "tasks": [{"task": "boom"}, {"task": "fine"}]},
                                {"name": "b", "tasks": [{"task": "use {a[2]}"}]}]}, ctx(tmp_path))
    assert seen[-1]["task"] == "use ANSWER<fine>"
    assert "failed: [1]" in r.text and not r.data["complete"]


def test_a_for_each_task_may_be_the_text_alone(tmp_path, monkeypatch):
    seen, _ = fake(monkeypatch)
    r = wf.workflow({"stages": [{"name": "a", "for_each": ["x", "y"], "task": "read {item}"}]}, ctx(tmp_path))
    assert r.ok and [s["task"] for s in seen] == ["read x", "read y"]


def test_it_is_registered_in_the_agents_set():
    from cuse.tools import registry
    t = registry.get("workflow")
    assert t is not None and t.toolset == "agents"


def test_dependencies_release_ready_work_without_waiting_for_unrelated_stages(tmp_path, monkeypatch):
    joined = threading.Event()
    def delegate(args, c):
        if args["task"] == "slow":
            assert joined.wait(3)
        if args["task"] == "use fast":
            joined.set()
        return ToolResult(args["task"])
    monkeypatch.setattr(wf, "delegate", delegate)
    r = wf.workflow({"stages": [
        {"name": "slow", "tasks": [{"task": "slow"}]},
        {"name": "fast", "depends_on": [], "tasks": [{"task": "fast"}]},
        {"name": "join", "depends_on": [], "tasks": [{"task": "use {fast[1]}"}]},
    ]}, ctx(tmp_path))
    assert joined.is_set() and r.data["complete"]
    assert [row["stage"] for row in r.data["stages"]] == ["slow", "fast", "join"]


def test_workflow_bounds_workers_and_rejects_forward_dependencies(tmp_path, monkeypatch):
    seen, peak = fake(monkeypatch, delay=0.03)
    c = ctx(tmp_path)
    c.config.limits["agents.at_once"] = 2
    stage = {"name": "a", "for_each": list(range(7)), "task": "read {item}"}
    for deps in (["a"], ["later"], "bad", [{}]):
        assert not wf.workflow({"stages": [dict(stage, depends_on=deps)]}, c).ok
    assert not seen
    assert wf.workflow({"stages": [stage]}, c).data["complete"]
    assert peak[0] == 2 and len(seen) == 7


def test_explicit_dependency_and_stop_barrier(tmp_path, monkeypatch):
    seen, _ = fake(monkeypatch, fail=("boom",))
    r = wf.workflow({"stages": [
        {"name": "a", "tasks": [{"task": "one"}]},
        {"name": "b", "depends_on": ["a"], "tasks": [{"task": "boom"}], "stop_on_failure": True},
        {"name": "c", "depends_on": [], "tasks": [{"task": "never"}]},
    ]}, ctx(tmp_path))
    assert not r.ok and [t["task"] for t in seen] == ["one", "boom"]


def test_cancel_does_not_start_waiting_tasks(tmp_path, monkeypatch):
    seen = []

    def delegate(args, c):
        seen.append(args["task"])
        c.cancel.set()
        return ToolResult("done")

    monkeypatch.setattr(wf, "delegate", delegate)
    c = ctx(tmp_path)
    c.config.limits["agents.at_once"] = 1
    result = wf.workflow({"stages": [{"for_each": ["first", "later"], "task": "{item}"}]}, c)
    assert not result.ok and not result.data["complete"] and seen == ["first"]
