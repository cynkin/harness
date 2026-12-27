"""First-time runs (speed-screen.md 15-16): short plans and look's text-first answers."""
from cuse import limits, prompts
from cuse.tools import screen


def test_the_short_plan_rule_replaces_rule_one_only_when_on(monkeypatch):
    assert prompts.PLAN_RULE in prompts.SYSTEM
    real = limits.get
    monkeypatch.setattr(limits, "get", lambda c, k: 0 if k == "run.short_plans" else real(c, k))
    assert prompts.system(None) == prompts.SYSTEM
    monkeypatch.setattr(limits, "get", lambda c, k: 1 if k == "run.short_plans" else real(c, k))
    text = prompts.system(None)
    assert prompts.SHORT_PLAN_RULE in text and prompts.PLAN_RULE not in text
    assert "send plan updates in the same reply" in text
    assert len(text.split()) < 530


def test_visual_questions_go_to_the_vision_model_and_others_to_the_text():
    for q in ("what colour is the selected button?", "Is there a chart?", "what does the icon look like",
              "which picture shows a bus"):
        assert screen.visual_question(q), q
    for q in ("Describe the map: what district labels are visible and where is Old Town?",
              "What does this window show, and what can be done in it?", "what is the total?"):
        assert not screen.visual_question(q), q


def test_the_benched_speed_switches_are_on_by_default():
    """speed-screen.md 16: the owner turned them on after the 11 Dec benches."""
    assert limits.get_default("sight.text_first") == 1
    assert limits.get_default("run.short_plans") == 1
    assert limits.get_default("steps.unchanged_goes_on") == 1
    assert limits.get_default("steps.opening_read") == "named"
    assert limits.get_default("run.replay_finish") == 1
