"""OCR rows in the desktop table (agent/native/ocr.py): text UI Automation leaves
unnamed, read by Windows' OCR, as cua's visual regions and typesafe's OCR merge."""
import pytest
from PIL import Image, ImageDraw, ImageFont

from agent.native import ocr, window as win
from agent.native.window import Window

REAL_READ = ocr._read           # conftest turns OCR off for every other test


def _word(text, x, y, w, h=20):
    return {"text": text, "bounding_rect": {"x": x, "y": y, "width": w, "height": h}}


def _lines(*lines):
    return lambda image: [{"words": list(words)} for words in lines]


def test_a_line_is_split_where_its_words_are_far_apart(monkeypatch):
    monkeypatch.setattr(ocr, "_read", _lines(
        [_word("File", 10, 10, 40), _word("Edit", 90, 10, 40), _word("Save", 400, 10, 40),
         _word("as", 445, 10, 20)],
        [_word("x", 900, 10, 12)]))                        # a close button's glyph
    found = ocr.items(Image.new("RGB", (2000, 100)), origin=(100, 50))
    assert found == [("File", (110, 60, 150, 80)), ("Edit", (190, 60, 230, 80)),
                     ("Save as", (500, 60, 565, 80))]


def test_the_text_inside_a_box():
    found = [("Current", (10, 10, 60, 25)), ("Archive", (10, 40, 60, 55))]
    assert ocr.inside(found, (0, 30, 100, 70)) == "Archive"
    assert ocr.inside(found, (200, 0, 300, 100)) == ""


def _drawn():
    image = Image.new("RGB", (500, 160), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=28)
    draw.text((20, 20), "Current", fill="black", font=font)
    draw.text((20, 90), "Archive", fill="black", font=font)
    return image


def test_windows_own_ocr_reads_drawn_text(monkeypatch):
    pytest.importorskip("winocr")
    monkeypatch.setattr(ocr, "_read", REAL_READ)
    found = ocr.items(_drawn())
    if not found:
        pytest.skip("no OCR language pack on this machine")
    assert [text.lower() for text, _ in found] == ["current", "archive"]
    assert found[1][1][1] > found[0][1][3]                 # below it


def test_ocr_reads_inside_a_running_event_loop(monkeypatch):
    # winocr starts an event loop of its own, which cannot start inside one.
    import asyncio
    pytest.importorskip("winocr")
    monkeypatch.setattr(ocr, "_read", REAL_READ)

    async def engine():
        return ocr.items(_drawn())
    if not ocr.items(_drawn()):
        pytest.skip("no OCR language pack on this machine")
    assert [text.lower() for text, _ in asyncio.run(engine())] == ["current", "archive"]


class _Region:
    Name = "Folders"
    BoundingRectangle = type("R", (), {"left": 100, "top": 200, "right": 400, "bottom": 500})()


def test_a_gap_with_text_is_read_by_ocr_and_clicked_at_its_centre(monkeypatch):
    monkeypatch.setattr(win.ImageGrab, "grab", lambda **k: Image.new("RGB", (300, 300)))
    monkeypatch.setattr(ocr, "items", lambda image, origin: [("Current", (110, 210, 170, 230)),
                                                             ("Archive", (110, 240, 170, 260))])
    monkeypatch.setattr(win.vision, "list_items", lambda *a: pytest.fail("the vision model was asked"))
    monkeypatch.setattr(win.vision, "locate", lambda *a: pytest.fail("the vision model was asked"))
    window = Window(0)
    rows = window._fill_gap(_Region(), "treeitem", None, None, start=3)
    assert [(r["id"], r["label"], r["seen"]) for r in rows] == [
        ("4", "Current", "by OCR, not UI Automation"), ("5", "Archive", "by OCR, not UI Automation")]
    clicked = []
    monkeypatch.setattr(window, "_post_click_at", lambda x, y: clicked.append((x, y)) or (True, {}))
    monkeypatch.setattr(win.user32, "PostMessageW", lambda *a: None)
    assert window._click_seen(window.elements["5"])[0]
    assert clicked == [(140, 250)]


def test_a_gap_with_no_text_goes_to_the_vision_model(monkeypatch):
    monkeypatch.setattr(win.ImageGrab, "grab", lambda **k: Image.new("RGB", (300, 300)))
    monkeypatch.setattr(ocr, "items", lambda image, origin: [])
    monkeypatch.setattr(win.vision, "list_items", lambda img, what: ["Folder icon"])
    rows = Window(0)._fill_gap(_Region(), "treeitem", None, None, start=0)
    assert [(r["label"], r["seen"]) for r in rows] == [("Folder icon", "by the vision model, not UI Automation")]


def test_a_nameless_button_is_labelled_by_the_text_on_it(monkeypatch):
    monkeypatch.setattr(win.ImageGrab, "grab", lambda **k: Image.new("RGB", (1000, 800)))
    monkeypatch.setattr(win, "_screen_origin", lambda: (0, 0))
    reads = []

    def items(image, origin):
        reads.append(image)
        return [("Export", (500, 300, 560, 320))]
    monkeypatch.setattr(ocr, "items", items)
    window = Window(0)
    assert window._text_on((490, 290, 570, 330)) == "Export"
    assert window._text_on((0, 0, 50, 50)) == ""
    window._screen_text = None                             # the next observation
    assert window._text_on((490, 290, 570, 330)) == "Export"
    assert len(reads) == 1                                 # the same pixels are not read again
