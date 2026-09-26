"""agent/decide.py and agent/deepseek.py: DeepSeek answers Jev's questions while Jev is down."""
from agent import decide, deepseek, jev

QUESTIONS = {"operation": decide.choice({"question": "which?"}, {"CLICK": "x", "WAIT": "y", "DONE": "z"}),
             "finished": decide.noul({"question": "done?"})}


def test_deepseek_answers_in_jevs_shape():
    got = deepseek.shaped({"operation": {"choice": "CLICK", "sure": 0.8}, "finished": {"yes": 0.1}},
                          QUESTIONS)
    assert got["operation"]["choice"] == "CLICK"
    shares = {k: round(v, 6) for k, v in got["operation"]["probabilities"].items()}
    assert shares == {"CLICK": 0.8, "WAIT": 0.1, "DONE": 0.1}
    assert got["finished"] == {"noul": 0.1}
    assert decide.check(got, QUESTIONS) is got
    assert "operation" not in deepseek.shaped({"operation": {"choice": "FLY"}}, QUESTIONS)


def test_jev_down_hands_decisions_to_deepseek_for_a_while(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.delenv("CUSE_DECIDER", raising=False)
    monkeypatch.setattr(decide, "_stand_in_until", 0.0)
    calls = []

    def down(state, questions):
        calls.append("jev")
        raise decide.DecisionError("could not reach TypeSafe")

    def stand_in(state, questions):
        calls.append("deepseek")
        return {"x": 1}, {"model": "deepseek (standing in for Jev)"}
    monkeypatch.setattr(jev, "ask", down)
    monkeypatch.setattr(deepseek, "ask", stand_in)
    assert decide.ask({}, QUESTIONS)[0] == {"x": 1}
    decide.ask({}, QUESTIONS)
    assert calls == ["jev", "deepseek", "deepseek"]         # Jev not tried again at once


def test_no_deepseek_key_leaves_jevs_failure_as_it_is(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(decide, "_stand_in_until", 0.0)
    monkeypatch.setattr(jev, "ask", lambda *a: (_ for _ in ()).throw(decide.DecisionError("down")))
    try:
        decide.ask({}, QUESTIONS)
    except decide.DecisionError:
        return
    raise AssertionError("a failure with nobody to stand in must stand")
