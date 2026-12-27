"""Prove a finish from the window's reads (internal notes, FF-019).

A finish after a press on an app window, whose answer's values all show in rows that press brought
into the window, is proved with no model; any doubt leaves the model check to decide. Shadow (the
default) only logs the proof."""
import pytest

from cuse import loop, read_proof
from cuse.config import Config
from cuse.session import Session
from cuse.tools import app, registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_loop import PLAN, Driver, Gate, done, reply

EFFECTS = {"app_click": "act", "app_fill": "act", "app_read": "read", "app_key": "act", "shell_run": "exec"}


def _state(rows, hwnd=7, fp="f2", settled=True, open_=False, seen_fp=None):
    return {"app_proof": {"hwnd": hwnd, "fingerprint": fp, "changed": True, "rows": rows, "settled": settled,
                          "open": open_},
            "app_seen": {"hwnd": hwnd, "state": {"fingerprint": seen_fp or fp}}}


def _press(name="app_click", changed=True, ok=True, hwnd=7):
    return {"type": "tool", "name": name, "ok": ok, "changed": changed, "data": {"hwnd": hwnd}}


EVENTS = [{"type": "tool", "name": "app_fill", "ok": True, "changed": True, "data": {"hwnd": 7}}, _press()]
ROWS = ['[9] text "Result: 42"', "Display is 42"]


def test_the_answers_values_in_the_new_rows_prove_it():
    assert read_proof.why_not("work out six times seven", "The result is 42.", EVENTS, _state(ROWS), EFFECTS) is None
    quoted = read_proof.why_not("rename the list", 'The list is now called "Groceries".', EVENTS,
                                _state(['[3] listitem "Groceries"']), EFFECTS)
    assert quoted is None


@pytest.mark.parametrize("change, why", [
    (dict(goal="send the result to Sam"), "sends, deletes, pays"),
    (dict(answer="Done."), "names no value"),
    (dict(answer="The result is 42 and 100."), "1 of the answer's 2 values"),
    (dict(events=EVENTS[:1]), "not a press"),
    (dict(events=[EVENTS[0], _press(changed=False)]), "changed nothing"),
    (dict(events=[EVENTS[0], _press(ok=False)]), "failed"),
    (dict(events=EVENTS + [{"type": "tool", "name": "shell_run", "ok": True, "changed": True}]), "shell_run"),
    (dict(events=[{"type": "approval", "verdict": "ask", "tool": "app_click"}] + EVENTS), "asked about"),
    (dict(events=EVENTS + [{"type": "verify", "ok": False}]), "turned down"),
    (dict(state=_state(ROWS, seen_fp="f3")), "read or changed again"),
    (dict(state=_state(ROWS, hwnd=8)), "no read of the window"),
    (dict(state=_state(ROWS, settled=False)), "still working"),
    (dict(state=_state(ROWS, open_=True)), "dialog or menu"),
    (dict(state={}), "no read of the window"),
    (dict(refused=True), "turned down"),
])
def test_any_doubt_leaves_it_to_the_model(change, why):
    got = read_proof.why_not(change.get("goal", "work out six times seven"), change.get("answer", "The result is 42."),
                             change.get("events", EVENTS), change.get("state", _state(ROWS)), EFFECTS,
                             refused_finish=change.get("refused", False))
    assert got is not None and why in got, got


def test_reads_after_the_press_are_fine_and_a_value_in_an_old_row_is_no_proof():
    events = EVENTS + [{"type": "tool", "name": "app_read", "ok": True, "changed": None}]
    assert read_proof.why_not("work out six times seven", "The result is 42.", events, _state(ROWS), EFFECTS) is None
    assert read_proof.why_not("work out six times seven", "The result is 42.", EVENTS,
                              _state(['[9] text "Result: 0"']), EFFECTS) is not None


def test_proof_rows_are_what_the_action_brought_in_without_the_runs_own_typing():
    before = {"controls": [{"sid": 1, "kind": "click", "role": "button", "label": "="},
                           {"sid": 2, "kind": "fill", "role": "textbox", "label": "Expr", "value": "6*7"}],
              "text": "Calculator\nDisplay is 0"}
    after = {"controls": [{"sid": 1, "kind": "click", "role": "button", "label": "="},
                          {"sid": 2, "kind": "fill", "role": "textbox", "label": "Expr", "value": "42"},
                          {"sid": 3, "kind": "click", "role": "button", "label": "Copy 42"}],
             "text": "Calculator\nDisplay is 42"}
    rows = app.proof_rows(before, after)
    assert rows == ['[3] button "Copy 42"', "Display is 42"]               # the field is the run's own


# ------------------------------------------------------------------ in Run.finish

@pytest.fixture
def press(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})

    def click(a, ctx):
        ctx.state.update(_state(ROWS))
        return ToolResult('clicked [4] button "=": it took effect.', changed=True, data={"hwnd": 7})
    registry.register(Tool(name="app_click", description="click", parameters=params({"id": {"type": "integer"}}),
                           run=click, toolset="test", effect="act"))


class Counting:
    def __init__(self):
        self.asked = 0

    def yes_no(self, question, facts):
        self.asked += 1
        return (True, 0.9, "")


def go(tmp_path, mode, checker):
    config = Config(root=tmp_path)
    config.limits.update({"bot_checks": 0, **({"run.read_proof": mode} if mode else {})})
    out = loop.run("work out six times seven in the calculator", config=config, driver=Driver(
        reply(PLAN), reply(("app_click", {"id": 4})), reply(done("The result is 42."))), gate=Gate(),
        checker=checker, toolsets=["test"])
    return out, Session.load(out.session_id, root=tmp_path / "runs" / "sessions")


def test_on_a_proof_stands_in_for_the_model_check(tmp_path, press):
    checker = Counting()
    out, s = go(tmp_path, "on", checker)
    v = [e for e in s.events() if e["type"] == "verify"][-1]
    assert (out.status, out.verified, checker.asked) == ("done", "yes", 0) and v["read_proof"] is True


def test_shadow_by_default_logs_the_proof_and_the_model_decides(tmp_path, press):
    checker = Counting()
    out, s = go(tmp_path, None, checker)
    v = [e for e in s.events() if e["type"] == "verify"][-1]
    assert checker.asked == 1 and v["read_proof"] == "proved" and out.status == "done"


def test_a_model_no_is_never_turned_into_a_pass(tmp_path, press):
    class No(Counting):
        def yes_no(self, question, facts):
            self.asked += 1
            return (False, 0.9, "the value is wrong") if self.asked == 1 else (True, 0.9, "")
    checker = No()
    config = Config(root=tmp_path)
    config.limits.update({"bot_checks": 0, "run.read_proof": "on"})
    out = loop.run("work out six times seven in the calculator", config=config, driver=Driver(
        reply(PLAN), reply(("app_click", {"id": 4})), reply(done("All done.")),
        reply(("app_click", {"id": 4})), reply(done("The result is 42."))), gate=Gate(), checker=checker,
        toolsets=["test"])
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    verifies = [e for e in s.events() if e["type"] == "verify"]
    assert verifies[0]["ok"] is False and not verifies[0].get("read_proof")
    assert checker.asked == 2 and not any(v.get("read_proof") is True for v in verifies)  # a no before: no proof
    assert out.status == "done"


def test_off_skips_it(tmp_path, press):
    out, s = go(tmp_path, "off", Counting())
    assert "read_proof" not in [e for e in s.events() if e["type"] == "verify"][-1]
