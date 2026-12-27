"""cuse/tools/screen.py with a fake window, fake OCR and a fake vision model: no real input."""
import sys
import time

import pytest
from PIL import Image, ImageDraw

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the screen tools are Windows only")

from agent.native import sight  # noqa: E402
from cuse.config import Config, narrow  # noqa: E402
from cuse.tools import screen  # noqa: E402
from cuse.types import Context  # noqa: E402

HWND, PID = 4242, 777
OCR = [("Crimson", (40, 40, 140, 70)), ("Emerald", (40, 100, 140, 130)), ("Apply", (300, 400, 380, 430)),
       ("Chosen: none", (40, 500, 220, 530))]


def _image():
    image = Image.new("RGB", (800, 600), "white")
    d = ImageDraw.Draw(image)
    d.polygon([(600, 100), (700, 100), (650, 30)], fill="green")      # a shape with no text
    return image


def _shot(image=None, checked=True):
    return sight.Shot(hwnd=HWND, pid=PID, title="Palette (bench fixture)", rect=(100, 100, 900, 700), dpi=96,
                      image=image or _image(), checked=checked)


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    cfg = Config()
    cfg.models = {"driver": ["x:y"], "vision": ["fake:vision"]}
    c = Context(goal="choose Emerald", session=None, workdir=tmp_path, config=cfg)
    looks = {"n": 0}

    def look(ctx_, hwnd):
        looks["n"] += 1
        return _shot(checked=looks.get("checked", True)), list(OCR), [], None
    monkeypatch.setattr(screen, "_look", look)
    monkeypatch.setattr(screen, "_pick_window", lambda ctx_, n: (HWND, None))
    monkeypatch.setattr(screen, "SETTLE", 0)
    c.looks = looks
    return c


@pytest.fixture
def no_vision(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the vision model was asked")
    monkeypatch.setattr(screen, "ask_vision", refuse)


@pytest.fixture
def hands(monkeypatch):
    """Real input recorded, never sent; the point maps 1:1 plus the window origin; the window
    under any point is ours unless the test says otherwise."""
    from agent import primitives
    sent = {"clicks": [], "under": {"hwnd": HWND, "pid": PID, "title": "Palette (bench fixture)"}, "after": []}
    monkeypatch.setattr(primitives, "reach", lambda x, y, window=None: None)
    monkeypatch.setattr(primitives.pyautogui, "click", lambda x, y, clicks=1, button="left": sent["clicks"].append((x, y)))
    monkeypatch.setattr(sight, "under", lambda x, y: sent["under"])
    monkeypatch.setattr(screen, "_screen_point", lambda ctx_, shot, region: (sight.to_screen(
        shot, region.centre, rect_now=shot.rect, dpi_now=shot.dpi), None))

    def capture(ctx_, hwnd, **kw):
        image = _image()
        if sent["after"] and sent["after"].pop(0):
            ImageDraw.Draw(image).rectangle([40, 100, 140, 130], fill="black")     # the click showed
        return _shot(image)
    monkeypatch.setattr(screen, "_capture", capture)
    return sent


# ------------------------------------------------------------------ targets

@pytest.mark.parametrize("raw,want", [("3", ("mark", 3)), ("mark 12", ("mark", 12)), ('"Old Town"', ("exact", "Old Town")),
                                      ("the Emerald button", ("words", "the Emerald button"))])
def test_parse_target(raw, want):
    assert screen.parse_target(raw) == want


def test_match_text_by_words_and_exact():
    regions = sight.candidates(OCR)
    assert [r.text for r in screen.match_text(regions, "words", "the Emerald button")] == ["Emerald"]
    assert [r.text for r in screen.match_text(regions, "exact", "Apply")] == ["Apply"]
    assert screen.match_text(regions, "words", "the Save button") == []


# ------------------------------------------------------------------ the ladder

def test_text_route_needs_no_model(ctx, no_vision):
    found = screen._find(ctx, HWND, "the Emerald button")
    assert found["route"] == "text" and found["found"].text == "Emerald"


def test_structure_route_comes_first(ctx, no_vision, monkeypatch):
    monkeypatch.setattr(screen, "_look", lambda c, h: (_shot(), list(OCR), [("Emerald", "Button", (38, 98, 142, 132))], None))
    found = screen._find(ctx, HWND, "Emerald")
    assert found["route"] == "structure" and found["found"].source == "uia"


def test_marks_route_answers_a_number(ctx, monkeypatch):
    asked = []

    def vision(c, image, prompt, json_reply=False, **kw):
        asked.append(prompt)
        n = next(r.n for r in screen._st(c)["regions"] if r.source == "edge")
        return f'{{"index": {n}}}'
    monkeypatch.setattr(screen, "ask_vision", vision)
    found = screen._find(ctx, HWND, "the green triangle")
    assert found["route"] == "marks" and found["found"].source == "edge"
    assert "Which number is: the green triangle?" in asked[0]


def test_grounding_when_no_mark(ctx, monkeypatch):
    answers = iter(['{"index": 0}', '{"x": 650, "y": 70}'])
    monkeypatch.setattr(screen, "ask_vision", lambda c, image, prompt, json_reply=False, **kw: next(answers))
    found = screen._find(ctx, HWND, "the green triangle")
    assert found["route"] == "grounding" and found["found"].centre == (650, 70)


def test_send_never_keeps_images_home(ctx, no_vision):
    ctx.config.screen = {"send": "never"}
    found = screen._find(ctx, HWND, "the green triangle")
    assert found["found"] is None and found["route"] == ""


def test_unchecked_passwords_keep_images_home(ctx, no_vision):
    ctx.looks["checked"] = False
    assert screen._find(ctx, HWND, "the green triangle")["found"] is None


def test_no_vision_role_keeps_images_home(ctx, no_vision):
    ctx.config.models = {"driver": ["x:y"]}             # the driver is never asked to see
    assert screen._find(ctx, HWND, "the green triangle")["found"] is None


def test_vision_host_down_is_said(ctx, monkeypatch):
    def down(*a, **k):
        raise RuntimeError("no model of vision answered")
    monkeypatch.setattr(screen, "ask_vision", down)
    result = screen.screen_find({"window": 0, "target": "the green triangle"}, ctx)
    assert not result.ok and "did not answer" in result.text and "Emerald" in result.text


def test_find_lists_marks_and_says_poor_structure_once(ctx, no_vision, monkeypatch):
    from agent import primitives
    monkeypatch.setattr(primitives, "SCREEN_W", 1200)
    monkeypatch.setattr(primitives, "SCREEN_H", 800)
    first = screen.screen_find({"window": 0, "target": "Apply"}, ctx)
    assert first.ok and "structure is poor" in first.text and "by its text (OCR)" in first.text
    assert '"Crimson"' in first.text
    again = screen.screen_find({"window": 0, "target": "Apply"}, ctx)
    assert "structure is poor" not in again.text


# ------------------------------------------------------------------ actions

def test_click_by_text_sends_at_the_centre(ctx, no_vision, hands):
    hands["after"] = [True]
    result = screen.screen_click({"target": "Emerald", "button": "left", "count": 1}, ctx)
    assert result.ok and result.changed and hands["clicks"] == [(190, 215)]


def test_wrong_window_sends_nothing(ctx, no_vision, hands):
    hands["under"] = {"hwnd": 5151, "pid": PID, "title": "Save changes?"}
    result = screen.screen_click({"target": "Emerald", "button": "left", "count": 1}, ctx)
    assert not result.ok and hands["clicks"] == []
    assert "Save changes?" in result.text and "dialog" in result.text


def test_another_app_sends_nothing(ctx, no_vision, hands):
    hands["under"] = {"hwnd": 9, "pid": 1, "title": "Owner's mail"}
    result = screen.screen_click({"target": "Apply", "button": "left", "count": 1}, ctx)
    assert not result.ok and hands["clicks"] == [] and "Owner's mail" in result.text


def test_no_change_is_said_and_never_clicked_blind_again(ctx, no_vision, hands):
    hands["after"] = [False, False]
    first = screen.screen_click({"target": "Emerald", "button": "left", "count": 1}, ctx)
    assert first.ok and first.changed is False and "Nothing visibly changed" in first.text
    second = screen.screen_click({"target": "Emerald", "button": "left", "count": 1}, ctx)
    assert not second.ok and "not clicked blind again" in second.text.lower()
    assert len(hands["clicks"]) == 1


def test_blind_repeat_tries_the_next_place(ctx, no_vision, hands, monkeypatch):
    two = OCR + [("Emerald", (400, 100, 500, 130))]
    monkeypatch.setattr(screen, "_look", lambda c, h: (_shot(), list(two), [], None))
    first = screen.screen_click({"target": "mark 2", "button": "left", "count": 1}, ctx)   # no marks yet
    assert not first.ok
    screen.screen_find({"window": 0, "target": ""}, ctx)
    n = next(r.n for r in screen._st(ctx)["regions"] if r.text == "Emerald" and r.box[0] == 40)
    screen.screen_click({"target": str(n), "button": "left", "count": 1}, ctx)
    assert hands["clicks"] == [(190, 215)]


def test_a_moved_window_is_looked_at_again(ctx, no_vision, hands, monkeypatch):
    calls = {"n": 0}

    def point(c, shot, region):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sight.Moved("the window moved")
        return (shot.rect[0] + region.centre[0], shot.rect[1] + region.centre[1]), None
    monkeypatch.setattr(screen, "_screen_point", point)
    hands["after"] = [True]
    result = screen.screen_click({"target": "Apply", "button": "left", "count": 1}, ctx)
    assert result.ok and ctx.looks["n"] == 2 and len(hands["clicks"]) == 1


def test_a_moved_window_refuses_a_stale_mark(ctx, no_vision, hands, monkeypatch):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    monkeypatch.setattr(screen, "_screen_point", lambda c, s, r: (_ for _ in ()).throw(sight.Moved("moved")))
    result = screen.screen_click({"target": "1", "button": "left", "count": 1}, ctx)
    assert not result.ok and "screen_find again" in result.text and hands["clicks"] == []


def _mark_of(ctx, text):
    return next(r.n for r in screen._st(ctx)["regions"] if r.text == text)


def _textless(ctx):
    return next(r.n for r in screen._st(ctx)["regions"] if not r.text)


def test_marks_go_stale_after_a_change(ctx, no_vision, hands):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    drawn = _textless(ctx)
    hands["after"] = [True]
    assert screen.screen_click({"target": "1", "button": "left", "count": 1}, ctx).ok
    again = screen.screen_click({"target": str(drawn), "button": "left", "count": 1}, ctx)
    assert not again.ok and "changed since the marks" in again.text


def test_a_stale_mark_with_text_follows_a_renumbering(ctx, no_vision, hands, monkeypatch):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    old = _mark_of(ctx, "Apply")
    hands["after"] = [True]
    assert screen.screen_click({"target": "1", "button": "left", "count": 1}, ctx).ok
    # a new line of text appears on top: every number moves
    shifted = [("Banner", (40, 5, 140, 30))] + OCR
    monkeypatch.setattr(screen, "_look", lambda c, h: (_shot(), list(shifted), [], None))
    hands["after"] = [False]
    result = screen.screen_click({"target": str(old), "button": "left", "count": 1}, ctx)
    new = _mark_of(ctx, "Apply")
    assert new != old and result.ok and f'mark {old} "Apply" is now {new}' in result.text
    assert len(hands["clicks"]) == 2


def test_a_stale_mark_with_two_matches_is_refused(ctx, no_vision, hands, monkeypatch):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    old = _mark_of(ctx, "Apply")
    hands["after"] = [True]
    assert screen.screen_click({"target": "1", "button": "left", "count": 1}, ctx).ok
    twice = OCR + [("Apply", (300, 300, 380, 330))]
    monkeypatch.setattr(screen, "_look", lambda c, h: (_shot(), list(twice), [], None))
    result = screen.screen_click({"target": str(old), "button": "left", "count": 1}, ctx)
    assert not result.ok and "changed since the marks" in result.text and len(hands["clicks"]) == 1


def test_keys_need_the_window_in_front(ctx, no_vision, monkeypatch):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    monkeypatch.setattr(screen, "_front", lambda hwnd: False)
    from agent import primitives
    pressed = []
    monkeypatch.setattr(primitives.pyautogui, "press", lambda k: pressed.append(k))
    result = screen.screen_key({"keys": "Enter"}, ctx)
    assert not result.ok and pressed == []
    assert not screen.screen_key({"keys": "win+r"}, ctx).ok


# ------------------------------------------------------------------ facts for the gate

def test_click_facts_from_the_last_look(ctx, no_vision, monkeypatch):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    from cuse.tools import app
    monkeypatch.setattr(app.DESKTOP, "exists", lambda h: True)
    monkeypatch.setattr(app.DESKTOP, "app_of", lambda h: "python")
    monkeypatch.setattr(app.DESKTOP, "title", lambda h: "Palette (bench fixture)")
    f = screen.target_facts({"target": "Emerald", "button": "left", "count": 1}, ctx)
    assert f["app"] == "python" and f["title"] == "Palette (bench fixture)" and f["pid"] == PID
    assert f["by_sight"] is True and f["role"] == "" and f["action"] == "click"
    assert f["label"] == "Emerald" and f["inside"] == "Emerald" and "Crimson" in f["near"]
    unknown = screen.target_facts({"target": "the Save icon", "button": "left", "count": 1}, ctx)
    assert unknown["label"] == "the Save icon" and unknown["inside"] == ""


def test_every_action_tool_is_an_act():
    from cuse.tools import registry
    tools = {t.name: t for t in registry.tools_for(["screen"])}
    assert set(tools) == {"screen_find", "screen_click", "screen_type", "screen_key", "screen_drag",
                          "screen_scroll", "screen_read", "screen_move", "screen_watch"}     # 24 Nov: games
    for name in ("screen_click", "screen_type", "screen_key", "screen_drag", "screen_scroll", "screen_move"):
        assert tools[name].effect == "act" and tools[name].facts is not None


# ------------------------------------------------------------------ config

def test_screen_send_config_narrows_only():
    cfg = Config()
    assert cfg.screen["send"] == "window"
    narrow(cfg, {"screen": {"send": "never"}})
    assert cfg.screen["send"] == "never"
    cfg2 = Config()
    cfg2.screen = {"send": "never"}
    narrow(cfg2, {"screen": {"send": "window"}})
    assert cfg2.screen["send"] == "never" and cfg2.ignored


def test_read_falls_back_to_text_when_vision_is_down(ctx, monkeypatch):
    def down(*a, **k):
        raise RuntimeError("no model of vision answered")
    monkeypatch.setattr(screen, "ask_vision", down)
    result = screen.screen_read({"question": "what colour are the dots?"}, ctx)   # a visual question: text_first sends others to the text
    assert result.ok and "did not answer" in result.text and "Emerald" in result.text and "Marks (" in result.text


def test_a_shape_named_by_its_label_is_the_shape(ctx, no_vision, monkeypatch):
    image = Image.new("RGB", (800, 600), "white")
    ImageDraw.Draw(image).ellipse([100, 400, 160, 460], fill="red")          # the dot
    labels = [("Start", (90, 480, 170, 510)), ("Finish", (600, 100, 690, 130))]
    monkeypatch.setattr(screen, "_look", lambda c, h: (_shot(image), list(labels), [], None))
    found = screen._find(ctx, HWND, "the dot labelled Start")
    assert found["found"].source == "edge" and abs(found["found"].centre[0] - 130) < 12
    assert screen._find(ctx, HWND, "Start")["found"].text == "Start"     # the words alone are the words


def test_change_summary_names_text_that_moved_appeared_or_went():
    before = [("Report", (100, 100, 180, 130)), ("Chosen: none", (40, 500, 220, 530))]
    after = [("Report", (600, 300, 680, 330)), ("Chosen: Emerald", (40, 500, 260, 530))]
    line = screen.change_summary((90, 90, 700, 540), before, after)
    assert '"Report" moved from 140,115 to 640,315' in line
    assert 'new "Chosen: Emerald"' in line and '"Chosen: none" is gone' in line
    assert screen.change_summary(None, before, after) == ""


def test_click_report_says_what_changed(ctx, no_vision, hands):
    hands["after"] = [True]
    result = screen.screen_click({"target": "Emerald", "button": "left", "count": 1}, ctx)
    assert "Changed area: 40,100" in result.text


def test_the_app_layer_refuses_real_input_while_the_person_has_the_pc(monkeypatch):
    from agent import primitives
    monkeypatch.setattr(primitives, "TURN", lambda: "the person has the PC")
    import pytest as _pt
    with _pt.raises(primitives.NotYourTurn):
        primitives.check_turn()
    monkeypatch.setattr(primitives, "TURN", lambda: "")
    primitives.check_turn()


# ------------------------------------------------------------------ exact points (point-click.md)

def test_parse_a_point():
    assert screen.parse_target("@120, 48") == ("point", (120, 48))
    assert screen.parse_target("120,48")[0] == "words"


def test_a_point_needs_a_look_and_lies_inside(ctx, no_vision, hands):
    first = screen.screen_click({"target": "@10,10", "button": "left", "count": 1}, ctx)
    assert not first.ok and "look first" in first.text and hands["clicks"] == []
    screen.screen_find({"window": 0, "target": ""}, ctx)
    out = screen.screen_click({"target": "@900,10", "button": "left", "count": 1}, ctx)
    assert not out.ok and "outside" in out.text and hands["clicks"] == []


def test_a_point_is_clicked_at_the_window_origin_plus_it(ctx, no_vision, hands):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    hands["after"] = [True]
    out = screen.screen_click({"target": "@333,222", "button": "left", "count": 1}, ctx)
    assert out.ok and hands["clicks"] == [(433, 322)] and "@333,222" in out.text


def test_a_point_under_another_window_sends_nothing(ctx, no_vision, hands):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    hands["under"] = {"hwnd": 9, "pid": 1, "title": "Owner's mail"}
    out = screen.screen_click({"target": "@333,222", "button": "left", "count": 1}, ctx)
    assert not out.ok and hands["clicks"] == []


@pytest.fixture
def stroke(monkeypatch):
    from agent import primitives
    got = []
    monkeypatch.setattr(primitives.pyautogui, "mouseDown", lambda x, y: got.append(("down", x, y)))
    monkeypatch.setattr(primitives.pyautogui, "mouseUp", lambda x, y: got.append(("up", x, y)))
    monkeypatch.setattr(primitives.pyautogui, "moveTo", lambda x, y: got.append(("move", x, y)))
    monkeypatch.setattr(sight, "to_screen", lambda shot, p, **k: (shot.rect[0] + p[0], shot.rect[1] + p[1]))
    monkeypatch.setattr(screen, "_turn", lambda c: None)
    return got


def test_a_drag_path_goes_through_every_point(ctx, no_vision, hands, stroke):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    out = screen.screen_drag({"points": ["@10,10", "@50,10", [50, 60]]}, ctx)
    assert out.ok, out.text
    assert stroke[0] == ("down", 110, 110) and stroke[-1] == ("up", 150, 160)
    assert ("move", 150, 110) in stroke and ("move", 150, 160) in stroke


def test_one_bad_point_sends_nothing(ctx, no_vision, hands, stroke):
    screen.screen_find({"window": 0, "target": ""}, ctx)
    assert not screen.screen_drag({"points": ["@10,10", "@5000,10"]}, ctx).ok
    assert not screen.screen_drag({"points": ["@10,10"]}, ctx).ok
    assert not screen.screen_drag({"points": ["@10,10", "Emerald"]}, ctx).ok
    assert stroke == []


def test_drag_path_facts_name_the_window(ctx, no_vision, monkeypatch):
    from cuse.tools import app
    monkeypatch.setattr(app.DESKTOP, "exists", lambda h: True)
    monkeypatch.setattr(app.DESKTOP, "app_of", lambda h: "python")
    monkeypatch.setattr(app.DESKTOP, "title", lambda h: "Palette (bench fixture)")
    screen.screen_find({"window": 0, "target": ""}, ctx)
    f = screen.drag_facts({"points": ["@40,45", "@60,45"]}, ctx)
    assert f["action"] == "drag" and "2 points" in f["label"] and "Crimson" in f["near"]


# ---- speed-screen.md part 2: the window settles on a signal, not a fixed pause -------------

def _shots(*colours):
    from types import SimpleNamespace as NS
    return [NS(image=Image.new("RGB", (40, 30), c), hwnd=7) for c in colours]


def test_a_settled_change_ends_the_wait_early(monkeypatch):
    before, *frames = _shots("white", "grey", "black", "black", "black")
    feed = iter(frames)
    monkeypatch.setattr(screen, "_capture", lambda ctx, hwnd, **kw: next(feed))
    from types import SimpleNamespace as NS
    ctx = NS(config=Config())
    monkeypatch.setattr(screen, "SETTLE", 5.0)
    t = time.monotonic()
    shot = screen._settled(ctx, before)
    assert shot.image.getpixel((0, 0)) == (0, 0, 0) and time.monotonic() - t < 1.0


def test_no_change_waits_the_whole_settle(monkeypatch):
    from types import SimpleNamespace as NS
    before, *_ = _shots("white")
    monkeypatch.setattr(screen, "_capture", lambda ctx, hwnd, **kw: _shots("white")[0])
    monkeypatch.setattr(screen, "SETTLE", 0.3)
    t = time.monotonic()
    screen._settled(NS(config=Config()), before)
    assert time.monotonic() - t >= 0.29


# ------------------------------------------------------------------ Jev finds targets (speed-screen.md part 11)

@pytest.fixture
def fake_jev(monkeypatch, no_vision):
    """Jev on, with answers the test sets: `list` (the region's text, p) and `box` (fractions, p)."""
    monkeypatch.setattr(screen, "_jev_on", lambda ctx_: screen.limits.get(ctx_.config, "sight.jev") == 1)
    said = {"list": (None, 0.0), "box": ({"top": .05, "bottom": .2, "left": .74, "right": .88}, 0.9), "asked": []}

    def ask(ctx_, state, questions, images=None):
        q = questions["q"]
        said["asked"].append((q["type"], bool(images)))
        if q["type"] == "box":
            box, p = said["box"]
            return {"q": {"box": box, "confidence": p}}
        text, p = said["list"]
        key = next((k for k, v in q["criteria"].items() if text and f'"{text}"' in v), "none")
        return {"q": {"choice": key, "probabilities": {key: p}}}
    monkeypatch.setattr(screen, "_jev_ask", ask)
    yield said
    import threading                    # a Box question left running must not land in the next test
    for t in threading.enumerate():
        if t.name.startswith("cuse-jev-box"):
            t.join(timeout=5)


def test_jev_picks_from_the_list_before_any_picture(ctx, fake_jev):
    fake_jev["list"] = ("Emerald", 0.93)
    r = screen.screen_find({"window": 0, "target": "the gem-green colour"}, ctx)
    assert r.ok and "Emerald" in r.text and "jev-list" in str(r.data)
    assert ("choice", False) in fake_jev["asked"]                 # the pick needs no picture


def test_jev_box_finds_what_no_list_names(ctx, fake_jev):
    r = screen.screen_find({"window": 0, "target": "the pointy shape"}, ctx)
    assert r.ok and "jev-box" in str(r.data)
    assert sorted(fake_jev["asked"]) == [("box", True), ("choice", False)]
    box = screen._find(ctx, HWND, "the pointy shape")["found"].box     # the triangle drawn at 600-700, 30-100
    assert 600 <= (box[0] + box[2]) / 2 <= 700 and 30 <= (box[1] + box[3]) / 2 <= 120


def test_a_shared_word_is_checked_by_jev_and_an_exact_word_is_not(ctx, fake_jev):
    fake_jev["list"] = ("Apply", 0.9)
    r = screen.screen_find({"window": 0, "target": "Emerald green"}, ctx)     # shares "Emerald" only
    assert r.ok and "jev-list" in str(r.data) and "Apply" in r.text
    fake_jev["asked"].clear()
    assert screen.screen_find({"window": 0, "target": "Emerald"}, ctx).ok
    assert fake_jev["asked"] == []


def test_unsure_jev_leaves_the_old_routes(ctx, fake_jev):
    fake_jev["list"], fake_jev["box"] = ("Apply", 0.3), ({"top": 0, "bottom": .1, "left": 0, "right": .1}, 0.2)
    r = screen.screen_find({"window": 0, "target": "Emerald green"}, ctx)
    assert r.ok and "Emerald" in r.text and "jev" not in str(r.data)        # the shared-word hit, as before


def test_no_picture_leaves_when_sending_is_never_or_off(ctx, fake_jev, monkeypatch):
    ctx.config.screen = {"send": "never"}
    screen.screen_find({"window": 0, "target": "the pointy shape"}, ctx)
    assert fake_jev["asked"] == [("choice", False)]
    fake_jev["asked"].clear()
    monkeypatch.setattr(ctx.config, "limits", {"sight.jev": 0}, raising=False)
    from cuse import limits
    monkeypatch.setattr(limits, "get", lambda cfg, key: 0 if key == "sight.jev" else limits.get_default(key))
    screen.screen_find({"window": 0, "target": "the pointy shape"}, ctx)
    assert fake_jev["asked"] == []
