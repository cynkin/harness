"""OCR engines behind agent/native/ocr.py `_read` (docs/designs/linux.md, 5d).

The adapters' shape is tested everywhere with recorded engine output; each real engine, when it is
installed, reads text drawn on a light and a dark background and must find the words where they
were drawn.
"""
import time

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
    monkeypatch.setattr(ocr, "_READERS", {"windows": missing, "rapidocr": missing,
                                          "tesseract": lambda image: [{"words": []}]})
    assert ocr._read(Image.new("RGB", (50, 20))) == [{"words": []}]
    assert ocr._missing == {"windows", "rapidocr"}


# ---------------------------------------------------------------- the real engines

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
