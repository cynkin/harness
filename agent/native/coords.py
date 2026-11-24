"""Coordinates on the virtual desktop: every monitor, wherever it sits, at its own scale.

docs/designs/computer-use-next.md item 6 (cua-driver's `CW/virtualdesk.rs`, `CW/dpi.rs`). Points
are physical pixels of the virtual desktop, whose origin is the primary monitor's top left: a
monitor left of or above the primary has negative coordinates.

- `monitors()`: each monitor's rectangle and DPI.
- `monitor_at(point)`: the monitor holding a point, or None when it is on none.
- `absolute(point)`: SendInput's 0..65535 coordinates for MOUSEEVENTF_ABSOLUTE |
  MOUSEEVENTF_VIRTUALDESK, so a point on a monitor left of or above the primary lands there.
- `moved_point(point, rect_then, dpi_then, rect_now, dpi_now)`: a window-relative point of a look,
  on the screen now. A window that only moved (to another place or another monitor, its size in
  logical pixels the same) has the point converted; a window whose logical size changed may have
  laid itself out anew, so that is refused, as is a point that is now on no monitor.

Pure functions take the monitor list as an argument, so the tests need no real screens.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
from ctypes import wintypes


class OffScreen(ValueError):
    """The point is on no monitor, or the window changed so the point cannot be carried over."""


@dataclass(frozen=True)
class Monitor:
    left: int
    top: int
    right: int
    bottom: int
    dpi: int = 96
    primary: bool = False

    def holds(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    @property
    def scale(self) -> float:
        return self.dpi / 96


def monitors() -> list[Monitor]:
    """The monitors of this session, the primary first."""
    out: list[Monitor] = []
    user32 = ctypes.WinDLL("user32")        # its own handle: another module's argtypes on windll's do not apply
    shcore = ctypes.WinDLL("shcore")

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                              wintypes.LPARAM)

    def each(hmon, _hdc, _rect, _):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(hmon, ctypes.byref(info))
        dpi = 96
        if shcore is not None:
            dx, dy = wintypes.UINT(), wintypes.UINT()
            if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                dpi = int(dx.value) or 96
        r = info.rcMonitor
        out.append(Monitor(r.left, r.top, r.right, r.bottom, dpi, bool(info.dwFlags & 1)))
        return True
    user32.EnumDisplayMonitors(None, None, proc(each), 0)
    out.sort(key=lambda m: not m.primary)
    return out


def desktop(mons: list[Monitor]) -> tuple[int, int, int, int]:
    """The virtual desktop's rectangle: the bounding box of every monitor."""
    return (min(m.left for m in mons), min(m.top for m in mons),
            max(m.right for m in mons), max(m.bottom for m in mons))


def monitor_at(point, mons: list[Monitor] | None = None) -> Monitor | None:
    mons = monitors() if mons is None else mons
    x, y = int(point[0]), int(point[1])
    return next((m for m in mons if m.holds(x, y)), None)


def absolute(point, mons: list[Monitor] | None = None) -> tuple[int, int]:
    """`point` as SendInput's normalised coordinates over the whole virtual desktop."""
    mons = monitors() if mons is None else mons
    if monitor_at(point, mons) is None:
        raise OffScreen(f"{tuple(point)} is on no monitor")
    left, top, right, bottom = desktop(mons)
    w, h = max(1, right - left - 1), max(1, bottom - top - 1)
    return round((point[0] - left) * 65535 / w), round((point[1] - top) * 65535 / h)


def moved_point(point, rect_then, dpi_then, rect_now, dpi_now, mons: list[Monitor] | None = None) -> tuple[int, int]:
    """Window-relative `point` (pixels of the look) as a screen point now."""
    if rect_now is None:
        raise OffScreen("the window is gone or minimised")
    then_w, then_h = rect_then[2] - rect_then[0], rect_then[3] - rect_then[1]
    now_w, now_h = rect_now[2] - rect_now[0], rect_now[3] - rect_now[1]
    k = (dpi_now or 96) / (dpi_then or 96)
    # The same window in logical pixels: its physical size follows the scale (one pixel of slack
    # for rounding). Anything else is a resize, and the layout may have changed under the point.
    if abs(now_w - then_w * k) > 1.5 or abs(now_h - then_h * k) > 1.5:
        raise OffScreen("the window changed size since it was looked at: look again")
    x, y = rect_now[0] + round(point[0] * k), rect_now[1] + round(point[1] * k)
    mons = monitors() if mons is None else mons
    if monitor_at((x, y), mons) is None:
        raise OffScreen(f"the point ({x}, {y}) is on no monitor now")
    return x, y
