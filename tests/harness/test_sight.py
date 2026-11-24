"""agent/native/sight.py on synthetic images: no window, no screen, no model."""
import pytest
from PIL import Image, ImageDraw

from agent.native import sight


def _canvas(w=400, h=300):
    return Image.new("RGB", (w, h), "white")


def _shot(image=None, rect=(100, 50, 500, 350), dpi=96, hwnd=11):
    image = image or _canvas()
    return sight.Shot(hwnd=hwnd, pid=7, title="Fixture", rect=rect, dpi=dpi, image=image)


# ------------------------------------------------------------------ the right window

def test_check_point_accepts_only_the_shot_window():
    shot = _shot()
    assert sight.check_point(shot, 120, 60, at=lambda x, y: {"hwnd": 11, "pid": 7, "title": "Fixture"}) is None


def test_check_point_refuses_a_dialog_of_the_same_app():
    shot = _shot()
    found = sight.check_point(shot, 120, 60, at=lambda x, y: {"hwnd": 12, "pid": 7, "title": "Save changes?"})
    assert found == {"hwnd": 12, "pid": 7, "title": "Save changes?"}


def test_check_point_refuses_another_app_and_nothing():
    shot = _shot()
    assert sight.check_point(shot, 1, 1, at=lambda x, y: {"hwnd": 99, "pid": 3, "title": "Other"})["hwnd"] == 99
    assert sight.check_point(shot, 1, 1, at=lambda x, y: {"hwnd": 0, "pid": 0, "title": ""}) is not None


# ------------------------------------------------------------------ coordinates

def test_to_screen_adds_the_window_origin():
    assert sight.to_screen(_shot(), (10, 20), rect_now=(100, 50, 500, 350), dpi_now=96) == (110, 70)


@pytest.mark.parametrize("rect_now,dpi_now", [((100, 50, 600, 350), 96), ((100, 50, 500, 350), 144),
                                              (None, 96)])
def test_to_screen_refuses_a_window_that_changed_size_or_is_gone(rect_now, dpi_now):
    with pytest.raises(sight.Moved):
        sight.to_screen(_shot(), (10, 20), rect_now=rect_now, dpi_now=dpi_now, mons=MONS)


# Since 24 Nov (computer-use-next.md 6) a window that only moved has the point carried over.
from agent.native.coords import Monitor  # noqa: E402
MONS = [Monitor(0, 0, 1920, 1080, 96, True), Monitor(-2880, -400, 0, 1220, 144)]


def test_to_screen_converts_a_window_that_moved():
    assert sight.to_screen(_shot(), (10, 20), rect_now=(101, 50, 501, 350), dpi_now=96, mons=MONS) == (111, 70)


def test_to_screen_converts_a_window_moved_to_a_scaled_monitor_left_of_the_primary():
    # 400x300 at 96 dpi becomes 600x450 at 144 dpi on the monitor left of the primary.
    got = sight.to_screen(_shot(), (10, 20), rect_now=(-2000, 100, -1400, 550), dpi_now=144, mons=MONS)
    assert got == (-1985, 130)


def test_to_screen_refuses_a_point_on_no_monitor():
    with pytest.raises(sight.Moved):
        sight.to_screen(_shot(), (10, 20), rect_now=(5000, 5000, 5400, 5300), dpi_now=96, mons=MONS)


def test_to_screen_refuses_a_point_outside_the_window():
    with pytest.raises(ValueError):
        sight.to_screen(_shot(), (400, 20), rect_now=(100, 50, 500, 350), dpi_now=96)


# ------------------------------------------------------------------ passwords

def test_blackout_paints_screen_boxes_window_relative():
    image = _canvas()
    done = sight.blackout(image, [(150, 100, 250, 120)], origin=(100, 50), pad=0)
    assert done == [(50, 50, 150, 70)]
    assert image.getpixel((60, 60)) == (0, 0, 0)
    assert image.getpixel((40, 60)) == (255, 255, 255)


def test_blackout_clips_and_skips_boxes_outside():
    image = _canvas()
    assert sight.blackout(image, [(0, 0, 50, 40)], origin=(100, 50), pad=0) == []
    done = sight.blackout(image, [(480, 300, 600, 400)], origin=(100, 50), pad=0)
    assert done == [(380, 250, 400, 300)]


# ------------------------------------------------------------------ regions

def test_edge_regions_find_drawn_shapes_and_skip_specks():
    image = _canvas()
    d = ImageDraw.Draw(image)
    d.rectangle([40, 40, 120, 90], fill="blue")
    d.ellipse([200, 150, 300, 250], fill="red")
    d.point((350, 20), fill="black")
    boxes = sight.edge_regions(image)
    assert len(boxes) == 2
    centres = sorted(((b[0] + b[2]) // 2, (b[1] + b[3]) // 2) for b in boxes)
    assert abs(centres[0][0] - 80) < 12 and abs(centres[0][1] - 65) < 12
    assert abs(centres[1][0] - 250) < 12 and abs(centres[1][1] - 200) < 12


def test_edge_regions_on_a_blank_image_find_nothing():
    assert sight.edge_regions(_canvas()) == []


def test_candidates_merge_and_number_in_reading_order():
    uia = [("Save", "Button", (300, 10, 380, 40))]
    ocr = [("Save", (305, 15, 350, 35)), ("Export", (20, 12, 90, 34)), ("Total 42", (20, 200, 120, 220))]
    edges = [(300, 10, 380, 40), (150, 100, 220, 160), (18, 198, 124, 224)]
    regions = sight.candidates(ocr, uia, edges)
    got = [(r.n, r.source, r.text) for r in regions]
    assert got == [(1, "ocr", "Export"), (2, "uia", "Save"), (3, "edge", ""), (4, "ocr", "Total 42")]


def test_candidates_cap():
    ocr = [(f"w{i}", (0, i * 20, 40, i * 20 + 15)) for i in range(100)]
    regions = sight.candidates(ocr, limit=10)
    assert [r.n for r in regions] == list(range(1, 11))


def test_draw_marks_leaves_the_original_and_draws_tags():
    image = _canvas()
    regions = sight.candidates(edges=[(40, 40, 120, 90)])
    marked = sight.draw_marks(image, regions)
    assert image.getpixel((45, 45)) == (255, 255, 255)
    assert marked.getpixel((45, 45)) != (255, 255, 255)
    assert "1. (no text) at 40,40" in sight.listing(regions)


# ------------------------------------------------------------------ look, act, look

def test_changed_in_a_region_only():
    before = _canvas()
    after = before.copy()
    ImageDraw.Draw(after).rectangle([200, 150, 260, 200], fill="black")
    assert sight.changed(before, after)
    assert sight.changed(before, after, (190, 140, 270, 210))
    assert not sight.changed(before, after, (0, 0, 100, 100))
    assert sight.changed(before, before.resize((300, 300)))


def test_changed_ignores_tiny_noise():
    before = _canvas()
    after = before.copy()
    after.putpixel((5, 5), (0, 0, 0))
    assert not sight.changed(before, after)


# ------------------------------------------------------------------ poor structure

@pytest.mark.parametrize("args,poor", [
    ((1200, 800, 2, 10), True),          # large, few controls, text on screen
    ((1200, 800, 12, 10), False),        # enough controls
    ((1200, 800, 2, 0), False),          # nothing read by OCR either: not "by sight" yet
    ((300, 200, 1, 10), False),          # a small window
])
def test_structure_poor(args, poor):
    assert sight.structure_poor(*args, screen=(1920, 1080)) is poor


def test_structure_poor_by_canvas_share():
    assert sight.structure_poor(300, 200, 40, 0, canvas_share=0.6)


def test_changed_box():
    before = _canvas()
    after = before.copy()
    ImageDraw.Draw(after).rectangle([200, 150, 259, 199], fill="black")
    assert sight.changed_box(before, after) == (200, 150, 260, 200)
    assert sight.changed_box(before, before) is None
