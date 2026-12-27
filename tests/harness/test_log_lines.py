"""Issue 109: a log line ends at a line feed only. U+2028, U+2029 and U+0085 stand raw in the logs,
and a web page can supply them; no reader may end a line there."""
from __future__ import annotations

import json

import pytest

from cuse.session import Session, log_lines

SEPARATORS = "\u2028\u2029\u0085"


def _session(root) -> Session:
    s = Session.new("a goal", root=root, scheduled="s1")
    s.append("user", content=f"one{SEPARATORS}two")
    s.append("approval", tool="shell", verdict="ask", kind="x", answer="once", relaxed=f"r{SEPARATORS}")
    s.append("end", status="done", answer=f"fine{SEPARATORS}so")
    return s


def test_log_lines_ends_a_line_at_a_line_feed_only():
    assert log_lines(f"a{SEPARATORS}b\x0b\x0c\x1c\x1d\x1ec\n\nd\n") == [f"a{SEPARATORS}b\x0b\x0c\x1c\x1d\x1ec", "d"]
    assert log_lines("") == []


def test_a_session_loads_whole(tmp_path):
    s = _session(tmp_path)
    assert Session.load(s.id, root=tmp_path).events() == s.events()


def test_a_fork_of_it_loads_whole(tmp_path):
    fork = _session(tmp_path).fork_last()
    assert Session.load(fork.id, root=tmp_path).events() == fork.events()


def test_a_last_line_cut_short_is_still_dropped(tmp_path):
    s = _session(tmp_path)
    with open(s.dir / "events.jsonl", "a", encoding="utf-8") as f:
        f.write('{"seq": 4, "ty')
    assert Session.load(s.id, root=tmp_path).events() == s.events()


@pytest.mark.parametrize("module, name", [("cuse.mcp_server", "_events"), ("cuse.schedule", "_events"),
                                          ("cuse.tree", "_events"), ("cuse.usage", "_events")])
def test_the_other_readers_of_a_session_log(tmp_path, module, name):
    import importlib
    s = _session(tmp_path)
    assert getattr(importlib.import_module(module), name)(s.dir / "events.jsonl") == s.events()


def test_search_policy_schedule_and_the_session_list(tmp_path):
    from cuse import policy, schedule, search
    from cuse.tui import commands
    s = _session(tmp_path)
    log = s.dir / "events.jsonl"
    assert search._read_log(log)[0] == s.events()
    assert [a["seq"] for a in policy.relaxed_actions(tmp_path)] == [2]
    assert schedule.last_runs(tmp_path)["s1"]["status"] == "done"
    assert commands._start_end_cost(log)[1] == s.events()[-1]


def test_the_smaller_logs(tmp_path):
    from cuse import aside
    from cuse.app import devices, harness_data
    from cuse.tools import tasks
    row = {"id": "1", "task": f"x{SEPARATORS}y"}
    line = json.dumps(row, ensure_ascii=False) + "\n"
    for name in (aside.FILE, "tasks.jsonl", "results.jsonl"):
        (tmp_path / name).write_text(line, encoding="utf-8")
    assert aside.list_asides(tmp_path) == [row]
    assert tasks.rows(tmp_path) == [row]
    assert harness_data._read_rows(tmp_path / "results.jsonl") == [row]
    devices.log(tmp_path, row)
    devices.log(tmp_path, row)
    assert [r["task"] for r in devices.read_log(tmp_path, 2)] == [row["task"]] * 2


@pytest.mark.parametrize("tail", ['{"seq": 4, "ty', '{"seq": 4, "content": "caf\u00e9', None],
                         ids=["cut", "cut inside a character", "only the line feed is missing"])
def test_what_is_added_after_a_crash_in_a_line_is_kept(tmp_path, tail):
    s = _session(tmp_path)
    log = s.dir / "events.jsonl"
    log.write_bytes(log.read_bytes() + tail.encode()[:-1] if tail else log.read_bytes().rstrip())
    again = Session.load(s.id, root=tmp_path)
    assert again.events() == s.events()
    again.append("user", content="two")
    again.append("user", content="three")
    assert Session.load(s.id, root=tmp_path).events() == again.events()
    assert len(again.events()) == 6
