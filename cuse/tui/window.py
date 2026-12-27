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


def rule(theme: Theme, width: int, kind: str | None = None) -> list[tuple[str, str]]:
    """One column short of the width: a line that fills the last column is marked as wrapping,
    and a terminal that re-wraps on resize would then break it over two rows. kind: the typed
    line's lead (highlight.lead), whose colour the rule takes; None keeps it grey."""
    style = theme.tok(kind) if kind else ""
    return [(style or theme.ptk("muted"), ("─" if theme.unicode else "-") * max(1, width - 1))]


def marker_style(theme: Theme, kind: str | None) -> str:
    """The caret's style: the lead's colour, else the accent."""
    return f"{theme.tok(kind)} bold".strip() if kind and theme.tok(kind) else theme.ptk("accent.b")


def message(theme: Theme, width: int, kind: str | None = None) -> list[tuple[str, str]]:
    """The idle prompt's message: the rule, then the caret line's marker, both in the colour of
    the typed line's lead (prompt-diffs-screens.md, 1)."""
    if kind is True:                                   # the older call: message(theme, width, shell)
        kind = "shell"
    kind = kind or None
    return [*rule(theme, width, kind), ("", "\n"), ("", " "), (marker_style(theme, kind), f"{theme.marks['prompt']} ")]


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
    rules = {**_style_rules(muted, accent), **token_rules(theme)}
    if bg:
        rules = {k: v.replace("bg:default", bg) for k, v in rules.items()}
    rules.update(menu_rules(theme, muted, accent))
    return Style.from_dict(rules)


def menu_rules(theme: Theme, muted: str, accent: str) -> dict:
    """The list of options painted solid, every row and its padding (prompt-diffs-screens.md, 3):
    the log under it never shows through. mono: reverse video for the chosen row."""
    panel = theme.panel()
    if panel is None:
        return {"completion-menu.completion.current": "reverse"}
    bg, on = (f"bg:{c}" for c in panel)
    return {
        "completion-menu": f"{bg} noreverse",
        "completion-menu.completion": f"{bg} fg:default",
        "completion-menu.completion.current": f"{on} noreverse {accent}",
        "completion-menu.meta.completion": f"{bg} {muted}",
        "completion-menu.meta.completion.current": f"{on} fg:default",
        "scrollbar.background": bg,
        "scrollbar.button": on,
        "question": bg,
        "question.rule": theme.ptk("accent") or "bold",
    }


def token_rules(theme: Theme) -> dict:
    """The prompt's coloured words (highlight.py): tok.cmd, tok.arg, tok.file, tok.shell."""
    from .theme import TOKEN_KINDS
    return {f"tok.{k}": theme.tok(k) for k in TOKEN_KINDS}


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


INDENT = "    "            # what Tab types when there is nothing to complete or take


def ctrl_backspace(data: str, vt_input: bool) -> bool:
    """Was this Backspace pressed with Ctrl? prompt_toolkit names both "c-h"; only the byte tells
    them apart, and the two kinds of input swap it: a terminal (and Windows' VT input) sends
    DEL for Backspace and ^H for Ctrl+Backspace, the old Windows console the other way round."""
    return data == ("\x08" if vt_input else "\x7f")


def _vt_input(app) -> bool:
    return getattr(app.input, "_use_virtual_terminal_input", True) is not False


def copy_to_clipboard(text: str, output=None) -> bool:
    """Put `text` on the system clipboard: the Windows clipboard on Windows, else OSC 52 (the
    terminal sets its clipboard; Windows Terminal, kitty, iTerm2, WezTerm and tmux do)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
            kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
            kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
            user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
            data = text.encode("utf-16-le") + b"\x00\x00"
            if not user32.OpenClipboard(None):
                return False
            try:
                user32.EmptyClipboard()
                handle = kernel32.GlobalAlloc(0x0002, len(data))          # GMEM_MOVEABLE
                ptr = kernel32.GlobalLock(handle)
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(handle)
                return bool(user32.SetClipboardData(13, handle))           # CF_UNICODETEXT
            finally:
                user32.CloseClipboard()
        except Exception:
            return False
    if output is None:
        return False
    import base64
    output.write_raw("\x1b]52;c;" + base64.b64encode(text.encode("utf-8")).decode("ascii") + "\x07")
    output.flush()
    return True


def add_editing_keys(kb, filter=None) -> None:
    """The editing keys people expect from any text box, on top of prompt_toolkit's Emacs set
    (Ctrl+←/→, Ctrl+Delete, Home/End, Shift+arrows select, Ctrl+W, Ctrl+U, Ctrl+K):
    Ctrl+Backspace deletes the word before the caret; Tab completes, takes the grey suggestion,
    or indents; Ctrl+Z undoes and Ctrl+Y redoes; Ctrl+C and Ctrl+X copy and cut a selection.
    Add these last: when two bindings match, prompt_toolkit uses the one added later."""
    from prompt_toolkit.filters import Always, Condition, has_selection
    from prompt_toolkit.key_binding.bindings.named_commands import get_by_name

    on = filter if filter is not None else Always()

    @kb.add("c-h", filter=on)                         # Backspace and Ctrl+Backspace
    def _(event):
        b = event.current_buffer
        if b.selection_state is not None:
            event.app.clipboard.set_data(b.cut_selection())
            return
        data = event.key_sequence[-1].data if event.key_sequence else ""
        if ctrl_backspace(data, _vt_input(event.app)):
            n = -(b.document.find_previous_word_beginning() or 0)
            b.delete_before_cursor(n or 1)
        else:
            get_by_name("backward-delete-char").call(event)

    @kb.add("tab", filter=on & ~has_selection)
    def _(event):
        b = event.current_buffer
        if b.complete_state or wants_menu(b.document.text_before_cursor):
            if not tab_complete(b):
                get_by_name("menu-complete").call(event)
        elif b.suggestion is not None and b.suggestion.text and b.document.is_cursor_at_the_end:
            b.insert_text(b.suggestion.text)
        else:
            b.insert_text(INDENT)

    @kb.add("s-tab", filter=on & ~has_selection)
    def _(event):
        b = event.current_buffer
        if b.complete_state:
            b.complete_previous()

    @kb.add("c-z", filter=on, save_before=lambda e: False)     # an undo step of its own would clear redo
    def _(event):
        event.current_buffer.undo()

    @kb.add("c-y", filter=on, save_before=lambda e: False)
    def _(event):
        event.current_buffer.redo()

    @kb.add("c-c", filter=on & has_selection)
    def _(event):
        data = event.current_buffer.copy_selection()
        event.app.clipboard.set_data(data)
        copy_to_clipboard(data.text, event.app.output)

    @kb.add("c-x", filter=on & has_selection)
    def _(event):
        data = event.current_buffer.cut_selection()
        event.app.clipboard.set_data(data)
        copy_to_clipboard(data.text, event.app.output)


def wants_menu(text: str) -> bool:
    """A slash command, one of its own arguments (commands.CHOICES) or an @path being typed:
    the only words the completer completes."""
    if text.startswith("/") and " " not in text:
        return True
    word = text.rsplit(None, 1)[-1] if text.strip() and not text[-1].isspace() else ""
    if word.startswith("@"):
        return True
    if word.startswith("/") and not text.startswith(("/", "!")) and text[-len(word) - 1:-len(word)].isspace():
        return True                             # a command later in a prompt: runs when the turn ends
    if text.startswith("/") and "\n" not in text:
        from .commands import CHOICES
        return text[1:].split(" ", 1)[0].lower() in CHOICES
    return False


def tab_complete(b) -> bool:
    """Tab, shell-style (docs/designs/command-highlight.md). A selected row is taken; else one
    match is taken; else several fill their longest common start. False: nothing was added, and
    the caller selects the first row (menu-complete) so the next Tab takes it."""
    st = b.complete_state
    if st and st.current_completion:
        take(b, st.current_completion)
        return True
    if st and st.completions:
        comps = list(st.completions)
    elif b.completer is not None:
        from prompt_toolkit.completion import CompleteEvent
        comps = list(b.completer.get_completions(b.document, CompleteEvent(completion_requested=True)))
    else:
        comps = []
    if not comps:
        return False
    if len(comps) == 1:
        take(b, comps[0])
        return True
    back = -comps[0].start_position
    if any(-c.start_position != back for c in comps):
        return False
    typed = b.document.text_before_cursor[len(b.document.text_before_cursor) - back:]
    common = os.path.commonprefix([c.text.lower() for c in comps])
    if len(common) <= len(typed):
        return False
    b.delete_before_cursor(back)
    b.insert_text(comps[0].text[:len(common)])
    return True


def take(b, completion) -> None:
    """Take a completion: a command with its own arguments gets a space and their menu; a
    folder keeps its / and lists what is in it."""
    b.apply_completion(completion)
    text = b.document.text_before_cursor
    if text.startswith("/") and " " not in text:
        from .commands import CHOICES, COMMANDS
        name = text[1:].lower()
        if name in CHOICES or (COMMANDS.get(name) or ("",))[0]:
            b.insert_text(" ")
            if name in CHOICES:
                b.start_completion(select_first=False)
    elif text.endswith("/") and text.rsplit(None, 1)[-1].startswith("@"):
        b.start_completion(select_first=False)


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
