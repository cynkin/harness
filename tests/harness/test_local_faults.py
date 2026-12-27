"""The loop's side of model profiles and the three faults the local runs showed
(internal notes, "Code or model"): repeated failing calls without a signature, an
empty reply that used tokens, empty native replies switching to constrained calls; and the
repair message, the thinking switch per step, one call per reply."""
import json

from cuse import llm, loop, prompts
from cuse.config import Config
from cuse.session import Session
from cuse.types import Reply, ToolResult, Usage

from .test_loop import (GOAL, PLAN, Checker, Gate, Strong, add, done, only_core_and_test_tools,  # noqa: F401
                        reminders, reply, results)


class LocalDriver(llm.Chain):
    """A scripted driver that is one of our providers, so the loop passes it thinking and calls."""

    def __init__(self, *script):
        super().__init__([], "driver")
        self.script, self.seen = list(script), []

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None, on_delta=None, cancel=None,
             calls=None):
        self.seen.append({"messages": [dict(m) for m in messages], "thinking": thinking, "calls": calls})
        return self.script.pop(0)


def empty(completion=40):
    return Reply("", [], Usage(prompt=100, completion=completion), {"role": "assistant", "content": ""}, "ol:q", 0.01)


def go(tmp_path, *script, profile=None, provider="ol", checker=None):
    providers = {"ol": {"kind": "ollama", "url": "http://x:11434"}, "ds": {"kind": "openai", "url": "https://x"}}
    config = Config(root=tmp_path, models={"driver": [f"{provider}:q"]}, providers=providers,
                    profiles={"q": profile} if profile else {})
    driver = LocalDriver(*script)
    out = loop.run(GOAL, config=config, driver=driver, gate=Gate(), checker=checker or Checker(True),
                   strong=Strong(), toolsets=["test"])
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def test_the_same_failing_call_three_times_is_a_stall(tmp_path):
    add("shellish", run=lambda a, c: ToolResult("command failed", ok=False), effect="write")
    bad = ("shellish", {"text": "x"})
    out, _, session = go(tmp_path, reply(PLAN), reply(bad), reply(bad), reply(bad), reply(done()))
    assert out.status == "done"
    stall = [r for r in reminders(session) if "stall" in r["kinds"]]
    assert stall and "the same failing shellish call 3 times" in stall[0]["content"]


def test_different_arguments_or_a_success_reset_the_count(tmp_path):
    add("shellish", run=lambda a, c: ToolResult("no", ok=a["text"] == "ok"), effect="write")
    calls = [("shellish", {"text": t}) for t in ("x", "x", "ok", "x", "y", "x")]
    out, _, session = go(tmp_path, reply(PLAN), *[reply(c) for c in calls], reply(done()))
    assert not [r for r in reminders(session) if "stall" in r["kinds"]]


def test_an_empty_reply_with_tokens_is_an_unreadable_call(tmp_path):
    out, driver, session = go(tmp_path, reply(PLAN), empty(), empty(completion=0), reply(done()))
    texts = [r["content"] for r in reminders(session)]
    assert texts[0].startswith("[harness] Your tool call could not be read")
    assert "only these tools exist" in texts[0].lower() and "echo" in texts[0]
    assert texts[1] == prompts.NO_TOOL_CALL


def test_two_empty_native_replies_switch_the_run_to_constrained(tmp_path):
    out, driver, session = go(tmp_path, reply(PLAN), empty(), empty(), reply(done()))
    assert [s["calls"] for s in driver.seen] == [None, None, None, "constrained"]
    assert [e for e in session.events() if e["type"] == "calls_switched"]


def test_hosted_drivers_never_switch_calls_and_think_on_plan(tmp_path):
    """Calls stay native. Thinking is think "plan" since 10 Dec (the owner, speed-screen.md):
    on for the first step, then a switch per reply."""
    out, driver, _ = go(tmp_path, reply(PLAN), empty(), empty(), reply(done()), provider="ds")
    assert all(s["calls"] is None for s in driver.seen)
    assert driver.seen[0]["thinking"] is True and all(isinstance(s["thinking"], bool) for s in driver.seen)


def test_think_plan_thinks_on_the_first_step_after_a_stall_and_after_a_refusal(tmp_path):
    add("act", run=lambda a, c: ToolResult("nothing", changed=False), effect="write")
    act = ("act", {"text": "x"})
    out, driver, _ = go(tmp_path, reply(PLAN), reply(act), reply(act), reply(act), reply(("echo", {"text": "a"})),
                        reply(done()), reply(("echo", {"text": "b"})), reply(done()),
                        checker=Checker(False, True))
    # step 1 plan, 2-4 act (the third is a stall), 5 echo, 6 finish refused, 7 echo, 8 finish
    assert [s["thinking"] for s in driver.seen] == [True, False, False, False, True, False, True, False]


def test_think_never_passes_nothing(tmp_path):
    out, driver, _ = go(tmp_path, reply(PLAN), reply(done()), profile={"think": "never"})
    assert [s["thinking"] for s in driver.seen] == [None, None]


def test_one_call_per_reply_runs_the_first_and_says_so(tmp_path):
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": "1"}), ("echo", {"text": "2"})), reply(done()))
    echoes = [r for r in results(session) if r["name"] == "echo"]
    assert len(echoes) == 1 and echoes[0]["args"] == {"text": "1"}
    logged = [e for e in session.events() if e["type"] == "assistant"][1]["message"]
    assert len(logged["tool_calls"]) == 1
    assert any("one_at_a_time" in r["kinds"] for r in reminders(session))


def test_parallel_calls_allowed_by_the_profile(tmp_path):
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": "1"}), ("echo", {"text": "2"})), reply(done()),
                         profile={"parallel_calls": True})
    assert len([r for r in results(session) if r["name"] == "echo"]) == 2


def test_the_repair_message_names_the_field_what_was_sent_and_the_schema(tmp_path):
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": 5})), reply(done()))
    bad = [r for r in results(session) if r["name"] == "echo"][0]["content"]
    assert "text must be string, not int 5" in bad and 'You sent: {"text": 5}' in bad
    assert json.dumps({"type": "object", "properties": {"text": {"type": "string"}}})[:30] in bad


def test_hosted_runs_keep_the_short_message(tmp_path):
    out, _, session = go(tmp_path, reply(PLAN), reply(("echo", {"text": 5})), reply(done()), provider="ds")
    bad = [r for r in results(session) if r["name"] == "echo"][0]["content"]
    assert bad == prompts.BAD_ARGS.format(name="echo", fault="text must be string, not int 5")
