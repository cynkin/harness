"""Choosing from a list with the arrow keys (docs/designs/cli-site-design.md, "Choices").

Every list the terminal offers is picked the same way: ↑/↓ (or k/j) move, a digit jumps to that
row, Enter takes the row, Esc or Ctrl+C leaves without a choice. For several answers, Space
ticks a row and Enter takes the ticked ones (the row under the cursor when none is ticked).

Every list says whether it takes one row or any number ("Choose one", "Choose any"). A list may
end with an "other" row ("Type something else"): taking it hides the rows and the caret line takes
the person's own words; ↑ or ↓ brings the rows back.

Choice holds the state and draws it, so tests check it without a terminal. pick() runs it as a
small prompt_toolkit application under the log, for the commands (/model, /history, /theme,
/mode, /effort); the run's input line uses the same Choice for the agent's questions and for
approvals (app.Conversation._run_message).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .theme import Theme

VISIBLE = 10                    # rows shown at once; the list scrolls past this
OTHER = "other"                 # pick()'s answer when the "other" row was taken


@dataclass
class Choice:
    items: list[str]
    metas: list[str] = field(default_factory=list)
    index: int = 0
    multi: bool = False
    ticked: set = field(default_factory=set)
    other: bool = False             # the last row is "type something else"
    typing: bool = False            # that row was taken: the rows give way to the caret line
    typing_hint: str = "Type your answer below and press Enter"
    esc: str = "Esc leaves"

    def is_other(self, i: int | None = None) -> bool:
        """Is row i (the cursor's when None) the "other" row?"""
        return self.other and bool(self.items) and (self.index if i is None else i) == len(self.items) - 1

    def took_other(self) -> bool:
        """Enter would take the "other" row: it is under the cursor and nothing is ticked."""
        return self.is_other() and self.chosen() == [self.index]

    def move(self, step: int) -> None:
        if self.typing:                 # ↑ or ↓ while typing: back to the rows
            self.typing = False
            return
        if self.items:
            self.index = (self.index + step) % len(self.items)

    def jump(self, digit: str) -> bool:
        n = int(digit) - 1 if digit.isdigit() else -1
        if 0 <= n < len(self.items):
            self.index = n
            return True
        return False

    def toggle(self) -> None:
        if self.multi and not self.is_other():
            self.ticked ^= {self.index}

    def chosen(self) -> list[int]:
        """The picked rows, in list order."""
        return sorted(self.ticked) if self.multi and self.ticked else [self.index]

    def window(self, rows: int = VISIBLE) -> range:
        """The rows on screen: the cursor kept in view."""
        n = len(self.items)
        if n <= rows:
            return range(n)
        top = min(max(0, self.index - rows // 2), n - rows)
        return range(top, top + rows)

    def fragments(self, theme: Theme, indent: int = 4, rows: int = VISIBLE) -> list[tuple[str, str]]:
        """The list as prompt_toolkit fragments, one row a line: ▸ and the accent on the cursor,
        a tick box when several may be taken, the meta muted, the "other" row muted; under it
        "Choose one" or "Choose any" and the keys. No newline after the last line."""
        m = theme.marks
        cur = "▸ " if theme.unicode else "> "
        accent, muted = theme.ptk("accent.b") or "bold", theme.ptk("muted")
        if self.typing:
            back = "↑ back to the list" if theme.unicode else "Up: back to the list"
            return [(muted, " " * indent + f"  {self.typing_hint}   {back}")]
        width = max((len(i) for i in self.items), default=0)
        out: list[tuple[str, str]] = []
        shown = self.window(rows)
        if shown.start > 0:
            out.append((muted, " " * indent + f"  {m['ellipsis']} {shown.start} more above\n"))
        for i in shown:
            here = i == self.index
            box = ""
            if self.multi:
                box = "    " if self.is_other(i) else ("[x] " if i in self.ticked else "[ ] ")
            label = f"{box}{self.items[i]}"
            out.append(("", " " * indent))
            out.append((accent if here else (muted if self.is_other(i) else ""),
                        (cur if here else "  ") + label.ljust(width + len(box))))
            meta = self.metas[i] if i < len(self.metas) else ""
            if meta:
                out.append((muted, f"   {meta}"))
            out.append(("", "\n"))
        if shown.stop < len(self.items):
            out.append((muted, " " * indent + f"  {m['ellipsis']} {len(self.items) - shown.stop} more below\n"))
        keys = "↑↓ move" if theme.unicode else "Up/Down move"
        keys += "  Space ticks" if self.multi else ""
        out.append((accent, " " * indent + ("  Choose any" if self.multi else "  Choose one")))
        out.append((muted, f"   {keys}  Enter takes  {self.esc}"))
        return out


def result_of(choice: Choice):
    """What pick() returns for Enter: OTHER, the rows (multi) or the row."""
    if choice.took_other():
        return OTHER
    return choice.chosen() if choice.multi else choice.index


def key_bindings(choice: Choice, on_enter, on_leave, filter=None):
    """The picker's keys on a new KeyBindings. on_enter() / on_leave() are called with the event."""
    from prompt_toolkit.key_binding import KeyBindings
    kb = KeyBindings()
    kw = {"filter": filter} if filter is not None else {}

    for key, step in (("up", -1), ("down", 1), ("k", -1), ("j", 1), ("pageup", -VISIBLE), ("pagedown", VISIBLE)):
        @kb.add(key, **kw)
        def _(event, step=step):
            choice.move(step)

    for d in "123456789":
        @kb.add(d, **kw)
        def _(event, d=d):
            choice.jump(d)

    @kb.add("space", **kw)
    def _(event):
        choice.toggle()

    @kb.add("enter", **kw)
    def _(event):
        on_enter(event)

    @kb.add("escape", **kw)
    @kb.add("c-c", **kw)
    def _(event):
        on_leave(event)
    return kb


def pick(conv, title: str, items: list[str], metas: list[str] | None = None, current: int = 0,
         multi: bool = False, other: str = ""):
    """Show `items` above the caret line and let the person pick with the arrow keys. Returns the
    row (a list of rows when multi), None when they left with Esc, or OTHER when `other` (the
    last row's words, "Type something else") is given and that row was taken: the caller then
    asks for the words. The list is erased after; the caller says what was chosen."""
    if not items:
        return None
    from prompt_toolkit.application import Application
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.layout import HSplit, Layout, Window
    from prompt_toolkit.layout.controls import FormattedTextControl

    current = max(0, min(current, len(items) - 1))
    if other:
        items, metas = [*items, other], list(metas or [])[:len(items)]
    choice = Choice(list(items), list(metas or []), current, multi, other=bool(other))
    if getattr(conv, "screen", None) is not None:      # full screen: above the caret line
        return conv.screen.pick(title, choice, multi)
    theme = conv.theme

    def text():
        return FormattedText([("", "\n"), (theme.ptk("accent.b") or "bold", f"  {title}\n"),
                              *choice.fragments(theme)])

    def enter(event):
        event.app.exit(result=result_of(choice))

    def leave(event):
        event.app.exit(result=None)

    kw = {}
    if getattr(conv, "pt_input", None) is not None:
        kw["input"] = conv.pt_input
    if getattr(conv, "pt_output", None) is not None:
        kw["output"] = conv.pt_output
    app = Application(layout=Layout(HSplit([Window(FormattedTextControl(text, show_cursor=False),
                                                   dont_extend_height=True)])),
                      key_bindings=key_bindings(choice, enter, leave), full_screen=False,
                      erase_when_done=True, **kw)
    try:
        return app.run()
    except (KeyboardInterrupt, EOFError):
        return None
