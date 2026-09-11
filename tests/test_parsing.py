"""Offline unit tests — no Ollama host, no screen access, no mouse."""
import pytest
from PIL import Image

from agent.loop import parse_action, changed
from agent.primitives import to_click_space, SCREEN_W, SCREEN_H
from agent.vision import _extract_xy


@pytest.mark.parametrize("raw, expected", [
    ('{"x":512,"y":384}',          (512.0, 384.0)),
    ('{"y":384,"x":512}',          (512.0, 384.0)),   # keys out of order
    ('x=512, y=384',               (512.0, 384.0)),
    ('The center is at 512, 384',  (512.0, 384.0)),   # bare-number fallback
    ('(512, 384)',                 (512.0, 384.0)),
    ('<think>0 0</think>{"x":512,"y":384}', (512.0, 384.0)),
])
def test_extract_xy(raw, expected):
    assert _extract_xy(raw) == expected


def test_extract_xy_rejects_junk():
    with pytest.raises(ValueError):
        _extract_xy("I could not find that element")


def test_click_space_clamps_to_screen():
    img = Image.new("RGB", (SCREEN_W, SCREEN_H))
    assert to_click_space(100, 200, img) == (100, 200)
    assert to_click_space(-50, -50, img) == (0, 0)
    assert to_click_space(10 ** 6, 10 ** 6, img) == (SCREEN_W - 1, SCREEN_H - 1)


def test_click_space_rescales_when_capture_differs_from_screen():
    """Guards the Windows-display-scaling case: capture size != pyautogui size."""
    half = Image.new("RGB", (SCREEN_W // 2, SCREEN_H // 2))
    x, y = to_click_space(SCREEN_W // 4, SCREEN_H // 4, half)
    assert (round(x), round(y)) == (SCREEN_W // 2, SCREEN_H // 2)


@pytest.mark.parametrize("text, expected", [
    ("click: the search bar",           ("click", "the search bar")),
    ("launch: Notepad",                 ("launch", "Notepad")),
    ("  done:  all finished  ",         ("done", "all finished")),
    ("CLICK: The Images Tab",           ("click", "The Images Tab")),
    ("<think>hmm</think>\nkey: ctrl+a", ("key", "ctrl+a")),
    ("Next action:\nscroll: bottom",    ("scroll", "bottom")),
])
def test_parse_action(text, expected):
    assert parse_action(text) == expected


def test_parse_action_rejects_prose():
    with pytest.raises(ValueError):
        parse_action("I think you should probably open the browser first.")


def test_changed_detects_a_real_difference():
    black = Image.new("RGB", (400, 300), "black")
    assert changed(black, black.copy()) is False

    patched = black.copy()
    patched.paste(Image.new("RGB", (200, 150), "white"), (0, 0))
    assert changed(black, patched) is True


# --- structured output ---------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ('{"verb": "click", "arg": "the search bar"}',   ("click", "the search bar")),
    ('{"arg": "Notepad", "verb": "launch"}',         ("launch", "Notepad")),
    ('  {"verb":"DONE","arg":" all set "}  ',        ("done", "all set")),
    ('<think>hm</think>{"verb":"key","arg":"ctrl+a"}', ("key", "ctrl+a")),
])
def test_parse_action_reads_json(text, expected):
    assert parse_action(text) == expected


def test_parse_action_falls_back_to_regex_when_json_is_unusable():
    """A server that ignores `format` still has to work."""
    assert parse_action('{"verb": "teleport", "arg": "x"}\nclick: the OK button') == \
        ("click", "the OK button")
    assert parse_action('not json at all\nscroll: bottom') == ("scroll", "bottom")


def test_action_schema_matches_the_verb_list():
    from agent.loop import ACTION_SCHEMA, VERBS
    assert ACTION_SCHEMA["properties"]["verb"]["enum"] == list(VERBS)


# --- the CAPTCHA guard ---------------------------------------------------

@pytest.mark.parametrize("verb, arg, screen, expected", [
    ("click", "the checkbox labeled 'I’m not a robot'", "",              True),
    ("click", "the reCAPTCHA checkbox",                     "",               True),
    ("click", "the checkbox",       "Google: our systems detected unusual traffic", True),
    ("type",  "hello",              "Please verify you are human",            True),
    ("click", "the search box",     "Google homepage with a search box",      False),
    ("click", "the Robot Framework docs link", "",                           False),
])
def test_is_blocked(verb, arg, screen, expected):
    from agent.loop import is_blocked
    assert is_blocked(verb, arg, screen) is expected


# --- sub-goal planning ---------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ('{"verb": "click", "arg": "Next", "completes_step": true}',    ("click", "Next", True)),
    ('{"verb": "click", "arg": "Next", "completes_step": false}',   ("click", "Next", False)),
    ('{"verb": "click", "arg": "Next"}',                           ("click", "Next", False)),
    ('{"verb": "click", "arg": "Next", "completes_step": "true"}',  ("click", "Next", True)),
    ('{"verb": "click", "arg": "Next", "completes_step": "false"}', ("click", "Next", False)),
    ('click: Next',                                                ("click", "Next", False)),
])
def test_parse_step(text, expected):
    from agent.loop import parse_step
    assert parse_step(text) == expected


def _decompose_with(monkeypatch, reply):
    from agent import loop
    monkeypatch.setattr(loop.ollama, "generate", lambda *a, **k: reply)
    return loop.decompose("the goal")


@pytest.mark.parametrize("reply, expected", [
    ('{"steps": ["A is open", "B is showing"]}', ["A is open", "B is showing"]),
    ('{"steps": ["  A is open  ", "", "B"]}',    ["A is open", "B"]),
    ('{"steps": []}',                            ["the goal"]),
    ('{"steps": "not a list"}',                  ["the goal"]),
    ('not json',                                 ["the goal"]),
    ('{"other": 1}',                             ["the goal"]),
])
def test_decompose(monkeypatch, reply, expected):
    assert _decompose_with(monkeypatch, reply) == expected


def test_decompose_folds_overflow_instead_of_dropping_it(monkeypatch):
    from agent import config
    monkeypatch.setattr(config, "MAX_SUBGOALS", 3)
    steps = _decompose_with(monkeypatch, '{"steps": ["a", "b", "c", "d", "e"]}')
    assert steps == ["a", "b", "c; then d; then e"]


def test_the_planner_sees_the_plan_as_a_checklist(monkeypatch):
    from agent import loop
    seen = {}

    def fake(model, prompt=None, **k):
        seen["prompt"] = prompt
        return '{"verb": "done", "arg": "x", "completes_step": false}'

    monkeypatch.setattr(loop.ollama, "generate", fake)
    loop.plan_step("goal", ["first", "second", "third"], 1, "a screen", [])
    assert "[x] 1. first" in seen["prompt"]
    assert "[>] 2. second   <- CURRENT" in seen["prompt"]
    assert "[ ] 3. third" in seen["prompt"]
