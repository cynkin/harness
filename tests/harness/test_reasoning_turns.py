"""Earlier turns' reasoning is dropped only inside a compaction (cache-forks.md, B1, case 2: the
24 Nov probe found DeepSeek bills old reasoning and keeps it cached). The current turn's stays."""
from cuse import context
from cuse.session import Session


def reply(session, text, reasoning="I think about it at length. " * 20):
    return session.append("assistant", message={"role": "assistant", "content": text,
                                                "reasoning_content": reasoning})


def two_turns(tmp_path):
    s = Session.new("goal", root=tmp_path)
    s.append("system", content="sys")
    s.append("user", content="first request " + "x" * 4000, turn=1)
    a = reply(s, "first answer")
    s.append("user", content="second request", turn=2, follow_up=True, from_person=True)
    b = reply(s, "second answer")
    return s, a["seq"], b["seq"]


def reasoning_of(session):
    return [m.get("reasoning_content") for m in session.messages() if m["role"] == "assistant"]


def test_normal_steps_keep_all_reasoning(tmp_path):
    s, _, _ = two_turns(tmp_path)
    assert all(reasoning_of(s))


def test_a_compaction_drops_only_earlier_turns_reasoning(tmp_path):
    s, first, second = two_turns(tmp_path)
    assert context.old_reasoning(s) == [first]
    event = context.compact(s, limit=10)
    assert event and event["reasoning"] == [first]
    old, new = reasoning_of(s)
    assert old is None and new
    assert s.events()[first]["message"]["reasoning_content"]      # the log keeps it


def test_one_turn_has_no_old_reasoning(tmp_path):
    s = Session.new("goal", root=tmp_path)
    s.append("system", content="sys")
    s.append("user", content="only request", turn=1)
    reply(s, "answer")
    assert context.old_reasoning(s) == []


def test_dropped_reasoning_is_not_dropped_twice(tmp_path):
    s, first, _ = two_turns(tmp_path)
    context.compact(s, limit=10)
    assert context.old_reasoning(s) == []
