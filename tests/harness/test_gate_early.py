"""The gate's checker questions, started early (internal notes, FF-002).

Every action of one reply gets its checker question started at once, on threads; the decisions
still come in call order, and a decision takes an early answer only for the same question about
the same facts. Only latency changes: every verdict is the one the gate gives without it."""
import threading
import time

import pytest

from cuse import loop
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolCall, ToolResult

from .test_gate import FakeChecker, browser, make, policy, shell  # noqa: F401  (fixtures)
from .test_loop import PLAN, Driver, done, reply


class SlowChecker(FakeChecker):
    """FakeChecker that takes `delay` seconds and records which threads asked, and when."""

    def __init__(self, answers=None, delay=0.2, down=False):
        super().__init__(answers, down)
        self.delay, self.threads, self.started = delay, [], []

    def yes_no(self, question, facts):
        self.started.append(time.monotonic())
        self.threads.append(threading.current_thread().name)
        time.sleep(self.delay)
        return super().yes_no(question, facts)


CLICKS = [("Add to cart", 1), ("Next", 2), ("Compare", 3)]


def _verdicts(gate, ctx, prefetch):
    tools = [(browser("browser_click", label=label), {"id": i}) for label, i in CLICKS]
    tools.append((shell(), {"command": "python tools/rotate.py"}))
    sigs = [gate.prefetch(t, a, ctx) for t, a in tools] if prefetch else []
    out = [(d.verdict, d.kind, d.reason) for d in (gate.check(t, a, ctx) for t, a in tools)]
    gate.prefetch_drop(ctx, sigs)
    return out


ANSWERS = {"pressing": (True, 0.8, "it adds the item to the cart"), "Run exactly": (True, 0.7, "it truncates")}


def test_the_same_verdicts_with_and_without_early_questions(make):
    plain, ctx = make(checker=FakeChecker(ANSWERS))
    early, ctx2 = make(checker=SlowChecker(ANSWERS, delay=0.01))
    assert _verdicts(plain, ctx, False) == _verdicts(early, ctx2, True)
    assert ctx2.state["gate_early"] == {}                                 # every early answer was taken


QUIET = {"pressing": (False, 0.9, ""), "Run exactly": (False, 0.9, "")}     # raises nothing: one question each


def test_the_questions_run_together_and_the_decisions_in_order(make):
    checker = SlowChecker(QUIET, delay=0.2)
    gate, ctx = make(checker=checker)
    t = time.monotonic()
    _verdicts(gate, ctx, True)
    took = time.monotonic() - t
    assert took < 0.7 and set(checker.threads) == {"cuse-gate-question"}     # 4 questions, about one delay
    assert max(checker.started) - min(checker.started) < 0.15
    serial, ctx3 = make(checker=SlowChecker(QUIET, delay=0.2))
    t = time.monotonic()
    _verdicts(serial, ctx3, False)
    assert time.monotonic() - t >= 0.75


def test_an_early_answer_is_taken_only_for_the_very_same_facts(make):
    checker = FakeChecker(QUIET)
    gate, ctx = make(checker=checker)
    t = browser("browser_click", label="Add to cart")
    sig = gate.prefetch(t, {"id": 1}, ctx)
    moved = browser("browser_click", label="Add to cart", title="Your basket")      # the page moved on
    assert gate.check(moved, {"id": 1}, ctx).verdict == "allow"           # asked again, about the new page
    assert sig in ctx.state["gate_early"] and ctx.state["gate_early"][sig][0].wait(2)
    assert len(checker.calls) == 2                                        # the early one went unused
    gate.prefetch_drop(ctx, [sig])
    assert sig not in ctx.state["gate_early"]


def test_a_checker_that_fails_early_fails_as_it_would_have_then(make):
    down, ctx = make(checker=SlowChecker(down=True, delay=0.01))
    plain, ctx2 = make(checker=FakeChecker(down=True))
    assert _verdicts(down, ctx, True) == _verdicts(plain, ctx2, False)
    assert "gate_checks" not in ctx.state or not ctx.state["gate_checks"]     # a failure is never cached


def test_nothing_is_started_for_a_call_with_no_question_or_already_answered(make):
    checker = FakeChecker(ANSWERS)
    gate, ctx = make(checker=checker)
    assert gate.prefetch(browser("browser_click", role="fill"), {"id": 1}, ctx) is None
    gate.check(browser("browser_click", label="Next"), {"id": 2}, ctx)
    assert gate.prefetch(browser("browser_click", label="Next"), {"id": 3}, ctx) is None
    nobody, ctx2 = make(checker=None)
    assert nobody.prefetch(browser("browser_click", label="Next"), {"id": 3}, ctx2) is None


# ------------------------------------------------------------------ through the loop

FINISH = {"satisfy": (True, 0.9, "")}                                    # the finish check says yes


@pytest.fixture
def clicks(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    ran = []

    def click(a, c):
        ran.append(a["id"])
        return ToolResult(f"clicked {a['id']}", changed=True)
    facts = lambda a, c: {"role": "button", "label": f"Button {a['id']}", "url": "https://shop.example.com/x",  # noqa: E731
                          "leaves_site": False, "secret": False}
    registry.register(Tool(name="browser_click", description="click", parameters=params({"id": {"type": "integer"}}),
                           run=click, toolset="test", effect="act", facts=facts))
    return ran


def _run(tmp_path, policy, checker, on=True, steps=False):  # noqa: F811
    from cuse.gate import Gate
    cfg = Config(root=tmp_path, mode="ask", policy_path=policy)
    cfg.limits.update({"bot_checks": 0, "run.gate_early": 1 if on else 0})
    calls = [("browser_click", {"id": n}) for n in (1, 2, 3)]
    if steps:
        calls = [("do_steps", {"steps": [{"tool": "browser_click", "args": {"id": n}, "expect": ""} for n in (1, 2, 3)]})]
    out = loop.run("look around the shop", config=cfg, driver=Driver(reply(PLAN), reply(*calls), reply(done())),
                   gate=Gate(cfg, checker), checker=checker, toolsets=["test"])
    return out, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


@pytest.mark.parametrize("steps", [False, True])
def test_a_reply_or_a_list_asks_its_questions_together(tmp_path, policy, clicks, steps):  # noqa: F811
    checker = SlowChecker(FINISH, delay=0.15)
    out, s = _run(tmp_path, policy, checker, steps=steps)
    assert clicks == [1, 2, 3] and checker.threads.count("cuse-gate-question") == 3
    assert max(checker.started[:3]) - min(checker.started[:3]) < 0.12


def test_the_switch_off_asks_them_one_by_one(tmp_path, policy, clicks):  # noqa: F811
    checker = SlowChecker(FINISH, delay=0.05)
    out, s = _run(tmp_path, policy, checker, on=False)
    assert clicks == [1, 2, 3] and "cuse-gate-question" not in checker.threads


def test_a_refused_call_stops_the_rest_as_before(tmp_path, policy, clicks):  # noqa: F811
    checker = SlowChecker({"pressing": (True, 0.9, "it buys"), **FINISH}, delay=0.01)
    out, s = _run(tmp_path, policy, checker)                              # ask mode, no approver: no
    assert clicks == []                                                   # the first was refused; the rest skipped
    tools = [e for e in s.events() if e["type"] == "tool" and e["name"] == "browser_click"]
    assert not any(e["ok"] for e in tools)
