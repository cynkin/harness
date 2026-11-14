"""Approvers and decide(), offline."""
import io
import os
import shutil
import threading
import time

import pytest

from cuse.approve import (Approver, AutoApprover, DenyApprover, TerminalApprover, decide, normalise)
from cuse.config import ROOT, Config
from cuse.gate import Gate
from cuse.types import Context, Decision, Tool, ToolResult


class FakeSession:
    def __init__(self, dir=None):
        self.dir = dir
        self.log = []

    def append(self, type, **fields):
        self.log.append({"type": type, **fields})


def tool(name, effect="external", facts=None):
    return Tool(name=name, description="", parameters={}, run=lambda a, c: ToolResult("ok"),
                toolset="test", effect=effect, facts=facts)


PURCHASE = tool("buy", facts=lambda a, c: {"kind": "purchase"})
ASK = Decision("ask", "purchase", "it spends money")


@pytest.fixture
def ctx(tmp_path):
    p = tmp_path / "policy.toml"
    shutil.copy(ROOT / "policy.toml", p)
    cfg = Config(policy_path=p)
    return Context(goal="g", session=FakeSession(tmp_path / "s"), workdir=tmp_path, config=cfg)


@pytest.mark.parametrize("said,answer", [("y", "once"), ("YES", "once"), ("s", "session"),
                                         ("always", "always"), ("a\n", "always"), ("n", "no"),
                                         ("maybe", "no"), ("", "no"), (None, "no")])
def test_normalise(said, answer):
    assert normalise(said) == answer


def test_auto_approver_forms():
    assert AutoApprover("session").ask(PURCHASE, {}, ASK) == "session"
    by_kind = AutoApprover({"message": "once", "*": "no"})
    assert by_kind.ask(PURCHASE, {}, ASK) == "no"
    assert by_kind.ask(PURCHASE, {}, Decision("ask", "message", "")) == "once"
    calls = AutoApprover(lambda t, a, d: "always" if a.get("ok") else "n")
    assert calls.ask(PURCHASE, {"ok": 1}, ASK) == "always" and calls.ask(PURCHASE, {}, ASK) == "no"
    assert len(calls.asked) == 2
    assert DenyApprover().ask(PURCHASE, {}, ASK) == "no" and Approver().ask(PURCHASE, {}, ASK) == "no"


def test_terminal_not_a_tty_is_no_at_once():
    out = io.StringIO()
    started = time.monotonic()
    answer = TerminalApprover(stdin=io.StringIO("y\n"), stdout=out, seconds=30).ask(PURCHASE, {"item": "hub"}, ASK)
    assert answer == "no" and time.monotonic() - started < 1
    assert "buy" in out.getvalue() and "it spends money" in out.getvalue() and "no terminal" in out.getvalue()


@pytest.mark.parametrize("typed,answer", [("y", "once"), ("s", "session"), ("a", "always"),
                                          ("n", "no"), ("what", "no")])
def test_terminal_answers(typed, answer):
    """The person types after the question is shown, through a real pipe."""
    r, w = os.pipe()
    with os.fdopen(r, "r") as stdin:
        approver = TerminalApprover(stdin=stdin, stdout=io.StringIO(), tty=True, seconds=5)
        threading.Timer(0.2, lambda: (os.write(w, typed.encode() + b"\n"), os.close(w))).start()
        assert approver.ask(PURCHASE, {}, ASK) == answer


def test_terminal_timeout_is_no():
    r, w = os.pipe()                                    # nothing is ever written: a person who never answers
    try:
        with os.fdopen(r, "r") as stdin:
            approver = TerminalApprover(stdin=stdin, stdout=io.StringIO(), tty=True, seconds=0.3)
            started = time.monotonic()
            assert approver.ask(PURCHASE, {}, ASK) == "no"
            assert time.monotonic() - started < 2
            os.close(w)
            w = None
    finally:
        if w is not None:
            os.close(w)


def test_terminal_seconds_from_config():
    cfg = Config(limits={"approval_seconds": 7})
    assert TerminalApprover(cfg).seconds == 7


def test_decide_no_approver_is_deny(ctx):
    allowed, message = decide(Gate(ctx.config), None, PURCHASE, {}, ctx)
    assert not allowed and "no one to ask" in message


def test_decide_failing_approver_is_no(ctx):
    class Broken(Approver):
        def ask(self, tool, args, decision):
            raise RuntimeError("panel gone")
    allowed, message = decide(Gate(ctx.config), Broken(), PURCHASE, {}, ctx)
    assert not allowed and "panel gone" in message


def test_decide_uses_ctx_approver(ctx):
    ctx.approver = AutoApprover("once")
    assert decide(Gate(ctx.config), None, PURCHASE, {}, ctx)[0]


def test_decide_deny_never_asks(ctx):
    approver = AutoApprover("always")
    t = tool("shell_run", "exec", lambda a, c: {"command": "format c:", "cwd": str(c.workdir)})
    allowed, message = decide(Gate(ctx.config), approver, t, {}, ctx)
    assert not allowed and approver.asked == [] and "formats" in message


def test_decide_records_the_answer(ctx):
    decide(Gate(ctx.config), AutoApprover("no"), PURCHASE, {}, ctx)
    answers = [e for e in ctx.session.log if "answer" in e]
    assert answers and answers[0]["answer"] == "no" and answers[0]["kind"] == "purchase"
