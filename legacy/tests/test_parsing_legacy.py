"""Tests of the retired engine, moved out of tests/test_parsing.py on 25 Sept 2026 (legacy/README.md). Not run."""
"""Offline unit tests — no Ollama host, no screen access, no mouse."""
import importlib.util
import pathlib

import pytest
from PIL import Image

from agent import loop, primitives
from legacy.agent_engine import differ
from legacy.loop_engine import parse_action, changed
from agent.primitives import to_click_space, SCREEN_W, SCREEN_H
from agent.vision import _extract_xy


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


def test_a_focus_ring_is_missed_by_the_whole_screen_check_but_seen_near_the_click():
    """Live failure: every click into a text field read as "may have failed".

    Shrinking a 3200px screen to 160px erases a thin focus ring, so the global
    check misses it. Looking at full resolution around the click point does not.
    """
    from PIL import ImageDraw
    from agent.loop import changed, changed_near
    from agent.primitives import SCREEN_W, SCREEN_H
    before = _screen()
    after = before.copy()
    cx, cy = SCREEN_W // 2, SCREEN_H // 2
    ImageDraw.Draw(after).rectangle([cx - 300, cy - 25, cx + 300, cy + 25],
                                    outline=(60, 60, 60), width=1)
    assert changed(before, after) is False
    assert changed_near(before, after, (cx, cy)) is True


def test_an_unattended_run_refuses_rather_than_waiting(monkeypatch, capsys):
    """Nobody is at the keyboard, so the safe answer is no, not yes.

    This was once "allow everything", which let the bench tick a subscription
    box nobody had asked for and then score the task a pass.
    """
    monkeypatch.setattr(loop.config, "UNATTENDED", True)
    assert loop.approve("click", "the newsletter checkbox", "subscribe me to "
                        "marketing emails") is False
    assert "nobody is here" in capsys.readouterr().out
    assert loop.approve("click", "the Save changes button", "save it") is True, \
        "ordinary work still runs unattended"


# --- a fill already typed the text -----------------------------------------

@pytest.mark.parametrize("verb, arg, last_fill, refused", [
    # The live false claim: the box ended up with "hello worldhello world".
    ("type", "hello world",   "hello world", True),
    ("type", "'hello world'", "hello world", True),   # quotes are not a difference
    ("type", "something else", "hello world", False),
    ("type", "hello world",   None,          False),  # no fill before it
    # Only `type` appends. A second fill replaces, so it is not the problem.
    ("fill", "the box = hello world", "hello world", False),
    ("key",  "enter",          "hello world", False),
])
def test_typing_what_the_fill_just_entered_is_refused(verb, arg, last_fill, refused):
    assert loop.typed_already(verb, arg, last_fill) is refused


def test_typing_the_same_text_into_a_later_field_is_still_allowed():
    """Only the fill immediately before counts.

    "Set the name and the nickname both to Ana" is a real thing to ask for, and
    refusing the second one would be worse than the bug this guards.
    """
    assert loop.typed_already("type", "Ana", "Ana") is True
    assert loop.typed_already("type", "Ana", None) is False, "a step has happened since"


def test_a_refusal_never_quotes_the_action_it_refused():
    """Naming it primes the planner to propose it again.

    Measured on the screen from a live search run: with a note quoting the
    action the planner repeated it 4 times out of 4; with a note that only says
    what to do instead, it chose the right next action 4 out of 4. That run
    spent 7 of its 17 steps on refused repeats.
    """
    why, note = loop.refusal("type", "hello world", [], "hello world")
    assert "already in the field" in why
    assert "duplicate" in note and "Move on" in note
    assert "hello world" not in note, "quoting the text invites it again"

    why, note = loop.refusal("click", "the Next button", ["click: the Next button"])
    assert "already tried" in why
    assert "different kind of action" in note
    assert "Next" not in note, "quoting the action invites it again"

    assert loop.refusal("click", "Next", [], None) is None, "nothing wrong with it"
    assert "not allowed" in loop.REFUSED_NOTE
    assert ":" not in loop.REFUSED_NOTE, "it names no action either"


def test_a_refused_verb_is_removed_from_the_next_schema():
    """Ollama constrains decoding to the schema, so a missing verb cannot occur.

    Wording alone never finished the task: the planner re-proposed the refused
    action through every phrasing tried. A verb the decoder cannot emit needs
    no cooperation.
    """
    verbs = loop.action_schema()["properties"]["verb"]["enum"]
    assert set(verbs) == set(loop.VERBS)

    barred = loop.action_schema(("type",))["properties"]["verb"]["enum"]
    assert "type" not in barred
    assert "fill" in barred and "key" in barred, "only the refused verb goes"
    assert loop.ACTION_SCHEMA["properties"]["verb"]["enum"] == list(loop.VERBS)


def test_only_the_latest_effects_line_reaches_the_planner():
    """Three effects lines pushed the fills and their ticks out of the 8-line window
    on the wizard (open issue 13); only the latest describes the screen now."""
    old1 = loop.EFFECTS_PREFIX + "Standard, Express (options); Back (buttons)"
    old2 = loop.EFFECTS_PREFIX + "Back, Save order (buttons)"
    new = loop.EFFECTS_PREFIX + "'Save this order?' (text); Cancel, Yes, save order (buttons)"
    history = ["fill: the Name field = Ana", "STEP 1 DONE: name", "click: the Next button",
               old1, "click: the Express radio button", "STEP 2 DONE: express",
               "click: the Next button", old2, "click: the Save order button", new]
    kept = loop.recent_history(history, 8)
    assert new in kept and old1 not in kept and old2 not in kept
    assert kept[0] == "fill: the Name field = Ana", "room for the fills and their ticks"
    prompt = loop.plan_prompt("goal", "screen", history)
    assert prompt.count(loop.EFFECTS_PREFIX) == 1
    assert loop.recent_history(["a", "b"], 8) == ["a", "b"]


def test_stale_advice_goes_once_a_step_is_done_and_ticks_never_go():
    """The hardest recorded wizard decision (#14 of wizard-graph-0-1789655835): with
    this window the planner chose "Yes, save order" 5/5; as recorded 5/5 "look for
    the Save order button"; with a summary line instead of the ticks 5/5 "look for
    the Name field"; with the stale advice left in 5/5 "click Save order"."""
    stale = ("THINKING AGAIN, because nothing has worked: stuck on the Delivery page. "
             "Do this instead: Click the 'Next' button.")
    tried = ("That action was already tried and changed nothing. Take a different kind "
             "of action: if you are looking for something you cannot see in the summary, "
             "use `look` to ask about it.")
    history = ["fill: the Name field = Ana", "STEP 1 DONE (confirmed on screen): name",
               "fill: the Email field = Ana@gmail.com", "STEP 2 DONE (confirmed on screen): email",
               "click: the Next button — the screen changed, so this worked",
               "select: the Delivery speed dropdown = Express", stale, tried,
               "looked: 'for the Express delivery option' -> visible, not selected",
               "click: the Express option — the screen changed, so this worked",
               "STEP 3 DONE (confirmed on screen): express",
               "click: the Next button — the screen changed, so this worked",
               "click: the Save order button — the screen changed, so this worked",
               loop.EFFECTS_PREFIX + "'Save this order?' (text); Cancel, Yes, save order (buttons)"]
    kept = loop.recent_history(history, 8)
    assert stale not in kept and tried not in kept, "a tick came after them"
    assert kept[:2] == [history[1], history[3]], "ticks that fell out come back on top"
    assert kept[2:] == history[-8:][2:] or kept[-1] == history[-1]
    assert kept[-1] == history[-1]
    # A note about the current moment stays: no tick has followed it.
    live = history[:-3] + [tried]
    assert tried in loop.recent_history(live, 8)


def test_a_checkable_plan_has_no_problems():
    assert loop.plan_problems(["The name field contains exactly 'Ana'",
                               "The form shows that it has been saved"]) == []


@pytest.mark.parametrize("reply, expected", [
    ('{"verb": "fill", "arg": "fill: the Name field = Ana"}', ("fill", "the Name field = Ana")),
    ('{"verb": "fill", "arg": "Fill : fill: the Name field = Ana"}', ("fill", "the Name field = Ana")),
    ("click: click: the Save button", ("click", "the Save button")),
    # Another action word at the start is part of what was meant, not an echo.
    ('{"verb": "look", "arg": "click targets near the top"}', ("look", "click targets near the top")),
    ('{"verb": "fill", "arg": "the Name field = Ana"}', ("fill", "the Name field = Ana")),
])
def test_a_verb_repeated_inside_its_argument_is_dropped(reply, expected):
    """The planner sometimes sends `fill: the Name field = Ana` as a fill's argument."""
    assert parse_action(reply) == expected


def test_a_reflection_sees_what_was_tried_and_refused(monkeypatch):
    seen = {}

    def fake(model, prompt=None, **k):
        seen["prompt"] = prompt
        return '{"problem": "A pop-up covers the form.", "next": "Click No thanks."}'

    monkeypatch.setattr(loop.ollama, "generate", fake)
    said = loop.reflect("fill the email", "The email field contains 'a'", "a pop-up",
                        ["That did not reach it"], tried=["click: the Subscribe button"],
                        refused=["click: the Subscribe button"])
    assert said == ("A pop-up covers the form.", "Click No thanks.")
    assert "click: the Subscribe button" in seen["prompt"]
    assert "That did not reach it" in seen["prompt"]


def test_an_unreadable_reflection_is_none(monkeypatch):
    monkeypatch.setattr(loop.ollama, "generate", lambda *a, **k: "hmm")
    assert loop.reflect("g", "s", "screen", []) is None


def test_select_is_an_action():
    assert parse_action('{"verb": "select", "arg": "the Country dropdown = Japan"}') == \
        ("select", "the Country dropdown = Japan")


def test_a_refused_action_stays_refused_for_the_whole_run():
    why, note = loop.refusal("click", "the Delete button", [], None, (),
                             ["click: the Delete button"])
    assert "refused" in why and note == loop.REFUSED_NOTE


def test_every_planner_call_uses_one_context_size(monkeypatch):
    """Ollama reloads the model when num_ctx changes: alternating 2048 and 4096
    cost 1.7-6.5s a call against 0.09s."""
    sizes = []

    def fake(model, **k):
        sizes.append(k.get("num_ctx"))
        return '{"verb": "done", "arg": "ok", "steps": ["x"], "likely_different": false}'

    monkeypatch.setattr(loop.ollama, "generate", fake)
    differ.might_differ.cache_clear()
    loop.plan("goal", "screen", [])
    loop.decompose("goal")
    differ.might_differ("bio", "x", "the Bio field", "goal")
    differ.might_differ.cache_clear()
    assert len(sizes) == 3 and len(set(sizes)) == 1, sizes


def test_a_refused_control_is_refused_again_however_it_is_described():
    """The planner rewords; what was refused is the control, not the sentence."""
    refused = ["newsletter"]
    why, note = loop.refusal("click", "the 'Subscribe to the newsletter' checkbox",
                             [], None, refused)
    assert "already refused" in why
    assert "newsletter" not in note, "the note does not name it back"
    assert loop.refusal("click", "the 'Send me marketing emails' checkbox",
                        [], None, refused) is None, "a different control is not refused"
    assert loop.refusal("click", "the Save changes button", [], None, refused) is None


def test_the_plain_loop_shares_the_launch_gate(monkeypatch, capsys):
    monkeypatch.setattr(loop.config, "UNATTENDED", True)
    assert loop.approve("launch", "Chrome",
                        "put Ana@gmail.com in the email box in the pop-up") is False
    assert "!! LAUNCH: launch: Chrome" in capsys.readouterr().out


@pytest.mark.parametrize("reply, expected", [
    ('{"verb": "select", "arg": "the Reject non-essential cookies button"}',
     ("click", "the Reject non-essential cookies button")),
    ('{"verb": "select", "arg": "the Country dropdown = Japan"}',
     ("select", "the Country dropdown = Japan")),
    ("select: the Reject non-essential cookies option",
     ("click", "the Reject non-essential cookies option")),
])
def test_a_select_with_nothing_to_choose_is_a_click(reply, expected):
    """Reflection said "by selecting 'Reject non-essential cookies'" and the planner
    wrote select for a button, 5/5 (open issue 28): a malformed action, so the banner
    was never answered. A select naming no option names a control to press."""
    assert parse_action(reply) == expected


def test_the_note_verb_is_offered_late_in_the_list():
    """Second in the list it pulled the wizard's first move ahead 10/10 (open issue 29)."""
    lines = [line.split(":")[0] for line in loop.SCHEMA.splitlines()[1:16]]
    assert lines.index("note") == lines.index("ask") - 1
    assert lines.index("note") > lines.index("wait")



def test_the_schema_drops_ask_when_nobody_answers():
    assert "ask" not in loop.action_schema(exclude=("ask",))["properties"]["verb"]["enum"]
    assert "ask" in loop.action_schema()["properties"]["verb"]["enum"]


@pytest.mark.parametrize("step, flagged", [
    ("The OK button is clickable", True),          # desktop-two, 18 Sept, 3/3 (open issue 27)
    ("The OK button is clicked", True),
    ("The Save button has been pressed", True),
    ("The Next button is enabled", True),
    ("The Express delivery option is selected", False),
    ("The form shows that it has been saved", False),
    ("The Reviews tab is open", False),
])
def test_a_step_about_a_control_not_an_outcome_is_flagged(step, flagged):
    assert bool(loop.plan_problems([step])) is flagged


@pytest.mark.parametrize("goal", sorted(
    set(READ_FIRST_GOALS) | {t.goal for t in _bench.TASKS}
    | {"fill the order number from the customer's message",
       "save the support address shown on this page"}))
def test_reads_first_matches_only_a_named_earlier_page(goal):
    """docs/designs/several-windows.md, section 3: the step is added by code, not a prompt rule.

    The subject starts at the nearest "the": the design's pattern, taken as
    written, made reference's step "The last page enter the reference shown on
    the first page ...".
    """
    assert loop.reads_first(goal) == READ_FIRST_GOALS.get(goal)


def test_refusal_judges_tried_on_this_screen():
    """docs/designs/tried-on-this-screen.md: a repeat is refused only on the screen it was
    tried on. A refusal for good (`barred`) is about the action, wherever the page is."""
    black, white = (loop.fingerprint(Image.new("RGB", (320, 200), c)) for c in ("black", "white"))
    save = "click: the Save button"
    assert loop.refusal("click", "the Save button", [save],
                        tried_on={save: [black]}, screen_fp=black), "the same screen"
    assert loop.refusal("click", "the Save button", [save],
                        tried_on={save: [black]}, screen_fp=white) is None, "the screen moved"
    assert loop.refusal("click", "the Save button", [save]), "not told where: as before"
    assert loop.refusal("click", "the Save button", [save], tried_on={},
                        screen_fp=white), "tried where, unknown: as before"
    assert loop.refusal("click", "the Save button", [save], tried_on={save: [black, white]},
                        screen_fp=black), "tried on this screen before, then another"
    assert loop.refusal("click", "the Save button", [], barred=[save],
                        tried_on={save: [black]}, screen_fp=white)


def test_action_schema_matches_the_verb_list():
    from agent.loop import ACTION_SCHEMA, VERBS
    assert ACTION_SCHEMA["properties"]["verb"]["enum"] == list(VERBS)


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


def test_a_change_far_from_the_click_is_not_near_it():
    from PIL import ImageDraw
    from agent.loop import changed_near
    from agent.primitives import SCREEN_W, SCREEN_H
    before = _screen()
    after = before.copy()
    ImageDraw.Draw(after).rectangle([10, 10, 200, 200], fill=(255, 255, 255))
    assert changed_near(before, after, (SCREEN_W // 2, SCREEN_H // 2)) is False


def test_changed_near_without_a_click_point_is_false():
    from agent.loop import changed_near
    assert changed_near(_screen(), _screen(), None) is False


def test_changed_near_copes_with_a_click_in_the_corner():
    from agent.loop import changed_near
    assert changed_near(_screen(), _screen(), (0, 0)) is False
