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


def test_stage_one_stubs_old_observations_and_leaves_short_results(tmp_path):
    s = long_run(tmp_path)
    helper = Helper()
    # About 6000 tokens before and 3900 after; each stub holds the path of its file, so a long temp folder adds some (issue 145).
    event = context.compact(s, limit=5000, helper=helper)
    assert event["stage"] == 1 and not helper.asked
    tools = [m for m in s.messages() if m["role"] == "tool"]
    assert tools[-2]["content"].startswith("18:")       # the latest page read is kept
    assert tools[-1]["content"].startswith("19:")       # recent results are kept
    # an old shell result of 1000 characters is under TRIM_OVER: left alone
    assert tools[1]["content"].startswith("1:") and "shortened" not in tools[1]["content"]
    # an old observation (a page read that is not the latest) is one line
    stub = tools[0]["content"]
    assert "shortened to save room" in stub
    path = stub.split("the full text is in ")[1].rstrip("]")
    assert open(path, encoding="utf-8").read().startswith("0:")
    reads = [e for e in s.events() if e["type"] == "tool" and e["name"] == "browser_read"]
    assert str(reads[-2]["seq"]) in event["stubs"]
    assert context.stubs(s) == {}                         # a second pass changes nothing


def test_there_is_no_stage_zero():
    assert not hasattr(context, "early")


def test_a_long_old_result_is_trimmed_to_head_and_tail(tmp_path):
    s = long_run(tmp_path, steps=20, size=10)
    s.append("assistant", message=call(50, "shell_run"))
    big = "H" * 4096 + "M" * 9000 + "T" * 1024
    seq = s.append("tool", call_id="c50", name="shell_run", args={}, content=big, ok=True)["seq"]
    for n in range(60, 70):
        s.append("assistant", message=call(n, "shell_run"))
        s.append("tool", call_id=f"c{n}", name="shell_run", args={}, content="ok", ok=True)
    found = context.stubs(s)
    text = found[seq]
    assert text.startswith("H" * 4096) and text.endswith("T" * 1024)
    assert "M" not in text and "9000 characters trimmed" in text
    path = text.split("the full text is in ")[1].split(" ...]")[0]
    assert open(path, encoding="utf-8").read() == big
    assert len(text) < len(big)


def test_a_result_of_5000_characters_outside_the_window_is_left_alone(tmp_path):
    s = long_run(tmp_path, steps=20, size=5000)
    shells = [e for e in s.events() if e["type"] == "tool" and e["name"] == "shell_run"]
    assert not {e["seq"] for e in shells} & set(context.stubs(s))


def test_a_result_cut_at_record_time_is_trimmed_to_the_same_file(tmp_path):
    s = long_run(tmp_path, steps=20, size=10)
    s.append("assistant", message=call(50, "shell_run"))
    saved = s.save_output("full text")
    cut = "A" * 9000 + " ... 1 characters left out ... " + "Z" * 500
    seq = s.append("tool", call_id="c50", name="shell_run", args={}, content=cut, ok=True,
                   saved=str(saved))["seq"]
    for n in range(60, 70):
        s.append("assistant", message=call(n, "shell_run"))
        s.append("tool", call_id=f"c{n}", name="shell_run", args={}, content="ok", ok=True)
    text = context.stubs(s)[seq]
    assert str(saved) in text and text.startswith("A" * 4096)


def test_recent_results_are_never_trimmed(tmp_path):
    s = long_run(tmp_path, steps=2, size=20000)
    assert not [q for q in context.stubs(s) if s.events()[q - 1]["name"] == "shell_run"]


def test_drop_still_makes_a_one_line_stub(tmp_path):
    s = long_run(tmp_path, steps=2, size=1000)
    seq = [e for e in s.events() if e["type"] == "tool" and e["name"] == "shell_run"][0]["seq"]
    event = context.drop(s, seq)
    assert event["stage"] == "drop" and "shortened to save room" in event["stubs"][str(seq)]


def test_stage_two_summarises_all_but_the_newest_messages(tmp_path):
    s = long_run(tmp_path)
    helper = Helper()
    event = context.compact(s, limit=200, helper=helper, count=lambda u, m="": None)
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
    """23 Nov (internal notes): the whole history is resent unchanged with the instruction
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
