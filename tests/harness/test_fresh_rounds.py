"""Ralph-style fresh rounds (agents-next.md 3): each later round is a new session, handed the
last answer. Scripted models only."""
from cuse import loop, rounds
from cuse.config import Config
from cuse.session import Session

from .test_goal_rounds import ECHO, go, goal_file
from .test_loop import GOAL, PLAN, done, reply, reminders


def _load(tmp_path, sid):
    return Session.load(sid, root=tmp_path / "runs" / "sessions")


def test_fresh_rounds_start_a_new_session_with_a_hand_over(tmp_path):
    out, driver, config = go(tmp_path, reply(PLAN), reply(ECHO), reply(content="half: wrote a.txt"),
                             reply(PLAN), reply(done()), limits={"goal.rounds": 3, "steps": 2, "goal.fresh": 1})
    assert out.status == "done" and out.usage["rounds"] == 2
    second = _load(tmp_path, out.session_id)
    start = [e for e in second.events() if e["type"] == "goal_fresh"]
    assert start and start[0]["round"] == 2
    first = _load(tmp_path, start[0]["previous"])
    assert first.id != second.id
    handed = [r for r in reminders(second) if "fresh session" in str(r)]
    assert handed and "Round 2 of 3" in str(handed[0])
    # the earlier round's history is not in the new session's messages
    assert not any(m.get("role") == "tool" and "echo" in str(m) for m in second.messages()[:3])
    g = goal_file(config, out)
    assert (g["round"], g["rounds"], g["status"]) == (2, 3, "done")


def test_the_hand_over_is_capped(tmp_path, monkeypatch):
    seen = []

    def fake_run(goal, *, config, state, session=None, **kw):
        seen.append((dict(state), session))
        state["round_box"]["end"] = "steps"
        sid = session.id if session is not None else "s1"
        if session is None:
            (tmp_path / "runs" / "sessions" / sid).mkdir(parents=True, exist_ok=True)
        return loop.Outcome("out_of_budget", "x" * 20_000, 1, 0.0, {"cost": 0.0}, sid)
    monkeypatch.setattr(loop, "run", fake_run)
    config = Config(root=tmp_path)
    config.limits["goal.fresh"] = 1
    out = rounds.pursue(GOAL, 2, config=config, state={}, run_kw={"workdir": tmp_path})
    assert out.usage["rounds"] == 2
    k, n, last, answer, previous = seen[1][0]["goal_fresh"]
    assert (k, n, previous) == (2, 2, "s1") and len(answer) == rounds.HANDOVER
    assert seen[1][1] is not None and seen[1][1].id != "s1"


def test_off_by_default_resumes_the_same_session(tmp_path):
    out, _, _ = go(tmp_path, reply(PLAN), reply(ECHO), reply(content="summary"),
                   reply(done()), limits={"goal.rounds": 3, "steps": 2})
    s = _load(tmp_path, out.session_id)
    assert not any(e["type"] == "goal_fresh" for e in s.events())
    assert not rounds.fresh(Config(root=tmp_path))


def test_cli_fresh_sets_the_switch():
    import cuse.cli as cli
    src = open(cli.__file__, encoding="utf-8").read()
    assert '"--fresh"' in src and 'cfg.limits["goal.fresh"] = 1' in src


def test_the_old_session_points_at_the_new_one_and_is_not_resumed(tmp_path):
    out, _, config = go(tmp_path, reply(PLAN), reply(ECHO), reply(content="half"),
                        reply(PLAN), reply(done()), limits={"goal.rounds": 3, "steps": 2, "goal.fresh": 1})
    second = _load(tmp_path, out.session_id)
    previous = next(e["previous"] for e in second.events() if e["type"] == "goal_fresh")
    old = rounds.read(config, previous)
    assert old["status"] == "continued" and old["next"] == out.session_id
    assert rounds.planned(config, _load(tmp_path, previous)) == (0, 0, 0.0)
