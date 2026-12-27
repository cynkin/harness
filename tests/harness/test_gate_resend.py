"""A second message in one run asks, whatever let the first through (internal notes, FF-028):
a model that did not see its message arrive sends it again."""
import pytest

from cuse import gate as gatemod
from cuse import policy as policymod
from cuse.approve import AutoApprover, decide
from tests.harness.test_gate import FakeChecker, browser, make, policy, tool  # noqa: F401  (fixtures)

SENDS = {"pressing": (True, 0.9, "it sends"), "publish a message": (True, 0.9, ""), "Does the request": (True, 0.95, "")}



@pytest.fixture(autouse=True)
def _strict_rules(monkeypatch):
    """These rules are behind policy.toml's `strict = true` (internal notes, "Strict rules")."""
    monkeypatch.setattr(policymod, "strict", lambda config=None: True)


def send_tool():
    return tool("send_message", "external", lambda a, c: {"kind": "message", "why": "it sends a message",
                                                           "url": "https://chat.example.com"})


def test_the_first_message_the_request_asks_for_goes_and_the_second_asks(make):
    gate, ctx = make(mode="goal", checker=FakeChecker(SENDS), goal="send Sam hi on chat")
    t = browser("browser_click", label="Send")
    assert gate.check(t, {"id": 1}, ctx).verdict == "allow"
    d = gate.check(t, {"id": 1}, ctx)
    assert (d.verdict, d.kind) == ("ask", "resend"), d


def test_a_session_yes_for_messages_does_not_cover_a_resend(make):
    gate, ctx = make(checker=FakeChecker(SENDS))
    t = browser("browser_click", label="Send")
    assert decide(gate, AutoApprover("session"), t, {"id": 1}, ctx)[0]     # a yes for this button
    ctx.state["gate_sent"] = 0
    assert gate.check(t, {"id": 1}, ctx).verdict == "allow"
    assert gate.check(t, {"id": 2}, ctx).kind == "resend"


def test_an_approved_send_counts(make):
    gate, ctx = make(checker=FakeChecker(SENDS))
    t = browser("browser_click", label="Send")
    ok, _ = decide(gate, AutoApprover("once"), t, {"id": 1}, ctx)
    assert ok and gatemod._sent(ctx) == 1
    d = gate.check(t, {"id": 1}, ctx)
    assert d.verdict == "ask" and "resend" in d.kinds, d


def test_a_tool_whose_job_is_messages_counts_too(make):
    gate, ctx = make(rules={"allow": ["send_message"]})
    assert gate.check(send_tool(), {"to": "a", "text": "x"}, ctx).verdict == "allow"
    assert gate.check(send_tool(), {"to": "a", "text": "x"}, ctx).kind == "resend"


def test_a_session_yes_to_the_resend_covers_later_ones(make):
    gate, ctx = make(rules={"allow": ["send_message"]})
    gate.check(send_tool(), {"to": "a"}, ctx)
    ctx.state["gate_session"].add(("send_message", "resend")) if "gate_session" in ctx.state else \
        ctx.state.setdefault("gate_session", {("send_message", "resend")})
    assert gate.check(send_tool(), {"to": "b"}, ctx).verdict == "allow"


def test_resend_allowed_by_policy(make, policy):
    text = policy.read_text(encoding="utf-8").replace('# resend = "ask"', 'resend = "allow"', 1)
    policy.write_text(text, encoding="utf-8")
    gate, ctx = make(rules={"allow": ["send_message"]})
    gate.check(send_tool(), {"to": "a"}, ctx)
    assert gate.check(send_tool(), {"to": "b"}, ctx).verdict == "allow"


def test_clicks_that_send_nothing_do_not_count(make):
    gate, ctx = make(checker=FakeChecker())
    t = browser("browser_click", label="Next page")
    for _ in range(3):
        assert gate.check(t, {"id": 1}, ctx).verdict == "allow"
    assert gatemod._sent(ctx) == 0


def test_the_kind_has_a_policy_key_that_asks_by_default():
    assert gatemod.DEFAULT["resend"] == "ask" and gatemod.KIND_RULE["resend"] == "resend"
    assert policymod.RULE_KINDS["resend"][0] == "ask"
