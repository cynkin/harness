"""The start screen's intro: the website's hero run ("Box dragged"), drawn in a terminal
(docs/designs/cli-site-design.md, "The hero run").

On a dot grid a crosshair hops in and drags a dashed selection box open; it clicks the field,
"cuse" is typed in a light outline face as large as the pixel letters, selected, and all four
letters switch to the pixel face at once while still highlighted; the highlight lets go, the
box springs tight round the word and goes. The agent's log runs beside it (the newest five
lines) and is cleared at the end, so the last frame is exactly the still wordmark of the banner.

The timings are the website's, in its own milliseconds, played a little quicker (SPEED).
frame(ms) only draws, so tests check frames; play() shows them on a terminal.
"""
from __future__ import annotations

import math
import os
import random
import sys
import time

from rich.style import Style
from rich.text import Text

from . import banner
from .theme import Theme

ROWS = 7                     # the box's top edge, the five letter rows, its bottom edge
WORD_COL = 2                 # the banner's left margin
LOG_COL = 54
LOG_LINES = 5
MIN_WIDTH = 80
FPS = 30
SPEED = 0.68                 # real ms per website ms: the website's run at 1.25x (owner, 9 Dec)
LETTER = 10                  # columns from one letter to the next (4 pixels and a gap, 2 columns a pixel)
WORD_W = 38                  # the word's width: 19 pixels
LOOSE = (0, 0, 6, WORD_COL + WORD_W + 7)     # top, left, bottom, right: the box as dragged
TIGHT = (0, 0, 6, WORD_COL + WORD_W + 1)     # the box sprung tight round the word
P0, P1 = (1, 47), (4, 30)    # where the crosshair appears, and its first hop
TYPE_AT = (3, WORD_COL)      # where the click lands: the field's left edge, mid-height

# The website's timings (A.CLK = 2080), in its own milliseconds.
CLK = 2080
KEY0, KEY = CLK + 220, 115   # the first key, then one key every KEY ms
SEL, SW, REL = CLK + 860, CLK + 1220, CLK + 1460      # select all, switch face, let go
FIT, FADE, T = CLK + 1780, CLK + 2340, CLK + 3040     # spring tight, fade out, the end
END = round(T * SPEED)       # real ms: the last frame

# The "type" face: a light outline drawn with box lines, as tall and wide as the pixel letters.
TYPE_FACE = {
    "c": ("╭──────╴", "│       ", "│       ", "│       ", "╰──────╴"),
    "u": ("│      │", "│      │", "│      │", "│      │", "╰──────╯"),
    "s": ("╭──────╴", "│       ", "╰──────╮", "       │", "╶──────╯"),
    "e": ("╭──────╴", "│       ", "├─────  ", "│       ", "╰──────╴"),
}

# (website ms, log line). Coordinates are the cells' pixel positions on an 8 x 16 cell.
LOG = [
    (120, "screenshot()"),
    (420, f"move_to({P1[1] * 8:04d}, {P1[0] * 16:04d})"),
    (900, f"move_to({LOOSE[1] * 8:04d}, {LOOSE[0] * 16:04d})"),
    (1320, f"drag_to({LOOSE[3] * 8:04d}, {LOOSE[2] * 16:04d})"),
    (CLK, f"click({TYPE_AT[1] * 8:04d}, {TYPE_AT[0] * 16:04d})"),
    (CLK + 140, 'type("cuse")'),
    (CLK + 820, "select_all()"),
    (CLK + 1140, 'set_font("Silkscreen")'),
    (CLK + 1940, "done"),
]


def _bezier(x1: float, y1: float, x2: float, y2: float):
    """CSS cubic-bezier easing, as the website's bezier()."""
    cx, cy = 3 * x1, 3 * y1
    bx, by = 3 * (x2 - x1) - cx, 3 * (y2 - y1) - cy
    ax, ay = 1 - cx - bx, 1 - cy - by

    def ease(x: float) -> float:
        if x <= 0:
            return 0.0
        if x >= 1:
            return 1.0
        lo, hi, t = 0.0, 1.0, x
        for _ in range(30):
            sx = ((ax * t + bx) * t + cx) * t
            if sx < x:
                lo = t
            else:
                hi = t
            t = (lo + hi) / 2
        return ((ay * t + by) * t + cy) * t
    return ease


E, E_HOP, E_OUT = _bezier(0.5, 0, 0.2, 1), _bezier(0.2, 0, 0, 1), _bezier(0.3, 0, 0, 1)


def _spring(ms: float, start: float, zeta: float = 0.45, hz: float = 3.0) -> float:
    """0 to 1 with an overshoot: the box's right edge settling round the word."""
    s = (ms - start) / 1000
    if s <= 0:
        return 0.0
    w = 2 * math.pi * hz
    wd = w * math.sqrt(1 - zeta * zeta)
    return 1 - math.exp(-zeta * w * s) * (math.cos(wd * s) + (zeta * w / wd) * math.sin(wd * s))


def _seg(ms: float, a: float, b: float) -> float:
    return min(max((ms - a) / (b - a), 0.0), 1.0)


def _lerp(a: float, b: float, t: float) -> int:
    return round(a + (b - a) * t)


class _Grid:
    def __init__(self, width: int):
        self.width = width
        self.cells = [[(" ", None)] * width for _ in range(ROWS)]

    def put(self, row: int, col: int, text: str, style) -> None:
        for i, ch in enumerate(text):
            if 0 <= row < ROWS and 0 <= col + i < self.width:
                self.cells[row][col + i] = (ch, style)

    def restyle(self, row: int, c0: int, c1: int, style) -> None:
        for c in range(max(c0, 0), min(c1, self.width)):
            self.cells[row][c] = (self.cells[row][c][0], style)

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


def _box(g: _Grid, bottom: int, right: int, ms: float, s: dict, *, dashed: bool, handles: bool) -> None:
    """The selection box from the top-left corner to (bottom, right); dashes march while dragged."""
    if right < 2 or bottom < 1:
        return
    march = int(ms // 40)

    def edge(pos: int) -> bool:
        return not dashed or (pos + march) % 4 < 2

    for c in range(1, right):
        if edge(c):
            g.put(0, c, "─", s["accent"])
        if edge(c + bottom):
            g.put(bottom, c, "─", s["accent"])
    for r in range(1, bottom):
        if edge(r):
            g.put(r, 0, "│", s["accent"])
        if edge(r + right):
            g.put(r, right, "│", s["accent"])
    corner = "▪" if handles else "┼"
    for r, c in ((0, 0), (0, right), (bottom, 0), (bottom, right)):
        g.put(r, c, corner, s["accent"])
    size = f" {(right + 1) * 8} × {(bottom + 1) * 16} "
    if handles and right > len(size) + 4:
        g.put(bottom, right - len(size) - 1, size, s["muted"])


def frame(ms: float, theme: Theme, width: int = MIN_WIDTH) -> list[Text]:
    """The intro at `ms` real milliseconds: ROWS lines of at most `width` columns."""
    t = ms / SPEED                       # the website's clock
    s = styles(theme)
    g = _Grid(width)

    # The dot grid the run happens on.
    if 100 <= t < FADE:
        for r in (1, 3, 5):
            for c in range(WORD_COL, min(LOG_COL - 4, width), 4):
                if not (t >= KEY0 and c < WORD_COL + WORD_W + 2):     # the word covers the grid
                    g.put(r, c, "·", s["muted"])

    # The box: dragged open (dashed, marching), handles once let go, sprung tight, gone at FADE.
    if 1320 <= t < FADE:
        d = E(_seg(t, 1320, 1760))
        bottom, right = _lerp(0, LOOSE[2], d), _lerp(0, LOOSE[3], d)
        if t >= FIT:
            right = _lerp(LOOSE[3], TIGHT[3], _spring(t, FIT))
        _box(g, bottom, right, t, s, dashed=t < 1800, handles=t >= 1800)

    # The letters: typed in the outline face, then all switched to pixels at SW.
    typed = sum(1 for i in range(4) if t >= KEY0 + i * KEY)
    if t >= SW:
        for r, row in enumerate(banner.WORDMARK):
            g.put(1 + r, WORD_COL, row.rstrip(), s["mark"])
    elif typed:
        for i, ch in enumerate("cuse"[:typed]):
            for r, line in enumerate(TYPE_FACE[ch]):
                g.put(1 + r, WORD_COL + i * LETTER, line, s["text"])

    # The flicker as the face changes: pixel chunks break through around the switch.
    if SW - 120 <= t < SW + 170:
        rnd = random.Random(int(t // 40))
        for _ in range(7):
            g.put(rnd.randrange(1, 6), WORD_COL + rnd.randrange(0, WORD_W), rnd.choice("▀▄█▌"), s["accent"])

    # The highlight: sweeps in from the left at select-all, lets go left to right after the switch.
    if SEL <= t < REL + 260:
        c0 = WORD_COL + (_lerp(0, WORD_W, E_OUT(_seg(t, REL, REL + 260))) if t >= REL else 0)
        c1 = WORD_COL + _lerp(0, WORD_W, E_OUT(_seg(t, SEL, SEL + 240)))
        for r in range(1, 6):
            g.restyle(r, c0, c1, s["selected"])

    # The click's ripple, then the block caret: steady while typing, blinking until select-all.
    row, col = TYPE_AT
    if CLK <= t < CLK + 440:
        k = E_OUT(_seg(t, CLK, CLK + 440))
        rad = 1 + round(k * 3)
        for dr, dc in ((0, -2 * rad), (0, 2 * rad), (-1, -rad), (-1, rad), (1, -rad), (1, rad)):
            g.put(row + dr, col + dc, "·", s["accent"])
    if CLK <= t < SEL:
        typing = KEY0 - 60 <= t < KEY0 + 4 * KEY
        if typing or int((t - CLK) // 260) % 2 == 0:
            cc = WORD_COL + typed * LETTER - 2
            for r in range(1, 6):
                g.put(r, cc if typed else WORD_COL, "█", s["accent"])

    # The crosshair: fades in, hops, drags the corner, hops to the field; the caret takes over.
    if 150 <= t < CLK:
        if t < 900:
            h = E_HOP(_seg(t, 420, 760))
            r, c = _lerp(P0[0], P1[0], h), _lerp(P0[1], P1[1], h)
        elif t < 1320:
            h = E_HOP(_seg(t, 900, 1240))
            r, c = _lerp(P1[0], 0, h), _lerp(P1[1], 0, h)
        elif t < 1840:
            d = E(_seg(t, 1320, 1760))
            r, c = _lerp(0, LOOSE[2], d), _lerp(0, LOOSE[3], d)
        else:
            h = E_HOP(_seg(t, 1840, 2040))
            r, c = _lerp(LOOSE[2], row, h), _lerp(LOOSE[3], col, h)
        g.put(r, c, "┼" if t >= 300 else "+", s["accent"] if t >= 300 else s["muted"])
        readout = f"{c * 8},{r * 16}"
        if c + 2 + len(readout) < LOG_COL - 2:
            g.put(r, c + 2, readout, s["muted"])

    # The log: the newest five lines; the newest in the accent until the fade. Cleared at the end.
    if t < T - 200 and width >= LOG_COL + 26:
        lines = [text for at, text in LOG if at <= t][-LOG_LINES:]
        for i, text in enumerate(lines):
            newest = i == len(lines) - 1 and t < FADE
            g.put(1 + i, LOG_COL, f"› {text}", s["accent"] if newest else s["muted"])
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
