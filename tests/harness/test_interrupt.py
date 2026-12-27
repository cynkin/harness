"""Alt+X stops what a task is doing at once and holds it; the change is the next thing the model reads
(docs/designs/island.md, sections 1 and 2)."""
import queue
import sys
import threading
import time

import pytest

from cuse import loop
from cuse.config import Config, load
from cuse.interrupt import Interrupt
from cuse.session import Session
from cuse.tools import shell as shell_tools
from cuse.types import Context, ToolResult
from tests.harness.test_loop import PLAN, Checker, Driver, Gate, Strong, add, done, go, reply, results
from tests.harness.test_loop import only_core_and_test_tools  # noqa: F401

CHANGE = "use the blue folder instead"


def hand_back(interrupt, inbox, text="", after=0.15):
    """The person, on a thread of their own: a moment later they send `text` and hand the PC back.
    The event returned is set just before they do."""
    back = threading.Event()

    def person():
        time.sleep(after)
        if text:
            inbox.put({"text": text, "now": True})
        back.set()
        interrupt.resume()
    threading.Thread(target=person, daemon=True).start()
    return back


def notes(session):
    return [e for e in session.events() if e["type"] == "user" and CHANGE in str(e.get("content"))]


# ---- the signal

def test_a_hit_holds_until_the_resume():
    i = Interrupt()
    assert not i.held and i.hits == 0
    i.hit()
    i.hit()                         # pressed again while held: still one hold
    assert i.held and i.hits == 1
    i.resume()
    assert not i.held and i.hits == 1
    i.hit()
    assert i.held and i.hits == 2


# ---- the model call

def test_a_model_call_is_dropped_at_once_and_asked_again_with_the_change(tmp_path):
    interrupt, inbox, late = Interrupt(), queue.Queue(), threading.Event()
    ran, hit_at, asked_at = [], [], []
    add("act", run=lambda a, c: (ran.append(a["text"]), ToolResult("did it"))[1], effect="act")

    def slow(messages, tools):
        interrupt.hit()
        hit_at.append(time.monotonic())
        hand_back(interrupt, inbox, CHANGE, after=0)
        late.wait(3)                # the dropped call answers long after: its actions must never run
        return reply(("act", {"text": "old"}))

    def again(messages, tools):
        asked_at.append(time.monotonic())
        assert CHANGE in str(messages[-1]["content"])
        return reply(("act", {"text": "new"}))

    out, driver, s = go(tmp_path, reply(PLAN), slow, again, reply(done()),
                        state={"interrupt": interrupt, "inbox": inbox})
    late.set()
    assert out.status == "done" and ran == ["new"]
    assert asked_at[0] - hit_at[0] < 0.25           # not the slow call's 3 s; the resume is at once here
    assert not [e for e in s.events() if e["type"] == "retry"]
    assert len(notes(s)) == 1


def test_nothing_is_asked_while_the_person_has_the_pc(tmp_path):
    interrupt, inbox, back, asked = Interrupt(), queue.Queue(), [], []

    def first(messages, tools):
        interrupt.hit()
        back.append(hand_back(interrupt, inbox, after=0.6))
        time.sleep(0.05)
        return reply(done("old"))

    def second(messages, tools):
        asked.append((back[0].is_set(), interrupt.held))    # not a time: Windows' clock steps by 16 ms
        return reply(done())
    out, _, s = go(tmp_path, reply(PLAN), first, second, state={"interrupt": interrupt, "inbox": inbox})
    assert out.status == "done" and out.answer == "42"
    assert asked == [(True, False)]
    assert not notes(s)                             # an empty hand-back adds no note


def test_a_stop_while_held_ends_the_task(tmp_path):
    interrupt, cancel = Interrupt(), threading.Event()

    def first(messages, tools):
        interrupt.hit()
        threading.Timer(0.2, cancel.set).start()
        return reply(("echo", {"text": "x"}))
    out, _, _ = go(tmp_path, reply(PLAN), first, state={"interrupt": interrupt}, cancel=cancel)
    assert out.status == "stopped"


def test_held_time_is_not_run_time(tmp_path):
    interrupt, inbox = Interrupt(), queue.Queue()

    def first(messages, tools):
        interrupt.hit()
        hand_back(interrupt, inbox, after=1.5)
        return reply(("echo", {"text": "x"}))
    out, _, _ = go(tmp_path, reply(PLAN), first, reply(done()), limits={"seconds": 1},
                   state={"interrupt": interrupt, "inbox": inbox})
    assert out.status == "done"


# ---- a reply's actions

@pytest.mark.parametrize("text", [CHANGE, ""])
def test_a_hit_during_an_action_skips_the_rest_of_the_reply(tmp_path, text):
    interrupt, inbox, ran = Interrupt(), queue.Queue(), []

    def act(a, c):
        ran.append(a["text"])
        if a["text"] == "one":
            interrupt.hit()
            hand_back(interrupt, inbox, text)
        return ToolResult("did it")
    add("act", run=act, effect="act")
    out, _, s = go(tmp_path, reply(PLAN), reply(("act", {"text": "one"}), ("act", {"text": "two"})), reply(done()),
                   state={"interrupt": interrupt, "inbox": inbox})
    assert out.status == "done" and ran == ["one"]
    assert [r["ok"] for r in results(s) if r["name"] == "act"] == [True, False]
    assert len(notes(s)) == (1 if text else 0)


# ---- a shell command

@pytest.mark.skipif(sys.platform != "win32", reason="a PowerShell command")
def test_a_command_lives_on_in_the_background(tmp_path):
    interrupt = Interrupt()
    ctx = Context(goal="test", session=None, workdir=tmp_path, config=load())
    ctx.state["interrupt"] = interrupt
    try:
        began = time.monotonic()
        threading.Timer(1.5, interrupt.hit).start()
        r = shell_tools.shell_run(
            {"command": "Write-Output early; Start-Sleep 5; Write-Output late; Set-Content kept.txt yes",
             "shell": "powershell", "timeout": 30, "background": False}, ctx)
        assert time.monotonic() - began < 2.5
        assert r.data.get("id") and r.data["id"] in r.text and "early" in r.text
        assert "still running" in r.text
        deadline = time.monotonic() + 12
        while not (tmp_path / "kept.txt").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert (tmp_path / "kept.txt").exists()     # it was never killed
        time.sleep(0.5)
        later = shell_tools.shell_output({"id": r.data["id"], "stop": False}, ctx)
        assert "late" in later.text
    finally:
        shell_tools.close(ctx)


# ---- real input

@pytest.mark.skipif(sys.platform != "win32", reason="Windows input")
def test_typing_stops_part_way(monkeypatch):
    from agent import primitives
    interrupt, sent = Interrupt(), []

    def send(n, event, size):
        sent.append(1)
        if len(sent) == 6:                          # three characters: a key down and up each
            interrupt.hit()
        return 1
    monkeypatch.setattr(primitives.ctypes.windll.user32, "SendInput", send)
    monkeypatch.setattr(primitives.own, "refuse_keys", lambda: None)
    monkeypatch.setattr(primitives, "INTERRUPTED", lambda: interrupt.held)
    with pytest.raises(primitives.Interrupted):
        getattr(primitives.type_text, "__wrapped__", primitives.type_text)("abcdefghij" * 5, interval=0)     # SendInput is faked
    assert len(sent) == 6                           # and never a key left down


@pytest.mark.skipif(sys.platform != "win32", reason="Windows input")
def test_every_guarded_input_is_refused_while_held_except_letting_go(monkeypatch):
    from agent import primitives
    sent = []
    monkeypatch.setattr(primitives.own, "check_send", lambda *a: None)
    monkeypatch.setattr(primitives, "INTERRUPTED", lambda: True)
    for name in ("press", "click", "moveTo", "scroll", "mouseDown"):
        with pytest.raises(primitives.Interrupted):
            primitives._guarded(lambda *a, **k: sent.append(name), name)()
    assert sent == []
    for name in ("mouseUp", "keyUp"):
        primitives._guarded(lambda *a, **k: sent.append(name), name)()
    assert sent == ["mouseUp", "keyUp"]


# ---- whose hands

def test_a_nudged_mouse_is_not_the_persons_hands(monkeypatch):
    from agent import presence, primitives
    monkeypatch.setattr(presence, "idle_seconds", lambda: 0.0)          # Windows saw a move just now
    monkeypatch.setattr(primitives, "person_input_at", lambda: None)    # the hooks saw no press
    assert presence.hands(quiet=1.5) is False
    monkeypatch.setattr(primitives, "person_input_at", lambda: time.time() - 0.2)
    assert presence.hands(quiet=1.5) is True
    monkeypatch.setattr(primitives, "person_input_at", lambda: time.time() - 5)
    assert presence.hands(quiet=1.5) is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows input")
def test_not_one_more_key_once_the_box_is_in_front(monkeypatch):
    """The box can take the keyboard before cuse hears of it: keys on their way must not land in it."""
    from agent import primitives
    sent, asked = [], []

    def refuse_keys():
        asked.append(1)
        if len(sent) >= 6:                          # the box came in front after three characters
            raise primitives.own.OwnWindow()
    monkeypatch.setattr(primitives.ctypes.windll.user32, "SendInput", lambda n, e, s: sent.append(1) or 1)
    monkeypatch.setattr(primitives.own, "refuse_keys", refuse_keys)
    with pytest.raises(primitives.own.OwnWindow):
        getattr(primitives.type_text, "__wrapped__", primitives.type_text)("abcdefghij" * 5, interval=0)
    assert len(sent) == 6


# ---- the finish

@pytest.mark.parametrize("status, first", [("done", True), ("done", False), ("cannot", None)])
@pytest.mark.parametrize("text", [CHANGE, ""])
def test_the_task_never_ends_while_the_person_takes_the_pc(tmp_path, status, first, text):
    """Alt+X while the finish is checked: the change is read before any end, whatever the check said."""
    interrupt, inbox, read = Interrupt(), queue.Queue(), []

    class Slow(Checker):
        def yes_no(self, question, facts):
            if interrupt.hits == 0:
                interrupt.hit()
                hand_back(interrupt, inbox, text, after=0.05)
            return super().yes_no(question, facts)

    def finishing(messages, tools):
        call = done() if status == "done" else ("finish", {"status": "cannot", "answer": "no", "evidence": "x"})
        return reply(call)

    def after(messages, tools):
        read.append((interrupt.held, CHANGE in str(messages[-1]["content"])))
        return reply(done())
    limits = {"run.max_refusals": 0} if first is False else {}
    if status == "cannot":
        def finishing(messages, tools):         # noqa: F811
            interrupt.hit()
            hand_back(interrupt, inbox, text, after=0.05)
            return reply(("finish", {"status": "cannot", "answer": "no", "evidence": "x"}))
    out, _, _ = go(tmp_path, reply(PLAN), finishing, after, checker=Slow(*([first] if first is not None else []), True),
                   limits=limits, state={"interrupt": interrupt, "inbox": inbox})
    assert out.status == "done" and read == [(False, bool(text))] and inbox.empty()


# ---- a sub-agent

@pytest.mark.parametrize("waited_for", [True, False])
def test_a_change_ends_the_sub_agent_that_is_waited_for(tmp_path, waited_for):
    interrupt, inbox, ran = Interrupt(), queue.Queue(), []

    def act(a, c):
        ran.append(a["text"])
        if a["text"] == "one":
            interrupt.hit()
            inbox.put({"text": CHANGE, "now": True})
            interrupt.resume()
        return ToolResult("did it")
    add("act", run=act, effect="act")

    def child(a, c):
        s = Session.new("child", root=tmp_path / "runs" / "sessions", workdir=tmp_path, parent=c.session.id)
        cfg = Config(root=tmp_path)
        cfg.limits["bot_checks"] = 0
        out = loop.run("child", config=cfg, session=s, depth=1, gate=Gate(), checker=Checker(True), strong=Strong(), toolsets=["test"],
                       driver=Driver(reply(PLAN), reply(("act", {"text": "one"})), reply(("act", {"text": "two"})), reply(done())),
                       state={"note_waiting": c.state["note_waiting"]} if waited_for else {})
        return ToolResult(out.answer, ok=out.status == "done")
    add("child", run=child, effect="act")

    def after(messages, tools):
        assert CHANGE in str(messages[-1]["content"])
        return reply(done())
    out, _, s = go(tmp_path, reply(PLAN), reply(("child", {"text": "x"})), after, state={"interrupt": interrupt, "inbox": inbox})
    assert ran == (["one"] if waited_for else ["one", "two"]) and len(notes(s)) == 1
    # The opaque child reports failure after acting and supplies no receipt for its
    # prefix. The next instruction still arrives, but cannot verify that effect.
    assert out.status == ("doubted" if waited_for else "done")
    if waited_for:
        from cuse.journal import Journal
        assert out.verified != "yes"
        assert [e["tool"] for e in Journal(s.dir).unsettled()] == ["child"]


# ---- input that is no real key or click

@pytest.mark.skipif(sys.platform != "win32", reason="window messages")
def test_posted_characters_stop_at_the_hit(monkeypatch):
    from types import SimpleNamespace

    from agent import primitives
    from cuse import interrupt as module
    from cuse.tools import app
    taken, posted = Interrupt(), []

    def post(hwnd, message, ch, extra):
        posted.append(ch)
        if len(posted) == 3:
            taken.hit()
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(user32=SimpleNamespace(PostMessageW=post)))
    monkeypatch.setattr(app, "_sleep", lambda s: None)
    with module.calling(taken, "app"):
        with pytest.raises(primitives.Interrupted):
            app._post_chars_to(5, "x" * 500)
        assert len(posted) == 3
        taken.resume()
        primitives.stop.refuse()                # handed back: it may look again
