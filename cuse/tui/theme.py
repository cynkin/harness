"""Colours and marks. One accent per theme; green, red and amber only for the marks.

Themes: amber (default, the wordmark's), ink (blue, the desktop app's), mono (no colour).
Marks fall back to ASCII when the output cannot encode them.
"""
from __future__ import annotations

from dataclasses import dataclass

from rich.theme import Theme as RichTheme

THEMES = {
    #        accent      shade (the wordmark's second step)
    "amber": ("#E5A445", "#8C5F22"),
    "ink":   ("#6F9CF2", "#3A5A9C"),
    "mono":  ("", ""),
}
DEFAULT = "amber"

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
        return RichTheme({
            "accent": "bold" if mono else self.accent,
            "accent.b": "bold" if mono else f"bold {self.accent}",
            "shade": "dim" if mono else self.shade,
            "ok": "bold" if mono else "green",
            "fail": "bold" if mono else "red",
            "warn": "bold" if mono else "yellow",
            "muted": "dim",
            "label": "dim",
        }, inherit=True)

    def ptk(self, name: str) -> str:
        """The same style as a prompt_toolkit style string."""
        mono = not self.accent
        return {
            "accent": "bold" if mono else f"fg:{self.accent}",
            "accent.b": "bold" if mono else f"fg:{self.accent} bold",
            "muted": "fg:ansibrightblack" if not mono else "",
            "warn": "bold" if mono else "fg:ansiyellow",
        }.get(name, "")


def make(name: str | None = None, encoding: str | None = "utf-8") -> Theme:
    name = name if name in THEMES else DEFAULT
    accent, shade = THEMES[name]
    uni = can_encode(encoding)
    return Theme(name, accent, shade, dict(UNICODE if uni else ASCII), uni)
