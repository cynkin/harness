"""agent/decide.py: Jev alone decides the moves (the owner, 28 Sept)."""
from agent import decide
from agent import jev

QUESTIONS = {"operation": decide.choice({"question": "which?"}, {"CLICK": "x", "WAIT": "y"})}


def test_jev_is_the_only_decider(monkeypatch):
    """No model stands in: Jev's failure is the run's, and it says so."""
    monkeypatch.delenv("CUSE_DECIDER", raising=False)
    monkeypatch.setattr(jev, "ask", lambda s, q: ({"by": "jev"}, {}))
    assert decide.ask({}, QUESTIONS)[0] == {"by": "jev"}
    monkeypatch.setattr(jev, "ask", lambda *a: (_ for _ in ()).throw(decide.DecisionError("down")))
    try:
        decide.ask({}, QUESTIONS)
    except decide.DecisionError:
        return
    raise AssertionError("Jev's failure must stand")
