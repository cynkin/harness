"""Pause holds before any tool of a reply acts; a run that ends while paused closes its pause;
the "sandboxed" word on shell steps (docs/designs/app-controls.md, docs/designs/sandbox.md)."""
import threading
import time

from cuse.app.runs import Runs
from cuse.summary import summarize
from cuse.types import ToolResult
from tests.harness.test_app_controls import held
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_loop import PLAN, add, done, reply


def _probe():
    ran = []
    add("probe", run=lambda a, c: (ran.append(time.monotonic()), ToolResult("probed"))[1])
    return ran


def test_a_pause_during_the_model_call_holds_its_tool_until_resumed(tmp_path):
    ran = _probe()
    go_on = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), held(go_on, reply(("probe", {"text": "p"}))), reply(done())])
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.pause(sid)                       # pressed while the model is replying
    go_on.set()
    time.sleep(1.0)
    assert ran == []                        # the reply came, its tool waits
    h.runs.pause(sid, False)
    assert h.finished(sid) == "done"
    assert len(ran) == 1


def test_a_stop_while_paused_never_runs_the_tool(tmp_path):
    ran = _probe()
    go_on = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), held(go_on, reply(("probe", {"text": "p"}))), reply(done())])
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.pause(sid)
    go_on.set()
    time.sleep(0.5)
    h.runs.stop(sid)
    assert h.finished(sid) == "stopped"
    assert ran == []


def test_paused_time_before_the_tool_is_not_run_time(tmp_path):
    _probe()
    go_on = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), held(go_on, reply(("probe", {"text": "p"}))), reply(done())],
                limits={"seconds": 2})
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.pause(sid)
    go_on.set()
    time.sleep(2.5)
    h.runs.pause(sid, False)
    assert h.finished(sid) == "done"


# ---- a run that ends while paused --------------------------------------------------------------

def test_a_run_stopped_while_paused_closes_the_pause_before_end(tmp_path):
    go_on = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), held(go_on, reply(("echo", {"text": "x"})))])
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.pause(sid)
    go_on.set()
    time.sleep(0.5)
    h.runs.stop(sid)
    assert h.finished(sid) == "stopped"
    events = h.runs.events(sid)
    kinds = [(e["type"], e.get("on")) for e in events if e["type"] in ("pause", "end")]
    assert kinds == [("pause", True), ("pause", False), ("end", None)]
    assert h.runs.paused_seconds(sid, events, "stopped") >= 0.4


def test_an_unclosed_pause_counts_up_to_the_end_event():
    runs = Runs.__new__(Runs)
    events = [{"type": "pause", "on": True, "t": 100.0}, {"type": "tool", "t": 101.0},
              {"type": "end", "t": 104.5}]
    assert runs.paused_seconds("s", events, "stopped") == 4.5
    closed = [{"type": "pause", "on": True, "t": 100.0}, {"type": "pause", "on": False, "t": 102.0},
              {"type": "end", "t": 110.0}]
    assert runs.paused_seconds("s", closed, "done") == 2.0


# ---- the "sandboxed" word ----------------------------------------------------------------------

def test_a_sandboxed_shell_step_says_so():
    line = summarize("shell_run", {"command": "dir"}, "ok", data={"sandboxed": True}).text
    assert line.endswith(" (sandboxed)")


def test_an_outside_shell_step_says_so():
    line = summarize("shell_run", {"command": "dir"}, "ok", data={"sandboxed": False}).text
    assert line.endswith(" (ran outside the sandbox)")


def test_without_the_key_the_line_is_unchanged():
    plain = summarize("shell_run", {"command": "dir"}, "ok")
    assert summarize("shell_run", {"command": "dir"}, "ok", data={}) == plain
    assert summarize("shell_run", {"command": "dir"}, "ok", data=None) == plain
    assert "sandbox" not in plain.text
    assert summarize("read_file", {"path": "a"}, "x", data={"sandboxed": True}) == summarize("read_file", {"path": "a"}, "x")
