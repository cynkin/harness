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
    monkeypatch.setattr(Window, "_shows", lambda self, box: True)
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
    monkeypatch.setattr(Window, "_shows", lambda self, box: True)
    monkeypatch.setattr(win.ImageGrab, "grab", lambda **k: Image.new("RGB", (300, 300)))
    monkeypatch.setattr(ocr, "items", lambda image, origin: [])
    monkeypatch.setattr(win.vision, "list_items", lambda img, what: ["Folder icon"])
    rows = Window(0)._fill_gap(_Region(), "treeitem", None, None, start=0)
    assert [(r["label"], r["seen"]) for r in rows] == [("Folder icon", "by the vision model, not UI Automation")]


def test_no_vision_host_reads_a_blank_gap_as_empty_not_a_lost_read(monkeypatch):
    # wdesktop off (8 Oct): HostDown from the vision model ended the whole read.
    monkeypatch.setattr(Window, "_shows", lambda self, box: True)
    monkeypatch.setattr(win.ImageGrab, "grab", lambda **k: Image.new("RGB", (300, 300)))
    monkeypatch.setattr(ocr, "items", lambda image, origin: [])

    def down(*a):
        raise win.ollama.HostDown("no Ollama host answers (wdesktop)")
    monkeypatch.setattr(win.vision, "list_items", down)
    window = Window(0)
    window.background = False
    assert window._fill_gap(_Region(), "treeitem", None, None, start=0) == []
    assert window._seen == {}                   # asked again at the next read


def test_a_gap_another_window_covers_is_never_read(monkeypatch):
    # A probe of Calculator behind the terminal read the terminal's words as
    # Calculator's buttons. The app is brought forward; still covered, nothing.
    fronted = []
    monkeypatch.setattr(Window, "_shows", lambda self, box: False)
    monkeypatch.setattr(Window, "_front", lambda self: fronted.append(True))
    monkeypatch.setattr(win.ImageGrab, "grab", lambda **k: pytest.fail("the screen was read"))
    window = Window(0)
    window.background = False
    assert window._fill_gap(_Region(), "treeitem", None, None, start=0) == []
    assert fronted == [True]


def test_in_the_background_a_covered_gap_is_read_from_what_the_app_draws(monkeypatch):
    # docs/designs/background-input.md: the app's own windows drawn over the
    # screen (PrintWindow), never brought forward to be read.
    monkeypatch.setattr(Window, "_shows", lambda self, box: False)
    monkeypatch.setattr(Window, "_front", lambda self: pytest.fail("brought forward"))
    monkeypatch.setattr(win, "_screen_origin", lambda: (0, 0))
    drawn = Image.new("RGB", (1000, 800))
    monkeypatch.setattr(Window, "_pixels", lambda self: drawn)
    seen = []
    monkeypatch.setattr(ocr, "items", lambda image, origin: seen.append((image.size, origin)) or
                        [("Current", (110, 210, 170, 230))])
    window = Window(0)
    window.background = True
    rows = window._fill_gap(_Region(), "treeitem", None, None, start=0)
    assert [r["label"] for r in rows] == ["Current"] and seen == [((300, 300), (100, 200))]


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


def _page(lines):
    """A stand-in for OCR over a page of `lines` [(text, (l, t, r, b))]: a band
    reads the lines wholly inside it, as OCR reads what it is shown."""
    reads = []

    def items(image, origin):
        reads.append(origin)
        top, bottom = origin[1], origin[1] + image.size[1]
        return [(t, b) for t, b in lines if b[1] >= top and b[3] <= bottom]
    return items, reads


def test_a_window_is_read_in_bands_and_unchanged_bands_are_not_read_again(monkeypatch):
    # typesafe's changed-tile cache. 600 px: bands at 0, 192 and 384.
    lines = [("Inbox", (0, 10, 80, 30)), ("Cut by the first band's edge", (0, 225, 200, 245)),
             ("Last line", (0, 560, 80, 580))]
    items, reads = _page(lines)
    monkeypatch.setattr(ocr, "items", items)
    image, cache = Image.new("RGB", (400, 600), "white"), {}
    found, read, reused = ocr.bands(image, cache=cache)
    assert [t for t, _ in found] == [t for t, _ in lines]          # each once, whole
    assert (read, reused) == (3, 0)
    assert ocr.bands(image, cache=cache)[1:] == (0, 3)              # nothing changed: nothing read
    image.paste("black", (0, 500, 400, 520))                        # only the last band changed
    assert ocr.bands(image, cache=cache)[1:] == (1, 2)


def test_ocr_lines_ui_automation_missed_are_added_and_counted_by_source(monkeypatch):
    monkeypatch.setattr(win.ImageGrab, "grab", lambda **k: Image.new("RGB", (1000, 800)))
    monkeypatch.setattr(win, "_screen_origin", lambda: (0, 0))
    monkeypatch.setattr(ocr, "bands", lambda image, origin, cache: ([
        ("Save changes", (110, 210, 200, 230)), ("Drawn on a canvas", (110, 260, 260, 280)),
        ("Over it, another app", (110, 300, 260, 320))], 1, 0))
    # Below y=300 lies another window: another app's, or a dialog of this one.
    monkeypatch.setattr(win.user32, "WindowFromPoint", lambda point: 7 if point.y < 300 else 8)
    monkeypatch.setattr(win.user32, "GetAncestor", lambda hwnd, how: 1 if hwnd == 7 else 2)
    window = Window(42)
    window.background = False                   # what the screen shows, as before
    window._tops = {1}
    region = type("W", (), {"NativeWindowHandle": 1, "BoundingRectangle": _Region.BoundingRectangle})()
    controls = [{"label": "Save changes", "kind": "click"}]
    lines = window._ocr_lines([region], set(), ["[window] Notes"], controls)
    assert lines == ["[ocr] Drawn on a canvas"]                     # not what lies over it
    assert window.text_sources == {"ax": 1, "ax+ocr": 1, "ocr": 1}
    assert window._ocr_lines([region], {1}, [], controls) == []     # a file dialog: never read


def test_ocr_lines_do_not_change_the_fingerprint():
    state = {"title": "Notes", "text": "Notes", "controls": []}
    assert win.fingerprint(state) == win.fingerprint({**state, "text": "Notes\n[ocr] Drawn text"})


def test_a_list_only_ocr_reads_is_scrolled_with_the_wheel(monkeypatch):
    # Services' list (open issue 38): no ScrollPattern, only the screen.
    window = Window(0, bring_to_front=False)
    window._scrolls = {"s1": ((100, 200, 400, 500), "Services (Local)")}
    wheel = []
    monkeypatch.setattr(window, "_hit", lambda x, y: (1, None))
    monkeypatch.setattr(win.primitives.pyautogui, "scroll", lambda n, x, y: wheel.append((n, x, y)))
    assert window._scrollables() == [{"id": "s1", "label": "Services (Local)", "below": True, "above": True}]
    assert window.scroll_in("s1", "down")
    assert wheel == [(-5, 250, 350)]


def test_in_the_background_ocr_reads_the_app_under_whatever_covers_it(monkeypatch):
    # Another app's window over it no longer matters: the app's pixels are its
    # own drawing. One of its own dialogs over a line still hides that line.
    monkeypatch.setattr(win, "_screen_origin", lambda: (0, 0))
    monkeypatch.setattr(Window, "_pixels", lambda self: Image.new("RGB", (1000, 800)))
    monkeypatch.setattr(ocr, "bands", lambda image, origin, cache: ([
        ("Drawn on a canvas", (110, 260, 260, 280)), ("Under its own dialog", (110, 300, 260, 320))], 1, 0))
    window = Window(42)
    window.background = True
    monkeypatch.setattr(window, "_top_own_at", lambda x, y: 1 if y < 300 else 2)
    window._tops = {1}
    region = type("W", (), {"NativeWindowHandle": 1, "BoundingRectangle": _Region.BoundingRectangle})()
    assert window._ocr_lines([region], set(), [], []) == ["[ocr] Drawn on a canvas"]
