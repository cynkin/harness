"""Interruption, acknowledgement loss and contention at the driver boundary."""
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from cuse import journal, loop
from cuse.session import Session
from cuse.tools import registry
from cuse.types import ToolResult
from .test_loop import PLAN, Gate, add, done, go, only_core_and_test_tools, reply, results  # noqa: F401


@pytest.mark.parametrize("boundary", ["approval", "prepared", "submit", "worker", "dispatch"])
def test_stop_at_each_boundary(tmp_path, monkeypatch, boundary):
    cancel = threading.Event()
    ran = []
    add("send", lambda a, c: ran.append(a) or ToolResult("sent"), effect="external", parallel=True)
    original = loop.Run.prepare
    execute = loop.Run.execute
    call_tool = loop.Run.call_tool
    called = []

    class Approver:
        def ask(self, tool, args, decision):
            called.append(args)
            if boundary == "approval":
                cancel.set()
            return "once"

    def prepare(self, call, skip):
        result = original(self, call, skip)
        if boundary == "prepared" and call.name == "send":
            cancel.set()
        return result

    def submit(self, batch, prepared):
        if boundary == "submit" and batch[0].name == "send":
            cancel.set()
        return execute(self, batch, prepared)

    def worker(self, tool, args, call_id=""):
        if boundary == "worker" and tool.name == "send":
            cancel.set()
        return call_tool(self, tool, args, call_id)

    if boundary == "dispatch":
        dispatch = journal.Journal.claim

        def stop_after_claim(self, *a, **kw):
            result = dispatch(self, *a, **kw)
            cancel.set()
            return result
        monkeypatch.setattr(journal.Journal, "claim", stop_after_claim)
    monkeypatch.setattr(loop.Run, "prepare", prepare)
    monkeypatch.setattr(loop.Run, "execute", submit)
    monkeypatch.setattr(loop.Run, "call_tool", worker)
    out, _, s = go(tmp_path, reply(PLAN), reply(("send", {"text": "one"}), ("send", {"text": "two"})),
                   reply(done()), gate=Gate({"send": "ask"}), approver=Approver(), cancel=cancel)
    assert not ran and out.status == "stopped"
    if boundary in ("approval", "prepared"):
        assert len(called) == 1
    assert not journal.Journal(s.dir).unsettled()
    assert [e["outcome"] for e in results(s) if e["name"] == "send"] == ["cancelled", "cancelled"]


@pytest.mark.parametrize("effect", ["exec", "act", "write", "external"])
def test_lost_ack_prohibits_retry_and_verified_finish(tmp_path, effect):
    ran = []
    add("execute_job", lambda a, c: ran.append(a) or ToolResult("timeout", uncertain=True), effect=effect)
    action = "execute_job", {"text": "one"}
    out, _, s = go(tmp_path, reply(PLAN), reply(action), reply(action), reply(done()), limits={"run.durable": 1})
    assert len(ran) == 1
    assert out.status == "doubted" and out.verified != "yes"
    assert results(s)[-2]["data"]["duplicate"]
    assert journal.Journal(s.dir).unsettled()[0]["tool"] == "execute_job"


@pytest.mark.parametrize("effect", ["act", "exec", "write"])
def test_intentional_repeat_after_success(tmp_path, effect):
    ran = []
    add("again", lambda a, c: ran.append(a) or ToolResult("ok"), effect=effect)
    action = "again", {"text": "one"}
    out, _, _ = go(tmp_path, reply(PLAN), reply(action), reply(action), reply(done()))
    assert len(ran) == 2 and out.status == "done"


def test_lost_final_record_does_not_free_the_action(tmp_path, monkeypatch):
    ran = []
    add("job", lambda a, c: ran.append(a) or ToolResult("ok"), effect="exec")
    write = journal.Journal._write

    def fail(self, entry):
        if entry["state"] == "done":
            raise OSError("disk full")
        write(self, entry)

    monkeypatch.setattr(journal.Journal, "_write", fail)
    action = "job", {"text": "one"}
    out, _, s = go(tmp_path, reply(PLAN), reply(action), reply(action), reply(done()))
    assert len(ran) == 1 and out.status == "doubted"
    assert journal.Journal(s.dir).unsettled()


def test_exit_before_and_after_dispatch(tmp_path):
    root = Path(__file__).resolve().parents[2]
    script = """import os, sys
from cuse.journal import Journal
j = Journal(sys.argv[1])
if sys.argv[2] == 'after':
    if j.claim('x', 'send', 'message', 1)[0] == 'run':
        with open(os.path.join(sys.argv[1], 'receipt'), 'ab') as receipt:
            receipt.write(b'x')
os._exit(13)"""
    for when, expected in (("before", "run"), ("after", "maybe")):
        p = subprocess.run([sys.executable, "-c", script, str(tmp_path), when], cwd=root)
        assert p.returncode == 13
        assert journal.Journal(tmp_path).guard("x")[0] == expected
    subprocess.run([sys.executable, "-c", script, str(tmp_path), "after"], cwd=root)
    assert (tmp_path / "receipt").read_bytes() == b"x"
    recovered = journal.Journal(tmp_path)
    recovered.reconcile("x", completed=True, evidence="receipt observed once")
    assert not recovered.unsettled() and recovered.guard("x")[0] == "done"


def test_two_session_handles_do_not_assign_the_same_sequence(tmp_path):
    first = Session.new("concurrent", root=tmp_path)
    second = Session.load(first.id, root=tmp_path)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda i: (first if i % 2 else second).append("note", number=i), range(40)))
    entries = Session.load(first.id, root=tmp_path).events()
    assert [r["seq"] for r in entries] == list(range(41))
    assert {r["number"] for r in entries[1:]} == set(range(40))


def test_cancel_during_mutation_requires_reconciliation(tmp_path):
    def interrupt(args, ctx):
        ctx.cancel.set()
        return ToolResult("interrupted", ok=False)
    add("write_once", interrupt, effect="write")
    _, _, s = go(tmp_path, reply(PLAN), reply(("write_once", {"text": "x"})))
    assert results(s)[-1]["uncertain"] and journal.Journal(s.dir).unsettled()


def test_corrupt_completion_preserves_dispatch(tmp_path):
    j = journal.Journal(tmp_path)
    j.claim("op", "effect", "action", 1)
    with j.path.open("ab") as f:
        f.write(b'{"key":"op","state":"do\xff')
    assert journal.Journal(tmp_path).claim("op", "effect", "action", 2)[0] == "maybe"


def test_concurrent_process_event_numbers(tmp_path):
    session = Session.new("fixture", root=tmp_path)
    script = """from cuse.session import Session
import sys
s = Session.load(sys.argv[1], root=sys.argv[2])
for i in range(12):
    s.append('note', number=int(sys.argv[3]) * 12 + i)
"""
    writers = [subprocess.Popen([sys.executable, "-c", script, session.id, str(tmp_path), str(i)])
               for i in range(3)]
    assert all(writer.wait(timeout=30) == 0 for writer in writers)
    rows = Session.load(session.id, root=tmp_path).events()
    assert [e["seq"] for e in rows] == list(range(37))
    assert {e["number"] for e in rows[1:]} == set(range(36))
