"""Automatic checkpoint at the start of every follow-up (run.auto_checkpoint) and /rewind in the
terminal, which uses the same undo.rewind as the app. Fakes only."""
import io

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from cuse import undo
from cuse.config import Config
from cuse.loop import Outcome
from cuse.session import Session
from cuse.tui import commands
from cuse.tui.app import Conversation
from tests.harness.test_app_controls import wait_for  # noqa: F401
from tests.harness.test_app_server import make  # noqa: F401
from tests.harness.test_loop import PLAN, done, reply


def labels(events):
    return [e["label"] for e in events if e["type"] == "checkpoint"]


def test_app_follow_ups_each_make_a_checkpoint(make):
    c = make([reply(PLAN), reply(done())], [reply(PLAN), reply(done("two"))], [reply(PLAN), reply(done("three"))])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    assert c.h.finished(sid) == "done"
    assert labels(c.h.runs.events(sid)) == []
    assert c.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "  second   thing "})[0] == 200
    assert c.h.finished(sid) == "done"
    assert c.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "third"})[0] == 200
    assert c.h.finished(sid) == "done"
    events = c.h.runs.events(sid)
    assert labels(events) == ["Before: second thing", "Before: third"]
    first = next(e for e in events if e["type"] == "checkpoint")
    users = [e for e in events if e["type"] == "user" and e.get("follow_up")]
    assert first["seq"] < users[0]["seq"]                      # taken before the turn began


def test_switch_off_makes_none(tmp_path):
    cfg = Config(root=tmp_path)
    cfg.limits["run.auto_checkpoint"] = 0
    s = Session.new("g", root=tmp_path)
    assert undo.auto_checkpoint(s, cfg, "x") is None
    assert undo.checkpoints(s) == []
    cfg.limits["run.auto_checkpoint"] = 1
    assert undo.auto_checkpoint(s, cfg, "x")["type"] == "checkpoint"


def test_terminal_follow_ups_checkpoint_and_rewind_restores_files_and_cuts_the_log(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("zero", encoding="utf-8")

    def fake(goal, *, config, approver, session, state, cancel, workdir, follow_up=None):
        session.append("start" if follow_up is None and not session.events() else "user",
                       **({"goal": goal} if follow_up is None and not session.events() else
                          {"content": follow_up or goal, "follow_up": True}))
        undo.back_up(session.dir, [str(target)], tool="write_file", args={"path": str(target)})
        target.write_text(follow_up or goal, encoding="utf-8")
        session.append("end", status="done", answer="ok", steps=1, seconds=0, usage={})
        return Outcome("done", "ok", 1, 0.0, {}, session.id)

    out = io.StringIO()
    console = Console(file=out, width=100, force_terminal=False, color_system=None, legacy_windows=False)
    with create_pipe_input() as inp:
        conv = Conversation(Config(root=tmp_path), workdir=tmp_path, console=console, pt_input=inp,
                            pt_output=DummyOutput(), run=fake, patch=False, show_banner=False, yes=True)
        conv.run("first")                       # a new goal: no checkpoint
        assert undo.checkpoints(conv.session) == []
        conv.run("second")
        conv.run("third")
        old = conv.session
        marks = undo.checkpoints(old)
        assert [m["label"] for m in marks] == ["Before: second", "Before: third"]
        assert target.read_text(encoding="utf-8") == "third"

        commands.dispatch(conv, "/rewind")      # lists
        assert "Before: second" in out.getvalue() and "Before: third" in out.getvalue()
        commands.dispatch(conv, "/rewind 9")
        assert conv.session is old
        commands.dispatch(conv, "/rewind 1")
        assert target.read_text(encoding="utf-8") == "first"      # as it was at checkpoint 1
        assert conv.session.id != old.id
        events = conv.session.events()
        assert events[-1]["type"] == "fork" and events[-1]["source"] == old.id
        assert events[-2]["seq"] == marks[0]["seq"]                # cut at the checkpoint
        assert not any(e.get("content") == "third" for e in events)
        assert len(old.events()) > len(events)                     # the old one is kept
