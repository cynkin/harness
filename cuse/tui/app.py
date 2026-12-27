"""The conversation: `cuse` in a terminal.

rich draws, prompt_toolkit reads. Output scrolls in the terminal's own scrollback; the only live
region is the line under it: the input prompt, and during a run the spinner line above it.

A run is loop.run on its own thread (as the desktop app runs one, cuse/app/runs.py). While it
goes the input line stays live: a typed line is a note the model reads before its next step (the
loop's inbox), keys 1 to 4 answer an approval, Esc or Ctrl+C stops the run and keeps the session,
Ctrl+C again leaves. After a run the next message continues the same session (a follow-up).
"""
from __future__ import annotations

import inspect
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from rich.console import Console
from rich.padding import Padding
from rich.text import Text

from .. import loop
from ..config import ignored_line
from ..live_output import ShellStream, known_keys
from ..session import Session
from . import banner as banner_module
from . import commands
from . import intro as intro_module
from . import theme as theme_module
from . import window as window_module
from . import bang
from . import highlight
from . import attach as attach_module
from .approver import KEYS, TuiApprover, YesApprover
from .render import Renderer

STOP_WAIT = 5.0          # seconds a stopping run gets to close what it opened, when leaving (run.stop_wait)


def _stop_wait() -> float:
    """[limits] run.stop_wait when the current config sets it, else STOP_WAIT."""
    from .. import limits
    cfg = limits.current()
    table = getattr(cfg, "limits", None)
    if isinstance(table, dict) and "run.stop_wait" in table:
        return float(limits.get(cfg, "run.stop_wait"))
    return STOP_WAIT
_DONE, _STOP, _LEAVE = object(), object(), object()


def supports_follow_up(run: Callable = loop.run) -> bool:
    try:
        return "follow_up" in inspect.signature(run).parameters
    except (TypeError, ValueError):
        return False


def enable_vt() -> None:
    """Windows consoles: turn on escape-sequence processing so colours draw (a no-op elsewhere)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        for n in (-11, -12):                 # stdout, stderr
            h = k.GetStdHandle(n)
            mode = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)
    except Exception:
        pass


class Settings:
    """The terminal's own settings (theme, appearance, banner, intro), kept in <home>/runs/terminal/settings.json."""

    def __init__(self, folder: Path | None):
        self.path = Path(folder) / "settings.json" if folder else None
        self.data = {"theme": theme_module.DEFAULT, "appearance": "auto", "banner": True, "intro": True,
                     "header_scale": banner_module.DEFAULT_SCALE}
        try:
            if self.path and self.path.is_file():
                self.data.update(json.loads(self.path.read_text(encoding="utf-8-sig")))   # a BOM too
        except (OSError, ValueError):
            pass
        # "scale" was saved with its old default (1) by every set(): it is not the person's choice,
        # and the header now starts at the hero run's size (cli-site-design.md, "The start").
        self.data.pop("scale", None)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value) -> None:
        self.data[key] = value
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        except OSError:
            pass


class Conversation:
    def __init__(self, cfg, *, workdir: Path | None = None, console: Console | None = None,
                 theme: str | None = None, verbose: bool = False, show_banner: bool | None = None,
                 pt_input=None, pt_output=None, run: Callable | None = None, patch: bool = True,
                 folder: Path | None = None, yes: bool = False, ticks: dict | None = None):
        self.cfg = cfg
        from .. import reload as reload_module
        self.cfg_base = reload_module.snapshot(cfg)        # reload.md: what was read from disk
        self.yes = yes                            # --yes: every approval is "once" (sandboxes)
        self.ticks = dict(ticks or {})            # --sign-ins / --admin / --bot-checks (cli.ticks)
        self.root = Path(cfg.root) / "runs" / "sessions"
        self.folder = folder if folder is not None else Path(cfg.root) / "runs" / "terminal"
        self.settings = Settings(self.folder)
        self.workdir = Path(workdir or (Path(cfg.root) / "work")).resolve()
        if console is None:
            enable_vt()
            console = Console(highlight=False, legacy_windows=False, soft_wrap=False)
        self.console = console
        self.terminal = console                   # the real terminal; console is the log's in the window
        self.theme = theme_module.make(theme or self.settings.get("theme"), console.encoding,
                                       self.settings.get("appearance", "auto"))
        console.push_theme(self.theme.rich())
        self.show_banner = self.settings.get("banner", True) if show_banner is None else show_banner
        self.verbose = verbose
        self.renderer = Renderer(console, self.theme, verbose=verbose, live=True)
        self.run_fn = run or loop.run
        self.follow_ups = supports_follow_up(self.run_fn)
        self.patch = patch
        self.pt_input, self.pt_output = pt_input, pt_output
        self.session: Session | None = None
        self.picked: list[str] = []              # ids of the last /sessions list, for /resume n
        self.totals = {"prompt": 0, "cached": 0, "completion": 0, "cost": 0.0, "runs": 0}
        self.running = False
        self.last_status = ""
        self._idle = None
        self._run_prompt = None
        self._run = None                          # the run's moving parts while it goes
        self._ctrl_c = 0.0
        self.told_ignored = False                 # the project file's ignored keys were said
        self.window = False                       # the full window: rule, caret line, status line
        self.tasks: dict = {}                     # background task id -> state, for the status line
        self.task_titles: dict = {}               # background task id -> title, for the status line
        self.attached: list = []                  # !command results for the next message (bang.py)
        self.files: list[str] = []                # /attach, /paste: files for the next message (attach.py)
        self.queued: list[str] = []               # /queue: requests sent when the run ends (steering.md)
        self._drawn_width = 0                     # the width the window prompt was last drawn at
        self.screen = None                        # the full-screen window while it is up (screen.py)
        self.full_screen: bool | None = None      # None: full screen whenever the output is a terminal
        self._shell_stop: threading.Event | None = None   # stops a !command (Ctrl+C in the window)
        self._shell_busy = False

    # ---- drawing ---------------------------------------------------------------------------

    def info(self) -> banner_module.Info:
        return banner_module.gather(self.cfg, self.workdir, self.session.id if self.session else "")

    def print_banner(self, full: bool = True, intro: bool = False) -> None:
        """The start screen. intro=True plays the hero run over the wordmark first, when the
        terminal and the settings allow it (docs/designs/cli-site-design.md)."""
        width = self.console.width
        if full and self.show_banner:
            if intro and intro_module.should_play(self.console, self.theme, self.settings.get("intro", True)):
                try:
                    intro_module.play(self.console, self.theme)
                    self.console.print(banner_module.banner(self.info(), self.theme, width, mark=False))
                    return
                except Exception:
                    pass                        # never let the intro stop a start
            self.console.print(banner_module.banner(self.info(), self.theme, width))
        else:
            self.console.print(Padding(banner_module.header(self.info(), self.theme), (1, 0, 1, 2)))

    def say(self, text, style: str = "muted", indent: int = 2) -> None:
        t = text if isinstance(text, Text) else Text(str(text), style=style)
        self.console.print(Padding(t, (0, 0, 0, indent)))

    def set_theme(self, name: str, appearance: str | None = None) -> None:
        if appearance:
            self.settings.set("appearance", appearance)
        self.console.pop_theme()
        self.theme = theme_module.make(name, self.terminal.encoding, self.settings.get("appearance", "auto"))
        self.console.push_theme(self.theme.rich())
        self.renderer.theme = self.theme
        self.settings.set("theme", self.theme.name)
        if self.screen is not None:               # the whole log and header again, in the new colours
            self.screen.theme_changed()

    def set_verbose(self, on: bool) -> None:
        self.verbose = self.renderer.verbose = on

    # ---- input -----------------------------------------------------------------------------

    def _session_kwargs(self) -> dict:
        kw = {}
        if self.pt_input is not None:
            kw["input"] = self.pt_input
        if self.pt_output is not None:
            kw["output"] = self.pt_output
        return kw

    def idle_prompt(self):
        if self._idle is None:
            from prompt_toolkit import PromptSession
            from prompt_toolkit.history import FileHistory, InMemoryHistory
            history = InMemoryHistory()
            if self.folder:
                try:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    history = FileHistory(str(self.folder / "history"))
                except OSError:
                    pass
            kw = dict(history=history, completer=commands.Completer(self), complete_while_typing=True,
                      key_bindings=self._idle_keys(), multiline=True,
                      prompt_continuation=lambda width, n, soft: " " * width, **self._session_kwargs())
            if self.window:
                from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
                from prompt_toolkit.formatted_text import FormattedText
                kw.update(message=lambda: FormattedText(self._idle_message()),
                          placeholder=FormattedText([(self.theme.ptk("muted"), window_module.PLACEHOLDER)]),
                          auto_suggest=AutoSuggestFromHistory(), erase_when_done=True,
                          complete_while_typing=window_module.completing(), reserve_space_for_menu=window_module.MENU_ROWS,
                          bottom_toolbar=self._status, style=window_module.style(self.theme),
                          prompt_continuation=lambda width, n, soft: " " * width)
                if (cursor := window_module.block_cursor()) is not None:
                    kw["cursor"] = cursor
            else:
                from prompt_toolkit.styles import DynamicStyle, Style
                kw["message"] = lambda: [(self.theme.ptk("accent.b"), f"{self.theme.marks['prompt']} ")]
                kw["style"] = DynamicStyle(lambda: Style.from_dict(window_module.token_rules(self.theme)))
            kw["lexer"] = self._lexer()
            self._idle = PromptSession(**kw)
            if self.window:
                window_module.follow_resize(self._idle.app, lambda: self._drawn_width)
        return self._idle

    def _lexer(self):
        """The prompt's coloured words: commands, their arguments, @paths, ! lines
        (docs/designs/command-highlight.md)."""
        from . import highlight
        paths = highlight.Paths(lambda: self.workdir)
        return highlight.Lexer(lambda name: commands.is_command(self, name),
                               lambda name: commands.choices(self, name), paths.exists)

    def _idle_message(self):
        """The window's rule and marker; keeps the width it was drawn at for window.follow_resize."""
        width = self._drawn_width = self._width()
        try:
            from prompt_toolkit.application.current import get_app
            kind = self.lead(get_app().current_buffer.text)
        except Exception:
            kind = None
        return window_module.message(self.theme, width, kind)

    def lead(self, text: str) -> str | None:
        """The typed line's lead kind, whose colour the rule and caret take
        (prompt-diffs-screens.md, 1); kept for the last text, as it is asked on every draw."""
        held = getattr(self, "_lead_held", None)
        if held and held[0] == text:
            return held[1]
        from . import highlight
        if getattr(self, "_lead_paths", None) is None:
            self._lead_paths = highlight.Paths(lambda: self.workdir)
        try:
            kind = highlight.lead(text, lambda n: commands.is_command(self, n),
                                  lambda n: commands.choices(self, n), self._lead_paths.exists)
        except Exception:
            kind = None
        self._lead_held = (text, kind)
        return kind

    def _width(self) -> int:
        if self.screen is not None:
            return self.screen.columns()
        try:
            from prompt_toolkit.application.current import get_app
            return get_app().output.get_size().columns
        except Exception:
            return self.console.width

    def _status(self):
        """The window's status line, under a blank line: mode, model, effort, agents."""
        from prompt_toolkit.formatted_text import FormattedText
        return FormattedText([("", "\n"), *self._status_frags()])

    def _status_frags(self, scrolled: int = 0) -> list:
        chain = self.cfg.chain("driver") if hasattr(self.cfg, "chain") else []
        effort = getattr(self, "effort", None)
        if not effort and hasattr(self.cfg, "effort_of"):
            effort = self.cfg.effort_of("driver")
        frags = window_module.status(
            self.theme, self._width(), mode=str(getattr(self.cfg, "mode", "ask")),
            model=chain[0] if chain else "no model set", effort=effort or "default",
            agents=self._tasks_label() + (
                f"{' │ ' if self.theme.unicode else ' | '}{len(self.attached)} shell output"
                f"{'' if len(self.attached) == 1 else 's'} attached" if self.attached else "") + (
                f"{' │ ' if self.theme.unicode else ' | '}{len(self.files)} file"
                f"{'' if len(self.files) == 1 else 's'} attached" if self.files else ""),
            running=self.running, scrolled=scrolled)
        return frags

    def _on_task(self, row: dict) -> None:
        """A background task changed (tasks.Board.on_task): the status line's agent count."""
        if isinstance(row, dict) and "id" in row:
            self.tasks[row["id"]] = row.get("state", "")
            if row.get("title"):
                self.task_titles[row["id"]] = str(row["title"])
            self._invalidate()

    def _tasks_label(self) -> str:
        """`2 tasks: first, second` while background tasks run (design: side-chats-forks-tasks 4)."""
        running = [i for i, s in self.tasks.items() if s not in window_module.ENDED]
        if not running:
            return window_module.agents_label(self.tasks)
        names = ", ".join(" ".join(self.task_titles.get(i, f"task {i}").split())[:28] for i in running[:3])
        more = f" +{len(running) - 3}" if len(running) > 3 else ""
        return f"{len(running)} task{'' if len(running) == 1 else 's'}: {names}{more}"

    def _idle_keys(self):
        from prompt_toolkit.key_binding import KeyBindings
        kb = KeyBindings()

        @kb.add("enter")
        def _(event):
            b = event.current_buffer
            if b.complete_state and b.complete_state.current_completion:
                b.apply_completion(b.complete_state.current_completion)
                return
            if b.text.endswith("\\"):                  # a trailing backslash: a new line
                b.delete_before_cursor(1)
                b.insert_text("\n")
                return
            b.validate_and_handle()

        @kb.add("escape", "enter")
        def _(event):
            event.current_buffer.insert_text("\n")

        if self.window:
            window_module.add_keys(kb)

        @kb.add("c-c")
        def _(event):
            b = event.current_buffer
            if b.text:
                b.reset()
            else:
                event.app.exit(exception=KeyboardInterrupt())

        window_module.add_editing_keys(kb)
        return kb

    def run_prompt(self):
        if self._run_prompt is None:
            from prompt_toolkit import PromptSession
            self._run_prompt = PromptSession(
                message=self._run_message, key_bindings=self._run_keys(), multiline=True,
                refresh_interval=0.12, erase_when_done=True,
                prompt_continuation=lambda width, n, soft: " " * width, **self._session_kwargs(),
                **({"bottom_toolbar": self._status, "style": window_module.style(self.theme)}
                   if self.window else {}))
        return self._run_prompt

    def _run_message(self):
        """The spinner line, then the input marker."""
        return [*self._run_rows(), ("", "\n"), *self._run_marker()]

    def _run_marker(self) -> list:
        """The input marker during a run: `1-4 ›` for an approval, `answer ›` for a question."""
        run, m = self._run, self.theme.marks
        waiting = run["approver"].waiting() if run else None
        marker = {"approval": "1-4 ", "question": "answer "}.get(waiting or "", "")
        return [(self.theme.ptk("accent.b"), f"{marker}{m['prompt']} ")]

    def _run_rows(self) -> list:
        """The spinner line, the running command's last lines and the offered rows (no newline
        after the last)."""
        r, m = self.renderer, self.theme.marks
        spin = m["spin"][int(time.monotonic() * 6) % len(m["spin"])]
        doing, right = r.status()
        run = self._run
        waiting = run and run["approver"].waiting()
        r.waiting = bool(waiting)
        if run and run["stopping"]:
            doing = "Stopping"
        width = self._width() if self.screen is not None else 80
        if self.screen is None:
            try:
                from prompt_toolkit.application.current import get_app
                width = get_app().output.get_size().columns
            except Exception:
                pass
        left = f"  {spin} {doing} {m['ellipsis']}"
        room = width - len(left) - len(right) - 3
        if room < 1:
            left = left[: max(8, width - len(right) - 6)] + m["ellipsis"]
            room = max(1, width - len(left) - len(right) - 3)
        accent, muted = self.theme.ptk("accent.b"), self.theme.ptk("muted")
        tail = [(muted, f"\n      {line}") for line in r.shell_tail(width)]
        choice = self._choice()
        # the rows, then a blank row: a list never touches the rule over the caret line
        rows = [("", "\n"), *choice.fragments(self.theme), ("", "\n")] if choice is not None else []
        return [(accent, left[:4]), ("", left[4:]), ("", " " * room), (muted, right), *tail, *rows]

    def _choice(self):
        """The open approval's or question's rows as a picker.Choice, kept while it is open; the
        "other" row last when the approver offers one."""
        run = self._run
        pending = run["approver"].choices() if run else None
        if pending is None:
            return None
        held = run.get("choice")
        if held is None or held[0] is not pending:
            from .picker import Choice
            other = getattr(pending, "other", "")
            choice = Choice(list(pending.options) + ([other] if other else []), multi=pending.multi,
                            other=bool(other), esc="Esc stops the run")
            if getattr(pending, "typing_hint", ""):
                choice.typing_hint = pending.typing_hint
            held = run["choice"] = (pending, choice)
        return held[1]

    def _take_choice(self) -> bool:
        """Enter on an empty line while rows are offered: answer with the picked rows. On the
        "other" row the rows give way to the caret line, which takes the person's words."""
        run, choice = self._run, self._choice()
        if choice is None:
            return False
        if choice.took_other():
            choice.typing = True
            self._invalidate()
            return True
        pending = run["choice"][0]
        values = [pending.values[i] for i in choice.chosen() if i < len(pending.values)]
        if not values:
            return False
        run["approver"].answer(",".join(values))
        picked = ", ".join(pending.options[i] for i in choice.chosen())
        self.say(Text.assemble((f"{self.theme.marks['prompt']} ", "accent"), (picked, "")), indent=4)
        return True

    def _run_keys(self):
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.key_binding import KeyBindings
        kb = KeyBindings()
        approval = Condition(lambda: bool(self._run and self._run["approver"].waiting() == "approval"))
        choosing = Condition(lambda: self._choice() is not None)
        from prompt_toolkit.application.current import get_app
        empty = Condition(lambda: not get_app().current_buffer.text)

        @kb.add("up", filter=choosing)
        def _(event):
            self._choice().move(-1)

        @kb.add("down", filter=choosing)
        def _(event):
            self._choice().move(1)

        @kb.add("space", filter=choosing & empty)
        def _(event):
            self._choice().toggle()


        for key in KEYS:
            @kb.add(key, filter=approval)
            def _(event, key=key):
                self._run["approver"].answer(key)

        @kb.add("escape")
        def _(event):
            self._stop()

        @kb.add("c-c")
        def _(event):
            if self._run and self._run["stopping"]:
                event.app.exit(result=_LEAVE)
            else:
                self._stop()

        @kb.add("c-d")
        def _(event):
            pass

        @kb.add("enter")
        def _(event):
            b = event.current_buffer
            if b.text.endswith("\\"):
                b.delete_before_cursor(1)
                b.insert_text("\n")
                return
            if not b.text and self._take_choice():   # the picked rows of an approval or question
                return
            text = b.text
            b.reset()
            if text.strip():
                event.app.exit(result=text)

        @kb.add("escape", "enter")
        def _(event):
            event.current_buffer.insert_text("\n")

        window_module.add_editing_keys(kb)
        return kb

    def _delta(self, d: dict) -> None:
        """A streamed piece of the reply: onto the spinner line (O1)."""
        self.renderer.delta(d)
        self._invalidate()

    def _shell(self, m: dict) -> None:
        """A live-shell message from a tool thread: the last lines of output under the spinner."""
        self.renderer.shell(m)
        self._invalidate()

    def _stop(self) -> None:
        run = self._run
        if not run or run["stopping"]:
            return
        run["stopping"] = True
        run["cancel"].set()
        run["approver"].stop()

    def _wake(self) -> None:
        """From the run thread: the run is over, end the input line."""
        if self.screen is not None:
            self.screen.put(_DONE)
            return
        p = self._run_prompt
        app = getattr(p, "app", None)
        loop_ = getattr(app, "loop", None)
        if app is not None and app.is_running and loop_ is not None:
            try:
                loop_.call_soon_threadsafe(self._exit_run_prompt)
            except RuntimeError:
                pass

    def _exit_run_prompt(self) -> None:
        app = getattr(self._run_prompt, "app", None)
        try:
            if app is not None and app.is_running:
                app.exit(result=_DONE)
        except Exception:
            pass

    def _invalidate(self) -> None:
        if self.screen is not None:
            self.screen.invalidate()
            return
        app = getattr(self._run_prompt, "app", None)
        try:
            if app is not None and app.is_running:
                app.invalidate()
        except Exception:
            pass

    # ---- a run -----------------------------------------------------------------------------

    def run(self, text: str | None, *, session: Session | None = None) -> str:
        """Run `text`: a new goal, a follow-up of the current session, or (text None and a loaded
        `session`) carry a stopped session on. Returns the outcome's status ("left" if the person
        left while it ran)."""
        follow = None
        if session is not None:
            self.session = session
            goal = session.goal
        elif self.session is not None and self.follow_ups:
            follow, goal = text, self.session.goal
            from .. import undo
            undo.auto_checkpoint(self.session, self.cfg, text)     # run.auto_checkpoint; /rewind n
        else:
            if self.session is not None:
                self.say("This loop cannot carry a session on yet; the message starts a new session.")
            self.session = Session.new(text, root=self.root, workdir=self.workdir)
            goal = text
        sess = self.session
        if (line := ignored_line(self.cfg)) and not self.told_ignored:
            self.told_ignored = True             # said once, at the first run start
            self.say(line, "warn")
        approver = (YesApprover if self.yes else TuiApprover)(
            self.console, self.theme, self.cfg.limit("approval_seconds"), notify=self._invalidate)
        approver.inline = self.screen is not None          # questions in their own panel (full screen)
        inbox: queue.Queue = queue.Queue()
        cancel = threading.Event()
        done = threading.Event()
        result: dict = {}
        self.renderer.live = True
        self.renderer.begin_run()
        sess.listener = self.renderer.event
        secrets: list = []                       # shared with the loop, which adds what the agent types
        output = ShellStream(self._shell, secrets=secrets, keys=known_keys(self.cfg))
        control: dict = {}                       # loop.Run.control: /compact puts its ask here
        boards: dict = {}                        # tasks.board puts the live Board here (/tasks stop n)
        kwargs = dict(config=self.cfg, approver=approver, session=sess,
                      state={"ask_user": approver.ask_user, "inbox": inbox, "on_delta": self._delta,
                             "on_output": output, "secrets": secrets, "control": control,
                             "on_task": self._on_task, "board_box": boards,
                             **getattr(self, "ticks", {})},
                      cancel=cancel, workdir=self.workdir)
        if follow is not None:
            kwargs["follow_up"] = follow
        if getattr(self, "effort", None) and "effort" in inspect.signature(self.run_fn).parameters:
            kwargs["effort"] = self.effort          # /effort: the driver's effort from now on

        def work():
            try:
                result["outcome"] = self.run_fn(goal, **kwargs)
            except BaseException as e:            # the loop's own errors end it; this is the rest
                result["error"] = e
            finally:
                done.set()
                self._wake()

        self._run = {"approver": approver, "inbox": inbox, "cancel": cancel, "stopping": False,
                     "control": control, "boards": boards}
        self.running = True
        thread = threading.Thread(target=work, daemon=True, name=f"run-{sess.id}")
        left = False
        with self._patched():
            thread.start()
            if self.screen is not None:
                read = self.screen.read
                threading.Thread(target=self._tick, args=(done,), daemon=True, name="cuse-spinner").start()
            else:
                prompt = self.run_prompt()
                read = lambda: prompt.prompt(pre_run=lambda: done.is_set() and self._exit_run_prompt())  # noqa: E731
            while not done.is_set():
                try:
                    got = read()
                except KeyboardInterrupt:
                    got = _STOP if not self._run["stopping"] else _LEAVE
                except EOFError:
                    got = None
                if got is _DONE or got is None:
                    continue
                if got is _STOP:
                    self._stop()
                elif got is _LEAVE:
                    self._stop()
                    left = True
                    break
                elif isinstance(got, str):
                    self._typed(got, approver, inbox)
            if left:
                thread.join(_stop_wait())
            else:
                thread.join()
        sess.listener = None
        self.running = False
        self._run = None
        if "error" in result:
            e = result["error"]
            self.say(Text(f"The run failed: {type(e).__name__}: {str(e)[:300]}", style="fail"))
            self.last_status = "error"
        outcome = result.get("outcome")
        if outcome is not None:
            u = outcome.usage or {}
            for k in ("prompt", "cached", "completion"):
                self.totals[k] += int(u.get(k, 0))
            self.totals["cost"] += float(u.get("cost", 0) or 0)
            self.totals["runs"] += 1
            self.last_status = outcome.status
        return "left" if left else self.last_status

    def _typed(self, text: str, approver: TuiApprover, inbox: queue.Queue) -> None:
        """A line typed while a run goes: an answer, a command, or a note for the model."""
        m = self.theme.marks
        waiting = approver.waiting()
        if waiting == "question":
            approver.answer(text.strip())
            self.say(Text.assemble((f"{m['prompt']} ", "accent"), (text.strip(), "")), indent=4)
            return
        if waiting == "approval":
            choice = self._choice()
            if choice is not None and choice.typing:
                # "No, tell it what to do instead": the note goes first, so the model reads it
                # at its next step, right after the "no".
                inbox.put({"text": text.strip(), "now": True})
                approver.answer("no")
                self.say(Text.assemble((f"{m['prompt']} ", "accent"), ("no: ", "muted"), (text.strip(), "")),
                         indent=4)
                return
            key = text.strip().lower()[:1]
            if key in KEYS:
                approver.answer(key)
            else:
                self.say("Answer with 1 once, 2 this run, 3 always or 4 no; to say what to do instead, "
                         "pick the last row first.", "warn", 4)
            return
        if text.strip().startswith("/"):
            commands.dispatch(self, text.strip())
            return
        if text.strip().startswith("!"):
            self.say(Text.assemble((f"{m['prompt']} ", "accent"), (text.strip(), "")), indent=2)
            self.shell(text.strip()[1:].strip(), note=True)
            return
        inbox.put(text.strip())
        from .render import prompt_bar
        self.console.print(prompt_bar(text.strip(), self.theme, self.spans(text.strip()),
                                      note="note: read when this plan step ends (/now sends it at once)"))

    def _tick(self, done: threading.Event) -> None:
        """The window's spinner and clock while a run goes (the run prompt's refresh_interval)."""
        while not done.wait(0.12):
            self._invalidate()

    def _patched(self):
        if not self.patch or self.screen is not None:
            import contextlib
            return contextlib.nullcontext()
        from prompt_toolkit.patch_stdout import patch_stdout
        return patch_stdout(raw=True)

    # ---- the whole conversation ------------------------------------------------------------

    def start_window(self) -> None:
        """The window's start (cli-site-design.md, "The window"): clear, play the run at full
        size, clear again, draw the small header, and put the prompt at the bottom."""
        self.window = True
        console = self.console
        if not console.is_terminal:
            self.print_banner(intro=True)
            return
        console.clear()
        if self.show_banner and intro_module.should_play(console, self.theme, self.settings.get("intro", True)):
            try:
                intro_module.play(console, self.theme)
            except Exception:
                pass                            # never let the intro stop a start
            console.clear()
        header = banner_module.window_header(self.info(), self.theme, console.width,
                                             scale=self.settings.get("header_scale", banner_module.DEFAULT_SCALE))
        console.print(header)
        used = len(console.render_lines(header, pad=False))
        console.print("\n" * max(0, console.height - used - window_module.PROMPT_ROWS - window_module.MENU_ROWS + 1), end="")

    def prefill(self, text: str) -> None:
        """Start the next caret line with `text` (a command waiting for its argument)."""
        if self.screen is not None:
            self.screen.prefill(text)
        else:
            self._prefill = text

    def _idle_read(self) -> str:
        text, self._prefill = getattr(self, "_prefill", ""), ""
        return self.idle_prompt().prompt(default=text)

    def _use_screen(self) -> bool:
        if self.full_screen is not None:
            return self.full_screen
        return bool(self.terminal.is_terminal and self.pt_input is None and self.pt_output is None)

    def converse(self, first: str | None = None, *, window: bool = False, history: bool = False) -> int:
        if window and self._use_screen():
            return self.converse_screen(first, history=history)
        if window:
            self.start_window()
        else:
            self.print_banner(intro=True)
        return self._talk(first, history, self._idle_read)

    def converse_screen(self, first: str | None = None, *, history: bool = False) -> int:
        """The full-screen window (cli-site-design.md, "Full screen"): the hero run plays on the
        alternate screen, then one application holds the screen and this conversation runs on a
        thread of its own."""
        from rich.console import Console as RichConsole
        from .screen import LogConsole, Screen
        self.window = True
        term = self.terminal
        if term.is_terminal and self.pt_output is None:
            term.file.write("\x1b[?1049h\x1b[H\x1b[2J")      # the alternate screen, for the run too
            term.file.flush()
            if self.show_banner and intro_module.should_play(term, self.theme, self.settings.get("intro", True)):
                try:
                    intro_module.play(term, self.theme)
                except Exception:
                    pass                                    # never let the intro stop a start
        screen = Screen(self, pt_input=self.pt_input, pt_output=self.pt_output)
        log = LogConsole(screen, self.theme.rich())
        self.screen, self.console, self.renderer.console = screen, log, log
        try:
            return screen.run(lambda: self._talk(first, history, self._screen_read))
        finally:
            self.screen, self.console, self.renderer.console = None, term, term
            if term.is_terminal and self.pt_output is None and isinstance(term, RichConsole):
                term.file.write("\x1b[?1049l")
                term.file.flush()

    def _screen_read(self) -> str:
        """The next typed line in the window; stale run markers are passed over."""
        self.screen.refresh_header()
        while True:
            got = self.screen.read()
            if isinstance(got, str):
                return got

    def _talk(self, first, history: bool, read) -> int:
        if history:
            commands.dispatch(self, "/history")
        if first:
            self.echo(first)
            if self.run(first) == "left":
                return 0
        while True:
            if self.queued:                       # /queue during the last run (steering.md)
                text = self.queued.pop(0)
                self.echo(text)
                if self.run(text) == "left":
                    break
                continue
            try:
                text = read()
            except KeyboardInterrupt:
                now = time.monotonic()
                if now - self._ctrl_c < 3:
                    break
                self._ctrl_c = now
                self.say("Ctrl+C again to leave.")
                continue
            except EOFError:
                break
            text = text.strip()
            if not text:
                continue
            if self.window:                       # the caret line was erased: the log keeps the words
                self.echo(text)
            if text.startswith("/"):
                if commands.dispatch(self, text) == "exit":
                    break
                continue
            if text.startswith("!"):
                self.shell(text[1:].strip())
                continue
            text, after = highlight.split_later(text, lambda n: commands.is_command(self, n))
            if not text:                          # only commands: run them now
                for name in after:
                    commands.dispatch(self, "/" + name)
                continue
            goal, self.attached = bang.attach(text, self.attached), []
            # multimodal.md 6: /attach, /paste and @path give the request the app's "Attached:" line.
            goal, self.files = attach_module.suffix(goal, self.files + attach_module.mentions(text, self.workdir)), []
            if self.run(goal) == "left":
                break
            for name in after:                    # "... and /compact after this": once the turn ends
                commands.dispatch(self, "/" + name)
        self.say("Bye.")
        return 0

    def shell(self, command: str, note: bool = False):
        """`!command`: run it, show the end of its output, and keep it for the agent: attached to
        the next message, or (note=True, during a run) sent at once as a note."""
        if not command:
            self.say("Type a command after ! to run it in the shell.", "warn")
            return None
        m = self.theme.marks
        self._shell_stop, self._shell_busy = threading.Event(), True
        try:
            result = bang.run(command, self.workdir, stop=self._shell_stop)
        finally:
            self._shell_busy = False
        shown, hidden = result.tail()
        if hidden:
            self.say(f"{m['ellipsis']} {hidden} lines above", indent=4)
        for line in shown:
            self.console.print(Padding(Text(line, style="muted", no_wrap=True, overflow="ellipsis"), (0, 0, 0, 4)))
        ended = ("stopped" if result.code is None else
                 "ok" if result.code == 0 else f"exit code {result.code}")
        tail = "sent to the agent" if note else "attached to your next message"
        self.say(Text.assemble((f"{result.shell} {m['sep']} {ended} {m['sep']} {result.seconds:.1f}s {m['sep']} ",
                                "muted" if result.code == 0 else "warn"), (tail, "muted")), indent=4)
        if note and self._run is not None:
            self._run["inbox"].put("I ran this in the shell:\n" + result.for_model())
        else:
            self.attached.append(result)
        self._invalidate()
        return result

    def echo(self, text: str) -> None:
        """A line the person sent, highlighted in the history (prompt-diffs-screens.md, 7)."""
        from .render import prompt_bar
        self.console.print(prompt_bar(text, self.theme, self.spans(text)))

    def spans(self, text: str) -> list:
        """The coloured words of `text`, as the prompt colours them (highlight.spans)."""
        from . import highlight
        if getattr(self, "_lead_paths", None) is None:
            self._lead_paths = highlight.Paths(lambda: self.workdir)
        try:
            return highlight.spans(text, lambda n: commands.is_command(self, n),
                                   lambda n: commands.choices(self, n), self._lead_paths.exists)
        except Exception:
            return []

    def once(self, goal: str | None, session: Session | None = None) -> int:
        """`cuse "goal"` in a terminal: the same drawing, one run, then exit."""
        self.print_banner(full=False)
        if session is not None:
            self.echo(session.goal)
            self.console.print(Padding(Text(f"resuming {session.id}", style="muted"), (0, 0, 0, 2)))
            self.run(None, session=session)
        else:
            self.echo(goal or "")
            # multimodal.md 6: `cuse "what is in @shot.png"` attaches the file as the app would.
            self.run(attach_module.suffix(goal or "", attach_module.mentions(goal or "", self.workdir)) if goal else goal)
        return 0 if self.last_status == "done" else 1
