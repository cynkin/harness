"""Colours and marks.

The default theme, `cuse`, is the website's palette (docs/designs/cli-site-design.md): the
terminal's own text colour, a secondary grey, the violet accent, amber only when the person must
act, red only when something failed. It has a dark and a light set; `appearance` picks one
(auto asks the terminal). The background is never painted.

The older single-hue themes stay: amber (the earlier default), ink (blue), red, purple,
neon-red, neon-purple, neon-green, and mono (no colour).
Marks fall back to ASCII when the output cannot encode them.
"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass

from rich.theme import Theme as RichTheme

# The website's tokens (design-system/tokens/tokens.css). Text keeps the terminal's own colour.
PALETTE = {
    "dark":  {"accent": "#a98bff", "muted": "#9c919a", "needs": "#f0b44c", "fail": "#ff6b6b"},
    "light": {"accent": "#6d3fd6", "muted": "#6b5a67", "needs": "#8a5300", "fail": "#c22a2a"},
}

# Words the prompt colours (docs/designs/command-highlight.md, scheme A): a valid /command, one
# of its arguments, an @path that exists, a ! shell line. The app's --tok-* tokens match.
TOKENS = {
    "dark":  {"cmd": "#b77dff", "arg": "#7fa8ff", "file": "#2ee6c5", "shell": "#ff5fb0"},
    "light": {"cmd": "#6d3fd6", "arg": "#3d5fb8", "file": "#1f7a6c", "shell": "#a3416e"},
}
TOKEN_KINDS = ("cmd", "arg", "file", "shell")

# Panels drawn over the log (prompt-diffs-screens.md, 3 and 6): the list of options, the agent's
# question. Painted, so nothing under them shows through: (panel, chosen row).
PANELS = {"dark": ("#1b1620", "#2c2342"), "light": ("#efe8e0", "#e4d9f7")}

THEMES = {
    #        accent      shade (the wordmark's second step)
    "cuse":  (PALETTE["dark"]["accent"], PALETTE["dark"]["muted"]),   # the light set when light
    "amber": ("#E5A445", "#8C5F22"),
    "ink":   ("#6F9CF2", "#3A5A9C"),
    "red":   ("#FF6B6B", "#B42318"),
    # Electric violet stays legible on terminals with a pure-black background.
    "purple": ("#B66BFF", "#6D28D9"),
    "neon-red": ("#FF1744", "#D50000"),
    # Epic-card-inspired royal purple: saturated, but not lavender or electric magenta.
    "neon-purple": ("#A334E0", "#5A1683"),
    "neon-green": ("#39FF14", "#00A82A"),
    "mono":  ("", ""),
}
DEFAULT = "cuse"
APPEARANCES = ("auto", "dark", "light")

# The red and purple themes deliberately do not introduce green, amber, or another hue for
# success, failure, and warning states. The marks themselves still distinguish each state.
STATUS_COLOURS = {
    "red": {"ok": "#FF9A9A", "fail": "#E23D3D", "warn": "#FF7777"},
    "purple": {"ok": "#D9B8FF", "fail": "#9D4EDD", "warn": "#C084FC"},
    "neon-red": {"ok": "#FF8A9C", "fail": "#FF1744", "warn": "#FF5277"},
    "neon-purple": {"ok": "#CD85F4", "fail": "#7D239F", "warn": "#B94FEA"},
    "neon-green": {"ok": "#B9FF9E", "fail": "#39FF14", "warn": "#76FF03"},
}

UNICODE = {"done": "✓", "fail": "✗", "same": "–", "now": "▸", "todo": "○", "prompt": "›",
           "dot": "●", "sep": "·", "warn": "!", "ellipsis": "…", "spin": "·•●•", "bar": "▌"}
ASCII = {"done": "+", "fail": "x", "same": "-", "now": ">", "todo": "o", "prompt": ">",
         "dot": "*", "sep": "|", "warn": "!", "ellipsis": "...", "spin": "-\\|/", "bar": "|"}


def can_encode(encoding: str | None, text: str = "✓✗–▸○›●·•█╗▌") -> bool:
    try:
        text.encode(encoding or "ascii")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


# ---- light or dark --------------------------------------------------------------------------

def from_colorfgbg(value: str | None) -> bool | None:
    """COLORFGBG="15;0": the last field is the background's ANSI index; 7 and 15 are light."""
    last = (value or "").split(";")[-1].strip()
    return int(last) in (7, 15) if last.isdigit() else None


def from_osc11(reply: str) -> bool | None:
    """An OSC 11 reply, `ESC ] 11 ; rgb:RRRR/GGGG/BBBB`: light (True) or dark (False)."""
    m = re.search(r"rgb:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)", reply or "")
    if not m:
        return None
    r, g, b = (int(x, 16) / (16 ** len(x) - 1) for x in m.groups())
    return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5


def _answered(got: str) -> bool:
    return bool(re.search(r"\x1b\[\?[\d;]*c", got))


def query_terminal(timeout: float = 0.2) -> str:
    """Ask the terminal for its background (OSC 11), then for its attributes (DA1), and read
    until the DA1 answer: every VT terminal answers that one, so the read does not wait for a
    reply that will not come. "" when stdin or stdout is not a terminal, or on any trouble."""
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return ""
    except (AttributeError, ValueError):
        return ""
    query = "\x1b]11;?\x1b\\\x1b[c"
    got = ""
    deadline = time.monotonic() + timeout
    try:
        if os.name == "nt":
            import ctypes
            import msvcrt
            k32 = ctypes.windll.kernel32
            h = k32.GetStdHandle(-10)
            mode = ctypes.c_uint32()
            if not k32.GetConsoleMode(h, ctypes.byref(mode)):
                return ""
            k32.SetConsoleMode(h, (mode.value | 0x0200) & ~0x0006)   # VT input; no line, no echo
            try:
                sys.stdout.write(query)
                sys.stdout.flush()
                while time.monotonic() < deadline and not _answered(got):
                    if msvcrt.kbhit():
                        got += msvcrt.getwch()
                    else:
                        time.sleep(0.005)
            finally:
                k32.SetConsoleMode(h, mode.value)
        else:
            import select
            import termios
            import tty
            fd = sys.stdin.fileno()
            old = termios.tcgetattr(fd)
            try:
                tty.setcbreak(fd)
                sys.stdout.write(query)
                sys.stdout.flush()
                while not _answered(got):
                    left = deadline - time.monotonic()
                    if left <= 0 or not select.select([fd], [], [], left)[0]:
                        break
                    got += os.read(fd, 64).decode("latin-1")
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old)
    except Exception:
        pass
    return got


_DETECTED: bool | None = None


def detect_light() -> bool:
    """True when the terminal's background is light. Asked once a process; dark when unsure."""
    global _DETECTED
    if _DETECTED is None:
        light = from_colorfgbg(os.environ.get("COLORFGBG"))
        if light is None and os.environ.get("TERM") != "dumb":
            light = from_osc11(query_terminal())
        _DETECTED = bool(light)
    return _DETECTED


# ---- the theme ------------------------------------------------------------------------------

@dataclass
class Theme:
    name: str
    accent: str
    shade: str
    marks: dict
    unicode: bool
    light: bool = False

    @property
    def site(self) -> bool:
        """The website's palette: the wordmark takes the text colour, muted is a real grey."""
        return self.name == "cuse"

    def colours(self) -> dict:
        """accent, shade, muted, ok, fail, needs as colours; {} for mono."""
        if self.site:
            p = PALETTE["light" if self.light else "dark"]
            return {"accent": p["accent"], "shade": p["muted"], "muted": p["muted"],
                    "ok": p["accent"], "fail": p["fail"], "needs": p["needs"]}
        if not self.accent:
            return {}
        status = STATUS_COLOURS.get(self.name, {"ok": "green", "fail": "red", "warn": "yellow"})
        return {"accent": self.accent, "shade": self.shade, "muted": "", "ok": status["ok"],
                "fail": status["fail"], "needs": status["warn"]}

    def rich(self) -> RichTheme:
        """Named styles for rich. mono keeps emphasis but drops every colour."""
        c = self.colours()
        if not c:
            return RichTheme({"accent": "bold", "accent.b": "bold", "shade": "dim", "ok": "bold",
                              "fail": "bold", "warn": "bold", "needs": "bold", "needs.b": "bold",
                              "muted": "dim", "label": "dim", "mark": "bold"}, inherit=True)
        muted = c["muted"] or "dim"
        # The answer's markdown: rich's own inline code is cyan on black, a black block on a light
        # terminal. The site theme draws code, links and bullets in its palette instead.
        markdown = {"markdown.code": f"bold {c['accent']}", "markdown.link": c["accent"],
                    "markdown.link_url": f"underline {muted}", "markdown.item.bullet": muted,
                    "markdown.item.number": muted, "markdown.block_quote": muted,
                    "markdown.hr": muted} if self.site else {}
        return RichTheme({
            **markdown,
            "accent": c["accent"],
            "accent.b": f"bold {c['accent']}",
            "shade": c["shade"],
            "ok": c["ok"],
            "fail": c["fail"],
            "warn": c["needs"],
            "needs": c["needs"],
            "needs.b": f"bold {c['needs']}",
            "muted": muted,
            "label": muted,
            "mark": "bold" if self.site else c["accent"],      # the wordmark
        }, inherit=True)

    def tok(self, kind: str) -> str:
        """A prompt_toolkit style for a coloured word in the prompt: cmd, arg, file or shell.
        The cuse theme has a colour for each; other themes use their accent and shade; mono
        keeps bold and underline only."""
        if self.site:
            return f"fg:{TOKENS['light' if self.light else 'dark'][kind]}"
        if not self.accent:
            return {"cmd": "bold", "file": "underline"}.get(kind, "")
        return {"cmd": f"fg:{self.accent}", "arg": f"fg:{self.shade}",
                "file": f"fg:{self.shade} underline", "shell": f"fg:{self.shade}"}.get(kind, "")

    def panel(self) -> tuple[str, str] | None:
        """(panel, chosen row) background colours; None for mono (reverse video marks the row)."""
        return PANELS["light" if self.light else "dark"] if self.colours() else None

    def ptk(self, name: str) -> str:
        """The same style as a prompt_toolkit style string."""
        c = self.colours()
        if not c:
            return {"accent": "bold", "accent.b": "bold", "warn": "bold"}.get(name, "")
        return {
            "accent": f"fg:{c['accent']}",
            "accent.b": f"fg:{c['accent']} bold",
            "muted": f"fg:{c['muted']}" if c["muted"] else "fg:ansibrightblack",
            "warn": f"fg:{c['needs']}",
        }.get(name, "")


def make(name: str | None = None, encoding: str | None = "utf-8", appearance: str = "auto") -> Theme:
    """A theme by name. For `cuse`, appearance auto asks the terminal whether it is light."""
    name = name if name in THEMES else DEFAULT
    accent, shade = THEMES[name]
    light = False
    if name == "cuse":
        light = appearance == "light" or (appearance not in ("dark", "light") and detect_light())
        p = PALETTE["light" if light else "dark"]
        accent, shade = p["accent"], p["muted"]
    uni = can_encode(encoding)
    return Theme(name, accent, shade, dict(UNICODE if uni else ASCII), uni, light)
