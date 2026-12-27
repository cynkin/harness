"""Judge done beside the next turn (internal notes, FF-018).

With `run.early_done` on, after a reply whose last action changed the surface, Jev is asked
whether the goal is done while the driver writes its next reply. A sure yes drops that reply
unrun and ends the run through the normal accept path; anything else leaves the reply to run.
Off by default."""
import threading
import time

import pytest

from cuse import loop, prompts
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Reply, Tool, ToolResult, Usage

from .test_loop import PLAN, Driver, done, reply

GOAL = "turn the lamp on"


class Jev:
    """A checker with Jev: `early` is its p for the early question (or a function of nothing),
    after `delay` seconds; the finish check always says yes."""

    def __init__(self, early=0.95, delay=0.0, jev=True):
        self.early, self.delay, self.jev, self.asked, self.threads = early, delay, jev, [], []

    def has_jev(self):
        return self.jev

    def jev_p(self, question, facts):
        if question == prompts.EARLY_DONE_QUESTION:
            self.asked.append(facts)
            self.threads.append(threading.current_thread().name)
            time.sleep(self.delay)
            return self.early
        return 0.99

    def second_opinion(self, question, facts):
        return (True, 0.9, "")

    def yes_no(self, question, facts):
        return (True, 0.9, "")


@pytest.fixture
def ran(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    seen = []

    def lamp(a, c):
        seen.append(("lamp", a.get("text")))
        return ToolResult(f"switched {a.get('text')}: the lamp is on", changed=a.get("text") != "same")

    def more(a, c):
        seen.append(("more", a.get("text")))
        return ToolResult("did more", changed=True)
    for name, run in (("lamp", lamp), ("more", more)):
        registry.register(Tool(name=name, description=name, parameters=params({"text": {"type": "string"}}),
                               run=run, toolset="test", effect="act"))
    return seen


def go(tmp_path, *script, checker, on=True, state=None):
    config = Config(root=tmp_path)
    config.limits.update({"bot_checks": 0, "run.early_done": 1 if on else 0})
    driver = Driver(*script)
    out = loop.run(GOAL, config=config, driver=driver, gate=None, checker=checker, toolsets=["test"],
                   state=state or {})
    return out, driver, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def test_a_sure_yes_drops_the_next_reply_unrun_and_ends_checked(tmp_path, ran):
    jev = Jev(0.95, delay=0.05)
    out, driver, s = go(tmp_path, reply(PLAN), reply(("lamp", {"text": "on"})),
                        reply(("more", {"text": "x"}), ("lamp", {"text": "again"})), checker=jev)
    assert ran == [("lamp", "on")]                                       # nothing of the third reply ran
    assert (out.status, out.verified) == ("done", "yes") and out.answer.startswith("Done: the check found")
    assert "the lamp is on" in out.answer and len(driver.seen) == 3
    dropped = [e for e in s.events() if e["type"] == "tool" and e["content"] == prompts.EARLY_DROPPED]
    assert [e["name"] for e in dropped] == ["more", "lamp"] and not any(e["ok"] for e in dropped)
    v = [e for e in s.events() if e["type"] == "verify"][-1]
    assert v["ok"] and v["early"] and v["models"] == {"jev": 0.95}
    assert len(jev.asked) == 1 and jev.threads == ["cuse-early-done"]   # asked on its own thread
    assert "Surface now:\nswitched on: the lamp is on" in jev.asked[0]


def test_it_is_off_by_default(tmp_path, ran):
    jev = Jev(0.99)
    out, _, _ = go(tmp_path, reply(PLAN), reply(("lamp", {"text": "on"})), reply(("more", {"text": "x"})),
                   reply(done()), checker=jev, on=False)
    assert out.status == "done" and ran == [("lamp", "on"), ("more", "x")] and not jev.asked


def test_an_unsure_check_leaves_the_reply_to_run(tmp_path, ran):
    jev = Jev(0.6)
    out, _, s = go(tmp_path, reply(PLAN), reply(("lamp", {"text": "on"})), reply(("more", {"text": "x"})),
                   reply(done()), checker=jev)
    assert ran == [("lamp", "on"), ("more", "x")] and out.answer == "42"
    assert [e for e in s.events() if e["type"] == "early_done"][0]["jev"] == 0.6


def test_a_reply_that_finishes_is_the_drivers_own_end(tmp_path, ran):
    jev = Jev(0.99)
    out, _, _ = go(tmp_path, reply(PLAN), reply(("lamp", {"text": "on"})), reply(done("the lamp is lit")),
                   checker=jev)
    assert out.answer == "the lamp is lit"


def test_a_check_slower_than_the_wait_is_not_used(tmp_path, ran):
    jev = Jev(0.99, delay=1.5)
    out, _, _ = go(tmp_path, reply(PLAN), reply(("lamp", {"text": "on"})), reply(("more", {"text": "x"})),
                   reply(done()), checker=jev)
    assert ran == [("lamp", "on"), ("more", "x")] and out.answer == "42"


def test_no_question_after_an_action_that_changed_nothing_or_without_jev(tmp_path, ran):
    jev = Jev(0.99)
    go(tmp_path, reply(PLAN), reply(("lamp", {"text": "same"})), reply(("more", {"text": "x"})), reply(done()),
       checker=jev)
    assert ("more", "x") in ran                                         # the reply after "same" ran
    assert len(jev.asked) == 1 and jev.asked[0].endswith("Surface now:\ndid more")   # asked after "more" only
    chat_only = Jev(0.99, jev=False)
    go(tmp_path, reply(PLAN), reply(("lamp", {"text": "on"})), reply(("more", {"text": "y"})), reply(done()),
       checker=chat_only)
    assert not chat_only.asked and ("more", "y") in ran


def test_the_check_reads_no_window(tmp_path, ran):
    def no_read():
        raise AssertionError("the early check read the window")
    jev = Jev(0.95)
    out, _, _ = go(tmp_path, reply(PLAN), reply(("lamp", {"text": "on"})), reply(("more", {"text": "x"})),
                   checker=jev, state={"surface_read": no_read})
    assert out.status == "done" and "could not be read" not in jev.asked[0]


def test_a_sub_agent_never_ends_early(tmp_path, ran, monkeypatch):
    jev = Jev(0.99)
    config = Config(root=tmp_path)
    config.limits.update({"bot_checks": 0, "run.early_done": 1})
    run = loop.Run.__new__(loop.Run)
    run.ctx = type("C", (), {"depth": 1, "config": config, "state": {}})()
    run.early_surface, run.checker = "the lamp is on", jev
    assert run.early_start() is None and not jev.asked


def test_the_switches_are_in_the_limits():
    from cuse import limits
    assert limits.get(Config(), "run.early_done") == 0
    assert limits.get(Config(), "run.early_done_sure") == 0.9
    cfg = Config()
    cfg.limits = {"run.early_done_sure": 0.1}
    assert limits.get(cfg, "run.early_done_sure") == 0.5                   # never below a coin toss
