"""A goal that keeps going: rounds (docs/designs/goal-rounds.md). Scripted models only."""
import json

from cuse import loop, rounds
from cuse.config import Config
from cuse.session import Session

from .test_loop import GOAL, PLAN, Checker, Driver, Gate, Strong, done, reply, reminders

ECHO = ("echo", {"text": "x"})


def go(tmp_path, *script, limits=None, **kw):
    config = Config(root=tmp_path)
    config.limits.update(limits or {})
    driver = Driver(*script)
    out = loop.run(GOAL, config=config, driver=driver, gate=Gate(), checker=Checker(True, True, True),
                   strong=Strong(), toolsets=["test"], **kw)
    return out, driver, config


def goal_file(config, out):
    return json.loads((tmp_dir(config, out) / "goal.json").read_text())


def tmp_dir(config, out):
    return config.root / "runs" / "sessions" / out.session_id


def test_out_of_steps_gets_a_second_round_on_the_same_session(tmp_path):
    out, driver, config = go(tmp_path, reply(PLAN), reply(ECHO), reply(content="summary"),
                             reply(done()), limits={"goal.rounds": 3, "steps": 2})
    assert out.status == "done" and out.usage["rounds"] == 2
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    said = [r for r in reminders(s) if r.get("kind") == "goal_round" or "Round 2 of 3" in str(r)]
    assert said, reminders(s)
    g = goal_file(config, out)
    assert (g["round"], g["rounds"], g["status"]) == (2, 3, "done")


def test_off_by_default_is_one_round(tmp_path):
    out, driver, config = go(tmp_path, reply(PLAN), reply(ECHO), reply(content="summary"), limits={"steps": 2})
    assert out.status == "out_of_budget" and "rounds" not in out.usage
    assert not (tmp_dir(config, out) / "goal.json").exists()


def test_done_and_stopped_end_at_once(tmp_path):
    out, driver, _ = go(tmp_path, reply(PLAN), reply(done()), limits={"goal.rounds": 3})
    assert out.status == "done" and out.usage["rounds"] == 1 and driver.script == []


def test_a_chosen_cannot_ends_at_once(tmp_path):
    cannot = ("finish", {"status": "cannot", "answer": "I need your password", "evidence": "a sign-in page"})
    out, driver, _ = go(tmp_path, reply(PLAN), reply(cannot), reply(done()), limits={"goal.rounds": 3})
    assert out.status == "gave_up" and out.usage["rounds"] == 1
    assert len(driver.script) == 1                  # round 2 never asked


def test_rounds_share_one_dollar_cap(tmp_path, monkeypatch):
    """Each round's cap is what earlier rounds left; once it is spent, no round starts."""
    config = Config(root=tmp_path)
    config.limits.update({"cost": 1.0})
    caps = []

    def fake_run(goal, *, config, state, **kw):
        caps.append(config.cost_cap())
        state["round_box"]["end"] = "steps"
        (tmp_path / "runs" / "sessions" / "s1").mkdir(parents=True, exist_ok=True)
        (tmp_path / "runs" / "sessions" / "s1" / "events.jsonl").write_text("")
        return loop.Outcome("out_of_budget", "", 1, 0.0, {"cost": 0.45}, "s1")
    monkeypatch.setattr(loop, "run", fake_run)
    out = rounds.pursue(GOAL, 5, config=config, state={}, run_kw={})
    assert caps == [1.0, 0.55, 0.1]                     # the third round has only $0.10 left
    assert out.usage["rounds"] == 3 and abs(out.usage["cost"] - 1.35) < 1e-9


def test_again_rules():
    O = lambda s: loop.Outcome(s, "", 0, 0.0, {}, "x")
    assert rounds.again(O("out_of_budget"), "steps") and not rounds.again(O("out_of_budget"), "cost")
    assert rounds.again(O("gave_up"), "silent") and not rounds.again(O("gave_up"), "")
    assert rounds.again(O("doubted"), "")
    for s in ("done", "stopped", "error", "plan"):
        assert not rounds.again(O(s), "steps")


def test_resume_of_an_active_goal_carries_on(tmp_path):
    config = Config(root=tmp_path)
    out, _, config = go(tmp_path, reply(PLAN), reply(ECHO), reply(content="summary"),
                        limits={"steps": 2})                     # one round, no goal file
    rounds.write(config, out.session_id, goal=GOAL, rounds=3, round=1, status="active", spent=0.0)
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    assert rounds.planned(config, s) == (3, 2, 0.0)
    out2 = loop.run(GOAL, config=config, session=s, driver=Driver(reply(done())), gate=Gate(),
                    checker=Checker(True, True), strong=Strong(), toolsets=["test"])
    assert out2.status == "done" and out2.usage["rounds"] == 2
    assert goal_file(config, out2)["status"] == "done"


def test_a_fresh_session_handed_in_counts_as_new(tmp_path):
    """The terminal and the app make the Session themselves before the first run."""
    s = Session.new(GOAL, root=tmp_path / "runs" / "sessions", workdir=tmp_path)
    out, _, _ = go(tmp_path, reply(PLAN), reply(ECHO), reply(content="summary"), reply(done()),
                   limits={"goal.rounds": 3, "steps": 2}, session=s)
    assert out.status == "done" and out.usage["rounds"] == 2
