"""The numbered boxes on a picture, and the screenshot's retries."""
import pytest
from PIL import Image

from agent import marks, primitives


def el(index, rect, name="thing", kind="ButtonControl"):
    return marks.Element(index, name, kind, rect)


def test_annotate_draws_without_mutating_the_original():
    img = Image.new("RGB", (400, 300), "black")
    marked = marks.annotate(img, [el(1, (10, 40, 120, 90))])
    assert marked is not img
    assert img.getcolors() == [(400 * 300, (0, 0, 0))], "original untouched"
    assert len(marked.getcolors(maxcolors=100000)) > 1, "something was drawn"


def test_annotate_clamps_boxes_that_run_off_screen():
    """Maximized windows report rects a few pixels outside the display."""
    img = Image.new("RGB", (400, 300), "black")
    marks.annotate(img, [el(1, (-11, -11, 411, 311))])      # must not raise


def test_screenshot_retries_a_transient_grab_failure(monkeypatch):
    """Windows refuses the grab mid desktop-switch; it works a moment later."""
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise OSError("screen grab failed")
        return Image.new("RGB", (10, 10))

    monkeypatch.setattr(primitives.ImageGrab, "grab", flaky)
    monkeypatch.setattr(primitives.time, "sleep", lambda s: None)
    assert primitives.screenshot().size == (10, 10)
    assert calls["n"] == 3


def test_screenshot_gives_up_after_the_last_attempt(monkeypatch):
    def always_fails():
        raise OSError("screen grab failed")

    monkeypatch.setattr(primitives.ImageGrab, "grab", always_fails)
    monkeypatch.setattr(primitives.time, "sleep", lambda s: None)
    with pytest.raises(OSError):
        primitives.screenshot(attempts=2)
