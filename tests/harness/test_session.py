"""The session log: append-only, messages derived from it, resumable."""
import json

from cuse.session import NOT_RUN, Session


def assistant(*call_ids, content="", reasoning="thinking"):
    message = {"role": "assistant", "content": content, "reasoning_content": reasoning}
    if call_ids:
        message["tool_calls"] = [{"id": c, "type": "function",
                                  "function": {"name": "t", "arguments": "{}"}} for c in call_ids]
    return message


def sample(tmp_path):
    s = Session.new("find the thing", root=tmp_path)
    s.append("system", content="SYS")
    s.append("user", content="Goal: find the thing")
    s.append("assistant", message=assistant("c1", "c2"))
    s.append("approval", tool="t", args={}, verdict="allow", kind="", reason="", answer="")
    s.append("tool", call_id="c1", name="t", args={}, content="one")
    s.append("tool", call_id="c2", name="t", args={}, content="two")
    s.append("reminder", kinds=["plan"], content="[harness] plan")
    return s


def test_new_session_has_a_time_sortable_id_and_a_start_event(tmp_path):
    a = Session.new("g", root=tmp_path)
    b = Session.new("g", root=tmp_path)
    assert a.id < b.id
    assert (a.dir / "events.jsonl").exists()
    assert a.events()[0]["type"] == "start" and a.goal == "g"


def test_messages_are_derived_from_the_log(tmp_path):
    msgs = sample(tmp_path).messages()
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool", "tool", "user"]
    assert msgs[2]["reasoning_content"] == "thinking"          # kept verbatim
    assert msgs[3] == {"role": "tool", "tool_call_id": "c1", "content": "one"}
    assert msgs[5]["content"] == "[harness] plan"


def test_load_gives_back_the_same_history(tmp_path):
    s = sample(tmp_path)
    again = Session.load(s.id, root=tmp_path)
    assert again.messages() == s.messages()
    assert again.events() == s.events()
    assert again.goal == "find the thing"


def test_lines_are_only_appended(tmp_path):
    s = sample(tmp_path)
    before = (s.dir / "events.jsonl").read_text(encoding="utf-8")
    s.append("end", status="done")
    after = (s.dir / "events.jsonl").read_text(encoding="utf-8")
    assert after.startswith(before)
    assert [json.loads(l)["seq"] for l in after.splitlines()] == list(range(len(s.events())))


def test_a_line_cut_short_by_a_crash_is_dropped(tmp_path):
    s = sample(tmp_path)
    with open(s.dir / "events.jsonl", "a", encoding="utf-8") as f:
        f.write('{"seq": 99, "type": "assis')
    assert Session.load(s.id, root=tmp_path).messages() == s.messages()


def test_a_call_without_a_result_gets_a_not_run_result(tmp_path):
    s = Session.new("g", root=tmp_path)
    s.append("system", content="S")
    s.append("user", content="U")
    s.append("assistant", message=assistant("c1", "c2"))
    s.append("tool", call_id="c1", name="t", args={}, content="one")
    msgs = s.messages()
    assert msgs[-1] == {"role": "tool", "tool_call_id": "c2", "content": NOT_RUN}
    s.append("reminder", kinds=["resumed"], content="R")
    assert [m["role"] for m in s.messages()][-3:] == ["tool", "tool", "user"]


def test_stubs_replace_tool_text_and_a_summary_replaces_what_it_covers(tmp_path):
    s = sample(tmp_path)
    s.append("assistant", message=assistant("c3"))
    s.append("tool", call_id="c3", name="t", args={}, content="three")
    s.append("compaction", stage=1, stubs={"5": "[stub]"})
    assert s.messages()[3]["content"] == "[stub]"
    s.append("compaction", stage=2, covers=[3, 7], summary="SUMMARY")
    msgs = s.messages()
    assert [m["role"] for m in msgs] == ["system", "user", "user", "assistant", "tool"]
    assert msgs[2]["content"] == "SUMMARY"
    # a later summary that covers the earlier one replaces it
    s.append("compaction", stage=2, covers=[3, 9], summary="NEWER")
    assert [m.get("content") for m in s.messages()] == ["SYS", "Goal: find the thing", "NEWER"]


def test_save_output_keeps_long_text_in_out(tmp_path):
    s = Session.new("g", root=tmp_path)
    p1, p2 = s.save_output("a" * 10), s.save_output("b")
    assert p1.parent == (s.dir / "out").resolve() and p1 != p2
    assert p1.read_text(encoding="utf-8") == "a" * 10
