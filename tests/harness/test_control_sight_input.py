"""Unified control, phase 5 part 2: the screen tools' clicks, keys, strokes and moves sent through control.
control is faked at its client and pyautogui is recorded; nothing here sends input."""
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

from agent import primitives  # noqa: E402
from agent.native import control_tree, own, sight  # noqa: E402
from cuse.config import Config  # noqa: E402
from cuse.tools import app, own_desktop, screen  # noqa: E402
from cuse.types import Context  # noqa: E402
from tests.harness.test_control_acting import OK, Client, error  # noqa: E402
from tests.harness.test_screen_tools import HWND, _shot  # noqa: E402

WINDOW = f"0x{HWND:X}"
REAL = {"mode": "takeover", "layer": "real-input", "verify": "off", "expect": {"window": WINDOW}}
RELEASE = ("release", {})
PAGE = {"role": "document", "name": "", "cls": "RichEditD2DPT", "value": "", "secret": False, "grid": False, "id": (1,),
        "framework": "win32", "in_dialog": False}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """desk(*answers, **desktop) -> (ctx, client, what cuse sent itself)."""
    mine = []
    gui = primitives.pyautogui
    for name in ("click", "press", "hotkey", "scroll", "hscroll", "mouseDown", "mouseUp", "moveTo"):
        monkeypatch.setattr(gui, name, lambda *a, _n=name, **k: mine.append((_n, *a)))
    monkeypatch.setattr(primitives, "type_text", lambda t: mine.append(("type", t)))
    monkeypatch.setattr(primitives, "put_whole", lambda t: False)
    monkeypatch.setattr(primitives, "send_scan_chord", lambda vks: mine.append(("scan", vks)))
    monkeypatch.setattr(primitives, "move_relative", lambda dx, dy, steps: mine.append(("move_relative", dx, dy, steps)))
    monkeypatch.setattr(primitives, "reach", lambda x, y, window=None: None)
    for name in ("check_unlocked", "check_turn", "wait_for_pause"):
        monkeypatch.setattr(primitives, name, lambda *a: None)
    monkeypatch.setattr(primitives, "stop_asked", lambda: False)
    monkeypatch.setattr(own, "is_own", lambda hwnd: False)
    monkeypatch.setattr(sight, "foreground", lambda: HWND)
    monkeypatch.setattr(sight, "to_screen", lambda shot, p, **k: (shot.rect[0] + p[0], shot.rect[1] + p[1]))
    monkeypatch.setattr(screen, "_covered", lambda shot, p: None)
    monkeypatch.setattr(screen, "_turn", lambda ctx: None)
    monkeypatch.setattr(screen, "_own", lambda: False)
    monkeypatch.setattr(own_desktop, "active", lambda: False)
    monkeypatch.setattr(screen, "_after", lambda ctx, shot, box=None: (shot, True, True))
    monkeypatch.setattr(screen, "_pick_window", lambda ctx, n: (HWND, None))
    monkeypatch.setattr(app, "_focused", lambda: dict(PAGE))
    monkeypatch.setattr(app, "FOCUS_MOVE_WAIT", 0)
    monkeypatch.setattr(app, "LOST_WAIT", 0)

    def make(*answers, **desktop):
        client = Client(*answers)
        monkeypatch.setattr(control_tree, "_client", client)
        monkeypatch.setattr(control_tree, "_down_until", 0.0)
        cfg = Config()
        cfg.desktop = desktop or {"reads": "control", "acts": "control"}
        ctx = Context(goal="", session=None, workdir=tmp_path, config=cfg)
        screen._st(ctx)["shot"] = _shot()
        return ctx, client, mine
    return make


def test_a_click_by_sight_goes_through_control(desk):
    ctx, client, mine = desk()
    out = screen.screen_click({"target": "@10,20", "button": "right", "count": 2}, ctx)
    assert out.ok and out.changed and mine == []
    assert client.calls == [("click", {"target": {"x": 110, "y": 120}, "button": "right", "count": 2, **REAL}), RELEASE]


@pytest.mark.parametrize("way,args", [("down", {"dy": -4}), ("up", {"dy": 4}), ("left", {"dx": -4}), ("right", {"dx": 4})])
def test_the_wheel_turns_the_way_asked(desk, way, args):
    ctx, client, mine = desk()
    assert screen.screen_scroll({"target": "@10,20", "direction": way, "amount": 4}, ctx).ok and mine == []
    assert client.calls == [("scroll", {"target": {"x": 110, "y": 120}, **args, **REAL}), RELEASE]


@pytest.mark.parametrize("way,name,step", [("down", "scroll", -120), ("up", "scroll", 120), ("left", "hscroll", -120), ("right", "hscroll", 120)])
def test_cuses_own_wheel_turns_one_notch_at_a_time(desk, monkeypatch, way, name, step):
    """An app may count one event as one step, however far it turned (issue 76)."""
    ctx, client, mine = desk(acts="python")
    pauses = []
    monkeypatch.setattr(primitives.pyautogui, name, lambda *a, _pause=True: mine.append((name, *a)) or pauses.append(_pause))
    assert screen.screen_scroll({"target": "@10,20", "direction": way, "amount": 3}, ctx).ok and client.calls == []
    assert mine == [(name, step, 110, 120)] * 3
    assert pauses == [False, False, True]           # one pause for them all, as for one event


def test_a_stroke_is_one_drag_through_every_point(desk):
    ctx, client, mine = desk()
    assert screen.screen_drag({"points": ["@10,10", "@50,10", "@50,60", "@5,5"]}, ctx).ok and mine == []
    assert client.calls == [("drag", {"from": {"x": 110, "y": 110}, "via": [{"x": 150, "y": 110}, {"x": 150, "y": 160}],
                                      "to": {"x": 105, "y": 105}, **REAL}), RELEASE]


def test_a_drag_between_two_places_has_no_points_between(desk, monkeypatch):
    ctx, client, mine = desk()
    regions = [sight.Region(n, box, "text", t) for n, box, t in ((1, (10, 10, 20, 20), "a"), (2, (30, 30, 40, 40), "b"))]
    monkeypatch.setattr(screen, "_resolve", lambda ctx, target, hwnd=None: (_shot(), regions[int(target) - 1], "mark", None))
    assert screen.screen_drag({"from": "1", "to": "2"}, ctx).ok and mine == []
    assert client.calls == [("drag", {"from": {"x": 115, "y": 115}, "to": {"x": 135, "y": 135}, **REAL}), RELEASE]


def test_text_goes_in_parts(desk):
    ctx, client, mine = desk()
    assert screen.screen_type({"text": "a" * 40}, ctx).ok and mine == []
    assert client.calls == [("type", {"text": "a" * 32, **REAL}), ("type", {"text": "a" * 8, **REAL}), RELEASE]


def sent(client) -> list:
    return [a.get("text") or a.get("keys") for name, a in client.calls if name != "release"]


@pytest.mark.parametrize("text", ["a\n\tb", "a\r\n\tb"])
def test_a_line_break_and_a_tab_are_pressed_as_keys(desk, text):
    """As characters Notepad lost every line break, and letters beside it (issue 102)."""
    ctx, client, mine = desk()
    assert screen.screen_type({"text": text}, ctx).ok and mine == []
    assert sent(client) == ["a", "enter", "tab", "b"]
    ctx, client, mine = desk(acts="python")
    assert screen.screen_type({"text": text}, ctx).ok and client.calls == []
    assert mine == [("type", "a"), ("press", "enter"), ("press", "tab"), ("type", "b")]


def test_the_text_between_the_keys_is_put_in_whole(desk, monkeypatch):
    ctx, client, mine = desk()
    monkeypatch.setattr(primitives, "put_whole", lambda t: mine.append(("whole", t)) or True)
    assert screen.screen_type({"text": "one two\nthree"}, ctx).ok
    assert mine == [("whole", "one two"), ("whole", "three")] and sent(client) == ["enter"]


@pytest.mark.parametrize("there,why", [({"id": (2,), "role": "edit", "secret": True}, "password"),
                                       ({"id": (2,), "role": "edit", "name": "PIN"}, "code field"),
                                       ({"id": (2,), "role": "terminal"}, "terminal"), (None, "could not be read")])
def test_nothing_is_typed_where_a_key_moved_the_keyboard_to_a_field_that_is_not_typed_in(desk, monkeypatch, there, why):
    ctx, client, mine = desk()
    monkeypatch.setattr(app, "_focused", lambda: dict(PAGE) if "tab" not in sent(client) else {**PAGE, **there} if there else {})
    r = screen.screen_type({"text": "name\tsecret"}, ctx)
    assert not r.ok and why in r.text and "2 of 3" in r.text
    assert sent(client) == ["name", "tab"] and mine == []


def test_typing_stops_when_enter_brought_another_window_in_front(desk, monkeypatch):
    ctx, client, mine = desk()
    monkeypatch.setattr(primitives, "bring_forward", lambda hwnd: mine.append("brought in front again"))
    monkeypatch.setattr(sight, "foreground", lambda: 999 if "enter" in sent(client) else HWND)
    r = screen.screen_type({"text": "a\nb"}, ctx)
    assert not r.ok and "window in front changed" in r.text and "2 of 3" in r.text
    assert sent(client) == ["a", "enter"] and mine == []


def test_a_last_enter_may_close_the_window(desk, monkeypatch):
    ctx, client, mine = desk()
    monkeypatch.setattr(sight, "foreground", lambda: 999 if "enter" in sent(client) else HWND)
    assert screen.screen_type({"text": "a\n"}, ctx).ok


def test_what_stopped_control_part_way_is_said_with_what_was_done(desk):
    ctx, client, mine = desk(OK, OK, error("interrupted", False))
    r = screen.screen_type({"text": "a\nb"}, ctx)
    assert not r.ok and "1 of 3" in r.text and mine == []


def test_keys_are_not_pressed_when_it_cannot_be_read_where_the_keyboard_is(desk, monkeypatch):
    ctx, client, mine = desk()
    monkeypatch.setattr(app, "_focused", lambda: {})
    assert not screen.screen_type({"text": "a\tb"}, ctx).ok and client.calls == [] and mine == []
    assert screen.screen_type({"text": "ab"}, ctx).ok


@pytest.mark.parametrize("text,held,missing", [("cuse live check", "cuse li check", "ve"), ("one\ntwo", "one\rto", "w"),
                                               ("one\ntwo", "one\rtwo", ""), ("cuse", "Cuse", "")])
def test_characters_that_did_not_arrive_are_named(desk, monkeypatch, text, held, missing):
    ctx, client, mine = desk()
    monkeypatch.setattr(app, "_focused", lambda: {**PAGE, "value": "before " + (held if client.calls else "")})
    r = screen.screen_type({"text": text}, ctx)
    assert r.ok is not bool(missing)
    assert ("NOT all of it arrived" in r.text and f'"{missing}"' in r.text) if missing else "NOT all" not in r.text


def test_a_page_that_takes_the_text_whole_gets_no_keys_from_control(desk, monkeypatch):
    ctx, client, mine = desk()
    monkeypatch.setattr(primitives, "put_whole", lambda t: mine.append(("whole", t)) or True)
    assert screen.screen_type({"text": "a" * 40}, ctx).ok
    assert client.calls == [] and mine == [("whole", "a" * 40)]


def test_nothing_is_put_whole_once_another_window_is_in_front(desk, monkeypatch):
    ctx, client, mine = desk()
    monkeypatch.setattr(primitives, "put_whole", lambda t: mine.append(("whole", t)) or True)
    monkeypatch.setattr(primitives, "wait_for_pause", lambda *a: monkeypatch.setattr(sight, "foreground", lambda: 999))
    assert not screen.screen_type({"text": "abc"}, ctx).ok
    assert client.calls == [] and mine == []


def test_keys_go_in_one_takeover(desk):
    ctx, client, mine = desk()
    assert screen.screen_key({"keys": "Down ctrl+s R"}, ctx).ok and mine == []
    assert client.calls == [("key", {"keys": k, **REAL}) for k in ("down", "ctrl+s", "R")] + [RELEASE]


def test_symbols_depend_on_the_keyboard_and_stay_cuses(desk):
    ctx, client, mine = desk()
    assert screen.screen_key({"keys": "a / b"}, ctx).ok
    assert client.calls == [("key", {"keys": "a", **REAL}), RELEASE]
    assert mine == [("press", "/"), ("press", "b")]


def test_scan_codes_are_held_a_moment(desk):
    ctx, client, mine = desk()
    assert screen.screen_key({"keys": "w shift+w", "scancode": True}, ctx).ok and mine == []
    assert client.calls == [("key", {"keys": k, "scancode": True, "hold_ms": 30, **REAL}) for k in ("w", "shift+w")] + [RELEASE]


def test_a_relative_move(desk):
    ctx, client, mine = desk()
    assert screen.screen_move({"dx": 100, "dy": -7, "steps": 3}, ctx).ok and mine == []
    how = {k: v for k, v in REAL.items() if k != "layer"}       # control refuses an argument its schema does not have
    assert client.calls == [("move_pointer", {"dx": 100, "dy": -7, "steps": 3, **how}), RELEASE]


ALL = [("screen_click", {"target": "@10,20"}), ("screen_scroll", {"target": "@10,20"}), ("screen_drag", {"points": ["@1,1", "@9,9"]}),
       ("screen_type", {"text": "abc"}), ("screen_key", {"keys": "Down"}), ("screen_key", {"keys": "w", "scancode": True}),
       ("screen_move", {"dx": 5, "dy": 5})]


@pytest.mark.parametrize("tool,args", ALL)
@pytest.mark.parametrize("code", ["not_running", "invalid_args", "layer_unavailable"])
def test_what_control_cannot_send_cuse_sends_after_the_takeover_ended(desk, tool, args, code):
    ctx, client, mine = desk(error(code))
    assert getattr(screen, tool)(args, ctx).ok and mine
    assert client.calls[1:] == [RELEASE]


@pytest.mark.parametrize("tool,args", ALL)
@pytest.mark.parametrize("code,delivered", [("interrupted", False), ("interrupted", True), ("killed", False), ("target_changed", False)])
def test_what_was_stopped_is_not_sent_another_way(desk, tool, args, code, delivered):
    ctx, client, mine = desk(error(code, delivered))
    out = getattr(screen, tool)(args, ctx)
    assert not out.ok and mine == [] and client.calls[1:] == [RELEASE]
    assert ("nothing was sent" in out.text) is not delivered
    assert bool(screen._st(ctx).get("stale")) is delivered      # marks from before cannot be trusted then


def test_a_click_that_may_have_arrived_is_looked_at_not_repeated(desk):
    ctx, client, mine = desk(error("connection_lost", None))
    assert screen.screen_click({"target": "@10,20"}, ctx).ok and mine == []


def test_keys_that_may_have_arrived_are_not_repeated(desk):
    ctx, client, mine = desk(error("connection_lost", None))
    out = screen.screen_key({"keys": "Down Down"}, ctx)
    assert not out.ok and mine == [] and len(client.calls) == 2 and "not known" in out.text


def test_the_keys_left_are_not_sent_when_another_window_comes_in_front(desk, monkeypatch):
    ctx, client, mine = desk()
    fronts = iter([HWND, HWND, 99])
    monkeypatch.setattr(sight, "foreground", lambda: next(fronts, 99))
    out = screen.screen_key({"keys": "Down Down Down"}, ctx)
    assert not out.ok and "no longer in front" in out.text and mine == []
    assert [c[0] for c in client.calls][-1] == "release" and len(client.calls) < 4


def test_cuses_own_window_and_the_emergency_stop_come_first(desk, monkeypatch):
    ctx, client, mine = desk()
    monkeypatch.setattr(primitives, "stop_asked", lambda: True)
    with pytest.raises(primitives.FailSafeException):
        screen.screen_click({"target": "@10,20"}, ctx)
    monkeypatch.setattr(primitives, "stop_asked", lambda: False)
    monkeypatch.setattr(own, "is_own", lambda hwnd: True)
    for tool, args in ALL:
        with pytest.raises(own.OwnWindow):
            getattr(screen, tool)(args, ctx)
    assert client.calls == [] and mine == []


@pytest.mark.parametrize("desktop", [{"reads": "control"}, {"acts": "control"}, {"reads": "control", "looks": "control"}])
@pytest.mark.parametrize("tool,args", ALL)
def test_off_unless_reads_and_acts_are_control(desk, desktop, tool, args):
    ctx, client, mine = desk(**desktop)
    assert getattr(screen, tool)(args, ctx).ok and mine and client.calls == []
