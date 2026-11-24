"""agent/native/coords.py: virtual-desktop coordinates (computer-use-next.md 6)."""
import pytest

from agent.native.coords import Monitor, OffScreen, absolute, desktop, monitor_at, moved_point

PRIMARY = Monitor(0, 0, 1920, 1080, 96, True)
LEFT = Monitor(-2880, 0, 0, 1620, 144)                 # left of the primary, 150 %
ABOVE = Monitor(0, -1440, 2560, 0, 120)                # above it, 125 %
MONS = [PRIMARY, LEFT, ABOVE]


def test_desktop_spans_every_monitor():
    assert desktop(MONS) == (-2880, -1440, 2560, 1620)


@pytest.mark.parametrize("point, mon", [((10, 10), PRIMARY), ((-1, 500), LEFT), ((-2880, 0), LEFT),
                                        ((100, -1), ABOVE), ((2559, -1440), ABOVE)])
def test_monitor_at(point, mon):
    assert monitor_at(point, MONS) == mon


def test_points_off_every_monitor():
    for p in ((-10, -10), (1920, 500), (3000, -5), (0, 1620)):
        assert monitor_at(p, MONS) is None
        with pytest.raises(OffScreen):
            absolute(p, MONS)


def test_absolute_covers_the_virtual_desktop_corners():
    assert absolute((0, -1440), MONS)[1] == 0           # the top of the monitor above
    x, y = absolute((0, 0), MONS)                      # the primary's corner sits inside, not at 0
    assert 0 < x < 65535 and 0 < y < 65535
    assert absolute((-2880, 0), MONS)[0] == 0


def test_moved_point_on_the_same_monitor():
    assert moved_point((10, 20), (100, 100, 500, 400), 96, (300, 200, 700, 500), 96, MONS) == (310, 220)


def test_moved_point_to_a_monitor_left_at_another_scale():
    # 400x300 logical at 96 -> 600x450 physical at 144 dpi.
    assert moved_point((10, 20), (100, 100, 500, 400), 96, (-2000, 100, -1400, 550), 144, MONS) == (-1985, 130)


def test_moved_point_to_the_monitor_above():
    # 125 %: 400x300 -> 500x375.
    assert moved_point((40, 80), (100, 100, 500, 400), 96, (200, -1000, 700, -625), 120, MONS) == (250, -900)


def test_a_resized_window_is_refused():
    with pytest.raises(OffScreen):
        moved_point((10, 20), (100, 100, 500, 400), 96, (100, 100, 600, 400), 96, MONS)
    with pytest.raises(OffScreen):                     # same pixels at a new scale: it was re-laid out
        moved_point((10, 20), (100, 100, 500, 400), 96, (100, 100, 500, 400), 144, MONS)


def test_a_point_now_on_no_monitor_is_refused():
    with pytest.raises(OffScreen):
        moved_point((10, 20), (100, 100, 500, 400), 96, (5000, 5000, 5400, 5300), 96, MONS)
    with pytest.raises(OffScreen):
        moved_point((10, 20), (100, 100, 500, 400), 96, None, 96, MONS)


def test_the_real_monitors_are_listed():
    import sys
    if sys.platform != "win32":
        pytest.skip("Windows")
    from agent.native.coords import monitors
    mons = monitors()
    assert mons and mons[0].primary and all(m.dpi >= 96 for m in mons)
