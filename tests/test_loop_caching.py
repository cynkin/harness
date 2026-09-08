"""The screen description is reused while the screen holds still.

These drive the real `run()` loop with the VLM, the planner and the OS stubbed
out, so they assert on how many times the expensive calls actually happen.
"""
import json, itertools
import pytest
from PIL import Image

from agent import loop


def _img(shade):
    return Image.new("RGB", (320, 200), shade)


@pytest.fixture
def harness(monkeypatch):
    """Stub the VLM, the planner and the OS. Returns a call-counter dict."""
    calls = {"describe": 0, "ask": 0, "act": []}

    def fake_describe(img):
        calls["describe"] += 1
        return f"screen description #{calls['describe']}"

    def fake_ask(img, question):
        calls["ask"] += 1
        return "yes"

    def fake_act(verb, arg, img=None):
        calls["act"].append((verb, arg))

    monkeypatch.setattr(loop.vision, "describe", fake_describe)
    monkeypatch.setattr(loop.vision, "ask", fake_ask)
    monkeypatch.setattr(loop.primitives, "act", fake_act)
    monkeypatch.setattr(loop.config, "STEP_PAUSE", 0)
    return calls


def _plan_script(monkeypatch, actions):
    """Make the planner emit `actions` in order, in the schema-constrained shape."""
    seq = iter(actions)

    def fake_generate(model, prompt, **kw):
        verb, arg = next(seq)
        return json.dumps({"verb": verb, "arg": arg})

    monkeypatch.setattr(loop.ollama, "generate", fake_generate)


def test_static_screen_is_described_once(monkeypatch, harness):
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    _plan_script(monkeypatch, [("type", "a"), ("type", "b"), ("done", "finished")])

    assert loop.run("goal", max_steps=5) == "finished"
    assert harness["describe"] == 1, "screen never moved, so one description suffices"
    assert harness["act"] == [("type", "a"), ("type", "b")]


def test_moving_screen_is_re_described_every_step(monkeypatch, harness):
    shades = itertools.cycle(["black", "black", "white", "white"])
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img(next(shades)))
    _plan_script(monkeypatch, [("type", "a"), ("type", "b"), ("done", "finished")])

    assert loop.run("goal", max_steps=5) == "finished"
    assert harness["describe"] == 3, "screen changed each step, so each needs a fresh look"


def test_look_reuses_the_cached_frame(monkeypatch, harness):
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    _plan_script(monkeypatch, [("look", "is there a button?"), ("done", "finished")])

    assert loop.run("goal", max_steps=5) == "finished"
    assert harness["ask"] == 1
    assert harness["describe"] == 1, "look asks about the frame we already have"


def test_dry_run_sends_no_input_events(monkeypatch, harness):
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    _plan_script(monkeypatch, [("click", "the OK button"), ("done", "finished")])

    assert loop.run("goal", max_steps=5, dry=True) == "finished"
    assert harness["act"] == [], "dry runs must never reach the OS"
