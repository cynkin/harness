"""Issue 74: with an administrator window in front Windows drops cuse's real input. Every tool that
is refused for it names that window and says only the person can minimise it. No real input here."""
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows' own rule (UIPI)")

from agent import primitives  # noqa: E402
from cuse.tools import screen  # noqa: E402

from .test_app_tools import call, desk  # noqa: E402,F401  (fixtures)
from .test_app_tools import ctx as app_ctx  # noqa: E402,F401
from .test_app_type import _no_uia, keys  # noqa: E402,F401
from .test_screen_tools import ctx as screen_ctx  # noqa: E402,F401
from .test_screen_tools import hands, no_vision  # noqa: E402,F401

ADMIN = "Administrator: Terminal"


def names_it(text):
    return ADMIN in text and "administrator window" in text and "only the person can minimise it" in text


@pytest.fixture
def admin(monkeypatch):
    """An administrator window in front; `admin[0] = None` for a normal one."""
    now = [ADMIN]
    monkeypatch.setattr(primitives, "elevated_in_front", lambda: now[0])
    return now


@pytest.fixture
def stuck(monkeypatch):
    """A pointer that does not move, as Windows leaves it then."""
    from agent import panel
    monkeypatch.setattr(primitives, "screen_locked", lambda: False)
    monkeypatch.setattr(panel, "avoid", lambda x, y: None)
    monkeypatch.setattr(primitives.own, "is_own", lambda h: False)
    monkeypatch.setattr(primitives.pyautogui, "moveTo", lambda *a, **k: None)


def test_the_note_is_empty_with_a_normal_window_and_when_it_cannot_be_told(admin, monkeypatch):
    assert names_it(primitives.admin_in_front_note())
    admin[0] = None
    assert primitives.admin_in_front_note() == ""

    def broken():
        raise OSError("no window")
    monkeypatch.setattr(primitives, "elevated_in_front", broken)
    assert primitives.admin_in_front_note() == ""


def test_the_title_is_kept_short_and_on_one_line(admin):
    admin[0] = 'a"\nb' + "x" * 300
    note = primitives.admin_in_front_note()
    assert "\n" not in note and len(note) < 260 and note.count('"') == 2


def test_a_pointer_that_stops_short_names_the_window(admin, stuck):
    assert names_it(primitives.reach(-5000, -5000)["why"])
    admin[0] = None
    why = primitives.reach(-5000, -5000)["why"]
    assert "the pointer stopped at" in why and "administrator" not in why


def test_screen_click_says_it(screen_ctx, no_vision, hands, admin, monkeypatch):  # noqa: F811
    monkeypatch.setattr(primitives, "reach", lambda x, y, window=None: {"why": primitives.admin_in_front_note()})
    r = screen.screen_click({"target": "Emerald"}, screen_ctx)
    assert not r.ok and names_it(r.text) and hands["clicks"] == []


@pytest.mark.parametrize("tool,args", [("screen_type", {"text": "hi"}), ("screen_key", {"keys": "Enter"}),
                                       ("screen_key", {"keys": "Enter", "scancode": True}),
                                       ("screen_move", {"dx": 1, "dy": 1})])
def test_screen_keys_say_it(screen_ctx, no_vision, admin, monkeypatch, tool, args):  # noqa: F811
    screen.screen_find({"window": 0, "target": ""}, screen_ctx)
    monkeypatch.setattr(screen, "_front", lambda hwnd: False)
    monkeypatch.setattr(screen, "_real_input_turn", lambda ctx: None)
    r = getattr(screen, tool)(args, screen_ctx)
    assert not r.ok and names_it(r.text)
    admin[0] = None
    r = getattr(screen, tool)(args, screen_ctx)
    assert not r.ok and "in front" in r.text and "administrator" not in r.text


def test_a_point_covered_by_it_says_it(screen_ctx, no_vision, hands, admin, monkeypatch):  # noqa: F811
    hands["under"] = {"hwnd": 9, "pid": 9, "title": ADMIN}
    monkeypatch.setattr(screen, "_front", lambda hwnd: False)
    r = screen.screen_click({"target": "Emerald"}, screen_ctx)
    assert not r.ok and names_it(r.text) and hands["clicks"] == []


def test_app_type_says_it(app_ctx, keys, admin):  # noqa: F811
    keys["front"][:] = [99]
    r = call(app_ctx, "app_type", text="hi")
    assert not r.ok and "Nothing was typed" in r.text and names_it(r.text)


def test_app_click_at_gives_the_real_reason_not_covered(app_ctx, desk, admin, monkeypatch):  # noqa: F811
    from . import test_app_tools as t
    monkeypatch.setattr(t.FakeWindow, "_real_click_at",
                        lambda self, x, y: (False, {"why": primitives.admin_in_front_note()}))
    r = call(app_ctx, "app_click_at", x=10, y=20)
    assert not r.ok and names_it(r.text) and "covered by" not in r.text


def test_an_app_control_refused_for_it_keeps_the_whole_note(admin):
    from cuse.tools import app
    admin[0] = "T" * 300
    why = f"UI Automation refused it: nothing was sent: {primitives.admin_in_front_note()}"
    r = app._refused({"sid": 3}, {"why": why}, None)
    assert "only the person can minimise it" in r.text and r.data["refusal"] == "blocked_by_window"
    r = app._refused({"sid": 3}, {"why": "covered", "by": "Terminal"}, None)
    assert "only the person can minimise it" in r.text and "close that first" not in r.text


def test_borrowed_input_says_it(admin, monkeypatch):
    from agent.native import window as native
    from cuse.tools.own_desktop import NoRealInput
    w = native.Window.__new__(native.Window)
    w.bring_to_front = True
    monkeypatch.setattr(w, "_front", lambda: None, raising=False)
    monkeypatch.setattr(w, "_mine", lambda hwnd: False, raising=False)
    with pytest.raises(NoRealInput, match="nothing was sent.*only the person can minimise it"):
        w._front_for_real_input()
