"""Token estimates and the two-stage compaction."""
from cuse import context
from cuse.session import Session
from cuse.types import Reply, Usage
from cuse.verify import ProviderError


class Helper:
    """A stand-in helper model that records what it was asked to summarise."""

    def __init__(self, answer="Goal: x\nDone: a few things", error=None):
        self.answer, self.error, self.asked = answer, error, []

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None):
        self.asked.append(messages)
        if self.error:
            raise self.error
        return Reply(self.answer, [], Usage(prompt=500, completion=50), {"role": "assistant"}, "helper")


def call(n, name):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": "{}"}}]}


def long_run(tmp_path, steps=20, size=1000):
    """A session of `steps` calls, alternating a page read (with a signature) and a shell call."""
    s = Session.new("g", root=tmp_path)
    s.append("system", content="SYS")
    s.append("user", content="Goal: g")
    for n in range(steps):
        name = "browser_read" if n % 2 == 0 else "shell_run"
        s.append("assistant", message=call(n, name))
        s.append("tool", call_id=f"c{n}", name=name, args={}, content=f"{n}:" + "x" * size, ok=True,
                 signature=f"page{n}" if name == "browser_read" else None)
        if n == 3:
            s.append("assistant", message=call(100, "note"))
            s.append("tool", call_id="c100", name="note", args={"text": "price is 9.99"}, content="Noted.", ok=True)
    return s


def test_estimate_counts_characters_and_prefers_the_real_count():
    msgs = [{"role": "user", "content": "a" * 350}, {"role": "assistant", "content": "", "reasoning_content": "b" * 35}]
    assert context.estimate(msgs) == 110
    assert context.tokens(msgs, known=(1000, 1)) == 1000 + 10
    assert context.tokens(msgs, known=None) == 110


def test_nothing_happens_under_the_limit(tmp_path):
    s = long_run(tmp_path, steps=2, size=10)
    assert context.compact(s, limit=10_000, helper=Helper()) is None
    assert not [e for e in s.events() if e["type"] == "compaction"]


def test_stage_one_stubs_old_observations_and_old_long_results(tmp_path):
    s = long_run(tmp_path)
    helper = Helper()
    event = context.compact(s, limit=3000, helper=helper)
    assert event["stage"] == 1 and not helper.asked
    tools = [m for m in s.messages() if m["role"] == "tool"]
    assert tools[-2]["content"].startswith("18:")       # the latest page read is kept
    assert tools[-1]["content"].startswith("19:")       # recent results are kept
    assert "shortened to save room" in tools[0]["content"]
    stub = tools[0]["content"]
    path = stub.split("the full text is in ")[1].rstrip("]")
    assert open(path, encoding="utf-8").read().startswith("0:")
    # the earlier read in the recent window is an old observation of the same surface
    reads = [e for e in s.events() if e["type"] == "tool" and e["name"] == "browser_read"]
    assert str(reads[-2]["seq"]) in event["stubs"]
    # a second pass does not stub the stubs again
    assert context.stubs(s) == {}


def test_stage_two_summarises_all_but_the_newest_messages(tmp_path):
    s = long_run(tmp_path)
    helper = Helper()
    event = context.compact(s, limit=200, helper=helper, count=lambda u: None)
    assert event["stage"] == 2 and len(helper.asked) == 1
    msgs = s.messages()
    assert msgs[0]["content"] == "SYS" and msgs[1]["content"] == "Goal: g"
    assert msgs[2]["role"] == "user" and "Done: a few things" in msgs[2]["content"]
    assert "- price is 9.99" in msgs[2]["content"]        # notes survive verbatim
    assert msgs[3]["role"] == "assistant"                  # never a tool result cut from its call
    assert len(msgs) - 3 <= context.KEEP


def test_a_later_compaction_updates_the_summary(tmp_path):
    s = long_run(tmp_path)
    context.compact(s, limit=200, helper=Helper("FIRST"))
    for n in range(20, 34):
        s.append("assistant", message=call(n, "shell_run"))
        s.append("tool", call_id=f"c{n}", name="shell_run", args={}, content="y" * 1000, ok=True)
    helper = Helper("SECOND")
    context.compact(s, limit=200, helper=helper)
    assert "FIRST" in helper.asked[0][1]["content"]       # the old summary is what gets updated
    summaries = [m for m in s.messages() if "Summary of the earlier part" in (m.get("content") or "")]
    assert len(summaries) == 1 and "SECOND" in summaries[0]["content"]


def test_without_a_helper_only_stage_one_runs(tmp_path):
    s = long_run(tmp_path)
    event = context.compact(s, limit=200, helper=Helper(error=ProviderError("down")))
    assert event["stage"] == 1
    assert context.compact(s, limit=200, helper=None) is None     # nothing more it can do
    assert all(e.get("stage") != 2 for e in s.events() if e["type"] == "compaction")


def test_the_summary_is_asked_on_the_drivers_own_conversation(tmp_path):
    """23 Nov (docs/compare-dsh.md): the whole history is resent unchanged with the instruction
    last, so it is a cache hit; the helper is not asked."""
    s = long_run(tmp_path, steps=40)
    driver, helper = Helper("Goal: g\nDone: read pages"), Helper()
    before = s.messages()
    event = context.compact(s, limit=2000, helper=helper, driver=driver, schemas=[{"t": 1}])
    assert event["stage"] == 2 and not helper.asked and len(driver.asked) == 1
    sent = driver.asked[0]
    assert sent[-1]["role"] == "user" and "Summarise" in sent[-1]["content"]
    assert sent[0] == before[0] and len(sent) >= 2


def test_a_driver_that_fails_falls_back_to_the_helper(tmp_path):
    s = long_run(tmp_path, steps=40)
    helper = Helper()
    event = context.compact(s, limit=2000, helper=helper, driver=Helper(error=ProviderError("down")))
    assert event["stage"] == 2 and len(helper.asked) == 1


def test_retry_after_is_honoured_and_backoff_is_jittered():
    from types import SimpleNamespace as NS
    from cuse import llm
    assert llm._wait_for(NS(headers={"Retry-After": "3"}), 0.5) == 3.0
    w = llm._wait_for(NS(headers={}), 2.0)
    assert 2.0 <= w <= 2.5
