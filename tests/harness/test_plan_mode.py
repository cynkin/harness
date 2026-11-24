"""Plan mode (docs/designs/claude-code-adoption.md, 5): only reading tools, then finish "plan"."""
from cuse import loop, prompts
from cuse.session import Session
from cuse.tools.registry import params
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_loop import GOAL, PLAN, add, done, go, reply, results

PLANNED = ("finish", {"status": "plan", "answer": "1. read it\n2. change it", "evidence": ""})


def names(seen):
    return [t["function"]["name"] for t in seen["tools"]]


def test_tools_are_limited_while_planning(tmp_path):
    add("act", effect="write")
    add("shell", effect="exec")
    out, driver, s = go(tmp_path, reply(PLAN), reply(PLANNED), plan=True)
    offered = names(driver.seen[0])
    assert "echo" in offered and {"update_plan", "note", "finish", "ask_user"} <= set(offered)
    assert "act" not in offered and "shell" not in offered
    assert all(names(x) == offered for x in driver.seen)


def test_the_normal_run_has_every_tool(tmp_path):
    add("act", effect="write")
    _, driver, _ = go(tmp_path, reply(PLAN), reply(done()))
    assert "act" in names(driver.seen[0])


def test_finish_plan_ends_the_run_with_status_plan(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN), reply(PLANNED), plan=True)
    assert out.status == "plan" and out.answer.startswith("1. read it")
    assert s.events()[-1]["type"] == "end" and s.events()[-1]["status"] == "plan"
    enum = next(t for t in driver.seen[0]["tools"] if t["function"]["name"] == "finish")["function"]["parameters"]
    assert "plan" in enum["properties"]["status"]["enum"]


def test_status_plan_is_refused_outside_plan_mode(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN), reply(PLANNED), reply(done()))
    finish = [r for r in results(s) if r["name"] == "finish"][0]
    assert not finish["ok"] and out.status == "done"


def test_system_and_the_goal_are_unchanged_and_the_harness_line_is_in_the_first_message(tmp_path):
    _, driver, _ = go(tmp_path, reply(PLAN), reply(PLANNED), plan=True)
    first = driver.seen[0]["messages"]
    assert first[0] == {"role": "system", "content": prompts.SYSTEM}
    assert first[1]["content"].startswith(f"Goal: {GOAL}") and loop.PLAN_LINE in first[1]["content"]
    assert "plan mode" in prompts.SYSTEM.lower() or loop.PLAN_LINE not in prompts.SYSTEM


def test_a_follow_up_has_every_tool_again(tmp_path):
    add("act", effect="write")
    out, _, s = go(tmp_path, reply(PLAN), reply(PLANNED), plan=True)
    from cuse.config import Config
    from tests.harness.test_loop import Checker, Driver, Gate, Strong
    d2 = Driver(reply(PLAN), reply(done()))
    loop.run(GOAL, config=Config(root=tmp_path), driver=d2, gate=Gate(), checker=Checker(True), strong=Strong(),
             toolsets=["test"], session=s, follow_up="Approved: carry out the plan.")
    assert "act" in names(d2.seen[0])


def test_the_start_option_is_accepted_and_runs_in_plan_mode(tmp_path):
    add("act", effect="write")
    h = Harness(tmp_path, [reply(PLAN), reply(PLANNED)])
    sid = h.runs.start(GOAL, {"plan": True})
    assert h.finished(sid) == "plan"
    start = Session.load(sid, root=tmp_path / "runs" / "sessions").events()[0]
    assert start["plan"] is True
    assert "act" not in names(h.drivers[0].seen[0])
