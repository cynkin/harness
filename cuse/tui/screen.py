"""The full-screen window (docs/designs/cli-site-design.md, "The window", "Full screen").

One prompt_toolkit application holds the terminal's whole screen (the alternate screen) for the
conversation, laid out top to bottom: the header, pinned; the log, which scrolls; the run's
spinner rows or a list being picked; the rule and the caret line; a blank row; the status line,
pinned to the last row.

The application runs on the main thread; the conversation (Conversation._talk, the commands, the
waits of a run) runs on a thread of its own and reads the typed lines with Screen.read().

Everything printed goes to the log as what was printed (rich renderables, LogConsole), not as
text: a resize or a theme change draws the whole log again at the new width and in the new
colours. Each entry is rendered once per (width, theme) and kept.
"""
from __future__ import annotations

import io
import os
import queue
import sys
import threading
from typing import Callable

from rich.console import Console, ConsoleDimensions
from rich.text import Text

from . import window as window_module

# The site's page colours, painted when an appearance is chosen (cli-site-design.md).
PAINT = {"dark": ("#0c0a0e", "#f6f1ec"), "light": ("#fbf7f2", "#1e1320")}
WHEEL = 3                      # lines a wheel notch scrolls
BELOW_RULE = 4                 # under the caret line's rows: the blank row and the status line,
                               # then above them the rule and one blank row the menu never covers
INTERRUPT, EOF = object(), object()


def console_title(title: str | None = None) -> str | None:
    """Windows: set the console's title (SetConsoleTitleW), or with no title read it. Windows
    Terminal shows it on the tab; elsewhere, or on any trouble, nothing happens."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        k = ctypes.windll.kernel32
        if title is None:
            buf = ctypes.create_unicode_buffer(1024)
            k.GetConsoleTitleW(buf, 1024)
            return buf.value
        k.SetConsoleTitleW(title)
    except Exception:
        pass
    return None
# The tabbed screen over the log (prompt-diffs-screens.md, 6): command name, tab label.
PANE_TABS = (("usage", "Usage"), ("cost", "Cost"), ("context", "Context"), ("help", "Help"),
             ("commands", "Commands"))
SPIN_TITLE = "◐◓◑◒"                 # the cuse mark, turning (the app's half-filled circle)
_CAPTURE = threading.local()        # .box: a list a command's prints go to instead of the log


def capture(fn) -> list:
    """Run fn() with this thread's prints to the window's console caught; the entries printed."""
    box: list = []
    _CAPTURE.box = box
    try:
        fn()
    finally:
        _CAPTURE.box = None
    return box


def title_for(conv, tick: int = 0) -> str:
    """The terminal's title: `cuse` while idle, a spinner and the task while a run works."""
    if not getattr(conv, "running", False):
        return "cuse"
    goal = " ".join(str(getattr(getattr(conv, "session", None), "goal", "") or "").split())
    goal = goal if len(goal) <= 40 else goal[:39] + "…"
    return f"{SPIN_TITLE[tick % len(SPIN_TITLE)]} {goal or 'cuse'}"


# ---- the log ------------------------------------------------------------------------------------

class _Entry:
    __slots__ = ("objects", "kw")

    def __init__(self, objects, kw):
        self.objects, self.kw = objects, kw


def render_ansi(objects, kw, width: int, rich_theme, no_color: bool = False) -> str:
    """What console.print(*objects, **kw) writes at `width` columns, as ANSI text."""
    buf = io.StringIO()
    c = Console(file=buf, width=max(10, width), color_system="truecolor", force_terminal=True,
                legacy_windows=False, highlight=False, soft_wrap=False, no_color=no_color,
                theme=rich_theme, emoji=False)
    kw = {k: v for k, v in kw.items() if k != "end"}          # every entry ends its own line
    c.print(*objects, **kw)
    return buf.getvalue()


def to_lines(ansi: str) -> list[list[tuple[str, str]]]:
    """ANSI text as prompt_toolkit fragment lines."""
    from prompt_toolkit.formatted_text import ANSI, to_formatted_text
    from prompt_toolkit.formatted_text.utils import split_lines
    if ansi.endswith("\n"):
        ansi = ansi[:-1]
    return [list(line) for line in split_lines(to_formatted_text(ANSI(ansi)))]


class Log:
    """The entries printed, and their lines at the width and theme last drawn."""

    def __init__(self):
        self.entries: list[_Entry] = []
        self.lock = threading.Lock()
        self._key = None                  # (width, theme generation) the lines below are for
        self._lines: list = []
        self._done = 0                    # entries already in _lines

    def add(self, objects, kw) -> None:
        with self.lock:
            self.entries.append(_Entry(objects, kw))

    def clear(self) -> None:
        with self.lock:
            self.entries.clear()
            self._lines, self._done = [], 0

    def lines(self, width: int, generation: int, render: Callable[[_Entry, int], list]) -> list:
        with self.lock:
            if self._key != (width, generation):
                self._key, self._lines, self._done = (width, generation), [], 0
            for entry in self.entries[self._done:]:
                try:
                    self._lines.extend(render(entry, width))
                except Exception as e:                # one bad entry never stops the window
                    self._lines.append([("", f"(could not draw: {type(e).__name__})")])
            self._done = len(self.entries)
            return self._lines


class LogConsole(Console):
    """The conversation's console in the window: prints go to the log, sized to the log."""

    def __init__(self, screen: "Screen", theme):
        super().__init__(file=io.StringIO(), force_terminal=True, color_system="truecolor",
                         legacy_windows=False, highlight=False, soft_wrap=False)
        self.push_theme(theme)                    # pushed, so set_theme can pop it
        self._screen = screen

    @property
    def size(self) -> ConsoleDimensions:
        return ConsoleDimensions(self._screen.columns(), self._screen.rows())

    @size.setter
    def size(self, value) -> None:
        pass

    def print(self, *objects, **kw) -> None:          # noqa: A003 (rich's own name)
        if not objects:
            objects = ("",)
        box = getattr(_CAPTURE, "box", None)
        if box is not None:                         # a tab of the tabbed screen is being drawn
            box.append(_Entry(objects, kw))
            return
        self._screen.log.add(objects, kw)
        self._screen.added()

    def line(self, count: int = 1) -> None:
        for _ in range(count):
            self.print("")

    def clear(self, home: bool = True) -> None:
        self._screen.log.clear()
        self._screen.to_bottom()


class _Writer(io.TextIOBase):
    """sys.stdout and sys.stderr while the window is up: whole lines go to the log."""

    def __init__(self, screen: "Screen"):
        self.screen, self.buf = screen, ""

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.screen.log.add((Text.from_ansi(line),), {})
            self.screen.added()
        return len(s)

    def flush(self) -> None:
        pass


# ---- the screen ---------------------------------------------------------------------------------

class Screen:
    def __init__(self, conv, *, pt_input=None, pt_output=None):
        self.conv = conv
        self.log = Log()
        self.lines: "queue.Queue" = queue.Queue()
        self.generation = 0               # bumped on a theme change: every entry is drawn again
        self.top: int | None = None       # the log's first row shown; None follows the end
        self.log_height = 10
        self.below = 0                    # log rows under the view while scrolled up
        self.picking = None               # (title, Choice, Event, result box) while a list is offered
        self.pane = None                  # the tabbed screen: {"at", "entries", "top", "height"}
        self._title = None
        self._header_cache = None
        self.info = None                  # banner.Info, refreshed after every line
        self.app = self._build(pt_input, pt_output)

    # ---- sizes and drawing helpers ---------------------------------------------------------

    def columns(self) -> int:
        try:
            return self.app.output.get_size().columns
        except Exception:
            return 80

    def rows(self) -> int:
        try:
            return self.app.output.get_size().rows
        except Exception:
            return 24

    def invalidate(self) -> None:
        try:
            if self.app.is_running:
                self.app.invalidate()     # thread-safe: it schedules the redraw on the app's loop
        except Exception:
            pass

    def added(self) -> None:
        self.invalidate()

    def _render(self, entry: _Entry, width: int) -> list:
        no_color = bool(os.environ.get("NO_COLOR"))
        return to_lines(render_ansi(entry.objects, entry.kw, width, self.conv.theme.rich(), no_color))

    def theme_changed(self) -> None:
        self.generation += 1
        self._header_cache = None
        self.invalidate()

    def refresh_header(self) -> None:
        try:
            self.info = self.conv.info()
        except Exception:
            pass
        self._header_cache = None
        self.invalidate()

    # ---- scrolling ---------------------------------------------------------------------------

    def scroll(self, step: int) -> None:
        """step < 0 scrolls up (older lines), > 0 down."""
        n = len(self.log.lines(self.columns(), self.generation, self._render))
        last = max(0, n - self.log_height)
        top = (last if self.top is None else self.top) + step
        self.top = None if top >= last else max(0, top)
        self.invalidate()

    def to_top(self) -> None:
        self.top = 0
        self.invalidate()

    def to_bottom(self) -> None:
        self.top = None
        self.invalidate()

    # ---- what the logic thread calls ---------------------------------------------------------

    def read(self):
        """The next typed line (blocks). Ctrl+C on an empty idle line raises KeyboardInterrupt,
        Ctrl+D EOFError; the run's own markers (app._DONE and the rest) are returned as they are."""
        got = self.lines.get()
        if got is INTERRUPT:
            raise KeyboardInterrupt
        if got is EOF:
            raise EOFError
        return got

    def put(self, value) -> None:
        self.lines.put(value)

    def pick(self, title: str, choice, multi: bool = False):
        """Offer `choice` above the caret line and wait for Enter or Esc (from the logic thread)."""
        done, box = threading.Event(), {}
        self.picking = (title, choice, done, box)
        self.invalidate()
        done.wait()
        self.picking = None
        self.invalidate()
        if not box.get("taken"):
            return None
        from .picker import result_of
        return result_of(choice)

    # ---- the tabbed screen ---------------------------------------------------------------

    def open_pane(self, name: str) -> None:
        """Show the tabbed screen with `name`'s tab (usage, cost, context, help, commands)."""
        names = [n for n, _ in PANE_TABS]
        self.pane = {"at": names.index(name) if name in names else 0, "entries": None, "top": 0, "height": 10}
        self._fill_pane()

    def _fill_pane(self) -> None:
        """Draw the chosen tab: the command's own output, caught (on the calling thread)."""
        pane = self.pane
        if pane is None:
            return
        name = PANE_TABS[pane["at"]][0]
        from . import commands

        def work():
            commands.COMMANDS[name][2](self.conv, "")
        try:
            entries = capture(work)
        except Exception as e:                      # a tab that fails says so; the screen stays
            entries = [_Entry((Text(f"/{name} failed: {type(e).__name__}: {str(e)[:200]}", style="fail"),), {})]
        if self.pane is pane and PANE_TABS[pane["at"]][0] == name:
            pane["entries"], pane["top"] = entries, 0
        self.invalidate()

    def switch_pane(self, step: int) -> None:
        if self.pane is None:
            return
        self.pane["at"] = (self.pane["at"] + step) % len(PANE_TABS)
        self.pane["entries"] = None
        self.invalidate()
        threading.Thread(target=self._fill_pane, daemon=True, name="cuse-pane").start()

    def scroll_pane(self, step: int) -> None:
        if self.pane is not None:
            self.pane["top"] = max(0, self.pane["top"] + step)
            self.invalidate()

    def close_pane(self) -> None:
        self.pane = None
        self.invalidate()

    def _pane_lines(self, width: int) -> list:
        """The tab row, a blank row, then the tab's lines."""
        theme, pane = self.conv.theme, self.pane
        accent = theme.ptk("accent") or ""
        on = f"reverse {accent}".strip() if theme.colours() else "reverse"
        tabs: list = [("bold", " cuse  ")]
        for i, (_, label) in enumerate(PANE_TABS):
            tabs += [(on, f" {label} ") if i == pane["at"] else (theme.ptk("muted"), f" {label} "), ("", " ")]
        lines = [tabs, []]
        if pane["entries"] is None:
            lines.append([(theme.ptk("muted"), "  …")])
            return lines
        no_color = bool(os.environ.get("NO_COLOR"))
        for entry in pane["entries"]:
            try:
                lines += to_lines(render_ansi(entry.objects, entry.kw, width, theme.rich(), no_color))
            except Exception as e:
                lines.append([("", f"(could not draw: {type(e).__name__})")])
        return lines

    def prefill(self, text: str) -> None:
        """Put `text` on the caret line, the caret at its end (from any thread)."""
        def put():
            self.buffer.text = text
            self.buffer.cursor_position = len(text)
        try:
            self.app.loop.call_soon_threadsafe(put)
        except Exception:
            put()
        self.invalidate()

    def _end_pick(self, taken: bool) -> None:
        if self.picking:
            _, _, done, box = self.picking
            box["taken"] = taken
            done.set()

    # ---- the layout --------------------------------------------------------------------------

    def _header(self):
        from . import banner
        width = self.columns()
        scale = self.conv.settings.get("header_scale", banner.DEFAULT_SCALE)
        key = (width, self.generation, scale, id(self.info))
        if self._header_cache and self._header_cache[0] == key:
            return self._header_cache[1]
        info = self.info or self.conv.info()
        r = banner.window_header(info, self.conv.theme, width, scale=scale)
        lines = to_lines(render_ansi((r,), {}, width, self.conv.theme.rich(),
                                     bool(os.environ.get("NO_COLOR"))))
        out: list = []
        for i, line in enumerate(lines):
            out += line + ([("", "\n")] if i < len(lines) - 1 else [])
        self._header_cache = (key, out)
        return out

    def _middle(self):
        """The rows between the log and the rule: a list being picked, or the run's rows."""
        theme = self.conv.theme
        if self.picking:
            title, choice, _, _ = self.picking
            # a blank row under the list: it never touches the rule over the caret line
            return [(theme.ptk("accent.b") or "bold", f"  {title}\n"), *choice.fragments(theme), ("", "\n")]
        if self.conv.running:
            panel = self._question()
            if panel is not None:
                return self._question_frags(panel)
            return self.conv._run_rows()
        return []

    def _question(self):
        """The agent's open question or approval, drawn in its own panel (full screen)."""
        run = getattr(self.conv, "_run", None)
        approver = run.get("approver") if isinstance(run, dict) else None
        return approver.panel() if approver is not None and hasattr(approver, "panel") else None

    def _question_frags(self, panel) -> list:
        """A rule in the accent, the question, its rows, a blank row; the panel is painted."""
        theme, width = self.conv.theme, self.columns()
        out: list = [("class:question.rule", ("─" if theme.unicode else "-") * max(1, width - 1)), ("", "\n")]
        lines = to_lines(render_ansi((panel,), {}, width - 1, theme.rich(), bool(os.environ.get("NO_COLOR"))))
        while lines and not "".join(t for _, t in lines[0]).strip():
            lines.pop(0)                            # the panel's own top padding
        for line in lines:
            out += [*line, ("", "\n")]
        choice = self.conv._choice()
        if choice is not None:
            out += [("", "\n"), *choice.fragments(theme), ("", "\n")]
        return out

    def _marker(self):
        conv, theme = self.conv, self.conv.theme
        if conv.running:
            return conv._run_marker()
        return [("", " "), (window_module.marker_style(theme, self._lead()), f"{theme.marks['prompt']} ")]

    def _lead(self):
        """The typed line's lead kind: the rule and the caret take its colour."""
        try:
            return self.conv.lead(self.buffer.text)
        except Exception:
            return None

    def _status(self):
        if self.pane is not None:
            uni = self.conv.theme.unicode
            keys = ("←/→ switch · ↑/↓ scroll · Esc close" if uni else "Left/Right switch - Up/Down scroll - Esc close")
            return [("", " "), (self.conv.theme.ptk("muted"), keys)]
        return self.conv._status_frags(scrolled=self.below)

    def set_title(self) -> None:
        """The terminal's title (prompt-diffs-screens.md, 4), set when it changes."""
        import time
        title = title_for(self.conv, int(time.monotonic() * 4))
        if title != self._title:
            self._title = title
            try:
                self.app.output.set_title(title)        # OSC 2, for every terminal
            except Exception:
                pass
            console_title(title)                        # and the console's own, on Windows

    def base_style(self) -> str:
        """The window's own colours: painted only for the cuse theme with an appearance chosen."""
        theme, appearance = self.conv.theme, self.conv.settings.get("appearance", "auto")
        if theme.name == "cuse" and appearance in PAINT and theme.colours():
            bg, fg = PAINT[appearance]
            return f"bg:{bg} fg:{fg}"
        return ""

    def _style(self):
        paint = self.base_style()
        bg = paint.split()[0] if paint else None
        return window_module.style(self.conv.theme, bg=bg)

    def _build(self, pt_input, pt_output):
        from prompt_toolkit.application import Application
        from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
        from prompt_toolkit.buffer import Buffer
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.formatted_text import FormattedText
        from prompt_toolkit.history import FileHistory, InMemoryHistory
        from prompt_toolkit.layout import (ConditionalContainer, Float, FloatContainer, HSplit,
                                           Layout, Window)
        from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
        from prompt_toolkit.layout.menus import CompletionsMenu
        from prompt_toolkit.layout.processors import (AppendAutoSuggestion, BeforeInput,
                                                      Processor, Transformation)
        from prompt_toolkit.styles import DynamicStyle
        from . import commands

        conv, screen = self.conv, self
        history = InMemoryHistory()
        if conv.folder:
            try:
                conv.folder.mkdir(parents=True, exist_ok=True)
                history = FileHistory(str(conv.folder / "history"))
            except OSError:
                pass
        self.buffer = Buffer(history=history, completer=commands.Completer(conv),
                             complete_while_typing=window_module.completing(),
                             auto_suggest=AutoSuggestFromHistory(), multiline=True)

        class Placeholder(Processor):
            def apply_transformation(self, ti):
                if ti.lineno == 0 and not ti.document.text and not conv.running:
                    return Transformation(ti.fragments + [(conv.theme.ptk("muted"), window_module.PLACEHOLDER)])
                return Transformation(ti.fragments)

        class LogControl(FormattedTextControl):
            def __init__(self):
                super().__init__(text="", focusable=False, show_cursor=False)

            def preferred_height(self, width, max_available_height, wrap_lines, get_line_prefix):
                return 1                              # the log takes whatever the rest leaves

            def create_content(self, width, height):
                from prompt_toolkit.layout.controls import UIContent
                if screen.pane is not None:
                    if screen._question() is not None:   # a question waits: the conversation comes back
                        screen.pane = None
                    else:
                        lines = screen._pane_lines(width)
                        pane = screen.pane
                        pane["height"] = height
                        top = min(pane["top"], max(0, len(lines) - height))
                        pane["top"] = top
                        shown = lines[top:top + height]
                        return UIContent(get_line=lambda i: shown[i], line_count=len(shown), show_cursor=False)
                screen.log_height = height
                lines = screen.log.lines(width, screen.generation, screen._render)
                last = max(0, len(lines) - height)
                top = last if screen.top is None else min(screen.top, last)
                if screen.top is not None and top >= last:
                    screen.top = None
                shown = lines[top:top + height]
                screen.below = max(0, len(lines) - top - height)
                return UIContent(get_line=lambda i: shown[i], line_count=len(shown), show_cursor=False)

            def mouse_handler(self, mouse_event):
                from prompt_toolkit.mouse_events import MouseEventType
                if mouse_event.event_type == MouseEventType.SCROLL_UP:
                    screen.scroll(-WHEEL)
                    return None
                if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
                    screen.scroll(WHEEL)
                    return None
                return NotImplemented

        middle = Condition(lambda: (bool(screen.picking) or conv.running) and screen.pane is None)
        talk = Condition(lambda: screen.pane is None)
        body = HSplit([
            Window(FormattedTextControl(lambda: FormattedText(screen._header()), show_cursor=False),
                   dont_extend_height=True),
            Window(LogControl(), wrap_lines=False,
                   style=lambda: "dim" if screen.pane is None and screen._question() is not None else ""),
            ConditionalContainer(Window(FormattedTextControl(lambda: FormattedText(screen._middle())),
                                        dont_extend_height=True,
                                        style=lambda: "class:question" if screen._question() is not None else ""),
                                 filter=middle),
            ConditionalContainer(Window(FormattedTextControl(
                lambda: FormattedText(window_module.rule(conv.theme, screen.columns(), screen._lead()))),
                height=1), filter=talk),
            ConditionalContainer(caret := Window(BufferControl(self.buffer, lexer=conv._lexer(), input_processors=[
                       BeforeInput(lambda: FormattedText(screen._marker())),
                       AppendAutoSuggestion(), Placeholder()]),
                   wrap_lines=True, dont_extend_height=True), filter=talk),
            Window(height=1),
            Window(FormattedTextControl(lambda: FormattedText(screen._status())), height=1),
        ], style=lambda: screen.base_style())

        class AboveRule(Float):
            """The completion menu, always above the rule with a blank row between, however long
            the list (a cursor float goes under the caret when a short list fits there)."""

            @property
            def bottom(self):
                info = caret.render_info
                rows = info.window_height if info is not None else 1
                return rows + BELOW_RULE

            @bottom.setter
            def bottom(self, value):
                pass

        # across the whole width, painted: the log under the list never shows through
        root = FloatContainer(body, floats=[AboveRule(left=0, right=0,
                                                      content=CompletionsMenu(max_height=8, scroll_offset=1))],
                              style=lambda: screen.base_style())
        kw = {}
        if pt_input is not None:
            kw["input"] = pt_input
        if pt_output is not None:
            kw["output"] = pt_output
        if (cursor := window_module.block_cursor()) is not None:
            kw["cursor"] = cursor
        app = Application(layout=Layout(root, focused_element=self.buffer), key_bindings=self._keys(),
                          style=DynamicStyle(self._style), full_screen=True, mouse_support=True,
                          erase_when_done=True, **kw)
        app.before_render += lambda _app: screen.set_title()
        return app

    # ---- keys --------------------------------------------------------------------------------

    def _keys(self):
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
        from prompt_toolkit.key_binding.defaults import load_key_bindings
        from . import app as app_module
        from .approver import KEYS
        from .picker import VISIBLE

        conv, screen = self.conv, self
        kb = KeyBindings()
        picking = Condition(lambda: bool(screen.picking))
        running = Condition(lambda: conv.running)
        run_choice = Condition(lambda: conv.running and conv._choice() is not None)
        approval = Condition(lambda: bool(conv._run and conv._run["approver"].waiting() == "approval"))
        empty = Condition(lambda: not screen.buffer.text)

        def choice():
            return screen.picking[1] if screen.picking else conv._choice()

        # a list being picked (the commands) or the run's question and approval rows
        for key, step in (("up", -1), ("down", 1)):
            @kb.add(key, filter=picking | run_choice)
            def _(event, step=step):
                choice().move(step)
        for key, step in (("k", -1), ("j", 1), ("pageup", -VISIBLE), ("pagedown", VISIBLE)):
            @kb.add(key, filter=picking)
            def _(event, step=step):
                choice().move(step)
        for d in "123456789":
            @kb.add(d, filter=picking)
            def _(event, d=d):
                choice().jump(d)

        @kb.add("space", filter=picking | (run_choice & empty))
        def _(event):
            choice().toggle()

        @kb.add("escape", filter=picking, eager=True)
        @kb.add("c-c", filter=picking)
        def _(event):
            screen._end_pick(False)

        for key in KEYS:
            @kb.add(key, filter=approval & ~picking)
            def _(event, key=key):
                conv._run["approver"].answer(key)

        @kb.add("enter")
        def _(event):
            b = screen.buffer
            if screen.picking:
                screen._end_pick(True)
                return
            if b.complete_state and b.complete_state.current_completion:
                b.apply_completion(b.complete_state.current_completion)
                return
            if b.text.endswith("\\"):                  # a trailing backslash: a new line
                b.delete_before_cursor(1)
                b.insert_text("\n")
                return
            if conv.running and not b.text and conv._take_choice():
                return
            text = b.text
            if text.strip():
                b.append_to_history()
            b.reset()
            if text.strip():
                screen.to_bottom()
                screen.put(text)

        @kb.add("escape", "enter", filter=~picking)
        def _(event):
            screen.buffer.insert_text("\n")

        @kb.add("escape", "c-j", filter=~picking)          # Ctrl+Enter (Windows): queue it
        @kb.add("c-j", filter=~picking)                    # Ctrl+Enter in a VT terminal
        def _(event):
            b = screen.buffer
            text = b.text.strip()
            if not text:
                return
            b.append_to_history()
            b.reset()
            screen.to_bottom()
            screen.put(("/queue " + text) if conv.running else text)

        @kb.add("escape", filter=running & ~picking)
        def _(event):
            conv._stop()

        @kb.add("c-c", filter=~picking)
        def _(event):
            b = screen.buffer
            if conv.running:
                if conv._run and conv._run["stopping"]:
                    screen.put(app_module._LEAVE)
                else:
                    conv._stop()
            elif conv._shell_stop is not None and not conv._shell_stop.is_set() and conv._shell_busy:
                conv._shell_stop.set()                  # a !command running: stop it
            elif b.text:
                b.reset()
            else:
                screen.put(INTERRUPT)

        @kb.add("c-d", filter=~picking)
        def _(event):
            if not conv.running and not screen.buffer.text:
                screen.put(EOF)

        # the log
        @kb.add("pageup", filter=~picking)
        def _(event):
            screen.scroll(-max(1, screen.log_height - 2))

        @kb.add("pagedown", filter=~picking)
        def _(event):
            screen.scroll(max(1, screen.log_height - 2))

        @kb.add("c-home")
        def _(event):
            screen.to_top()

        @kb.add("c-end")
        def _(event):
            screen.to_bottom()

        window_module.add_keys(kb)
        window_module.add_editing_keys(kb, filter=~picking)
        return merge_key_bindings([load_key_bindings(), kb, self._pane_keys()])

    def _pane_keys(self):
        """The tabbed screen's keys, merged last so they win; while it is up nothing reaches the
        caret line."""
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.keys import Keys
        screen = self
        kb = KeyBindings()
        up = Condition(lambda: screen.pane is not None)

        @kb.add(Keys.Any, filter=up)
        def _(event):
            pass
        for key in ("c-h", "tab", "s-tab", "enter", "c-z", "c-y", "c-x", "c-d", "delete", "home", "end",
                    "c-left", "c-right", "c-w", "c-u", "c-k", "c-home", "c-end", "space"):
            kb.add(key, filter=up)(lambda event: None)
        for key, step in (("left", -1), ("right", 1)):
            kb.add(key, filter=up)(lambda event, step=step: screen.switch_pane(step))
        for key, step in (("up", -1), ("down", 1), ("k", -1), ("j", 1)):
            kb.add(key, filter=up)(lambda event, step=step: screen.scroll_pane(step))
        for key, sign in (("pageup", -1), ("pagedown", 1)):
            kb.add(key, filter=up)(lambda event, sign=sign: screen.scroll_pane(sign * max(1, screen.pane["height"] - 2)))
        for key in ("escape", "q", "c-c"):
            kb.add(key, filter=up, eager=True)(lambda event: screen.close_pane())
        return kb

    # ---- running it --------------------------------------------------------------------------

    def run(self, logic: Callable[[], object]):
        """Run the window on this thread and `logic` on its own; returns logic's result when it
        ends (the window closes then). sys.stdout and sys.stderr go to the log meanwhile."""
        result: dict = {}

        def work():
            try:
                result["value"] = logic()
            except BaseException as e:               # carried to the main thread
                result["error"] = e
            finally:
                try:
                    self.app.loop.call_soon_threadsafe(lambda: self.app.is_running and self.app.exit())
                except Exception:
                    pass

        thread = threading.Thread(target=work, daemon=True, name="cuse-conversation")
        out, err = sys.stdout, sys.stderr
        writer = _Writer(self)

        def started():
            thread.start()

        sys.stdout = sys.stderr = writer
        try:
            self.refresh_header()
            before = console_title()                    # given back when the window closes
            self.set_title()
            try:
                self.app.run(pre_run=started)
            finally:
                if before:
                    console_title(before)
        finally:
            sys.stdout, sys.stderr = out, err
        if thread.is_alive():                          # the window closed first (the terminal went)
            self.put(EOF)
            thread.join(2)
        if "error" in result:
            raise result["error"]
        return result.get("value")
