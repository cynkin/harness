"""cuse/tui/app.py: the conversation, driven through prompt_toolkit's pipe input with a scripted
loop in place of the model. Covers an approval answered by a key, a note sent while a run goes,
a stop with Esc, a follow-up in the same session, the agent's question, and the commands."""
import io
import threading
import time
from pathlib import Path

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from cuse.config import Config
from cuse.loop import Outcome
from cuse.session import Session
from cuse.types import Decision, Tool
from cuse.tui.app import Conversation, supports_follow_up

WRITE = Tool(name="write_file", description="", parameters={}, run=None, toolset="files", effect="write")


class Script:
    """A stand-in for loop.run: one write that needs an approval, then maybe waits to be stopped."""

    def __init__(self):
        self.calls = []

    def __call__(self, goal, *, config, approver, session, state, cancel, workdir, follow_up=None):
        self.calls.append({"goal": goal, "follow_up": follow_up, "session": session.id, "workdir": workdir})
        if follow_up is None:
            session.append("user", content=f"Goal: {goal}")
        else:
            session.append("user", content=f"Next request:\n{follow_up}", from_person=True, follow_up=True)
        session.append("assistant", message={"content": "Working on it.", "tool_calls": [
            {"id": "c1", "function": {"name": "write_file", "arguments": '{"path": "w/notes.txt"}'}}]},
            model="m", seconds=0.5, usage={"prompt": 100, "cached": 50, "completion": 10})
        text = follow_up or goal
        if "question" in text:
            said = state["ask_user"]("Which file?")
            session.append("tool", call_id="c1", name="ask_user", args={"question": "Which file?"},
                           content=f"The person said: {said}", ok=True, seconds=0)
            self.calls[-1]["said"] = said
        else:
            answer = approver.ask(WRITE, {"path": "w/notes.txt"}, Decision("ask", "overwrite", "Overwrites notes.txt."))
            self.calls[-1]["answer"] = answer
            session.append("approval", tool="write_file", kind="overwrite", verdict="ask",
                           reason="Overwrites notes.txt.", answer=answer)
            if answer != "no":
                session.append("tool", call_id="c1", name="write_file", args={"path": "w/notes.txt"},
                               content="wrote", ok=True, changed=True, seconds=0.1)
        if "slow" in text:
            cancel.wait(10)
            self.calls[-1]["note"] = state["inbox"].get_nowait() if not state["inbox"].empty() else None
        status = "stopped" if cancel.is_set() else "done"
        usage = {"prompt": 100, "cached": 50, "completion": 10, "cache_hit": 0.5, "cost": 0.0001}
        session.append("end", status=status, answer="All **done**." if status == "done" else "",
                       steps=1, seconds=1.0, usage=usage, verified="yes" if status == "done" else "")
        return Outcome(status, "", 1, 1.0, usage, session.id)


def until(cond, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out waiting")


@pytest.fixture
def chat(tmp_path):
    """(conversation, pipe input, script, output buffer); call go(steps) to drive it."""
    cfg = Config(root=tmp_path)
    cfg.limits["approval_seconds"] = 5
    out = io.StringIO()
    console = Console(file=out, width=100, force_terminal=False, color_system=None, legacy_windows=False)
    script = Script()
    with create_pipe_input() as inp:
        conv = Conversation(cfg, workdir=tmp_path, console=console, pt_input=inp, pt_output=DummyOutput(),
                            run=script, patch=False, show_banner=False)

        def go(drive):
            errors = []

            def wrapped():
                try:
                    time.sleep(0.2)
                    drive(conv, inp)
                except BaseException as e:      # keep the failure, and let the conversation end
                    errors.append(e)
                    conv._stop()
                    inp.send_text("\x03\x03")
                    time.sleep(0.2)
                    inp.send_text("/exit\r")
            t = threading.Thread(target=wrapped, daemon=True)
            t.start()
            rc = conv.converse()
            t.join(5)
            if errors:
                raise errors[0]
            return rc
        yield conv, inp, script, out, go


def waiting(conv, kind):
    return lambda: conv._run is not None and conv._run["approver"].waiting() == kind


def test_approval_by_key_note_stop_and_follow_up(chat):
    conv, inp, script, out, go = chat

    def drive(conv, inp):
        inp.send_text("write the notes\r")
        until(waiting(conv, "approval"))
        inp.send_text("1")                                      # no Enter: the key answers
        until(lambda: conv.totals["runs"] == 1 and not conv.running)
        inp.send_text("slow follow up\r")
        until(waiting(conv, "approval"))
        inp.send_text("2")
        until(lambda: len(script.calls) == 2 and "answer" in script.calls[1])
        time.sleep(0.2)
        inp.send_text("also add a title\r")                     # a note while it runs
        time.sleep(0.3)
        inp.send_text("\x1b")                                   # Esc stops
        until(lambda: conv.totals["runs"] == 2 and not conv.running)
        inp.send_text("/exit\r")

    assert go(drive) == 0
    first, second = script.calls
    assert first["answer"] == "once" and first["follow_up"] is None
    assert second["answer"] == "session"
    assert second["follow_up"] == "slow follow up"              # the same session, carried on
    assert second["session"] == first["session"] == conv.session.id
    assert second["note"] == "also add a title"
    text = out.getvalue()
    assert "Allow this?" in text and "1 once   2 this run   3 always   4 no" in text
    assert "Allowed once" in text and "Allowed for this run" in text
    assert "note: read when this plan step ends" in text
    assert "– Stopped" in text and "✓ Done · checked" in text
    assert conv.last_status == "stopped"


def test_question_answered_with_a_line(chat):
    conv, inp, script, out, go = chat

    def drive(conv, inp):
        inp.send_text("a question please\r")
        until(waiting(conv, "question"))
        inp.send_text("the big one\r")
        until(lambda: conv.totals["runs"] == 1 and not conv.running)
        inp.send_text("/exit\r")

    go(drive)
    assert script.calls[0]["said"] == "the big one"
    assert "The agent asks" in out.getvalue() and "Which file?" in out.getvalue()


def test_new_session_and_commands(chat, tmp_path):
    conv, inp, script, out, go = chat
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "MEMORY.md").write_text("- likes **csv**\n", encoding="utf-8")

    def drive(conv, inp):
        inp.send_text("one\r")
        until(waiting(conv, "approval"))
        inp.send_text("4")                                      # no
        until(lambda: conv.totals["runs"] == 1 and not conv.running)
        for line in ("/help", "/mode plan", "/model", "/model nope:x", "/tools web off", "/theme ink",
                     "/verbose", "/verbose", "/cost", "/plan", "/changes", "/undo", "/sessions",
                     "/memory", "/skills", "/mcp", "/hooks", "/frob", "/new"):
            inp.send_text(line + "\r")
            time.sleep(0.05)
        inp.send_text("two\r")
        until(waiting(conv, "approval"))
        inp.send_text("1")
        until(lambda: conv.totals["runs"] == 2 and not conv.running)
        inp.send_text("/exit\r")

    go(drive)
    assert script.calls[0]["answer"] == "no"
    assert script.calls[0]["session"] != script.calls[1]["session"]     # /new
    assert script.calls[1]["follow_up"] is None
    assert conv.cfg.mode == "plan" and "web" not in conv.cfg.toolsets
    assert conv.theme.name == "ink" and conv.settings.get("theme") == "ink"
    text = out.getvalue()
    assert "Not allowed" in text and "No command /frob" in text and "likes csv" in text
    assert "/resume [n|id]" in text and "Esc, Ctrl+C" in text
    assert "2 runs" not in text and "1 run" in text                     # /cost after one run


def test_resume_replays_and_carries_a_stopped_session_on(chat, tmp_path):
    conv, inp, script, out, go = chat
    old = Session.new("an old goal", root=conv.root)
    old.append("user", content="Goal: an old goal")
    old.append("assistant", message={"content": "Started.", "tool_calls": []}, model="m", seconds=1, usage={})

    def drive(conv, inp):
        inp.send_text("/sessions\r")
        time.sleep(0.2)
        inp.send_text("/resume 1\r")
        until(waiting(conv, "approval"))
        inp.send_text("1")
        until(lambda: conv.totals["runs"] == 1 and not conv.running)
        inp.send_text("/exit\r")

    go(drive)
    assert script.calls[0]["session"] == old.id and script.calls[0]["follow_up"] is None
    assert "Resumed" in out.getvalue() and "Started." in out.getvalue()


def test_ctrl_c_twice_leaves(chat):
    conv, inp, script, out, go = chat

    def drive(conv, inp):
        inp.send_text("\x03")
        time.sleep(0.2)
        inp.send_text("\x03")

    assert go(drive) == 0
    assert "Ctrl+C again to leave" in out.getvalue()


def test_follow_up_is_detected():
    assert supports_follow_up(lambda goal, *, follow_up=None: None)
    assert not supports_follow_up(lambda goal, *, session=None: None)
