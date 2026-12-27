"""Unified control, phase 5: the screen tools look at a window through control (agent/native/control_sight.py).
control is faked at its client; nothing here looks at a real window or sends input."""
import mmap
import sys
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

from agent import primitives  # noqa: E402
from agent.native import control_sight, control_tree, sight  # noqa: E402
from cuse.config import Config  # noqa: E402
from cuse.control_client import ControlError  # noqa: E402
from cuse.tools import screen  # noqa: E402
from cuse.types import Context  # noqa: E402

HWND, RECT = 0x1A2B, (100, 50, 500, 350)


def picture():
    image = Image.new("RGB", (400, 300), (250, 240, 230))
    ImageDraw.Draw(image).rectangle([40, 30, 119, 69], fill=(200, 30, 10))
    return image


class Client:
    """control's client: `look` paints its picture into the memory it is given."""

    def __init__(self, **more):
        self.calls, self.image, self.fails = [], picture(), None
        self.data = {"window": {}, "box": list(RECT), "dpi": 144, "drawn_by": "window", "passwords": [], **more}
        self.tree = {"window": {}, "uia": "ok", "elements": [
            {"id": "42.1", "depth": 0, "role": "Window", "name": "Paint", "box": list(RECT), "pid": 7},
            {"id": "42.2", "depth": 1, "role": "Button", "name": "Save", "box": [150, 90, 210, 120]},
            {"id": "42.3", "depth": 1, "role": "Button", "name": "Hidden", "box": [150, 90, 210, 120], "offscreen": True}]}

    def call(self, action, **args):
        self.calls.append((action, args))
        if self.fails:
            raise self.fails
        if action == "read_tree":
            return {"data": self.tree}
        if action == "watch":           # a control from before contract 0.65.0; the newer one is in test_control_watching.py
            raise ControlError("invalid_args", "unknown action 'watch'", False)
        assert action == "look"
        raw = self.image.convert("RGBA").tobytes("raw", "BGRA")
        with mmap.mmap(-1, len(raw), tagname=args["pixels_to"]) as m:
            m[:] = raw
        data = dict(self.data)
        if args.get("text") is not False:
            data["items"] = [{"text": "Apply", "box": [120, 70, 180, 90]}]
        if args.get("shapes") is not False:
            data["shapes"] = [[140, 80, 220, 120]]
        return {"data": data}


@pytest.fixture
def control(monkeypatch):
    client = Client()
    monkeypatch.setattr(control_tree, "_client", client)
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    monkeypatch.setattr(primitives, "_shown", lambda h: True)
    monkeypatch.setattr(primitives, "window_rect", lambda h: RECT)
    return client


@pytest.fixture
def no_python(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("cuse's own code looked")
    for name in ("capture", "password_boxes", "ocr_regions", "edge_regions"):
        monkeypatch.setattr(sight, name, forbidden)
    monkeypatch.setattr(primitives, "window_pixels", forbidden)


def context(tmp_path, **desktop):
    cfg = Config()
    cfg.desktop = desktop
    return Context(goal="", session=None, workdir=tmp_path, config=cfg)


BOTH = {"reads": "control", "looks": "control"}


def test_a_look_gives_the_picture_its_words_and_shapes(control):
    shot = control_sight.capture(HWND)
    assert shot.image.tobytes() == picture().tobytes()
    assert (shot.hwnd, shot.rect, shot.dpi, shot.checked, shot.covered) == (HWND, RECT, 144, True, False)
    assert shot.words == [("Apply", (20, 20, 80, 40))] and shot.shapes == [(40, 30, 120, 70)]     # relative to the window
    action, args = control.calls[0]
    assert action == "look" and args["window"] == "handle:0x1A2B" and args["region"] == list(RECT)


def test_only_the_picture_when_no_words_are_asked(control):
    shot = control_sight.capture(HWND, words=False)
    assert (shot.words, shot.shapes) == (None, None)
    assert control.calls[0][1]["text"] is False and control.calls[0][1]["shapes"] is False


def test_password_fields_are_black_even_if_control_left_them(control):
    control.data["passwords"] = [[140, 80, 220, 120]]
    shot = control_sight.capture(HWND)
    assert shot.checked and shot.blacked == [(40, 30, 120, 70)]
    assert shot.image.crop((40, 30, 120, 70)).getcolors() == [(80 * 40, (0, 0, 0))]


def test_an_unanswered_password_search_is_unchecked(control):
    del control.data["passwords"]
    assert control_sight.capture(HWND).checked is False


def test_uncensored_is_said_to_control_and_censored_goes_without_a_word(control, no_python, tmp_path):
    """An older control does not know `censor`, and must go on being used for censored looks."""
    ctx = context(tmp_path, **BOTH)
    assert screen._capture(ctx, HWND).censored and "censor" not in control.calls[-1][1]
    del control.data["passwords"]
    ctx.config.screen = {"send": "window", "passwords": "uncensored"}
    shot = screen._capture(ctx, HWND)
    assert control.calls[-1][1]["censor"] is False
    assert shot.checked and not shot.censored and shot.blacked == [] and shot.image.tobytes() == picture().tobytes()


@pytest.mark.parametrize("censor", [True, False])
def test_the_waits_through_control_say_it_too(monkeypatch, censor):
    asked = []
    monkeypatch.setattr(control_tree, "_ask", lambda action, line=None, **a: asked.append(a) or (None, "x"))
    monkeypatch.setattr(control_tree, "client", lambda: SimpleNamespace(another=lambda: SimpleNamespace(close=lambda: None)))
    monkeypatch.setattr(control_sight, "_rect", lambda h: RECT)
    control_sight.settled(SimpleNamespace(hwnd=HWND, image=picture()), 1, 0.1, censor)
    control_sight.watch(HWND, RECT, "changed", 1, 0.1, censor=censor)
    assert [a.get("censor", True) for a in asked] == [censor, censor]


@pytest.mark.parametrize("fails", [ControlError("not_running", "no", False), ControlError("invalid_args", "an older control", False),
                                   ControlError("layer_unavailable", "no picture"), ControlError("timeout", "no answer")])
def test_a_control_that_cannot_look_leaves_it_to_cuse(control, fails):
    control.fails = fails
    assert control_sight.capture(HWND) is None


def test_a_window_that_moved_meanwhile_is_left_to_cuse(control):
    control.data["box"] = [110, 50, 500, 350]
    assert control_sight.capture(HWND) is None


def test_a_window_that_is_gone_is_not_asked_for(control, monkeypatch):
    monkeypatch.setattr(primitives, "window_rect", lambda h: None)
    assert control_sight.capture(HWND) is None and control.calls == []


def test_the_screen_tools_look_through_control(control, no_python, tmp_path, monkeypatch):
    monkeypatch.setattr(screen._app(), "_guard", lambda ctx, hwnd: None)
    monkeypatch.setattr(screen, "_pick_window", lambda ctx, n: (HWND, None))
    found = screen._find(context(tmp_path, **BOTH), HWND, "Save")
    assert found["found"].text == "Save" and found["found"].box == (50, 40, 110, 70)
    assert [a for a, _ in control.calls] == ["look", "read_tree"]
    assert "Hidden" not in [r.text for r in found["regions"]] and "Apply" in [r.text for r in found["regions"]]


@pytest.mark.parametrize("desktop", [{}, {"looks": "control"}, {"reads": "control"}])
def test_off_unless_both_are_control(control, tmp_path, monkeypatch, desktop):
    mine = sight.Shot(HWND, 7, "", RECT, 96, picture())
    monkeypatch.setattr(sight, "capture", lambda h, **kw: mine)
    assert screen._capture(context(tmp_path, **desktop), HWND) is mine and control.calls == []


def test_cuse_looks_itself_when_control_cannot(control, tmp_path, monkeypatch):
    control.fails = ControlError("not_running", "no", False)
    mine = sight.Shot(HWND, 7, "", RECT, 96, picture())
    monkeypatch.setattr(sight, "capture", lambda h, **kw: mine)
    assert screen._capture(context(tmp_path, **BOTH), HWND) is mine


def test_after_an_action_only_the_last_look_reads_the_words_without_watch(control, no_python, tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "SETTLE", 5.0)
    ctx = context(tmp_path, **BOTH)
    before = control_sight.capture(HWND)
    screen._st(ctx)["ocr"] = before.words
    control.calls.clear()
    ImageDraw.Draw(control.image).rectangle([200, 200, 300, 260], fill="black")
    after, _, whole = screen._after(ctx, before)
    assert whole and after.words == [("Apply", (20, 20, 80, 40))]
    asked = [args.get("text") is not False for action, args in control.calls if action == "look"]
    assert asked[-1] and not any(asked[:-1])
    assert screen._st(ctx)["shot"] is after and "Changed area" in screen._st(ctx)["change"]


def test_the_setting_is_known():
    from cuse import schema
    assert schema.TABLES["desktop"]["looks"][:2] == (str, ("python", "control"))
