"""Reliability at the boundary between dispatch, observation and crash recovery."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from cuse import journal
from cuse.tools import registry
from cuse.types import ToolResult

from .test_loop import PLAN, add, done, go, only_core_and_test_tools, reply, results  # noqa: F401


def test_claim_survives_a_torn_tail_and_concurrent_callers(tmp_path):
    j = journal.Journal(tmp_path)
    j.path.write_bytes(b'{"torn":"\\xe2')
    with ThreadPoolExecutor(6) as pool:
        states = list(pool.map(lambda _: journal.Journal(tmp_path).claim("k", "send", "message", 1)[0],
                               range(6)))
    assert states.count("run") == 1 and states.count("maybe") == 5
    assert journal.Journal(tmp_path).guard("k")[0] == "maybe"


@pytest.mark.parametrize("failure", ["timeout", "missing", "check_error", "explicit", "unchanged"])
def test_uncertain_effect_blocks_repeat_and_survives_resume(tmp_path, failure):
    sent = []

    def send(args, ctx):
        sent.append(args)
        if failure == "timeout":
            raise TimeoutError("lost acknowledgment")
        return ToolResult("sent", uncertain=failure == "explicit", changed=failure != "unchanged")

    def check(args, ctx, result):
        if failure == "check_error":
            raise OSError()
        return False

    add("send", send, effect="external")
    if failure in ("missing", "check_error"):
        registry.get("send").postcondition = check
    action = ("send", {"text": "one"})
    _, _, s = go(tmp_path, reply(PLAN), reply(action), reply(action), reply(done()))
    first, second = [r for r in results(s) if r["name"] == "send"]
    assert first["outcome"] == "uncertain" and not first["ok"] and "before retrying" in first["content"]
    assert second["data"]["duplicate"] and len(sent) == 1
    assert journal.Journal(s.dir).unsettled()[0]["what"].startswith("send ")


def test_parallel_duplicates_are_reserved_before_dispatch(tmp_path):
    sent = []
    add("send", lambda a, c: sent.append(a) or ToolResult("ok"), effect="external", parallel=True)
    action = ("send", {"text": "one"})
    _, _, s = go(tmp_path, reply(PLAN), reply(action, action), reply(done()))
    assert len(sent) == 1
    assert [r["ok"] for r in results(s) if r["name"] == "send"] == [True, False]


def test_shared_resource_waits_for_write(tmp_path):
    seen = []
    add("change", lambda a, c: seen.append("write") or ToolResult("ok"), effect="act", parallel=True)
    add("inspect", lambda a, c: seen.append("read") or ToolResult("ok"), parallel=True)
    for name in ("change", "inspect"):
        registry.get(name).resources = lambda a, c: {"board"}
    _, _, s = go(tmp_path, reply(PLAN), reply(("change", {"text": "a"}), ("inspect", {"text": "b"})),
                 reply(done()), limits={"run.durable": 1})
    events = [e["type"] for e in s.events() if e.get("name") in ("change", "inspect")
              and e["type"] in ("started", "tool")]
    assert events == ["started", "tool", "started", "tool"]
    assert seen == ["write", "read"]
