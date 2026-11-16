"""Colours and marks. One hue per colour-only theme.

Themes: amber (default, the wordmark's), ink (blue, the desktop app's), red, purple,
neon-red, neon-purple, neon-green, and mono (no colour). The single-hue themes keep their
respective hue for every terminal mark.
Marks fall back to ASCII when the output cannot encode them.
"""
from __future__ import annotations

from dataclasses import dataclass

from rich.theme import Theme as RichTheme

THEMES = {
    #        accent      shade (the wordmark's second step)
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
DEFAULT = "amber"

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
           "dot": "●", "sep": "·", "warn": "!", "ellipsis": "…", "spin": "·•●•"}
ASCII = {"done": "+", "fail": "x", "same": "-", "now": ">", "todo": "o", "prompt": ">",
         "dot": "*", "sep": "|", "warn": "!", "ellipsis": "...", "spin": "-\\|/"}


def can_encode(encoding: str | None, text: str = "✓✗–▸○›●·•█╗") -> bool:
    try:
        text.encode(encoding or "ascii")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


@dataclass
class Theme:
    name: str
    accent: str
    shade: str
    marks: dict
    unicode: bool

    def rich(self) -> RichTheme:
        """Named styles for rich. mono keeps emphasis but drops every colour."""
        mono = not self.accent
        status = STATUS_COLOURS.get(self.name, {"ok": "green", "fail": "red", "warn": "yellow"})
        return RichTheme({
            "accent": "bold" if mono else self.accent,
            "accent.b": "bold" if mono else f"bold {self.accent}",
            "shade": "dim" if mono else self.shade,
            "ok": "bold" if mono else status["ok"],
            "fail": "bold" if mono else status["fail"],
            "warn": "bold" if mono else status["warn"],
            "muted": "dim",
            "label": "dim",
        }, inherit=True)

    def ptk(self, name: str) -> str:
        """The same style as a prompt_toolkit style string."""
        mono = not self.accent
        status = STATUS_COLOURS.get(self.name, {"warn": "yellow"})
        return {
            "accent": "bold" if mono else f"fg:{self.accent}",
            "accent.b": "bold" if mono else f"fg:{self.accent} bold",
            "muted": "fg:ansibrightblack" if not mono else "",
            "warn": "bold" if mono else f"fg:{status['warn']}",
        }.get(name, "")


def make(name: str | None = None, encoding: str | None = "utf-8") -> Theme:
    name = name if name in THEMES else DEFAULT
    accent, shade = THEMES[name]
    uni = can_encode(encoding)
    return Theme(name, accent, shade, dict(UNICODE if uni else ASCII), uni)
