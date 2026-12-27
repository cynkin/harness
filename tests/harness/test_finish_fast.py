"""speed-screen.md 13, parts 1, 2 and the finish half of 5: finish after a list in the same reply,
an answer without a tool as a finish attempt, and the short-answer wording."""
from cuse import limits, prompts
from cuse.tools import registry
from cuse.types import ToolResult

from .test_loop import PLAN, Checker, add, done, go, reminders, reply, results
from .test_loop import only_core_and_test_tools   # noqa: F401  (autouse: core and test tools only)


def kinds(session):
    return [k for e in reminders(session) for k in e["kinds"]]


ECHO = ("echo", {"text": "x"})


def test_a_text_reply_after_an_action_is_a_verified_finish(tmp_path):
    checker = Checker(True)
    out, driver, s = go(tmp_path, reply(PLAN, ECHO), reply(content="The answer is 42."), checker=checker)
    assert out.status == "done" and out.answer == "The answer is 42." and len(driver.seen) == 2
    assert checker.asked and "echo x" in checker.asked[0]       # checked as a finish, on the results
    assert not reminders(s)


def test_a_text_reply_on_the_first_reply_is_a_reminder(tmp_path):
    out, driver, s = go(tmp_path, reply(content="Which file?"), reply(PLAN, ECHO, done()))
    assert out.status == "done" and "no_tool" in kinds(s)


def test_a_text_reply_after_only_a_plan_is_not_a_finish(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN), reply(content="Planned."), reply(ECHO, done()))
    assert out.status == "done" and "no_tool" in kinds(s)


def test_a_refused_text_finish_goes_back_and_the_run_continues(tmp_path):
    out, driver, s = go(tmp_path, reply(PLAN, ECHO), reply(content="Probably 41."), reply(done()),
                        checker=Checker(False, True))
    assert out.status == "done" and out.answer == "42"
    sent = [m["content"] for m in driver.seen[2]["messages"] if m["role"] == "user"]
    assert any(c.startswith("Not finished: the check says") for c in sent)
    assert "finish" in kinds(s)


def test_a_refused_text_finish_counts_as_silent(tmp_path):
    out, _, _ = go(tmp_path, reply(PLAN, ECHO), reply(content="a"), reply(content="b"),
                   limits={"run.max_silent": 2}, checker=Checker(False, False))
    assert out.status == "gave_up"


def test_text_finish_switch_off_keeps_the_old_reminder(tmp_path):
    out, _, s = go(tmp_path, reply(PLAN, ECHO), reply(content="The answer is 42."), reply(done()),
                   limits={"run.text_finish": 0})
    assert out.status == "done" and out.answer == "42" and "no_tool" in kinds(s)


def test_finish_after_a_list_that_ran_ends_the_run(tmp_path):
    steps = [{"tool": "echo", "args": {"text": "a"}, "expect": "echo a"}]
    out, driver, s = go(tmp_path, reply(("do_steps", {"steps": steps}), done()))
    assert out.status == "done" and len(driver.seen) == 1


def test_finish_after_a_list_that_stopped_is_skipped(tmp_path):
    add("broken", run=lambda a, c: ToolResult("no such control", ok=False), effect="act")
    steps = [{"tool": "broken", "args": {}, "expect": ""}]
    out, driver, s = go(tmp_path, reply(("do_steps", {"steps": steps}), done()), reply(done("42", "again")))
    assert out.status == "done" and len(driver.seen) == 2
    finishes = [e for e in results(s) if e["name"] == "finish"]
    assert not finishes[0]["ok"] and "skipped" in finishes[0]["content"].lower()
    assert finishes[1]["ok"]


def test_the_prompt_teaches_finish_with_a_list_unless_switched_off():
    assert prompts.FINISH_WITH_LIST in prompts.system(None)
    # run.short_plans is on by default (speed-screen.md 17): only rule 1 differs from SYSTEM.
    assert prompts.system(None) == prompts.SYSTEM.replace(prompts.PLAN_RULE, prompts.SHORT_PLAN_RULE)

    class Cfg:
        limits = {"run.finish_with_list": 0}
    assert prompts.FINISH_WITH_LIST not in prompts.system(Cfg())
    assert "finish" in prompts.system(Cfg())


def test_the_finish_text_and_prompt_ask_for_a_short_answer():
    finish = registry.get("finish") if hasattr(registry, "get") else None
    text = finish.description if finish else ""
    assert "one or two lines" in text
    assert "one or two lines" in prompts.SYSTEM
    assert limits.get(None, "run.finish_with_list") == 1 and limits.get(None, "run.text_finish") == 1
