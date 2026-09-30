"""A question marked safe_default takes its default when unanswered for 10 s;
any other question waits for the person (the owner, 1 Oct)."""
from agent import engine_graph, panel


def _no_panel(monkeypatch, typed):
    monkeypatch.setattr(engine_graph.settings, "UNATTENDED", False)
    monkeypatch.setattr(engine_graph, "_in_panel", lambda request, timeout=None: panel.NOBODY)
    monkeypatch.setattr(engine_graph, "_notify", lambda: None)
    waited = []
    monkeypatch.setattr(engine_graph, "_typed_within",
                        lambda prompt, seconds: waited.append(seconds) or typed)
    monkeypatch.setattr(engine_graph, "_input", lambda prompt: (_ for _ in ()).throw(AssertionError))
    return waited


def test_a_safe_choice_unanswered_takes_its_default(monkeypatch):
    waited = _no_panel(monkeypatch, None)
    got = engine_graph._choose({"kind": "choice", "safe_default": True, "question": "Save to Notepad too?",
                                "options": ["No", "Yes"], "default": "No"})
    assert got == "No" and waited == [10]


def test_a_safe_choice_answered_in_time_is_the_answer(monkeypatch):
    _no_panel(monkeypatch, "2")
    got = engine_graph._choose({"kind": "choice", "safe_default": True, "question": "Which?",
                                "options": ["a", "b"], "default": "a"})
    assert got == "b"


def test_a_safe_question_unanswered_takes_its_default(monkeypatch):
    _no_panel(monkeypatch, None)
    assert engine_graph._answer({"kind": "question", "safe_default": True, "question": "Which site?",
                                 "default": "bing.com"}) == "bing.com"


def test_other_questions_wait_for_the_person(monkeypatch):
    _no_panel(monkeypatch, None)
    monkeypatch.setattr(engine_graph, "_input", lambda prompt: "typed")
    assert engine_graph._answer({"kind": "question", "question": "Type the name:", "default": ""}) == "typed"


def test_a_safe_choice_in_the_panel_times_out_to_its_default(monkeypatch):
    monkeypatch.setattr(engine_graph.settings, "UNATTENDED", False)
    seen = []
    monkeypatch.setattr(engine_graph, "_in_panel",
                        lambda request, timeout=None: seen.append(timeout) or panel.TIMED_OUT)
    got = engine_graph._choose({"kind": "choice", "safe_default": True, "question": "Keep it?",
                                "options": ["Keep", "Change"], "default": "Keep"})
    assert got == "Keep" and seen == [10]


def test_an_elevated_window_in_front_is_handed_to_the_person(monkeypatch):
    from agent import primitives
    monkeypatch.setattr(primitives, "_elevated", lambda pid: pid == 4242)
    monkeypatch.setattr(primitives, "_front_window", lambda: (4242, "Administrator: Registry Editor"))
    assert primitives.elevated_in_front() == "Administrator: Registry Editor"
    monkeypatch.setattr(primitives, "_front_window", lambda: (7, "Notepad"))
    assert primitives.elevated_in_front() is None


def test_nothing_is_handed_over_when_cuse_itself_is_elevated(monkeypatch):
    from agent import primitives
    monkeypatch.setattr(primitives, "_elevated", lambda pid: True)
    assert primitives.elevated_in_front() is None
