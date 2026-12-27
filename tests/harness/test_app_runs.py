"""cuse/app/runs.py and approver.py, and the loop's inbox: scripted model, stand-in tools, no network."""
import queue
import threading
import time

import pytest

from cuse import loop
from cuse.app.approver import AppApprover, Requests, what, why
from cuse.app.runs import Hub, Refused, Runs
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.types import Decision, Tool, ToolResult
from tests.harness.test_loop import PLAN, Checker, Driver, Gate, Strong, add, done, reply


@pytest.fixture(autouse=True)
def only_core_and_test_tools(monkeypatch):
    # Load everything first: a tool module imported while the registry is narrowed registers
    # into the narrowed dict, which is thrown away, and is never registered again.
    registry.load()
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    add("echo")
    add("act", run=lambda a, c: ToolResult("acted"), effect="act")


def wait_for(cond, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out waiting")


class Harness:
    """A Runs over tmp_path whose runs use `script` and the stand-in gate; the hub's messages
    are collected in `seen`."""

    def __init__(self, tmp_path, *scripts, gate=None, limits=None, max_running=3):
        self.tmp, self.scripts, self.gate = tmp_path, list(scripts), gate or Gate()
        self.limits = limits or {}
        self.hub = Hub()
        self.q = self.hub.subscribe()
        self.drivers = []
        self.runs = Runs(self.hub, config=self.config, inject=self.inject, max_running=max_running)

    def config(self):
        cfg = Config(root=self.tmp, providers={"fake": {"kind": "openai", "url": "http://x", "key_env": ""}},
                     models={"driver": ["fake:m"]}, policy_path=self.tmp / "policy.toml")
        cfg.limits.update(self.limits)
        return cfg

    def inject(self):
        driver = Driver(*(self.scripts.pop(0) if self.scripts else []))
        self.drivers.append(driver)
        return {"driver": driver, "gate": self.gate, "checker": Checker(*[True] * 5), "strong": Strong(),
                "toolsets": ["test"], "extra": ""}

    def messages(self):
        out = []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out

    def finished(self, sid, seconds=5.0):
        wait_for(lambda: not self.runs.running(sid), seconds)
        # The run leaves the live list just before its last status is published: wait for its thread.
        import threading
        wait_for(lambda: not any(th.name == f"run-{sid}" for th in threading.enumerate()), seconds)
        return self.runs.status(sid)


def blocking(event):
    """A script item that holds the model call until `event` is set (or 5 s pass)."""
    def item(messages, tools):
        event.wait(5)
        return reply(done())
    return item


# ---- the loop's inbox --------------------------------------------------------------------------

def test_a_note_from_the_person_reaches_the_model_as_a_user_message(tmp_path):
    inbox = queue.Queue()
    inbox.put("use the blue folder")
    driver = Driver(reply(PLAN), reply(done()))
    out = loop.run("goal", config=Config(root=tmp_path), driver=driver, gate=Gate(), checker=Checker(True),
                   strong=Strong(), toolsets=["test"], state={"inbox": inbox}, extra="")
    assert out.status == "done"
    first = driver.seen[0]["messages"]
    assert first[-1]["role"] == "user" and "A note from the person" in first[-1]["content"]
    assert "use the blue folder" in first[-1]["content"]
    assert first[0]["role"] == "system"                     # the prefix is untouched
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    notes = [e for e in s.events() if e["type"] == "user" and e.get("from_person")]
    assert len(notes) == 1 and inbox.empty()


def test_a_note_sent_mid_run_is_read_before_the_next_call(tmp_path):
    inbox = queue.Queue()

    def second(messages, tools):
        inbox.put({"text": "also check the date", "now": True})      # steering.md 2: sent now
        return reply(("echo", {"text": "x"}))
    driver = Driver(reply(PLAN), second, reply(done()))
    loop.run("goal", config=Config(root=tmp_path), driver=driver, gate=Gate(), checker=Checker(True),
             strong=Strong(), toolsets=["test"], state={"inbox": inbox}, extra="")
    last = driver.seen[2]["messages"]
    assert "also check the date" in last[-1]["content"] and last[-2]["role"] == "tool"
    assert not any("also check" in str(m.get("content")) for m in driver.seen[1]["messages"])


# ---- runs --------------------------------------------------------------------------------------

def test_a_run_starts_streams_its_events_and_finishes(tmp_path):
    h = Harness(tmp_path, [reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())])
    sid = h.runs.start("find the answer")
    assert h.finished(sid) == "done"
    msgs = [{k: v for k, v in m.items() if k != "paused_seconds"} for m in h.messages()]   # paused time: test_app_catchup
    assert {"type": "status", "session": sid, "status": "running"} in msgs
    kinds = [m["event"]["type"] for m in msgs if m["type"] == "event"]
    assert kinds[0] == "system" and kinds[-1] == "end"     # "start" is written before the listener
    assert msgs[-1] == {"type": "status", "session": sid, "status": "done"}
    row = h.runs.list()[0]
    assert (row["id"], row["goal"], row["status"], row["steps"], row["verified"]) == (sid, "find the answer", "done", 3, "yes")
    assert h.runs.list("nothing like it") == [] and h.runs.list("ANSWER")[0]["id"] == sid


def test_approval_answered_yes_and_no(tmp_path):
    h = Harness(tmp_path, [reply(PLAN), reply(("act", {"text": "send it"})), reply(done())],
                [reply(PLAN), reply(("act", {"text": "send it"})), reply(done())], gate=Gate({"act": "ask"}))
    for answer, ok in (("once", True), ("no", False)):
        sid = h.runs.start("send the thing")
        req = wait_for(lambda: h.runs.requests.pending(sid))[0]
        assert h.runs.status(sid) == "waiting"
        assert req["kind"] == "approval" and req["tool"] == "act" and req["what"] == "act: send it"
        assert req["why"] == "it sends something"
        assert h.runs.requests.answer(req["id"], {"answer": answer})
        assert h.finished(sid) == "done"
        tool = [e for e in h.runs.events(sid) if e["type"] == "tool" and e["name"] == "act"][0]
        assert tool["ok"] is ok
        msgs = h.messages()
        assert {"type": "settled", "session": sid, "id": req["id"]} in msgs
        assert any(m["type"] == "request" and m["request"]["id"] == req["id"] for m in msgs)


def test_an_unanswered_approval_is_a_no(tmp_path):
    h = Harness(tmp_path, [reply(PLAN), reply(("act", {"text": "x"})), reply(done())],
                gate=Gate({"act": "ask"}), limits={"approval_seconds": 1})
    sid = h.runs.start("act")
    assert h.finished(sid) == "done"
    approval = [e for e in h.runs.events(sid) if e["type"] == "approval" and e["tool"] == "act"][0]
    assert approval["answer"] == "no"
    assert any(m["type"] == "settled" for m in h.messages())


def test_a_question_is_answered_with_text(tmp_path):
    def check(messages, tools):
        assert "blue" in messages[-1]["content"]
        return reply(done())
    h = Harness(tmp_path, [reply(PLAN), reply(("ask_user", {"question": "Which colour?", "options": [], "multi": False})), check])
    sid = h.runs.start("paint")
    req = wait_for(lambda: h.runs.requests.pending(sid))[0]
    assert req == {"id": req["id"], "kind": "question", "question": "Which colour?"}
    h.runs.requests.answer(req["id"], {"text": "blue"})
    assert h.finished(sid) == "done"


def test_stop_and_resume(tmp_path):
    gate = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), blocking(gate)], [reply(done())])
    sid = h.runs.start("long job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    assert h.runs.stop(sid)
    assert h.finished(sid) == "stopped"
    gate.set()
    with pytest.raises(Refused):
        h.runs.message(sid, "too late")
    h.runs.resume(sid)
    assert h.finished(sid) == "done"
    ends = [e["status"] for e in h.runs.events(sid) if e["type"] == "end"]
    assert ends == ["stopped", "done"]


def test_a_message_reaches_a_running_run(tmp_path):
    hold = threading.Event()

    def held(messages, tools):
        hold.wait(5)
        return reply(("echo", {"text": "x"}))

    def check(messages, tools):
        assert "the person" in messages[-1]["content"] and "hurry" in messages[-1]["content"]
        return reply(done())
    h = Harness(tmp_path, [reply(PLAN), held, check])
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.message(sid, "hurry", now=True)          # steering.md 2: sent now
    hold.set()
    assert h.finished(sid) == "done"


def test_at_most_three_runs_go_at_once(tmp_path):
    hold = threading.Event()
    h = Harness(tmp_path, *[[blocking(hold)] for _ in range(4)])
    sids = [h.runs.start(f"job {i}") for i in range(3)]
    with pytest.raises(Refused) as e:
        h.runs.start("job 4")
    assert e.value.status == 429 and "3 tasks are already running" in str(e.value)
    h.runs.stop_all(wait=5)
    hold.set()
    assert all(h.runs.status(s) == "stopped" for s in sids)


def test_a_session_id_cannot_escape_the_sessions_folder(tmp_path):
    h = Harness(tmp_path)
    (tmp_path / "runs" / "sessions").mkdir(parents=True)
    for bad in ("..", "../..", "x/../../y"):
        with pytest.raises(Refused):
            h.runs.dir(bad)


def test_what_and_why_say_it_in_plain_words():
    tool = Tool("shell_run", "", {}, lambda a, c: None, "shell")
    assert what(tool, {"command": "git push " + "x" * 500}).startswith("shell run: git push")
    assert len(what(tool, {"command": "y" * 1000})) <= 300
    assert why(Decision("ask", "delete", "it removes files")) == "it removes files"


def test_requests_cancelled_when_a_run_stops():
    seen = []
    r = Requests(lambda s, kind, req: seen.append(kind))
    a = AppApprover(r, "s1", 5)
    got = []
    t = threading.Thread(target=lambda: got.append(a.ask_user("hm?")))
    t.start()
    wait_for(lambda: r.pending("s1"))
    r.cancel("s1")
    t.join(2)
    assert got == [""] and seen == ["request", "settled"]


def test_the_exact_action_holds_a_long_buttons_whole_name():
    """Issue 136: what the reason shortens is whole under "Show the exact action"."""
    from types import SimpleNamespace as NS
    from cuse.app.approver import AppApprover
    from cuse.types import Decision
    shown = []
    a = AppApprover(NS(ask=lambda s, body, secs: shown.append(body)), "s1", 5)
    name = "Show more " * 60 + "Delete all " + "and so on " * 60
    a.ask(NS(name="browser_click"), {"id": 4}, Decision("ask", "unasked_change", "r", label=name))
    a.ask(NS(name="browser_click"), {"id": 4}, Decision("ask", "unasked_change", "r"))
    assert shown[0]["args"] == {"id": "4", "the control's whole name": name}
    assert shown[1]["args"] == {"id": "4"}
