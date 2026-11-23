"""Follow-ups (docs/designs/terminal.md, "The conversation"): loop.run(..., session=s,
follow_up=text) carries a finished session on with the person's next request."""
import pytest

from cuse import loop, prompts
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry

from .test_loop import PLAN, Checker, Driver, Gate, Strong, add, done, reply

DONE_PLAN = "[x] look\n[x] answer"    # PLAN, shown as finished in the follow-up message


@pytest.fixture(autouse=True)
def only_core_and_test_tools(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    add("echo")


def first_run(tmp_path, *script, limits=None, checker=None):
    config = Config(root=tmp_path)
    config.limits.update(limits or {})
    driver = Driver(*(script or (reply(PLAN), reply(("echo", {"text": "one"})), reply(done()))))
    out = loop.run("write the first thing", config=config, driver=driver, gate=Gate(),
                   checker=checker or Checker(True), toolsets=["test"], strong=Strong())
    return config, out, driver


def again(tmp_path, config, out, text, *script, checker=None):
    session = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    driver = Driver(*script)
    checker = checker or Checker(True)
    nxt = loop.run("ignored", config=config, session=session, follow_up=text, driver=driver, gate=Gate(),
                   checker=checker, toolsets=["test"], strong=Strong())
    return nxt, driver, checker, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def test_a_follow_up_continues_the_same_session_with_its_whole_history(tmp_path):
    config, out, d1 = first_run(tmp_path)
    before = Session.load(out.session_id, root=tmp_path / "runs" / "sessions").messages()
    nxt, d2, _, s = again(tmp_path, config, out, "now the second thing",
                          reply(PLAN, ("echo", {"text": "two"})), reply(done("43")))
    assert (nxt.status, nxt.answer, nxt.session_id) == ("done", "43", out.session_id)
    sent = d2.seen[0]["messages"]
    assert sent[:len(before)] == before                 # the cached prefix is untouched
    assert sent[len(before):] == [{"role": "user", "content": prompts.follow_up_message("now the second thing", DONE_PLAN)}]
    assert d2.seen[0]["tools"] == d1.seen[0]["tools"]
    events = s.events()
    assert sum(e["type"] == "system" for e in events) == 1 and s.goal == "write the first thing"
    [user] = [e for e in events if e["type"] == "user" and e.get("follow_up")]
    assert user["from_person"] is True
    assert [e["status"] for e in events if e["type"] == "end"] == ["done", "done"]
    assert not any(e["type"] == "reminder" and "resumed" in e["kinds"] for e in events)


def test_a_follow_up_must_plan_again(tmp_path):
    config, out, _ = first_run(tmp_path)
    config.limits["plan_first"] = 1                     # looser-limits.md: off by default
    nxt, d2, _, s = again(tmp_path, config, out, "and another",
                          reply(("echo", {"text": "straight in"})), reply(PLAN), reply(done()))
    assert nxt.status == "done"
    tools = [e for e in s.events() if e["type"] == "tool"]
    assert tools[3]["name"] == "echo" and tools[3]["content"] == prompts.PLAN_FIRST


def test_step_and_time_budgets_start_again(tmp_path):
    config, out, _ = first_run(tmp_path, limits={"steps": 3})
    assert out.steps == 3
    nxt, _, _, _ = again(tmp_path, config, out, "more",
                         reply(PLAN), reply(("echo", {"text": "x"})), reply(done()))
    assert (nxt.status, nxt.steps) == ("done", 3)


def test_the_token_budget_is_the_turns_own(tmp_path):
    # docs/designs/conversation.md, 1: limits are per turn. Turn 1 spent 330 of 400; turn 2
    # starts again at 0, so its three replies (330) fit.
    config, out, _ = first_run(tmp_path, limits={"tokens": 400})     # three replies of 110 tokens: 330
    assert out.status == "done"
    nxt, d2, _, s = again(tmp_path, config, out, "more",
                          reply(PLAN), reply(("echo", {"text": "x"})), reply(done()))
    assert nxt.status == "done" and nxt.steps == 3


def test_the_finish_is_judged_on_the_latest_request_with_the_first_goal_as_background(tmp_path):
    config, out, _ = first_run(tmp_path)
    nxt, _, checker, _ = again(tmp_path, config, out, "now translate it to French",
                               reply(PLAN), reply(done("bonjour")))
    facts = checker.asked[0]
    assert "Goal (the person's latest request, the one to judge): now translate it to French" in facts
    assert "background only" in facts and "write the first thing" in facts
    assert facts.index("write the first thing") < facts.index("now translate it")


def test_the_verifier_sees_files_the_first_goal_named(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "report.txt").write_text("the report body", encoding="utf-8")
    config = Config(root=tmp_path)
    out = loop.run("write report.txt", config=config, driver=Driver(reply(PLAN), reply(done())), gate=Gate(),
                   checker=Checker(True), toolsets=["test"], strong=Strong(), workdir=tmp_path / "work")
    session = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    checker = Checker(True)
    loop.run("", config=config, session=session, follow_up="add a title to it",
             driver=Driver(reply(PLAN), reply(done())), gate=Gate(), checker=checker, toolsets=["test"],
             strong=Strong(), workdir=tmp_path / "work")
    assert "the report body" in checker.asked[0]


def test_two_follow_ups_in_a_row(tmp_path):
    config, out, _ = first_run(tmp_path)
    again(tmp_path, config, out, "second", reply(PLAN), reply(done()))
    nxt, d3, checker, s = again(tmp_path, config, out, "third", reply(PLAN), reply(done("3")))
    assert nxt.status == "done"
    assert "third" in checker.asked[0] and "second" not in checker.asked[0]
    assert [m["content"] for m in d3.seen[0]["messages"] if m["role"] == "user"][-2:] == [
        prompts.follow_up_message("second", DONE_PLAN), prompts.follow_up_message("third", DONE_PLAN)]


def test_a_follow_up_after_a_stopped_run(tmp_path):
    config, out, _ = first_run(tmp_path, reply(PLAN), KeyboardInterrupt())
    assert out.status == "stopped"
    nxt, _, _, _ = again(tmp_path, config, out, "carry on but shorter", reply(PLAN), reply(done()))
    assert nxt.status == "done"


def test_a_follow_up_needs_a_session(tmp_path):
    with pytest.raises(ValueError):
        loop.run("g", config=Config(root=tmp_path), follow_up="more", driver=Driver(), gate=Gate(),
                 checker=Checker(), toolsets=["test"])


def test_run_start_hooks_fire_for_a_follow_up(tmp_path):
    import sys
    config, out, _ = first_run(tmp_path)
    config.hooks = [{"on": "run_start", "run": f'"{sys.executable}" -c "import json,sys; print(json.load(sys.stdin)[\'request\'])"'}]
    nxt, d2, _, _ = again(tmp_path, config, out, "the next one", reply(PLAN), reply(done()))
    assert d2.seen[0]["messages"][-1]["content"] == prompts.HOOK_NOTE.format(note="the next one")


def test_the_follow_up_message_asks_for_a_new_plan_and_shows_the_old_one_finished(tmp_path):
    config, out, _ = first_run(tmp_path, reply(PLAN), reply(("echo", {"text": "one"})), reply(done()))
    nxt, d2, _, _ = again(tmp_path, config, out, "next", reply(PLAN), reply(done()))
    text = d2.seen[0]["messages"][-1]["content"]
    assert "new plan" in text and "exactly one step in_progress" in text and "update_plan" in text
    assert "previous plan is finished:\n" + DONE_PLAN in text and "[>]" not in text
    assert "previous plan" not in prompts.follow_up_message("x")
    assert "exactly one step in_progress" in prompts.follow_up_message("x")
