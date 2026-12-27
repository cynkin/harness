"""OCR engines behind agent/native/ocr.py `_read` (docs/designs/linux.md, 5d).

The adapters' shape is tested everywhere with recorded engine output; each real engine, when it is
installed, reads text drawn on a light and a dark background and must find the words where they
were drawn.
"""
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from agent.native import ocr

REAL_READ = ocr._read           # conftest turns OCR off for every other test


# ---------------------------------------------------------------- the adapters' shape

def test_rapid_lines_with_word_boxes():
    boxes = [[[10, 10], [110, 10], [110, 30], [10, 30]]]
    words = [(("File", 0.99, [[10, 10], [40, 10], [40, 30], [10, 30]]),
              ("Edit", 0.98, [[60, 10], [100, 10], [100, 30], [60, 30]]))]
    lines = ocr.rapid_lines(boxes, ["File Edit"], words)
    assert [w["text"] for w in lines[0]["words"]] == ["File", "Edit"]
    assert lines[0]["words"][1]["bounding_rect"] == {"x": 60.0, "y": 10.0, "width": 40.0, "height": 20.0}


def test_rapid_lines_without_word_boxes_is_one_word_per_line():
    lines = ocr.rapid_lines([[[5, 5], [55, 5], [55, 25], [5, 25]]], ["Save as"], None)
    assert lines == [{"words": [{"text": "Save as", "bounding_rect":
                                 {"x": 5.0, "y": 5.0, "width": 50.0, "height": 20.0}}]}]
    assert ocr.rapid_lines(None, None) == []


def test_tesseract_lines_groups_by_line_and_scales_back():
    data = {"text": ["", "File", "Edit", "Save", "?"], "conf": ["-1", "95", "90", "88", "10"],
            "block_num": [1, 1, 1, 1, 1], "par_num": [1, 1, 1, 1, 1], "line_num": [0, 1, 1, 2, 2],
            "left": [0, 20, 120, 20, 300], "top": [0, 20, 20, 80, 80],
            "width": [0, 60, 60, 60, 10], "height": [0, 40, 40, 40, 10]}
    lines = ocr.tesseract_lines(data, scale=2)
    assert [[w["text"] for w in l["words"]] for l in lines] == [["File", "Edit"], ["Save"]]
    assert lines[0]["words"][0]["bounding_rect"] == {"x": 10.0, "y": 10.0, "width": 30.0, "height": 20.0}


def test_no_engine_reads_nothing(monkeypatch):
    monkeypatch.setattr(ocr, "_read", REAL_READ)
    monkeypatch.setattr(ocr, "CHOICE", "off")
    assert ocr._read(Image.new("RGB", (50, 20))) == []
    assert ocr.engine() == ""


def test_a_missing_engine_falls_through_to_the_next(monkeypatch):
    def missing(image):
        raise ImportError("not installed")
    monkeypatch.setattr(ocr, "_read", REAL_READ)
    monkeypatch.setattr(ocr, "_missing", set())
    monkeypatch.setattr(ocr, "ENGINES", ("windows", "rapidocr", "tesseract"))
    monkeypatch.setattr(ocr, "_READERS", {"windows": missing, "rapidocr": missing,
                                          "tesseract": lambda image: [{"words": []}]})
    assert ocr._read(Image.new("RGB", (50, 20))) == [{"words": []}]
    assert ocr._missing == {"windows", "rapidocr"}


@pytest.mark.skipif(sys.platform != "win32", reason="the engines of Windows")
@pytest.mark.parametrize("asked", ["auto", "rapidocr", "tesseract"])
def test_windows_reads_with_its_own_engine_only(asked):
    """internal notes, D5: an old CUSE_OCR naming one of the others reads as auto."""
    code = "from agent.native import ocr; print(ocr.ENGINES, ocr.CHOICE)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "CUSE_OCR": asked},
                         cwd=Path(__file__).resolve().parents[2], creationflags=subprocess.CREATE_NO_WINDOW)
    assert out.stdout.strip() == "('windows',) auto", out.stderr


# ---------------------------------------------------------------- Windows OCR: tilted text, small pictures

class FakeWinocr:
    """Windows' OCR with one word, "Title", at `at` of the picture it is given."""

    def __init__(self, angle, at=(100, 40, 60, 20)):
        self.angle, self.at, self.given = angle, at, None

    def recognize_pil_sync(self, image, lang):
        self.given = image
        rect = dict(zip(("x", "y", "width", "height"), self.at))
        return {"text_angle": self.angle, "lines": [{"words": [{"text": "Title", "bounding_rect": rect}]}]}


@pytest.fixture
def windows_ocr(monkeypatch):
    def use(*a, **k):
        engine = FakeWinocr(*a, **k)
        monkeypatch.setattr(ocr, "_load_windows", lambda: engine)
        monkeypatch.setattr(ocr, "_read", REAL_READ)
        monkeypatch.setattr(ocr, "_missing", set())
        monkeypatch.setattr(ocr, "CHOICE", "windows")
        return engine
    return use


def test_the_place_of_tilted_text_is_turned_back(windows_ocr):
    # A quarter turn about the middle (200, 150): 70 left of it and 100 above is 100 right of it and 70 above.
    windows_ocr(90)
    assert ocr.items(Image.new("RGB", (400, 300)), origin=(1000, 0)) == [("Title", (1270, 70, 1330, 90))]


@pytest.mark.parametrize("angle", [0, None])
def test_the_place_of_straight_text_stays(windows_ocr, angle):
    engine = windows_ocr(angle)
    assert ocr.items(Image.new("RGB", (400, 300))) == [("Title", (100, 40, 160, 60))]
    assert engine.given.size == (400, 300)


@pytest.mark.parametrize("size", [(300, 39), (39, 300)])
def test_a_small_picture_gets_a_margin_that_the_places_do_not_show(windows_ocr, size):
    engine = windows_ocr(0, at=(30, 28, 20, 18))
    assert ocr.items(Image.new("RGB", size, "navy"), origin=(500, 600)) == [("Title", (510, 608, 530, 626))]
    assert engine.given.size == (size[0] + 40, size[1] + 40)
    assert engine.given.getcolors() == [(engine.given.width * engine.given.height, (0, 0, 128))]    # its own colour


# ---------------------------------------------------------------- the real engines

def _windows_reads(image, monkeypatch):
    if not _installed("windows"):
        pytest.skip("Windows OCR is not installed")
    monkeypatch.setattr(ocr, "_read", REAL_READ)
    monkeypatch.setattr(ocr, "CHOICE", "windows")
    if not ocr.items(_drawn(False)):
        pytest.skip("no OCR language pack on this machine")
    return ocr.items(image)


@pytest.mark.parametrize("turned", [0, 4, -4])
def test_windows_words_are_where_they_are_drawn(monkeypatch, turned):
    # Windows takes this straight picture for tilted by 1.8 degrees.
    image = Image.new("RGB", (900, 500), "white")
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=26)
    drawn = {}
    for text, at in (("Current", (40, 40)), ("Archive", (650, 60)), ("Settings", (40, 400)), ("Printer", (650, 420)),
                     ("Harbour lights", (300, 230))):
        draw.text(at, text, fill="black", font=font)
        left, top, right, bottom = draw.textbbox(at, text, font=font)
        x, y, a = (left + right) / 2 - 450, (top + bottom) / 2 - 250, math.radians(turned)
        drawn[text] = 450 + x * math.cos(a) - y * math.sin(a), 250 + x * math.sin(a) + y * math.cos(a)
    found = _windows_reads(image.rotate(-turned, resample=Image.Resampling.BICUBIC, fillcolor="white"), monkeypatch)
    assert {text for text, _ in found} == set(drawn)
    off = {text: math.dist(drawn[text], ((l + r) / 2, (t + b) / 2)) for text, (l, t, r, b) in found}
    assert max(off.values()) <= 4, off


@pytest.mark.parametrize("height", [23, 27, 39])
def test_windows_reads_a_line_cut_out_close(monkeypatch, height):
    image = Image.new("RGB", (200, height), "white")
    ImageDraw.Draw(image).text((10, 0), "Harbour lights", fill="black", font=ImageFont.load_default(size=18))
    (text, (left, top, right, bottom)), = _windows_reads(image, monkeypatch)
    assert text == "Harbour lights" and 5 <= left <= 15 and 0 <= top and bottom <= 26 and right <= 135


def _drawn(dark):
    image = Image.new("RGB", (640, 200), (32, 32, 36) if dark else "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=26)
    ink = (230, 230, 230) if dark else "black"
    draw.text((20, 20), "Current", fill=ink, font=font)
    draw.text((330, 20), "Archive", fill=ink, font=font)
    draw.text((20, 110), "Settings", fill=ink, font=font)
    return image


def _installed(name):
    try:
        ocr._LOADERS[name]()
        return True
    except Exception:
        return False


@pytest.mark.parametrize("name", ["rapidocr", "tesseract"])
@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_engine_reads_drawn_words_where_they_are(monkeypatch, name, dark):
    if name not in ocr.ENGINES:
        pytest.skip(f"{name} is not used on this system")
    if not _installed(name):
        pytest.skip(f"{name} is not installed")
    monkeypatch.setattr(ocr, "_read", REAL_READ)
    monkeypatch.setattr(ocr, "CHOICE", name)
    started = time.perf_counter()
    found = ocr.items(_drawn(dark))
    seconds = time.perf_counter() - started
    print(f"{name} {'dark' if dark else 'light'}: {seconds:.2f}s {found}")
    text = " ".join(t for t, _ in found)
    for word in ("Current", "Archive", "Settings"):
        assert word in text, (name, found)
    archive = next(box for t, box in found if "Archive" in t)
    assert archive[0] >= 300 and archive[1] < 80, archive          # right half, first line
