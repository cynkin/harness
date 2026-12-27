"""The gate's "ask" and the agent's ask_user, answered in the terminal conversation.

The run thread calls ask() or ask_user(): a panel is printed and the thread waits. The
conversation's input line (on the main thread) answers with a key (1 to 4) or a line of text
through answer(). A stop, or no answer in limits.approval_seconds, is a "no" (no text for a
question): a question nobody answered is never a yes.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from typing import Callable

from rich.console import Console, Group
from rich.padding import Padding
from rich.text import Text

from .. import summary
from ..approve import Approver, normalise
from .theme import Theme

KEYS = {"1": "once", "2": "session", "3": "always", "4": "no",
        "y": "once", "s": "session", "a": "always", "n": "no"}
CHOICES = (("1", "once"), ("2", "this run"), ("3", "always"), ("4", "no"))
PANEL_WIDTH = 100


@dataclass
class Pending:
    kind: str                                   # approval | question
    done: threading.Event = field(default_factory=threading.Event)
    answer: str | None = None
    options: list = field(default_factory=list)  # the rows the arrow keys pick from (picker.Choice)
    values: list = field(default_factory=list)   # what each row answers
    multi: bool = False
    other: str = ""                             # a last row that opens the caret line for own words
    typing_hint: str = ""                       # what the caret line asks for then
    panel: object = None                        # the question drawn in its own panel (full screen)
    logged: bool = False                        # the panel was written into the log


OTHER_QUESTION = ("Type something else", "Type your answer below and press Enter")
OTHER_APPROVAL = ("No, tell it what to do instead", "Type what to do instead and press Enter: the call is refused")


def what(tool, args: dict) -> tuple[str, str]:
    """What the call would do, in plain words, and a second line (a command, a folder) or ""."""
    s = summary.summarize(tool.name, args)
    text = summary.imperative(s.text)
    second = s.detail or ""
    path = args.get("path") if isinstance(args, dict) else None
    if path and not second:
        folder = os.path.dirname(str(path))
        if folder:
            text = f"{text} in {folder}"
    elif not s.detail and tool.name not in summary.TABLE:
        second = summary.clip(", ".join(f"{k}={v}" for k, v in (args or {}).items()), 300)
    return text, second


class TuiApprover(Approver):
    def __init__(self, console: Console, theme: Theme, seconds: float = 300,
                 notify: Callable[[], None] | None = None):
        self.console, self.theme, self.seconds = console, theme, seconds
        self.notify = notify or (lambda: None)
        self.pending: Pending | None = None
        self.lock = threading.Lock()
        self.stopped = False
        # Full screen (prompt-diffs-screens.md, 6): the panel is drawn above the caret line while
        # it is open, and written into the log once it is answered.
        self.inline = False
        self._held = None

    # ---- the run thread asks

    def _panel(self, title: str, body: list) -> None:
        """The question with an amber bar down its left edge, no box
        (docs/designs/cli-site-design.md, "Steps and approvals")."""
        width = max(20, min(self.console.width - 2, PANEL_WIDTH) - 2)
        bar = Text(f"{self.theme.marks['bar']} ", style="needs")
        lines = []
        for part in [Text(title, style="needs.b"), *body]:
            for line in (part.wrap(self.console, width) if part.plain else [Text("")]):
                lines.append(Text.assemble(bar.copy(), line) if line.plain else Text(bar.plain.rstrip(), style="needs"))
        panel = Padding(Group(*lines), (1, 0, 0, 2))
        if self.inline:
            self._held = panel
        else:
            self.console.print(panel)

    def _log(self, p: Pending) -> None:
        """Write an inline panel into the log once: the history keeps the question."""
        with self.lock:
            if p.panel is None or p.logged:
                return
            p.logged = True
        self.console.print(p.panel)

    def panel(self):
        """The open question's panel while it waits, else None."""
        p = self.pending
        return p.panel if p is not None and not p.done.is_set() else None

    def _wait(self, kind: str, options=(), values=(), multi: bool = False, other=("", "")) -> str | None:
        with self.lock:
            if self.stopped:
                return None
            p = self.pending = Pending(kind, options=list(options), values=list(values), multi=multi,
                                       other=other[0], typing_hint=other[1], panel=self._held)
            self._held = None
        self.notify()
        answered = p.done.wait(max(0.0, self.seconds))
        self._log(p)
        with self.lock:
            if self.pending is p:
                self.pending = None
        self.notify()
        if not answered:
            self.console.print(Padding(Text(f"No answer in {int(self.seconds)} s: taken as no.",
                                            style="warn"), (0, 0, 0, 4)))
        return p.answer

    def ask(self, tool, args, decision) -> str:
        text, second = what(tool, args or {})
        body = [Text(text, style="bold")]
        if second:
            body.append(Text(second, style="muted"))
        reason = decision.reason or (decision.kind or "action").replace("_", " ")
        body.append(Text(reason))
        from ..app.approver import always_allowed, rule_line
        line = rule_line(decision)
        if line:
            body.append(Text(line, style="muted"))
        self.no_always = not always_allowed(decision)
        shown = [c for c in CHOICES if c[1] != "always" or not self.no_always]
        keys = Text()
        for i, (key, words) in enumerate(shown):
            if i:
                keys.append("   ")
            keys.append(key, style="needs.b")
            keys.append(f" {words}")
        body += [Text(""), keys]
        self._panel("Allow this?", body)
        return normalise(self._wait("approval", [w for _, w in shown], [k for k, _ in shown],
                                    other=OTHER_APPROVAL))

    def ask_user(self, question: str, options: list[str] | None = None, multi: bool = False) -> str:
        lines = [Text(str(question)), Text("")]
        if options:
            hint = ("Choose any: Space ticks rows, Enter takes them; or type your own answer."
                    if multi else "Choose one with the arrow keys and Enter, or type your own answer.")
            self._panel("The agent asks", lines + [Text(hint, style="muted")])
            values = [str(n) for n in range(1, len(options) + 1)]    # tools.core.chosen reads numbers
            return (self._wait("question", options, values, multi, other=OTHER_QUESTION) or "").strip()
        self._panel("The agent asks", lines + [Text("Type your answer and press Enter.", style="muted")])
        return (self._wait("question") or "").strip()

    # ---- the input line answers

    def choices(self) -> Pending | None:
        """The open approval or question when it offers rows to pick from."""
        p = self.pending
        return p if p is not None and p.options and not p.done.is_set() else None

    def waiting(self) -> str | None:
        """approval | question | None."""
        p = self.pending
        return p.kind if p else None

    def answer(self, value: str) -> bool:
        with self.lock:
            p = self.pending
            if p is None or p.done.is_set():
                return False
            said = KEYS.get(value, value) if p.kind == "approval" else value
            if p.kind == "approval" and said == "always" and getattr(self, "no_always", False):
                return False                # not offered for this one: an unseen answer is no answer
            p.answer = said
            p.done.set()
        self._log(p)                            # before the conversation says what was picked
        return True

    def stop(self) -> None:
        """The run is stopping: settle what is open with no answer, and ask nothing more."""
        with self.lock:
            self.stopped = True
            p = self.pending
            if p and not p.done.is_set():
                p.answer = None
                p.done.set()


class YesApprover(TuiApprover):
    """--yes: every approval is "once" without a panel (sandboxes and benches); questions still ask."""

    def ask(self, tool, args, decision) -> str:
        return "once"
