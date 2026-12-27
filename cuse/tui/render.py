"""Session log events drawn for a terminal with rich.

Everything is printed once, in order, and never redrawn: a step is one line (mark, plain-words
summary, time at the right), the plan is a compact row when it changes, what the model says is
dim, the end is one line of facts and the answer as markdown. The step in progress is not
printed here: status() gives its text for the live line the conversation draws.

The same Renderer replays a recorded log (live=False), which is how it is tested.
"""
from __future__ import annotations

import json
import re
import threading
import time

from rich.console import Console
from rich.markdown import Markdown
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from .. import summary
from .theme import Theme

STATUS = {"done": "Done", "doubted": "Doubted", "gave_up": "Gave up", "out_of_budget": "Out of budget",
          "stopped": "Stopped", "error": "Error"}
SHOWN_REMINDERS = {"budget", "stall", "resumed"}     # other reminders only with /verbose
TAIL_LINES = 6                                       # lines of a running command shown under the spinner
KEPT_LINES = 200                                     # lines of a running command kept for that
# Every escape sequence (colour too: the tail is plain text) and control character but \n \r \t.
_ESC = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)|\x1b[PX^_][^\x1b]*(?:\x1b\\|$)"
                  r"|\x1b[ -/]*[0-~]?|\x9b[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def plain(text: str) -> str:
    """Output text for a terminal line: no colour, no escape sequence, no control character."""
    return _ESC.sub("", text or "")


def tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return str(n)


def duration(seconds: float) -> str:
    s = int(round(seconds or 0))
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    return f"{m}m {s:02d}s" if m < 60 else f"{m // 60}h {m % 60:02d}m"


def money(usd: float) -> str:
    usd = usd or 0.0
    return f"${usd:.4f}" if usd < 0.01 else f"${usd:.3f}" if usd < 1 else f"${usd:.2f}"


def verified_words(v: str) -> str:
    v = v or ""
    if v == "yes":
        return "checked"
    if v == "unverified":
        return "not checked"
    if v.startswith("doubted"):
        return "doubted"
    return ""


def hard_breaks(text: str) -> str:
    """Keep the answer's own line breaks: two lines from the model stay two lines, not one
    paragraph. Code blocks are left alone."""
    out, fence = [], False
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fence = not fence
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if not fence and line.strip() and nxt.strip() and not line.endswith("  "):
            line += "  "
        out.append(line)
    return "\n".join(out)


def _args(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            v = json.loads(value)
            return v if isinstance(v, dict) else {}
        except ValueError:
            return {}
    return {}


def _first_line(text: str, n: int = 200) -> str:
    text = re.sub(r"</?data>", "", str(text or "")).strip()
    line = next((l.strip() for l in text.splitlines() if l.strip()), "")
    return summary.clip(line, n)


def _cost(model: str, usage: dict, at=None) -> float:
    try:
        from ..llm import cost
        from ..types import Usage
        return cost(model or "", Usage(int(usage.get("prompt", 0)), int(usage.get("cached", 0)),
                                       int(usage.get("completion", 0))), at)
    except Exception:
        return 0.0


class Renderer:
    def __init__(self, console: Console, theme: Theme, *, verbose: bool = False, live: bool = True):
        self.console, self.theme, self.verbose, self.live = console, theme, verbose, live
        self.plan: list[dict] | None = None
        self.reply_seconds: dict[str, float] = {}     # call id -> the model's time, on its first call
        self.calls: dict[str, tuple[str, dict]] = {}  # call id -> (name, args) not yet answered
        self.change: int | None = None                # a backup made for the next tool line
        self.ended = False
        self.shells: dict[str, dict] = {}             # call id -> a command's lines, while it runs
        self.shell_lock = threading.Lock()            # the messages come from tool threads
        self.shell_printed: set[str] = set()               # calls whose output was already printed (/verbose)
        self.last_answer = ""                         # the last run's answer, for /copy
        self.begin_run()

    # ---- the live line ----------------------------------------------------------------------

    def begin_run(self, now: float | None = None) -> None:
        self.started = now if now is not None else time.time()
        self.steps = 0
        self.cost = 0.0
        self.activity = "Thinking"
        self.waiting = False
        self.shells.clear()
        self.shell_printed.clear()
        self._stream_reset()

    def _stream_reset(self) -> None:
        self.streaming, self.streamed = "", ""
        self.reasoning_buf, self.reasoning_shown = "", False

    def status(self, now: float | None = None) -> tuple[str, str]:
        """(what is going on, "step 6 · 14s · $0.002") for the live line."""
        now = now if now is not None else time.time()
        sep = f" {self.theme.marks['sep']} "
        right = sep.join([f"step {max(self.steps, 1)}", duration(now - self.started), money(self.cost)])
        doing = "Waiting for your answer" if self.waiting else (self.streaming or self.activity)
        return doing, right

    def delta(self, d: dict) -> None:
        """One streamed piece of the reply (O1): the live line shows the last 60 characters of
        text or "calling <tool>"; with /verbose, reasoning is printed line by line as it comes."""
        kind, text = d.get("kind"), d.get("text") or ""
        if kind == "tool":
            self.streaming = f"calling {d.get('name') or 'a tool'}"
        elif kind == "text":
            self.streamed = (self.streamed + text)[-200:]
            self.streaming = " ".join(self.streamed.split())[-60:]
        elif kind == "reasoning" and self.verbose:
            self.reasoning_shown = True
            self.reasoning_buf += text
            *lines, self.reasoning_buf = self.reasoning_buf.split("\n")
            for line in lines:
                if line.strip():
                    self._indented(Text(line, style="muted italic"))

    def shell(self, m: dict) -> None:
        """One live-shell message (live_output.ShellStream): the command's output as it runs.
        Normal mode: the last lines show under the spinner (shell_tail) and are gone at the end,
        where the usual result line comes. /verbose: every finished line is printed as it arrives."""
        call = str(m.get("call") or "")
        out: list[str] = []
        with self.shell_lock:
            sh = self.shells.get(call)
            if sh is None:
                sh = self.shells[call] = {"command": "", "lines": [""], "cr": False, "done": False}
            if m.get("command"):
                sh["command"] = plain(str(m["command"])).replace("\n", " ")
            for tok in re.split(r"(\r\n|\n|\r)", plain(str(m.get("text") or ""))):
                if tok == "":
                    continue
                if tok == "\r":
                    sh["cr"] = True
                elif tok in ("\n", "\r\n"):
                    out.append(sh["lines"][-1])
                    sh["lines"].append("")
                    sh["cr"] = False
                else:
                    if sh["cr"]:
                        sh["lines"][-1], sh["cr"] = "", False
                    sh["lines"][-1] += tok
            del sh["lines"][:-KEPT_LINES]
            if m.get("done"):
                sh["done"] = True
                if sh["lines"][-1]:
                    out.append(sh["lines"][-1])
                self.shells.pop(call, None)               # replaced by the result line
            if self.verbose and (out or m.get("done")):
                self.shell_printed.add(call)
        if self.verbose:
            for line in out:
                self._indented(Text(line, style="muted"), indent=6)

    def shell_tail(self, width: int = 80) -> list[str]:
        """The last TAIL_LINES lines of the command that runs now, each cut to the console width."""
        with self.shell_lock:
            running = [sh for sh in self.shells.values() if not sh["done"]]
            if not running or self.verbose:               # /verbose prints them instead
                return []
            lines = [ln.replace("\t", "    ") for ln in running[-1]["lines"] if ln.strip()][-TAIL_LINES:]
        room = max(10, width - 6)
        ell = self.theme.marks.get("ellipsis", "...")
        return [ln if len(ln) <= room else ln[: room - 1] + ell for ln in lines]

    # ---- events -----------------------------------------------------------------------------

    def replay(self, events: list[dict]) -> None:
        for e in events:
            self.event(e)

    def event(self, e: dict) -> None:
        kind = e.get("type")
        handler = getattr(self, f"_on_{kind}", None)
        if handler:
            handler(e)
        elif self.verbose and kind not in ("start", "system"):
            self._note(f"{kind}")

    def _print(self, *things, **kw) -> None:
        self.console.print(*things, **kw)

    def _note(self, text: str, style: str = "muted") -> None:
        self._print(Padding(Text(f"{self.theme.marks['sep']} {text}", style=style), (0, 0, 0, 4)))

    def _row(self, mark: str, mark_style: str, text: Text, right: str = "") -> None:
        g = Table.grid(expand=True, padding=0)
        g.add_column(width=4, no_wrap=True)
        g.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        g.add_column(justify="right", no_wrap=True)
        g.add_row(Text(f"  {mark} ", style=mark_style), text, Text(f"  {right}" if right else "", style="muted"))
        self._print(g)

    def _indented(self, text: Text | str, style: str = "muted", indent: int = 4) -> None:
        t = text if isinstance(text, Text) else Text(text, style=style)
        self._print(Padding(t, (0, 0, 0, indent)))

    # start, system: nothing to show

    def _on_user(self, e: dict) -> None:
        # The person's own words: live, the conversation already shows what was typed.
        text = re.sub(r"^[^\n]*:\n", "", e.get("content", ""), count=1)
        if e.get("follow_up"):
            # The turn divider (docs/designs/conversation.md, 1): "-- Turn 2 . 14:05 --".
            when = time.strftime("%H:%M", time.localtime(e["t"])) if isinstance(e.get("t"), (int, float)) else ""
            label = f"Turn {e.get('turn') or ''}".strip() + (f" {self.theme.marks['sep']} {when}" if when else "")
            label += f" {self.theme.marks['sep']} effort {e['effort']}" if e.get("effort") else ""
            self._print(Text(f"── {label} ──", style="muted"))
            if not self.live:
                self._print(prompt_bar(summary.clip(text, 400), self.theme))
            self.ended = False
            self.begin_run(None if self.live else e.get("t"))
            return
        if e.get("from_person"):                    # a note sent while the run worked
            if not self.live:
                self._print(prompt_bar(summary.clip(text, 400), self.theme, note="note"))
            return
        self.ended = False                          # the goal message: a run begins
        self.begin_run(None if self.live else e.get("t"))

    def _on_hook(self, e: dict) -> None:
        m = self.theme.marks
        if e.get("blocked"):
            self._row(m["fail"], "warn", Text.assemble(("Blocked by a hook", ""),
                                                       (f"  {_first_line(e.get('reason', ''), 200)}", "muted")))
        elif e.get("error"):
            self._note(f"A hook failed ({e.get('on', '')}): {_first_line(e.get('error', ''), 200)}", "warn")
        elif self.verbose:
            self._note(f"hook {e.get('on', '')}: {summary.clip(e.get('run', ''), 80)}")

    def _on_unpriced(self, e: dict) -> None:        # the cost limit cannot count this model
        self._note(e.get("note", ""), "warn")

    def _on_mcp(self, e: dict) -> None:
        if not e.get("ok", True):
            self._note(f"MCP server {e.get('server', '')} did not start: "
                       f"{_first_line(e.get('error', ''), 200)}", "warn")
        elif self.verbose:
            self._note(f"MCP server {e.get('server', '')} started")

    def _on_assistant(self, e: dict) -> None:
        self.steps += 1
        self.cost += _cost(e.get("model", ""), e.get("usage") or {}, e.get("t"))
        message = e.get("message") or {}
        reasoning = message.get("reasoning_content")
        shown, rest = self.reasoning_shown, self.reasoning_buf
        self._stream_reset()
        if shown:                       # streamed already; only its unfinished last line is left
            if self.verbose and rest.strip():
                self._indented(Text(rest, style="muted italic"))
        elif self.verbose and reasoning:
            self._indented(Text(summary.clip(reasoning.strip(), 1200), style="muted italic"))
        content = (message.get("content") or "").strip()
        if content:
            self._indented(Text(content, style="muted"))
        calls = message.get("tool_calls") or []
        for i, c in enumerate(calls):
            fn = c.get("function") or {}
            self.calls[c.get("id", "")] = (fn.get("name", ""), _args(fn.get("arguments")))
            if i == 0:
                self.reply_seconds[c.get("id", "")] = float(e.get("seconds") or 0)
        first = next((self.calls[c.get("id", "")] for c in calls
                      if (c.get("function") or {}).get("name") not in ("update_plan",)), None)
        if first:
            self.activity = summary.ongoing(summary.summarize(first[0], first[1]).text)
        elif calls:
            self.activity = "Planning"
        else:
            self.activity = "Thinking"

    def _on_tool(self, e: dict) -> None:
        name = e.get("name", "")
        args = _args(e.get("args"))
        self.calls.pop(e.get("call_id", ""), None)
        seconds = float(e.get("seconds") or 0) + self.reply_seconds.pop(e.get("call_id", ""), 0.0)
        if self.calls:                                 # the next call of the same reply
            nxt = next(iter(self.calls.values()))
            self.activity = summary.ongoing(summary.summarize(nxt[0], nxt[1]).text)
        else:
            self.activity = "Thinking"
        if name == "update_plan" and e.get("ok"):
            self._plan(args.get("steps") or [])
            return
        if name == "finish" and e.get("ok"):
            return
        m = self.theme.marks
        s = summary.summarize(name, args, e.get("content"), e.get("data"))
        if not e.get("ok"):
            mark, style = m["fail"], "fail"
        elif e.get("changed") is False:
            mark, style = m["same"], "warn"
        else:
            mark, style = m["done"], "ok"
        text = Text(s.text)
        if s.detail:
            text.append(f"  {s.detail}", style="muted")
        self._row(mark, style, text, f"{seconds:.1f}s")
        diff = (e.get("data") or {}).get("diff") if isinstance(e.get("data"), dict) else None
        if e.get("ok") and isinstance(diff, dict) and diff.get("rows"):
            self._print(diff_view(diff, (e.get("data") or {}).get("path") or args.get("path") or "", self.theme))
        if not e.get("ok"):
            self._indented(_first_line(e.get("content", ""), 300))
        elif e.get("changed") is False:
            self._indented("changed nothing")
        if self.change is not None:
            self._indented(f"backed up first as change {self.change} {m['sep']} /undo puts it back")
            self.change = None
        if self.verbose:
            shown = json.dumps(args, ensure_ascii=False, default=str)
            self._indented(Text(summary.clip(shown, 400), style="muted"))
            result = re.sub(r"</?data>", "", str(e.get("content", ""))).strip()
            if result and e.get("call_id") not in self.shell_printed:          # streamed output was printed already
                self._indented(Text(summary.clip(result, 800), style="muted"), indent=6)

    def _plan(self, steps: list[dict]) -> None:
        if steps == self.plan:
            return
        self.plan = [dict(s) for s in steps]
        m = self.theme.marks
        self._print(Text.assemble(("  ", ""), (m["dot"], "accent"), (" Plan", "bold")))
        items = []
        for s in steps:
            status = s.get("status")
            if status == "done":
                items.append((m["done"], "ok", s.get("text", ""), "muted"))
            elif status == "in_progress":
                items.append((m["now"], "accent", s.get("text", ""), "bold"))
            else:
                items.append((m["todo"], "muted", s.get("text", ""), ""))
        row = Text("    ")
        for i, (mark, ms, text, ts) in enumerate(items):
            if i:
                row.append("    ")
            row.append(mark, style=ms)
            row.append(" " + text, style=ts)
        if row.cell_len <= self.console.width:
            self._print(row, no_wrap=True, overflow="ellipsis")
            return
        g = Table.grid(padding=(0, 1))
        g.add_column(width=5, justify="right", no_wrap=True)
        g.add_column(ratio=1)
        for mark, ms, text, ts in items:
            g.add_row(Text(mark, style=ms), Text(text, style=ts))
        self._print(g)

    def _on_approval(self, e: dict) -> None:
        m = self.theme.marks
        if e.get("verdict") == "allow" and e.get("relaxed"):     # free-mode.md: a relaxed rule let it through
            self._note(str(e.get("reason") or "[allowed]"))
            return
        if e.get("verdict") == "deny":
            text = Text("Refused: ")
            text.append(e.get("reason", "") or "the gate said no")
            self._row(m["fail"], "fail", text)
            return
        if e.get("verdict") == "ask" and "answer" in e:
            answer = e.get("answer") or "no"
            words = summary.ANSWER.get(answer, answer)
            text = Text(words, style="bold" if answer != "no" else "")
            reason = e.get("note") or e.get("reason") or ""
            if reason:
                text.append(f"  {reason}", style="muted")
            if answer == "no":
                self._row(m["fail"], "fail", text)
            else:
                self._row(m["done"], "accent", text)

    def _on_change(self, e: dict) -> None:
        self.change = e.get("n")

    def _on_reminder(self, e: dict) -> None:
        kinds = set(e.get("kinds") or [])
        if self.verbose or kinds & SHOWN_REMINDERS:
            what = summary.note_text(e)
            if "budget" in kinds:
                what = "Budget: " + _first_line(e.get("content", ""), 160)
            elif "stall" in kinds:
                what = "Stalled: " + _first_line(e.get("content", ""), 160)
            elif "resumed" in kinds:
                what = "Picked up where it stopped"
            self._note(what)

    def _on_strategy(self, e: dict) -> None:
        self._note(summary.progress_line(e))

    _on_workflow_progress = _on_strategy
    _on_criteria = _on_strategy
    _on_procedure = _on_strategy
    _on_route = _on_strategy

    def _on_verify(self, e: dict) -> None:
        if not e.get("ok"):
            self._indented(Text.assemble((f"{self.theme.marks['warn']} ", "warn"),
                                         ("The check did not agree: ", "warn"),
                                         (_first_line(e.get("reason", ""), 240), "muted")), indent=2)
        elif self.verbose:
            self._note(summary.note_text(e))

    def _on_compaction(self, e: dict) -> None:
        self._note(summary.note_text(e))

    _on_compaction_short = _on_compaction
    _on_retry = _on_compaction

    def _on_policy(self, e: dict) -> None:
        """Free mode, or a relaxed rule, said at run start (docs/designs/free-mode.md)."""
        self._note(str(e.get("note") or ""))

    def _on_end(self, e: dict) -> None:
        if e.get("completion"):
            self._note(e["completion"].replace("_", " "))
        self.ended = True
        self.calls.clear()
        m = self.theme.marks
        status = e.get("status", "")
        u = e.get("usage") or {}
        mark, style = ((m["done"], "ok") if status == "done" else
                       (m["same"], "warn") if status == "stopped" else (m["fail"], "fail"))
        facts = [STATUS.get(status, status.replace("_", " ").capitalize())]
        v = verified_words(e.get("verified", ""))
        if v:
            facts.append(v)
        facts.append(f"{e.get('steps', 0)} step{'' if e.get('steps') == 1 else 's'}")
        facts.append(duration(e.get("seconds", 0)))
        total = int(u.get("prompt", 0)) + int(u.get("completion", 0))
        if total:
            facts.append(f"{tokens(total)} tokens ({float(u.get('cache_hit', 0)):.0%} cached)")
        if u.get("cost") is not None:
            facts.append(money(float(u.get("cost") or 0)))
        line = Text()
        line.append(facts[0], style=f"bold {style}" if self.theme.accent else "bold")
        line.append("".join(f" {m['sep']} {f}" for f in facts[1:]), style="muted")
        self._print("")
        self._row(mark, style, line)
        answer = (e.get("answer") or "").strip()
        if answer:
            self.last_answer = answer           # /copy
        if answer:
            self._print(Padding(Markdown(hard_breaks(answer)), (0, 2, 0, 4)))
        doubt = e.get("verified", "")
        if doubt.startswith("doubted"):
            self._indented(Text(doubt, style="warn"))
        self._print("")


# ---- a file change as a diff (docs/designs/prompt-diffs-screens.md, 5) ---------------------------

DIFF_ROWS = 40                 # rows drawn before the rest folds
DIFF_COLOURS = {               # (removed background, removed text, added background, added text)
    False: ("#3a1418", "#ff8a8a", "#123222", "#7ed69a"),
    True: ("#fbe4e4", "#b42318", "#e1f3e6", "#1a7f37"),
}


def diff_view(diff: dict, path: str, theme: Theme, limit: int = DIFF_ROWS):
    """The header ("Updated path +a −r") and the rows: line numbers, the sign, the text, a red or
    green background across the full width; a gap between hunks is a "⋯" row."""
    rows = list(diff.get("rows") or [])
    colours = bool(theme.colours())
    del_bg, del_fg, add_bg, add_fg = DIFF_COLOURS[bool(theme.light)]
    added, removed = int(diff.get("added") or 0), int(diff.get("removed") or 0)
    minus = "−" if theme.unicode else "-"
    head = Text.assemble(("    ⎿ " if theme.unicode else "    > ", "muted"),
                         ("Created " if diff.get("new") else "Updated ", "muted"), (str(path), "bold"),
                         (f"  +{added}", add_fg if colours else "bold"),
                         (f" {minus}{removed}" if removed else "", del_fg if colours else "bold"))
    numbers = [n for r in rows for n in (r[1], r[2]) if isinstance(n, int)]
    width = max(3, len(str(max(numbers) if numbers else 1)))
    g = Table.grid(expand=True, padding=0)
    g.add_column(width=6, no_wrap=True)
    g.add_column(width=width + 1, justify="right", no_wrap=True)
    g.add_column(width=3, no_wrap=True)
    g.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    shown = rows[:limit]
    for kind, old, new, line in shown:
        if kind == "…":
            g.add_row("", Text("⋯" if theme.unicode else "...", style="muted"), "", "")
            continue
        no = new if kind == "+" else old
        if kind == " ":
            g.add_row("", Text(str(no or ""), style="muted"), Text("  "), Text(line))
            continue
        fg, bg = (add_fg, add_bg) if kind == "+" else (del_fg, del_bg)
        g.add_row("", Text(str(no or ""), style=fg if colours else "bold"), Text(f" {kind}", style=fg if colours else "bold"),
                  Text(line), style=f"on {bg}" if colours else None)
    left = len(rows) - len(shown) + int(diff.get("more") or 0)
    parts = [head, g]
    if left > 0:
        parts.append(Text(f"      {'…' if theme.unicode else '...'} {left} more line{'' if left == 1 else 's'}", style="muted"))
    from rich.console import Group
    return Group(*parts)


# ---- the person's own prompts, highlighted (prompt-diffs-screens.md, 7) --------------------------

def prompt_bar(text: str, theme: Theme, spans=(), note: str = ""):
    """A prompt the person sent: `› text` on a band of the design's dark purple (light: lavender)
    across the full width, the valid words in their colours (highlight.spans); mono: bold."""
    m = theme.marks
    line = Text(f"{m['prompt']} ", style="accent.b")
    body = Text(text, style="bold")
    for s, e, kind in spans or ():
        style = theme.tok(kind).replace("fg:", "")
        if style:
            body.stylize(style, s, e)
    line.append_text(body)
    if note:
        line.append(f"  {m['sep']} {note}", style="muted")
    panel = theme.panel()
    if panel is None:
        return line
    return Padding(line, (0, 1), style=f"on {panel[1]}", expand=True)
