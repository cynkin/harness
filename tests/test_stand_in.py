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
    monkeypatch.setenv("CUSE_DECIDER", "jev")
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
    monkeypatch.setenv("CUSE_DECIDER", "jev")
    monkeypatch.setattr(decide, "_stand_in_until", 0.0)
    monkeypatch.setattr(jev, "ask", lambda *a: (_ for _ in ()).throw(decide.DecisionError("down")))
    try:
        decide.ask({}, QUESTIONS)
    except decide.DecisionError:
        return
    raise AssertionError("a failure with nobody to stand in must stand")


def test_qwen_decides_first_and_deepseek_takes_a_decision_it_cannot_make(monkeypatch):
    """The owner's workflow (28 Sept): qwen3:4b on the host, DeepSeek when it fails."""
    from agent import decide, deepseek, qwen_decide
    monkeypatch.setenv("CUSE_DECIDER", "qwen")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.setattr(qwen_decide, "ask", lambda s, q: ({"by": "qwen"}, {}))
    monkeypatch.setattr(deepseek, "ask", lambda s, q: ({"by": "deepseek"}, {}))
    assert decide.ask({}, {})[0] == {"by": "qwen"}

    def fails(s, q):
        raise decide.DecisionError("no JSON")
    monkeypatch.setattr(qwen_decide, "ask", fails)
    assert decide.ask({}, {})[0] == {"by": "deepseek"}


def test_qwens_reply_is_held_to_the_options():
    from agent import qwen_decide
    from agent.decide import choice, noul
    s = qwen_decide.schema({"a": choice("which?", {"1": "x", "2": "y"}), "b": noul("done?")})
    a = s["properties"]["answers"]["properties"]
    assert a["a"]["properties"]["choice"]["enum"] == ["1", "2"] and "yes" in a["b"]["properties"]


def test_qwens_moves_that_do_not_work_hand_the_next_ones_to_deepseek(monkeypatch):
    """Live, 28 Sept: qwen clicked a covered control nine times running."""
    from agent import decide, deepseek, qwen_decide
    monkeypatch.setenv("CUSE_DECIDER", "qwen")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.setattr(decide, "_misses", [0])
    monkeypatch.setattr(decide, "_hosted", [0])
    monkeypatch.setattr(qwen_decide, "ask", lambda s, q: ({"by": "qwen"}, {}))
    monkeypatch.setattr(deepseek, "ask", lambda s, q: ({"by": "deepseek"}, {}))
    decide.outcome("CLICK", "not done: covered by 'Privacy Promise'")
    assert decide.ask({}, {})[0] == {"by": "qwen"}              # one miss: qwen again
    decide.outcome("CLICK", "not done: covered by 'Privacy Promise'")
    assert [decide.ask({}, {})[0]["by"] for _ in range(4)] == ["deepseek"] * 3 + ["qwen"]
    decide.outcome("REFLECT", "it did the same move three times in a row")
    assert decide.ask({}, {})[0] == {"by": "deepseek"}           # going round: at once
