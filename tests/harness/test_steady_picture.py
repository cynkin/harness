"""A window's picture is taken again until two agree: one try may be half drawn (issue 79). No window is opened."""
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from agent import primitives

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")
RECT = (100, 100, 140, 130)


def picture(*drawn):
    image = Image.new("RGB", (40, 30), "white")
    for x in (1, *drawn):               # 1: never one colour, which would count as not drawn
        image.putpixel((x, 3), (255, 0, 0))
    return image


HALF, WHOLE = picture(5), picture(5, 20)


@pytest.fixture
def window(monkeypatch):
    """`window.gives`: what each try draws, the last one again and again."""
    state = SimpleNamespace(gives=[WHOLE], tries=0, rects=[RECT])

    def printed(handle):
        got = state.gives[min(state.tries, len(state.gives) - 1)]
        state.tries += 1
        return got and (got, state.rects[min(state.tries, len(state.rects)) - 1][:2])
    monkeypatch.setattr(primitives, "_printed", printed)
    monkeypatch.setattr(primitives, "_shown", lambda h: True)
    monkeypatch.setattr(primitives, "window_rect", lambda h: state.rects[min(state.tries, len(state.rects) - 1)])
    monkeypatch.setattr(primitives, "_finish_paint", lambda h: None)
    monkeypatch.setattr(primitives, "_dpi_scale", lambda h: 1)
    monkeypatch.setattr(primitives, "_wgc_pixels", lambda h, rect: "the compositor's")
    return state


@pytest.mark.parametrize("gives, got, tries", [
    ([WHOLE], WHOLE, 2),
    ([HALF, WHOLE], WHOLE, 3),
    ([picture(n) for n in range(4, 12)], picture(8), 5),    # an animation: the last of five, not for ever
    ([WHOLE, None], WHOLE, 2),                          # gone meanwhile: what there is
])
def test_two_that_agree_or_the_last(window, gives, got, tries):
    window.gives = gives
    image, rect = primitives.window_pixels(5, steady=True)
    assert image.tobytes() == got.tobytes() and rect == RECT and window.tries == tries


def test_one_that_does_not_draw_itself_is_asked_once(window):
    window.gives = [Image.new("RGB", (40, 30))]
    assert primitives.window_pixels(5, steady=True) == "the compositor's" and window.tries == 1


def test_a_window_that_moved_between_two_has_its_new_place(window):
    moved = (200, 100, 240, 130)
    window.rects = [RECT, moved]
    image, rect = primitives.window_pixels(5, steady=True)
    assert rect == moved and image.tobytes() == WHOLE.tobytes() and window.tries == 3


def test_others_still_take_one(window):
    primitives.window_pixels(5)
    assert window.tries == 1


def test_a_look_is_steady_and_the_wait_for_a_window_to_settle_compares_by_itself(monkeypatch):
    from agent.native import sight
    from cuse.tools import screen
    asked = []
    monkeypatch.setattr(screen, "_by_control", lambda ctx: False)
    monkeypatch.setattr(screen, "_own", lambda: False)
    monkeypatch.setattr(screen, "_pointer_hidden", lambda ctx, hwnd: __import__("contextlib").nullcontext())
    monkeypatch.setattr(sight, "capture", lambda hwnd, steady=True: asked.append(steady))
    screen._capture(None, 5)
    screen._settled(SimpleNamespace(config=None), SimpleNamespace(hwnd=5, image=WHOLE))
    assert asked == [True, False]


@pytest.fixture
def looks(monkeypatch):
    """`_find` over the pictures in `looks.gives`; the vision model is not asked."""
    from cuse.tools import screen
    state = SimpleNamespace(gives=[], taken=0)

    def look(ctx, hwnd):
        image, words = state.gives[state.taken]
        state.taken += 1
        return SimpleNamespace(image=image, shapes=[], hwnd=hwnd), [(w, (2, 2, 30, 12)) for w in words], [], None
    monkeypatch.setattr(screen, "_look", look)
    monkeypatch.setattr(screen, "_jev_on", lambda ctx: False)
    monkeypatch.setattr(screen, "sending", lambda ctx, shot=None: False)
    state.find = lambda target: screen._find(SimpleNamespace(state={}, config=None), 5, target)
    return state


def test_a_target_missing_from_a_half_drawn_picture_is_found_in_the_next(looks):
    looks.gives = [(HALF, ["Print"]), (WHOLE, ["Print", "Archive"])]
    got = looks.find('"Archive"')
    assert got["found"].text == "Archive" and got["shot"].image is WHOLE and looks.taken == 2


def test_a_target_that_is_not_there_is_looked_for_once_more_and_no_longer(looks):
    looks.gives = [(HALF, ["Print"]), (WHOLE, ["Print"])]
    assert looks.find('"Archive"')["found"] is None and looks.taken == 2
    looks.taken, looks.gives = 0, [(WHOLE, ["Print"])] * 2
    assert looks.find('"Archive"')["found"] is None and looks.taken == 2


def test_a_target_that_is_found_costs_one_look(looks):
    looks.gives = [(WHOLE, ["Print"])]
    assert looks.find('"Print"')["found"].text == "Print" and looks.taken == 1


# ------------------------------------------------------------------ who else takes a picture of a window

@pytest.fixture
def surface(window, monkeypatch):
    from agent.native import window as win
    surface = win.Window(0)
    surface.background = True
    monkeypatch.setattr(win.ImageGrab, "grab", lambda **k: Image.new("RGB", (300, 300)))
    monkeypatch.setattr(win, "_screen_origin", lambda: (0, 0))
    monkeypatch.setattr(surface, "handles", lambda: [5])
    monkeypatch.setattr(surface, "_top_own_at", lambda x, y: 5)
    return surface


def test_an_item_whose_words_are_missing_from_the_picture_is_pictured_again(window, surface):
    words = (118, 102, 124, 105)                    # WHOLE has something there, HALF one colour
    window.gives = [HALF, WHOLE]
    assert len(set(surface._item_pixels(words))) == 2
    window.tries, window.gives = 0, [WHOLE]
    surface._item_pixels(words)
    assert window.tries == 1                        # its words are there: no second picture, no time lost


def test_what_an_investigation_reads_off_a_window_is_whole(window, monkeypatch, tmp_path):
    from agent.investigate import collect
    monkeypatch.setattr(collect, "find_window", lambda words: {
        "hwnd": 5, "title": "Notes", "process": "notes", "pid": 1, "rect": RECT, "minimised": False, "not_responding": False})
    monkeypatch.setattr(collect, "_uia_lines", lambda hwnd: ([], False))
    read = []
    monkeypatch.setattr(collect, "_ocr", lambda image, origin=(0, 0): read.append(image.tobytes()) or "")
    window.gives = [HALF, WHOLE]
    workspace = SimpleNamespace(save_image=lambda image, folder, name: tmp_path / name)
    collect.screenshot(workspace, tmp_path, {"window": "notes"})
    window.tries = 0
    collect.window_text(workspace, tmp_path, {"window": "notes"})
    assert read == [WHOLE.tobytes()] * 2
