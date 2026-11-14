"""The engine's history for a decision (split out of tests/test_effects.py when
the engine was retired)."""


def test_only_the_last_three_actions_carry_their_changes():
    from legacy.agent_engine.engine import recent
    history = [{"action": "CLICK", "control": f"b{n}", "result": "done",
                "changes": [f"c{n}"], "next": f"n{n}"} for n in range(5)]
    rows = recent(history, 4)
    assert [r["control"] for r in rows] == ["b1", "b2", "b3", "b4"]
    assert "changes" not in rows[0] and rows[1]["changes"] == ["c2"] and rows[3]["next"] == "n4"
