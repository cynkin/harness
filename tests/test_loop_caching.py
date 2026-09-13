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

    def fake_act(verb, arg, img=None, gate=None):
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


# --- not going in circles ------------------------------------------------

def test_a_planner_stuck_on_one_action_gives_up(monkeypatch, harness):
    """A weak planner can propose the same rejected action forever.

    Without a stuck limit it burns the whole step budget, which looks like a
    hang. It should bail out early instead.
    """
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    monkeypatch.setattr(loop.config, "STUCK_LIMIT", 3)
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: json.dumps({"verb": "type", "arg": "same"}))

    assert loop.run("goal", max_steps=50) is None
    assert harness["act"] == [("type", "same")], "acts once, then only repeats"


def test_repeated_looks_are_throttled(monkeypatch, harness):
    """The throttle counts looks taken, not history lines that mention them."""
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    monkeypatch.setattr(loop.config, "STUCK_LIMIT", 3)

    questions = iter([f"question {i}" for i in range(50)])
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: json.dumps({"verb": "look", "arg": next(questions)}))

    assert loop.run("goal", max_steps=50) is None
    assert harness["ask"] == 2, "at most two looks before demanding a real action"


def test_progress_resets_the_stuck_counter(monkeypatch, harness):
    """A rejected step followed by a real one must not creep toward the limit."""
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    monkeypatch.setattr(loop.config, "STUCK_LIMIT", 3)
    _plan_script(monkeypatch, [
        ("type", "a"), ("type", "a"),          # second is a repeat -> rejected
        ("type", "b"), ("type", "b"),          # rejected again
        ("type", "c"), ("done", "finished"),
    ])

    assert loop.run("goal", max_steps=20) == "finished"
    assert harness["act"] == [("type", "a"), ("type", "b"), ("type", "c")]


def test_a_click_that_works_is_recorded_as_working(monkeypatch, harness):
    """The planner repeated successful clicks because only failures were logged."""
    frames = iter([_img("black"), _img("black"),       # describe, then before
                   _img("white"),                       # after: the click landed
                   _img("white"), _img("white"), _img("white")])
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: next(frames))

    seen = []
    real_plan = loop.plan
    monkeypatch.setattr(loop, "plan",
                        lambda goal, screen, history, exclude=(): (
                            seen.append(list(history)),
                            real_plan(goal, screen, history, exclude))[1])
    _plan_script(monkeypatch, [("click", "Next"), ("done", "finished")])

    assert loop.run("goal", max_steps=4) == "finished"
    assert any("the screen changed, so this worked" in h for h in seen[-1])


def test_a_click_that_does_nothing_is_recorded_as_suspect(monkeypatch, harness):
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    seen = []
    real_plan = loop.plan
    monkeypatch.setattr(loop, "plan",
                        lambda goal, screen, history, exclude=(): (
                            seen.append(list(history)),
                            real_plan(goal, screen, history, exclude))[1])
    _plan_script(monkeypatch, [("click", "Next"), ("done", "finished")])

    assert loop.run("goal", max_steps=4) == "finished"
    assert any("may have failed" in h for h in seen[-1])


def test_loop_refuses_to_touch_a_captcha(monkeypatch, harness):
    """Reproduces a live run: Google served a reCAPTCHA and the agent clicked it."""
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    _plan_script(monkeypatch, [("click", "the checkbox labeled 'I’m not a robot'"),
                               ("done", "finished")])
    assert loop.run("goal", max_steps=5) is None
    assert harness["act"] == [], "must stop before acting, not after"


def test_a_click_into_a_text_field_counts_as_working(monkeypatch, harness):
    """A focus ring is too thin for the whole-screen check; the local one sees it."""
    from PIL import ImageDraw
    W, H = loop.primitives.SCREEN_W, loop.primitives.SCREEN_H
    plain = Image.new("RGB", (W, H), "black")
    focused = plain.copy()
    ImageDraw.Draw(focused).rectangle([W // 2 - 300, H // 2 - 25, W // 2 + 300, H // 2 + 25],
                                      outline=(60, 60, 60), width=1)
    frames = iter([plain, plain, focused] + [focused] * 10)
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: next(frames))
    monkeypatch.setattr(loop.primitives, "act", lambda verb, arg, img=None, gate=None: (W // 2, H // 2))

    seen = []
    real_plan = loop.plan
    monkeypatch.setattr(loop, "plan",
                        lambda goal, screen, history, exclude=(): (
                            seen.append(list(history)),
                            real_plan(goal, screen, history, exclude))[1])
    _plan_script(monkeypatch, [("click", "the search box"), ("done", "finished")])

    assert loop.run("goal", max_steps=4) == "finished"
    assert any("the screen changed, so this worked" in h for h in seen[-1])


def test_the_emergency_stop_ends_the_run(monkeypatch, harness):
    """pyautogui's fail-safe (pointer in a screen corner) is the documented stop.

    Found by the first live bench run: the agent caught it like any other error
    and carried on, so every click was refused and nothing stopped.
    """
    def corner(verb, arg, img=None, gate=None):
        raise loop.primitives.FailSafeException("pointer in a corner")

    monkeypatch.setattr(loop.primitives, "act", corner)
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    _plan_script(monkeypatch, [("click", "anything"), ("done", "finished")])
    with pytest.raises(loop.primitives.FailSafeException):
        loop.run("goal", max_steps=5)


def test_a_fill_is_never_recorded_as_suspect(monkeypatch, harness):
    """Live false claim: the box ended up holding "hello worldhello world".

    The fill worked, but new text in a box is about as many changed pixels as
    the taskbar clock ticking over, so the change test cannot be set to see it.
    It read as a miss, the history said the fill may have failed, and the
    planner typed the text again. Typed text is checked by the sub-goal
    tracker, which reads the field; it is not the change test's job.
    """
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    seen = []
    real_plan = loop.plan
    monkeypatch.setattr(loop, "plan",
                        lambda goal, screen, history, exclude=(): (
                            seen.append(list(history)),
                            real_plan(goal, screen, history, exclude))[1])
    _plan_script(monkeypatch, [("fill", "the search box = hello world"),
                               ("done", "finished")])

    assert loop.run("goal", max_steps=4) == "finished"
    assert not any("may have failed" in h for h in seen[-1]), \
        "a false alarm here makes the planner type the text a second time"


def test_the_text_a_fill_entered_is_not_typed_again(monkeypatch, harness):
    """The live search false claim: the box held "hello worldhello world".

    `fill` types the text, but the goal asks for it as "type 'hello world'" and
    the planner does not match its own "fill: ..." history against that. Asked
    directly it types the text again 4 times out of 4, so the engine refuses
    rather than relying on it to notice.
    """
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    _plan_script(monkeypatch, [("fill", "the search box = hello world"),
                               ("type", "hello world"),
                               ("key", "enter"), ("done", "finished")])

    assert loop.run("goal", max_steps=6) == "finished"
    assert ("type", "hello world") not in harness["act"], "it would double the text"
    assert ("fill", "the search box = hello world") in harness["act"]
    assert ("key", "enter") in harness["act"], "the run still gets on with the goal"



def test_the_loop_survives_a_malformed_fill(monkeypatch, harness):
    """Same as the graph: a bad fill is recorded, not fatal."""
    monkeypatch.setattr(loop.primitives, "screenshot", lambda: _img("black"))
    _plan_script(monkeypatch, [("fill", "the name field Ana"), ("done", "finished")])
    assert loop.run("goal", max_steps=4) == "finished"
    assert harness["act"] == []
