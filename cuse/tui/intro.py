"""The start screen's intro: the website's hero run, drawn in a terminal
(docs/designs/cli-site-design.md, "The hero run").

A crosshair hops in and drags a selection box, "cuse" is typed, selected, and switched to the
pixel wordmark by a scan line; the box snaps tight and goes. The agent's log runs beside it and
is cleared at the end, so the last frame is exactly the still wordmark of the banner.

frame(ms) only draws, so tests check frames; play() shows them on a terminal.
"""
from __future__ import annotations

import os
import random
import sys
import time

from rich.style import Style
from rich.text import Text

from . import banner
from .theme import Theme

ROWS = 7                     # the blank line, the five wordmark rows, the blank line
WORD_COL = 2                 # the banner's left margin
LOG_COL = 52
MIN_WIDTH = 80
FPS = 30
END = 3500                   # ms: the last frame
TIGHT = (0, 0, 6, 41)        # top, left, bottom, right of the box around the wordmark
LOOSE = (0, 0, 6, 47)
TYPE_AT = (3, 3)             # where "cuse" is typed
START = (1, 44)              # where the crosshair appears
HOP = (4, 24)

# (ms, log line). Coordinates are the cells' pixel positions on an 8 x 16 cell.
LOG = [
    (0, "screenshot()"),
    (300, f"move_to({HOP[1] * 8:04d}, {HOP[0] * 16:04d})"),
    (600, "move_to(0000, 0000)"),
    (900, f"drag_to({LOOSE[3] * 8:04d}, {LOOSE[2] * 16:04d})"),
    (1400, f"click({TYPE_AT[1] * 8:04d}, {TYPE_AT[0] * 16:04d})"),
    (1500, 'type("cuse")'),
    (2050, "select_all()"),
    (2300, 'set_font("Silkscreen")'),
    (3150, "done"),
]


def _ease(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def _seg(ms: float, a: float, b: float) -> float:
    return _ease((ms - a) / (b - a))


def _lerp(a: int, b: int, t: float) -> int:
    return round(a + (b - a) * t)


class _Grid:
    def __init__(self, width: int):
        self.width = width
        self.cells = [[(" ", None)] * width for _ in range(ROWS)]

    def put(self, row: int, col: int, text: str, style) -> None:
        for i, ch in enumerate(text):
            if 0 <= row < ROWS and 0 <= col + i < self.width:
                self.cells[row][col + i] = (ch, style)

    def lines(self) -> list[Text]:
        out = []
        for row in self.cells:
            t = Text(no_wrap=True, end="")
            for ch, style in row:
                t.append(ch, style)
            t.rstrip()
            out.append(t)
        return out


def styles(theme: Theme) -> dict:
    c = theme.colours()
    acc = c.get("accent") or None
    return {
        "accent": Style(color=acc, bold=not acc),
        "muted": Style(color=c.get("muted") or None, dim=not c.get("muted")),
        "mark": Style(bold=True) if theme.site or not acc else Style(color=acc),
        "text": Style(bold=True),
        "selected": Style(color=acc, reverse=True) if acc else Style(reverse=True),
    }


def _box(g: _Grid, top: int, left: int, bottom: int, right: int, s: dict) -> None:
    if right - left < 2:
        return
    for c in range(left + 1, right):
        g.put(top, c, "─", s["accent"])
        if bottom > top:
            g.put(bottom, c, "─", s["accent"])
    for r in range(top + 1, bottom):
        g.put(r, left, "│", s["accent"])
        g.put(r, right, "│", s["accent"])
    for r, c in ((top, left), (top, right), (bottom, left), (bottom, right)):
        g.put(r, c, "▪", s["accent"])
    size = f" {(right - left + 1) * 8} × {(bottom - top + 1) * 16} "
    if bottom > top and right - left > len(size) + 4:
        g.put(bottom, right - len(size) - 1, size, s["muted"])


def frame(ms: float, theme: Theme, width: int = MIN_WIDTH) -> list[Text]:
    """The intro at `ms`: ROWS lines of `width` columns."""
    s = styles(theme)
    g = _Grid(width)
    pix = banner.pixels()
    word_w = len(pix[0]) * 2

    # The box: dragged open, then snapped tight, then gone.
    if 900 <= ms < 3350:
        t = _seg(ms, 900, 1300)
        bottom, right = _lerp(0, LOOSE[2], t), _lerp(0, LOOSE[3], t)
        snap = _seg(ms, 2950, 3150)
        if snap:
            right = _lerp(LOOSE[3], TIGHT[3], snap)
        _box(g, 0, 0, bottom, right, s)

    # The typed word, its caret, the selection.
    row, col = TYPE_AT
    if 1400 <= ms < 2300:
        typed = "cuse"[: max(0, min(4, int((ms - 1500) // 110) + 1))] if ms >= 1500 else ""
        g.put(row, col, typed, s["selected"] if ms >= 2050 else s["text"])
        if ms < 2050 and int(ms // 260) % 2 == 0 or ms < 1900:
            g.put(row, col + len(typed), "▏", s["accent"])

    # The pixel wordmark, left of the scan line; chunks break through ahead of it.
    if ms >= 2300:
        scan = WORD_COL + _lerp(0, word_w, _seg(ms, 2400, 2900)) if ms < 2900 else WORD_COL + word_w + 1
        for r, bits in enumerate(pix):
            for i, bit in enumerate(bits):
                c = WORD_COL + i * 2
                if bit == "#" and c < scan:
                    g.put(1 + r, c, "██", s["mark"])
        if ms < 2900:
            rnd = random.Random(int(ms // 66))
            for _ in range(3):
                r, c = rnd.randrange(1, 6), scan + rnd.randrange(1, 6)
                if c < WORD_COL + word_w:
                    g.put(r, c, rnd.choice("▀▄█"), s["accent"])
            for r in range(1, 6):
                g.put(r, scan, "▌", s["accent"])

    # The crosshair: appears, two hops, follows the dragged corner, gone at the click.
    if ms < 1380:
        if ms < 900:
            h1, h2 = _seg(ms, 300, 500), _seg(ms, 600, 800)
            r = _lerp(_lerp(START[0], HOP[0], h1), 0, h2)
            c = _lerp(_lerp(START[1], HOP[1], h1), 0, h2)
        else:
            t = _seg(ms, 900, 1300)
            r, c = _lerp(0, LOOSE[2], t), _lerp(0, LOOSE[3], t)
        g.put(r, c, "┼", s["accent"])

    # The log, dimmed; the last line in the accent. Cleared at the end.
    if ms < 3400 and width >= LOG_COL + 24:
        lines = [(at, text) for at, text in LOG if at <= ms][-ROWS:]
        for i, (at, text) in enumerate(lines):
            g.put(i, LOG_COL, f"› {text}", s["accent"] if text == "done" else s["muted"])
    return g.lines()


def still(theme: Theme, width: int = MIN_WIDTH) -> list[Text]:
    return frame(END, theme, width)


# ---- playing it -----------------------------------------------------------------------------

def reduced_motion() -> bool:
    """CUSE_REDUCED_MOTION=1, or Windows' "Show animations in Windows" turned off."""
    if os.environ.get("CUSE_REDUCED_MOTION", "").strip() not in ("", "0"):
        return True
    if os.name == "nt":
        try:
            import ctypes
            on = ctypes.c_int(1)
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0):
                return not on.value
        except Exception:
            pass
    return False


def should_play(console, theme: Theme, enabled: bool = True) -> bool:
    return bool(enabled and console.is_terminal and console.width >= MIN_WIDTH and theme.unicode
                and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
                and not reduced_motion())


class _Keys:
    """Whether a key was pressed during the intro; the key is swallowed, not typed later."""

    def __enter__(self):
        self.old = None
        if os.name != "nt":
            try:
                import termios
                import tty
                self.fd = sys.stdin.fileno()
                self.old = termios.tcgetattr(self.fd)
                tty.setcbreak(self.fd)
            except Exception:
                self.old = None
        return self

    def pressed(self) -> bool:
        try:
            if os.name == "nt":
                import msvcrt
                hit = False
                while msvcrt.kbhit():
                    msvcrt.getwch()
                    hit = True
                return hit
            if self.old is None:
                return False
            import select
            if select.select([self.fd], [], [], 0)[0]:
                os.read(self.fd, 64)
                return True
        except Exception:
            pass
        return False

    def __exit__(self, *exc):
        if self.old is not None:
            try:
                import termios
                termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)
            except Exception:
                pass


def play(console, theme: Theme) -> None:
    """Show the intro in place; any key jumps to the last frame."""
    from rich.live import Live

    width = min(console.width, banner.MAX_WIDTH)

    def at(ms: float):
        # The rows are Text(end=""): joined with newlines, or a Group would run them into one line.
        return Text("\n", no_wrap=True).join(frame(ms, theme, width))

    start = time.monotonic()
    with _Keys() as keys, Live(at(0), console=console, auto_refresh=False, transient=False) as live:
        while True:
            ms = (time.monotonic() - start) * 1000
            if ms >= END or keys.pressed():
                live.update(at(END), refresh=True)
                break
            live.update(at(ms), refresh=True)
            time.sleep(1 / FPS)
