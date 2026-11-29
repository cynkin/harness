"""app_read mode "look" (docs/designs/next-batch.md, section 6): a fake window with a fake element
list and a fake capture. No real window, no OCR engine, no input.

Live check (CUSE_DESKTOP_TESTS=1): Notepad opened by the test, looked at, closed by handle.
"""
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the app tools are Windows only")

from PIL import Image  # noqa: E402

from agent.native import sight  # noqa: E402
from cuse.config import Config  # noqa: E402
from cuse.tools import app, app_elevated, screen  # noqa: E402
from cuse.tools import app_render as render  # noqa: E402
from cuse.tools.registry import get  # noqa: E402
from cuse.types import Context  # noqa: E402

HWND = 10
ORIGIN = (100, 100)             # the window's screen position
SIZE = (400, 300)


class El:
    """A UI Automation element as far as look needs one: a runtime id and a bounding rectangle."""

    def __init__(self, rid, box):
        self.rid, self.box = rid, box
        self.ControlTypeName = "ButtonControl"

    def GetRuntimeId(self):
        return [1, self.rid]

    @property
    def BoundingRectangle(self):
        return SimpleNamespace(left=self.box[0], top=self.box[1], right=self.box[2], bottom=self.box[3])


# (label, kind, screen box or None, extra). Screen boxes: window origin is (100, 100).
ROWS = [
    ("Save", "click", (110, 110, 170, 140), {}),                    # mark
    ("Name", "fill", (120, 160, 300, 190), {"value": ""}),         # mark
    ("Hidden", "click", None, {}),                                  # no box: no mark
    ("Far", "click", (110, 110, 170, 140), {"where": "off screen"}),  # off screen: no mark
    ("Behind", "click", (200, 200, 260, 230), {"covered_by": "Dialog"}),   # covered: no mark
    ("Cell", "click", (130, 230, 190, 260), {}),                    # a row OCR saw: dict box
]


class FakeWindow:
    def __init__(self):
        self.elements = {}
        self.quiet_read = True
        self.full = False

    def observe(self):
        self.elements, controls = {}, []
        for n, (label, kind, box, extra) in enumerate(ROWS, 1):
            c = {"id": str(n), "kind": kind, "role": "button" if kind == "click" else "textbox",
                 "label": label, "where": "in view", **extra}
            if label == "Cell":
                self.elements[c["id"]] = {"box": box, "label": label}
            elif box is not None:
                self.elements[c["id"]] = El(n, box)
            else:
                self.elements[c["id"]] = object()           # no BoundingRectangle at all
            controls.append(c)
        return {"url": "", "title": "Doc", "text": "Hello", "controls": controls, "dialogs": [],
                "popups": [], "kept_local": [], "scrollables": [], "omitted": 0, "fingerprint": "f"}


class Desk:
    def __init__(self):
        self.win = FakeWindow()

    def exists(self, h):
        return h == HWND

    def uac(self):
        return False

    def locked(self):
        return False

    def elevated(self, pid):
        return False

    def pid(self, h):
        return 5

    def title(self, h):
        return "Doc"

    def app_of(self, h):
        return "editor"

    def rect(self, h):
        return (100, 100, 500, 400)

    def window(self, h):
        return self.win


def _shot(checked=True):
    return sight.Shot(hwnd=HWND, pid=5, title="Doc", rect=(ORIGIN[0], ORIGIN[1], 500, 400), dpi=96,
                      image=Image.new("RGB", SIZE, "white"), checked=checked)


OCR = [("Save", (12, 12, 50, 28)), ("Type here", (30, 70, 150, 90)), ("Loose words", (300, 250, 380, 270))]


@pytest.fixture
def setup(monkeypatch, tmp_path):
    desk = Desk()
    monkeypatch.setattr(app, "DESKTOP", desk)
    monkeypatch.setattr(app_elevated, "routes", lambda ctx, h: False)
    monkeypatch.setattr(app, "_drawn", lambda h, s: False)
    monkeypatch.setattr(app, "_read_field", lambda el: "")
    monkeypatch.setattr(screen, "_capture", lambda ctx, h: _shot(state["checked"]))
    monkeypatch.setattr(sight, "ocr_regions", lambda image: list(OCR))
    state = {"checked": True}

    def make(sees):
        c = Context(goal="", session=None, workdir=tmp_path, config=Config(), cancel=threading.Event())
        c.state["driver_sees"] = sees
        app._claim(c, HWND)
        app._touch(c, HWND)
        return c
    return SimpleNamespace(make=make, state=state, desk=desk)


def look(ctx, **kw):
    return get("app_read").run({"window": 0, "mode": "look", **kw}, ctx)


def test_look_is_an_app_read_mode_and_described():
    t = get("app_read")
    assert "look" in t.parameters["properties"]["mode"]["enum"]
    assert "look" in t.description and "thin" in t.description


def test_one_call_gives_controls_and_a_picture_with_the_same_numbers(setup):
    ctx = setup.make(sees=True)
    r = look(ctx)
    assert r.ok
    assert '[1] button "Save"' in r.text and '[2] fill "Name"' in r.text
    ids = {c["label"]: c["sid"] for c in ctx.state["app_seen"]["controls"].values()}
    assert r.data["marks"] == [ids["Save"], ids["Name"], ids["Cell"]]       # the numbers app_click takes
    for label in ("Save", "Name", "Cell"):
        assert f"[{ids[label]}]" in r.text
    path = Path(r.data["image_path"])
    assert path.exists() and r.data["surface"] == f"window {HWND}"
    image = Image.open(path)
    assert image.size == SIZE
    assert image != Image.new("RGB", SIZE, "white")                          # marks were drawn
    assert image.getpixel((10 + 5, 10 + 5)) != (255, 255, 255)               # Save's box (10,10)-(70,40)
    assert "attached" in r.text and "app_click(id)" in r.text


def test_elements_without_a_box_on_screen_get_no_mark(setup):
    ctx = setup.make(sees=True)
    r = look(ctx)
    ids = {c["label"]: c["sid"] for c in ctx.state["app_seen"]["controls"].values()}
    for label in ("Hidden", "Far", "Behind"):
        assert ids[label] not in r.data["marks"], label
        assert f"[{ids[label]}]" in r.text                                  # still listed
    assert "No mark (" in r.text


def test_a_driver_that_sees_gets_the_image_and_a_text_only_driver_does_not(setup):
    blind = look(setup.make(sees=False))
    assert "image_path" not in blind.data and "surface" not in blind.data
    assert "no picture goes to this driver" in blind.text
    seeing = look(setup.make(sees=True))
    assert "image_path" in seeing.data


def test_text_only_driver_gets_the_marks_ocr_text(setup):
    ctx = setup.make(sees=False)
    r = look(ctx)
    ids = {c["label"]: c["sid"] for c in ctx.state["app_seen"]["controls"].values()}
    assert "MARK TEXT" in r.text
    assert f'[{ids["Name"]}] \'Type here\'' in r.text.replace('"', "'")      # inside Name's box
    assert f"[{ids['Save']}] " not in r.text.split("MARK TEXT")[1]           # same as its label: not repeated
    assert "SEEN OUTSIDE ANY MARK (OCR): Loose words" in r.text


def test_nothing_leaves_when_the_password_check_could_not_run(setup):
    setup.state["checked"] = False
    for sees in (True, False):
        r = look(setup.make(sees))
        assert "image_path" not in r.data
        assert "MARK TEXT" not in r.text and "password fields could not be ruled out" in r.text


def test_send_never_keeps_the_image_back_for_a_driver_that_sees(setup):
    ctx = setup.make(sees=True)
    ctx.config.screen = {"send": "never"}
    r = look(ctx)
    assert "image_path" not in r.data and "MARK TEXT" in r.text


def test_no_capture_still_gives_the_controls(setup, monkeypatch):
    monkeypatch.setattr(screen, "_capture", lambda ctx, h: None)
    r = look(setup.make(sees=True))
    assert r.ok and "no picture" in r.text and '"Save"' in r.text and "image_path" not in r.data


def test_look_does_not_change_the_other_modes(setup):
    ctx = setup.make(sees=True)
    r = get("app_read").run({"window": 0, "mode": "controls"}, ctx)
    assert "look:" not in r.text and "image_path" not in r.data
    bad = get("app_read").run({"window": 0, "mode": "peek"}, ctx)
    assert not bad.ok and "look" in bad.text


def test_mark_box_clips_and_drops():
    assert render.mark_box((110, 110, 170, 140), (100, 100), (400, 300)) == (10, 10, 70, 40)
    assert render.mark_box((50, 50, 120, 120), (100, 100), (400, 300)) == (0, 0, 20, 20)     # clipped
    assert render.mark_box(None, (0, 0), (10, 10)) is None
    assert render.mark_box((0, 0, 2, 2), (0, 0), (400, 300)) is None                         # a speck
    assert render.mark_box((0, 0, 400, 300), (0, 0), (400, 300)) is None                     # a container
    assert render.mark_box((900, 900, 950, 950), (0, 0), (400, 300)) is None                 # off the picture


@pytest.mark.skipif(not os.environ.get("CUSE_DESKTOP_TESTS"), reason="live: set CUSE_DESKTOP_TESTS=1")
def test_live_look_at_notepad():
    import time
    c = Context(goal="", session=None, workdir=Path("."), config=Config(), cancel=threading.Event())
    c.state["driver_sees"] = True
    r = get("app_open").run({"target": "notepad.exe"}, c)
    try:
        assert r.ok, r.text
        time.sleep(1)
        out = get("app_read").run({"window": 0, "mode": "look"}, c)
        assert out.ok and out.data.get("marks")
        assert Path(out.data["image_path"]).exists()
    finally:
        for h in list(c.state.get("app_windows") or ()):
            app.DESKTOP.post_close(h)
