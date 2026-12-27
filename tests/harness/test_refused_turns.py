"""Replies whose every action is refused, several in a row, are a stall: a reminder, never a stop
(internal notes, FF-025)."""
from .test_loop import PLAN, Gate, add, done, go, only_core_and_test_tools, reminders, reply  # noqa: F401


def stalls(session):
    return [r for r in reminders(session) if "stall" in r["kinds"]]


def test_three_refused_replies_in_a_row_are_a_stall(tmp_path):
    add("poster", effect="external")
    post = ("poster", {"text": "x"})
    out, _, session = go(tmp_path, reply(PLAN), reply(post), reply(post, ("poster", {"text": "y"})),
                         reply(("poster", {"text": "z"})), reply(done()), gate=Gate({"poster": "deny"}))
    assert out.status == "done"
    found = stalls(session)
    assert found and "was refused by the permission check" in found[0]["content"], found


def test_a_reply_that_ran_something_resets_the_count(tmp_path):
    add("poster", effect="external")
    post = ("poster", {"text": "x"})
    out, _, session = go(tmp_path, reply(PLAN), reply(post), reply(("echo", {"text": "a"})),
                         reply(("poster", {"text": "y"})), reply(("poster", {"text": "z"})), reply(done()),
                         gate=Gate({"poster": "deny"}))
    assert not [s for s in stalls(session) if "refused" in s["content"]]


def test_the_limit_can_be_turned_off(tmp_path):
    add("poster", effect="external")
    calls = [reply(("poster", {"text": t})) for t in "abcd"]
    out, _, session = go(tmp_path, reply(PLAN), *calls, reply(done()), gate=Gate({"poster": "deny"}),
                         limits={"run.refused_turns": 0})
    assert not [s for s in stalls(session) if "refused" in s["content"]]
