"""Steering mid-run (docs/designs/steering.md): a person's note stops the rest of a reply's
actions; another agent's message does not; /queue sends a request when the run ends."""
import queue

from cuse import prompts
from cuse.tui import commands
from cuse.types import ToolResult
from tests.harness.test_loop import PLAN, add, done, go, reply, results  # noqa: F401
from tests.harness.test_loop import only_core_and_test_tools  # noqa: F401


def three_actions(tmp_path, put, limits=None, more=()):
    inbox = queue.Queue()
    ran = []

    def act(a, c):
        ran.append(a["text"])
        if a["text"] == "one":
            put(inbox)                          # the person types while the first call runs
        return ToolResult(f"did {a['text']}")
    add("act", run=act, effect="act")
    out, driver, s = go(tmp_path, reply(PLAN),
                        reply(("act", {"text": "one"}), ("act", {"text": "two"}), ("echo", {"text": "look"}),
                              ("act", {"text": "three"})),
                        *more, reply(done()), state={"inbox": inbox}, limits=limits)
    return out, ran, s


def test_a_note_stops_the_remaining_actions_but_not_reads(tmp_path):
    out, ran, s = three_actions(tmp_path, lambda q: q.put({"text": "stop, use the blue folder instead", "now": True}))
    assert out.status == "done" and ran == ["one"]
    rows = [r for r in results(s) if r["name"] in ("act", "echo")]
    assert [r["ok"] for r in rows] == [True, False, True, False]
    assert all("the person sent a note" in r["content"] for r in rows if not r["ok"])
    users = [e for e in s.events() if e["type"] == "user" and "blue folder" in str(e.get("content"))]
    assert users                                 # the note reached the model at the next step


def test_another_agents_message_steers_nothing(tmp_path):
    out, ran, _ = three_actions(tmp_path, lambda q: q.put(("helper", "I am done")))
    assert ran == ["one", "two", "three"]


def test_steering_can_be_turned_off(tmp_path):
    out, ran, _ = three_actions(tmp_path, lambda q: q.put({"text": "a note", "now": True}), limits={"run.steer": 0})
    assert ran == ["one", "two", "three"]


def test_a_plain_note_waits_for_the_plan_step_and_is_read_before_finishing(tmp_path):
    # steering.md 2 (owner, 7 Dec): the note waits until the plan step ends; a finish first
    # is turned back so the note is read.
    out, ran, s = three_actions(tmp_path, lambda q: q.put("also tidy up"), more=(reply(done()),))
    assert ran == ["one", "two", "three"] and out.status == "done"
    assert any(e["type"] == "note_held" for e in s.events())
    finishes = [r for r in results(s) if r["name"] == "finish"]
    assert not finishes[0]["ok"] and "sent a note" in finishes[0]["content"]
    assert any(e["type"] == "user" and "also tidy up" in str(e.get("content")) for e in s.events())


def test_send_now_releases_a_held_note_and_steers(tmp_path):
    def put(q):
        q.put("use the blue folder")
        q.put({"release": True})                 # "send now" under the note just sent
    out, ran, s = three_actions(tmp_path, put)
    assert ran == ["one"]
    assert any(e["type"] == "user" and "blue folder" in str(e.get("content")) for e in s.events())


def test_note_wait_off_reads_every_note_at_the_next_step(tmp_path):
    out, ran, _ = three_actions(tmp_path, lambda q: q.put("stop"), limits={"run.note_wait": 0})
    assert ran == ["one"]


class Conv:
    def __init__(self, running):
        self._run = {"x": 1} if running else None
        self.queued, self.said = [], []

    def say(self, text, *a, **k):
        self.said.append(str(text))


def test_queue_holds_requests_only_while_a_run_goes():
    c = Conv(running=True)
    commands.c_queue(c, "then tidy the folder")
    assert c.queued == ["then tidy the folder"]
    commands.c_queue(c, "")
    assert "1. then tidy the folder" in c.said[-1]
    idle = Conv(running=False)
    commands.c_queue(idle, "now")
    assert idle.queued == [] and "Nothing is running" in idle.said[-1]
