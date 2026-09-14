"""The run-time breakdown."""
from agent import config, primitives, timing


def test_each_kind_is_totalled_and_the_rest_is_reported():
    timing.reset()
    with timing.timed("vision calls"):
        pass
    timing.sleep(0.01, "pause after a click")
    totals = timing.totals()
    assert totals["vision calls"][1] == 1
    assert totals["pause after a click"][0] >= 0.01
    text = timing.report(total=1.0)
    assert "everything else" in text and "the whole run" in text


def test_waiting_for_the_person_is_taken_out_of_the_run():
    timing.reset()
    with timing.waiting():
        pass
    timing._waited[0] = 30.0                    # as if they took half a minute
    text = timing.report(total=40.0)
    whole = next(l for l in text.splitlines() if "the whole run" in l)
    assert whole.split()[-1] == "10.0"
    assert "waiting for you" in text
    timing.reset()
    assert timing.waited() == 0.0


def test_an_answer_given_at_once_is_not_shown_as_waiting():
    """The bench answers some questions itself, and printed 'waiting 0.0'."""
    timing.reset()
    with timing.waiting():
        pass
    assert "waiting for you" not in timing.report(total=1.0)


def test_model_loading_is_counted_apart_from_the_call(monkeypatch):
    """A reload is a different problem from a slow answer, so it gets its own line."""
    from agent import ollama

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"response": "ok", "load_duration": 2_000_000_000}

    monkeypatch.setattr(ollama, "_HTTP",
                        type("Session", (), {"post": lambda self, *a, **k: Reply()})())
    timing.reset()
    assert ollama.generate(config.VLM, "hi", label="vision: describing the screen") == "ok"
    totals = timing.totals()
    assert totals["loading a model"] == (2.0, 1)
    assert totals["vision: describing the screen"][1] == 1
    timing.reset()


def test_models_taking_turns_are_called_out():
    """A popup run spent 31s of 70s loading models that no longer fitted together."""
    timing.reset()
    timing.add("loading a model", 31.3, count=12)
    assert "not fitting in GPU memory" in timing.report(total=70.5)
    timing.reset()
    timing.add("loading a model", 1.8, count=2)     # each loaded once: normal
    assert "not fitting" not in timing.report(total=40.0)
    timing.reset()


def test_a_zero_sleep_is_not_counted():
    timing.reset()
    timing.sleep(0)
    assert timing.totals() == {}


def test_pyautogui_pauses_for_what_the_config_says():
    """Its own default is 0.1s after every call, on top of the engine's pauses."""
    assert primitives.pyautogui.PAUSE == config.INPUT_PAUSE
