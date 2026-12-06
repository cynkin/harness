"""The window's furniture (docs/designs/cli-site-design.md, "The window"): the rule and caret
line of the prompt, the status line under it, kitty-style keys for the suggestion and word
jumps, and the launcher that opens `cuse` in a Windows Terminal window of its own.

The pieces only build fragments and command lines; app.Conversation wires them into
prompt_toolkit, so tests check them without a terminal.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .theme import Theme

PLACEHOLDER = "Give this PC a goal  ·  / for commands  ·  ! for the shell"
PROMPT_ROWS = 4             # the rule, the caret line, the blank line, the status line
MENU_ROWS = 4               # rows kept for the completion menu while / or @ is typed
ENDED = ("done", "failed", "cancelled")


def model_name(spec: str) -> str:
    return spec.split(":", 1)[1] if ":" in spec else spec


def agents_label(tasks: dict) -> str:
    n = sum(1 for s in tasks.values() if s not in ENDED)
    return "no agents" if n == 0 else f"{n} agent{'' if n == 1 else 's'} running"


def status(theme: Theme, width: int, *, mode: str, model: str, effort: str, agents: str,
           running: bool = False, scrolled: int = 0) -> list[tuple[str, str]]:
    """The status line as prompt_toolkit fragments: the mode as a filled tab, model │ effort │
    agents, the keys on the right. Narrow: the tab and the model only. scrolled: the log's rows
    under the view while it is scrolled up (full screen), said in place of the keys."""
    uni = theme.unicode
    bar = " │ " if uni else " | "
    tab_style = f"reverse {theme.ptk('accent.b')}".strip() if theme.colours() else "reverse bold"
    muted = theme.ptk("muted")
    tab = [(tab_style, f" {mode} ")] if uni else [(theme.ptk("accent.b"), f"[{mode}]")]
    left = [("", " "), *tab, (muted, f"  {model_name(model)}")]
    if width >= 80:
        left += [(muted, f"{bar}effort {effort}{bar}{agents}")]
    keys = ("Esc stops  Ctrl+C twice leaves" if running else
            ("→ accepts  ↑ history  /help" if uni else "-> accepts  Up history  /help"))
    if scrolled:
        keys = f"{'↑' if uni else '^'} {scrolled} line{'' if scrolled == 1 else 's'} {'·' if uni else '-'} Ctrl+End"
    used = sum(len(t) for _, t in left)
    if width >= 80 and used + len(keys) + 2 <= width:
        left += [("", " " * (width - used - len(keys) - 1)), (muted, keys)]
    return left


def rule(theme: Theme, width: int) -> list[tuple[str, str]]:
    """One column short of the width: a line that fills the last column is marked as wrapping,
    and a terminal that re-wraps on resize would then break it over two rows."""
    return [(theme.ptk("muted"), ("─" if theme.unicode else "-") * max(1, width - 1))]


def message(theme: Theme, width: int, shell: bool = False) -> list[tuple[str, str]]:
    """The idle prompt's message: the rule, then the caret line's marker (amber while a `!`
    shell line is typed)."""
    style = (theme.ptk("warn") or "bold") if shell else theme.ptk("accent.b")
    marker = [(style, f"{theme.marks['prompt']} ")]
    return [*rule(theme, width), ("", "\n"), ("", " "), *marker]


def rows(length: int, width: int) -> int:
    """How many rows a line of `length` columns takes in a terminal `width` columns wide."""
    return max(1, -(-max(1, length) // max(1, width)))


def rewrapped_rows(old_width: int, new_width: int, before_cursor: int) -> int:
    """After a resize, the rows above the caret that prompt_toolkit does not know of: the rule and
    the caret line as the terminal re-wrapped them, less the rows it drew. A terminal that
    re-wraps (Windows Terminal) leaves the old rule behind otherwise."""
    if not old_width or new_width >= old_width:
        return 0
    rule_len, caret = old_width - 1, 3 + before_cursor
    return ((rows(rule_len, new_width) - rows(rule_len, old_width))
            + (rows(caret, new_width) - rows(caret, old_width)))


def follow_resize(app, drawn_width) -> None:
    """Wrap app._on_resize so it first moves up over the rows the terminal's re-wrap added.
    drawn_width() gives the width the prompt was last drawn at."""
    original = app._on_resize

    def on_resize():
        try:
            extra = rewrapped_rows(drawn_width(), app.output.get_size().columns,
                                   len(app.current_buffer.document.text_before_cursor))
            if extra > 0:
                app.output.cursor_up(extra)
        except Exception:
            pass
        original()
    app._on_resize = on_resize


def style(theme: Theme, bg: str | None = None):
    """prompt_toolkit styles for the placeholder, the suggestion, the menu and the status line
    (its default is reverse video; here it is drawn plain). bg: the painted background
    ("bg:#0c0a0e"), which the menu then takes in place of the terminal's own."""
    from prompt_toolkit.styles import Style
    muted, accent = theme.ptk("muted") or "fg:ansibrightblack", theme.ptk("accent.b") or "bold"
    rules = _style_rules(muted, accent)
    if bg:
        rules = {k: v.replace("bg:default", bg) for k, v in rules.items()}
    return Style.from_dict(rules)


def _style_rules(muted: str, accent: str) -> dict:
    return {
        "placeholder": muted,
        "auto-suggestion": muted,
        "bottom-toolbar": "noreverse",
        "bottom-toolbar.text": "noreverse",
        "completion-menu": "bg:default noreverse",
        "completion-menu.completion": "bg:default fg:default",
        "completion-menu.completion.current": f"bg:default noreverse {accent}",
        "completion-menu.meta.completion": f"bg:default {muted}",
        "completion-menu.meta.completion.current": f"bg:default {muted}",
        "scrollbar.background": "bg:default",
        "scrollbar.button": "bg:default",
    }


def next_word(text: str) -> str:
    """The suggestion's next word with the spaces before it: what Ctrl+→ takes."""
    i = len(text) - len(text.lstrip())
    while i < len(text) and not text[i].isspace():
        i += 1
    return text[:i]


def add_keys(kb) -> None:
    """kitty/fish-style keys on a KeyBindings: End and → take the whole suggestion (→ is
    prompt_toolkit's own), Ctrl+→ its next word or jumps a word, Ctrl+← jumps back a word."""
    from prompt_toolkit.filters import Condition

    @Condition
    def suggestion_at_end():
        from prompt_toolkit.application.current import get_app
        b = get_app().current_buffer
        return b.suggestion is not None and bool(b.suggestion.text) and b.document.is_cursor_at_the_end

    @kb.add("end", filter=suggestion_at_end)
    def _(event):
        b = event.current_buffer
        b.insert_text(b.suggestion.text)

    @kb.add("c-right")
    def _(event):
        b = event.current_buffer
        if b.suggestion is not None and b.suggestion.text and b.document.is_cursor_at_the_end:
            b.insert_text(next_word(b.suggestion.text))
            return
        b.cursor_position += b.document.find_next_word_ending() or 0

    @kb.add("c-left")
    def _(event):
        b = event.current_buffer
        b.cursor_position += b.document.find_previous_word_beginning() or 0


def wants_menu(text: str) -> bool:
    """A slash command or an @path being typed: the only words the completer completes."""
    if text.startswith("/") and " " not in text:
        return True
    word = text.rsplit(None, 1)[-1] if text.strip() and not text[-1].isspace() else ""
    return word.startswith("@")


def completing():
    """complete_while_typing only while wants_menu(): prompt_toolkit keeps rows free for the menu
    whenever completing while typing is on, which would leave a gap above the status line."""
    from prompt_toolkit.filters import Condition

    @Condition
    def on():
        from prompt_toolkit.application.current import get_app
        b = get_app().current_buffer
        return wants_menu(b.document.text_before_cursor)
    return on


def block_cursor():
    try:
        from prompt_toolkit.cursor_shapes import CursorShape
        return CursorShape.BLOCK
    except ImportError:                     # an older prompt_toolkit: the terminal's own caret
        return None


# ---- the launcher -------------------------------------------------------------------------------

def own_command(args: list[str]) -> list[str]:
    """The command line that runs `cuse args` again: the frozen cuse-cli.exe, or this Python."""
    if getattr(sys, "frozen", False) or Path(sys.executable).stem.lower().startswith("cuse-"):
        exe = Path(sys.executable)
        cli = exe.with_name("cuse-cli.exe")
        return [str(cli if cli.is_file() else exe), "cli", *args]
    return [sys.executable, "-m", "cuse", *args]


def launch_command(args: list[str], folder: Path, wt: str | None) -> list[str]:
    """`wt -w new --maximized --title cuse -d folder <cuse args>`; wt reads `;` as its own
    separator, so a `;` in an argument is escaped."""
    cmd = [a.replace(";", "\\;") for a in own_command(args)]
    return [wt, "-w", "new", "--maximized", "--title", "cuse", "-d", str(folder), *cmd]


def open_window(args: list[str], folder: Path | None = None) -> int:
    """`cuse window [args]`: open cuse in a new maximized Windows Terminal window (a console
    window when there is no Windows Terminal). Returns at once."""
    folder = Path(folder or Path.cwd()).resolve()
    wt = shutil.which("wt") if os.name == "nt" else None
    try:
        if wt:
            subprocess.Popen(launch_command(args, folder, wt), cwd=str(folder))
        elif os.name == "nt":
            subprocess.Popen(own_command(args), cwd=str(folder),
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
        else:
            print("cuse window opens a Windows Terminal window; here, run cuse in this terminal.",
                  file=sys.stderr)
            return 2
    except OSError as e:
        print(f"cuse window: could not start a window: {e}", file=sys.stderr)
        return 1
    return 0
