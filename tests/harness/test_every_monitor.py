"""Unified control, phase 5 part 4: windows on every monitor, a window that moves before the click, the display kept on.
The monitors are made up; nothing here looks at a real window or sends input."""
import sys

import pytest
from PIL import Image

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

from agent import primitives  # noqa: E402
from agent.native import control_tree, sight  # noqa: E402
from cuse import awake  # noqa: E402
from cuse.tools import screen  # noqa: E402
from tests.harness.test_control_sight_input import REAL, RELEASE, WINDOW, desk  # noqa: E402,F401
from tests.harness.test_screen_tools import HWND  # noqa: E402

# A primary of 1920 x 1080, one of 2880 x 1620 to its left and one of 2560 x 1440 above.
DESKTOP = (-2880, -1440, 2560, 1620)


@pytest.fixture
def monitors(monkeypatch):
    monkeypatch.setattr(primitives, "SCREEN_W", 1920)
    monkeypatch.setattr(primitives, "SCREEN_H", 1080)
    monkeypatch.setattr(primitives, "_virtual_screen", lambda: DESKTOP)
    monkeypatch.setattr(primitives, "_shown", lambda h: True)

    def window(*rect):
        monkeypatch.setattr(primitives, "_frame_rect", lambda h: rect)
    return window


@pytest.mark.parametrize("rect", [(-2000, 100, -1400, 550), (200, -1000, 700, -625), (-300, 100, 300, 500), (100, 100, 500, 400)])
def test_a_window_on_any_monitor_is_whole(monitors, rect):
    monitors(*rect)
    assert primitives.window_rect(5) == rect


def test_it_is_cut_where_no_monitor_is(monitors):
    monitors(-3000, 100, -2000, 1700)
    assert primitives.window_rect(5) == (-2880, 100, -2000, 1620)
    monitors(2600, 100, 3200, 700)
    assert primitives.window_rect(5) is None


def test_a_window_that_does_not_draw_itself_is_cropped_from_its_own_monitor(monitors, monkeypatch):
    grabbed = []

    def grab(bbox=None, all_screens=False):
        grabbed.append((bbox, all_screens))
        return Image.new("RGB", (bbox[2] - bbox[0], bbox[3] - bbox[1]), "red")
    monkeypatch.setattr(primitives.ImageGrab, "grab", grab)
    monkeypatch.setattr(primitives, "window_pixels", lambda h, **kw: None)
    monkeypatch.setattr(sight, "password_boxes", lambda h: [])
    monitors(-2000, 100, -1400, 550)
    shot = sight.capture(5)
    assert shot.covered and shot.rect == (-2000, 100, -1400, 550) and shot.image.getcolors() == [(600 * 450, (255, 0, 0))]
    image = primitives.window_image(5, Image.new("RGB", (1920, 1080)))
    assert image.size == (600, 450) and image.getcolors() == [(600 * 450, (255, 0, 0))]
    assert grabbed == [((-2000, 100, -1400, 550), True)] * 2


# ------------------------------------------------------------------ a window that moves before the click

@pytest.mark.parametrize("tool,args", [("screen_click", {"target": "@10,20"}), ("screen_scroll", {"target": "@10,20"}),
                                       ("screen_drag", {"points": ["@1,1", "@9,9"]})])
def test_control_is_told_where_the_window_was_before_the_wait(desk, monkeypatch, tool, args):  # noqa: F811
    ctx, client, mine = desk()
    at = [(100, 100, 500, 400)]
    monkeypatch.setattr(primitives, "_frame_rect", lambda h: at[-1])
    monkeypatch.setattr(sight, "dpi", lambda h: 144)
    monkeypatch.setattr(primitives, "wait_for_pause", lambda *a: at.append((300, 200, 700, 500)))      # the person drags it away
    assert getattr(screen, tool)(args, ctx).ok and mine == []
    assert client.calls[0][1]["expect"] == {"window": WINDOW, "frame": [100, 100, 500, 400], "dpi": 144}
    assert client.calls[1:] == [RELEASE]


def test_keys_have_no_place(desk, monkeypatch):  # noqa: F811
    ctx, client, mine = desk()
    monkeypatch.setattr(primitives, "_frame_rect", lambda h: (100, 100, 500, 400))
    assert screen.screen_key({"keys": "Down"}, ctx).ok
    assert client.calls == [("key", {"keys": "down", **REAL}), RELEASE]


# ------------------------------------------------------------------ the display

@pytest.fixture
def power(monkeypatch):
    asked = []
    monkeypatch.setattr(awake, "_make", lambda: 1234)
    monkeypatch.setattr(awake, "_clear", lambda h: asked.append("cleared"))
    monkeypatch.setattr(awake, "_display_on", lambda h: asked.append(h) or True)
    return asked


def test_the_display_stays_on_from_the_first_use_of_control_to_the_end_of_the_run(power, monkeypatch):
    monkeypatch.setattr(control_tree, "_client", object())
    with awake.hold():
        assert power == []                  # a run that only writes code lets it go off
        control_tree.client()
        control_tree.client()
        assert power == [1234]
    assert power == [1234, "cleared"]
    with awake.hold():
        assert power == [1234, "cleared"]   # the next run asks anew
        control_tree.client()
    assert power == [1234, "cleared", 1234, "cleared"]


def test_outside_a_run_or_with_keep_awake_off_nothing_is_asked(power, monkeypatch):
    monkeypatch.setattr(control_tree, "_client", object())
    control_tree.client()
    with awake.hold(False):
        control_tree.client()
    assert power == []


def test_the_real_display_request_is_taken_and_given_back():
    with awake.hold():
        if not awake.holding():
            pytest.skip("no power request here")
        assert awake.keep_display()
    assert not awake.holding() and not awake.keep_display()
