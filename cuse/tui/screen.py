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
INTERRUPT, EOF = object(), object()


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
        return choice.chosen() if multi else choice.index

    def _end_pick(self, taken: bool) -> None:
        if self.picking:
            _, _, done, box = self.picking
            box["taken"] = taken
            done.set()

    # ---- the layout --------------------------------------------------------------------------

    def _header(self):
        from . import banner
        width = self.columns()
        scale = self.conv.settings.get("scale", 1)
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
            return [(theme.ptk("accent.b") or "bold", f"  {title}\n"), *choice.fragments(theme)]
        if self.conv.running:
            return self.conv._run_rows()
        return []

    def _marker(self):
        conv, theme = self.conv, self.conv.theme
        if conv.running:
            return conv._run_marker()
        shell = self.buffer.text.startswith("!")
        style = (theme.ptk("warn") or "bold") if shell else theme.ptk("accent.b")
        return [("", " "), (style, f"{theme.marks['prompt']} ")]

    def _status(self):
        return self.conv._status_frags(scrolled=self.below)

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

        middle = Condition(lambda: bool(screen.picking) or conv.running)
        body = HSplit([
            Window(FormattedTextControl(lambda: FormattedText(screen._header()), show_cursor=False),
                   dont_extend_height=True),
            Window(LogControl(), wrap_lines=False),
            ConditionalContainer(Window(FormattedTextControl(lambda: FormattedText(screen._middle())),
                                        dont_extend_height=True), filter=middle),
            Window(FormattedTextControl(lambda: FormattedText(window_module.rule(conv.theme, screen.columns()))),
                   height=1),
            Window(BufferControl(self.buffer, input_processors=[
                       BeforeInput(lambda: FormattedText(screen._marker())),
                       AppendAutoSuggestion(), Placeholder()]),
                   wrap_lines=True, dont_extend_height=True),
            Window(height=1),
            Window(FormattedTextControl(lambda: FormattedText(screen._status())), height=1),
        ], style=lambda: screen.base_style())
        root = FloatContainer(body, floats=[Float(xcursor=True, ycursor=True,
                                                  content=CompletionsMenu(max_height=8, scroll_offset=1))],
                              style=lambda: screen.base_style())
        kw = {}
        if pt_input is not None:
            kw["input"] = pt_input
        if pt_output is not None:
            kw["output"] = pt_output
        if (cursor := window_module.block_cursor()) is not None:
            kw["cursor"] = cursor
        return Application(layout=Layout(root, focused_element=self.buffer), key_bindings=self._keys(),
                           style=DynamicStyle(self._style), full_screen=True, mouse_support=True,
                           erase_when_done=True, **kw)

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
        return merge_key_bindings([load_key_bindings(), kb])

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
            self.app.run(pre_run=started)
        finally:
            sys.stdout, sys.stderr = out, err
        if thread.is_alive():                          # the window closed first (the terminal went)
            self.put(EOF)
            thread.join(2)
        if "error" in result:
            raise result["error"]
        return result.get("value")
