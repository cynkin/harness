"""Milestones for long work (docs/designs/bridge.md, section 2): the state and its rules.

A long task is a list of milestones. Each has a check that is decided by code or by the
checker, never by the driver's say-so; a budget cut from the run's; and a ladder of things to
try when it is stuck. This module is the state machine and its file (`progress.json` in the
session folder). It runs nothing itself: the loop gives it `run_check` and tells it what
happened.

Not wired yet (left for Opus): make milestones from the plan in `Run.begin` / `update_plan`,
call `step()` per tool call, `try_close()` when the driver says a milestone is done, `stuck()`
on a stall or a failed check, compact at `closed_record()`, resume from `resume_point()`.
Built by the designing model on 17 Nov and only lightly checked, by the owner's choice.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import limits, platform_paths
from .replacing import WAITS, replace

FILE = "progress.json"
# What to try when a milestone is stuck, once each, in this order.
LADDER = ("again", "another_way", "advice", "replan", "person")
SAID = {
    "again": "Try the same thing once more, after looking at what is there now.",
    "another_way": "That way has failed twice. Do this milestone another way: a different tool, a script "
                   "in place of clicks, a different source.",
    "advice": "Ask for advice on this milestone before the next step.",
    "replan": "Make a new plan for this milestone and the ones after it. The milestones already closed stay closed.",
    "person": "Ask the person: say what was tried, what was seen, and what you need.",
}
CHECK_KINDS = ("file", "command", "question", "none")
MIN_SHARE = 5                                       # steps a milestone always gets


@dataclass
class Milestone:
    id: int
    text: str
    check: dict = field(default_factory=lambda: {"kind": "none"})
    state: str = "open"                             # open | doing | closed | skipped
    budget: int = 0                                 # steps it may use
    spent: int = 0
    rung: int = 0                                   # how far up the ladder it has gone
    evidence: str = ""                              # what the check saw when it closed
    record: str = ""                                # the short account kept after compaction
    failed_checks: int = 0


def valid_check(check) -> str:
    """"" when `check` is one the harness can run, else what is wrong with it."""
    if not isinstance(check, dict) or check.get("kind") not in CHECK_KINDS:
        return "a check is {\"kind\": \"file\" | \"command\" | \"question\" | \"none\", ...}"
    kind = check["kind"]
    if kind == "file" and not isinstance(check.get("path"), str):
        return "a file check names a `path` (and may give `contains`, `min_lines`, `parses`: csv | json)"
    if kind == "command" and not isinstance(check.get("run"), str):
        return "a command check gives `run`, a command that exits 0 when the milestone is met"
    if kind == "question" and not isinstance(check.get("ask"), str):
        return "a question check gives `ask`, a yes-or-no question about the result"
    return ""


def done_when(text: str) -> dict:
    """A plan step's done_when ("out.csv" or "out.csv contains Total") as a file check."""
    path, _, needle = str(text).strip().partition(" contains ")
    check = {"kind": "file", "path": path.strip().strip("\"'")}
    if needle.strip():
        check["contains"] = needle.strip().strip("\"'")
    return check


def file_check(check: dict, workdir) -> tuple[bool, str]:
    """A file check, decided here with no model: exists, contains, has enough lines, parses."""
    root = os.path.realpath(str(workdir))
    path = str(platform_paths.resolved(os.path.join(root, check["path"])))
    if os.path.commonpath([root, path]) != root:
        return False, "the file to check must be inside the working folder"
    if not os.path.isfile(path):
        return False, f"{check['path']} does not exist"
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError as e:
        return False, f"{check['path']} cannot be read ({type(e).__name__})"
    if not text.strip():
        return False, f"{check['path']} is empty"
    if "contains" in check and str(check["contains"]) not in text:
        return False, f"{check['path']} does not contain {str(check['contains'])[:60]!r}"
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if isinstance(check.get("min_lines"), int) and len(lines) < check["min_lines"]:
        return False, f"{check['path']} has {len(lines)} lines, and at least {check['min_lines']} are needed"
    if check.get("parses") == "json":
        try:
            json.loads(text)
        except ValueError:
            return False, f"{check['path']} is not valid JSON"
    if check.get("parses") == "csv":
        widths = {ln.count(",") for ln in lines}
        if len(widths) > 1 and "\"" not in text:
            return False, f"{check['path']} has rows with different numbers of columns"
    return True, f"{check['path']}: {len(lines)} lines"


class Progress:
    """The milestones of one session, kept in progress.json after every change."""

    def __init__(self, folder, total_steps: int = 60):
        self.path = Path(folder) / FILE
        self.total = int(total_steps)
        self.items: list[Milestone] = []
        self.log: list[dict] = []                   # what the ladder did, for the trace
        self.blocked = False                        # the run was told to finish if no tool can go on (blocked.py)
        self.unsaved = ""                           # why the last save failed, "" when it did not

    # -- making and loading

    @classmethod
    def load(cls, folder, total_steps: int = 60) -> "Progress":
        p = cls(folder, total_steps)
        try:
            data = json.loads(p.path.read_text(encoding="utf-8"))
            p.items = [Milestone(**m) for m in data.get("milestones", [])]
            p.total, p.log = int(data.get("total", total_steps)), list(data.get("log", []))
        except (OSError, ValueError, TypeError):
            p.items = []
        return p

    def save(self) -> None:
        """Write the file. A failure never ends the run: the milestones stay in memory, `unsaved` says
        why, and the next save writes all of them (without waiting again if the file is still refused).
        Only a run that stops before that resumes from an older file."""
        try:
            self._write(() if self.unsaved else WAITS)
            self.unsaved = ""
        except OSError as e:
            self.unsaved = f"{type(e).__name__}: {e.strerror or e}"

    def _write(self, waits) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"total": self.total, "milestones": [asdict(m) for m in self.items],
                                   "log": self.log[-200:]}, ensure_ascii=False, indent=1), encoding="utf-8")
        replace(tmp, self.path, waits)

    def set(self, steps: list[dict]) -> list[str]:
        """Make or remake the milestones from a plan: [{"text", "check"?}]. Closed milestones are
        kept as they are, by their text; the rest are replaced. Returns what was wrong with any
        check (those milestones get no check, which means the checker is asked)."""
        problems, closed = [], {m.text: m for m in self.items if m.state == "closed"}
        out = []
        for i, s in enumerate(steps, 1):
            text = str(s.get("text") or "").strip()
            if not text:
                continue
            if text in closed:
                m = closed[text]
                m.id = i
                out.append(m)
                continue
            check = s.get("check") or {"kind": "none"}
            wrong = valid_check(check)
            if wrong:
                problems.append(f"milestone {i}: {wrong}")
                check = {"kind": "none"}
            out.append(Milestone(i, text, check))
        self.items = out
        self._share()
        self.save()
        return problems

    def _share(self) -> None:
        """Split what is left of the run's steps over the open milestones, evenly, with a floor.
        One stuck milestone can then never spend the whole run."""
        open_ = [m for m in self.items if m.state in ("open", "doing")]
        if not open_:
            return
        left = max(0, self.total - sum(m.spent for m in self.items))
        each = max(limits.get(None, "milestones.min_share"), left // len(open_))
        for m in open_:
            m.budget = max(m.spent + limits.get(None, "milestones.min_share"), m.spent + each) if m.state == "doing" else each

    # -- the run tells it what happens

    def current(self) -> Milestone | None:
        for m in self.items:
            if m.state == "doing":
                return m
        for m in self.items:
            if m.state == "open":
                m.state = "doing"
                self.save()
                return m
        return None

    def step(self) -> str:
        """One tool call was made. Returns a line for the model when the milestone's budget is
        nearly or fully used, else ""."""
        m = self.current()
        if m is None:
            return ""
        m.spent += 1
        self.save()
        if m.spent >= m.budget:
            said = self.stuck(f"its {m.budget} steps are used up")
            m.budget = max(m.budget, m.spent + limits.get(None, "milestones.min_share"))   # one rung per spent share, not one per step
            self.save()
            return said
        if m.spent == m.budget - 2:
            return f"Milestone {m.id} has 2 steps left of its {m.budget}. Close it or say what blocks it."
        return ""

    def try_close(self, run_check, workdir) -> tuple[bool, str]:
        """The driver says the current milestone is done. It closes only if its check passes.
        `run_check(check) -> (ok, what was seen)` is the loop's: it runs a command check in the
        shell tool's own path (gate included) and puts a question to the checker; file checks are
        decided here."""
        m = self.current()
        if m is None:
            return True, "every milestone is closed"
        kind = m.check.get("kind", "none")
        if kind == "file":
            ok, seen = file_check(m.check, workdir)
        elif kind == "none":
            ok, seen = run_check({"kind": "question", "ask": f"Is this done, judging by what is there now: {m.text}?"})
        else:
            ok, seen = run_check(m.check)
        if not ok:
            m.failed_checks += 1
            self.save()
            line = f"Milestone {m.id} is not closed: {seen}."
            return False, line + (" " + self.stuck("its check failed twice") if m.failed_checks >= 2 else "")
        m.state, m.evidence = "closed", str(seen)[:300]
        self._share()                               # what it did not spend goes to the rest
        self.save()
        return True, f"Milestone {m.id} closed: {m.evidence}"

    def stuck(self, why: str) -> str:
        """The current milestone is stuck (a stall, a failed check, its budget). Returns the next
        rung's instruction; each rung is used once per milestone. A blocked run gets the fact only:
        a rung would send it on where the reminder says to finish."""
        m = self.current()
        if m is None:
            return ""
        if self.blocked:
            return f"Milestone {m.id} is stuck ({why})."
        rung = LADDER[min(m.rung, len(LADDER) - 1)]
        m.rung += 1
        if rung in ("another_way", "replan"):       # a new approach gets a little room to work
            m.budget = max(m.budget, m.spent + limits.get(None, "milestones.min_share"))
        self.log.append({"t": round(time.time(), 1), "milestone": m.id, "why": why, "rung": rung})
        self.save()
        return f"Milestone {m.id} is stuck ({why}). {SAID[rung]}"

    def skip(self, why: str) -> None:
        """The person, or a replan, dropped the current milestone."""
        m = self.current()
        if m:
            m.state, m.evidence = "skipped", str(why)[:300]
            self._share()
            self.save()

    # -- compaction and resuming

    def closed_record(self, m: Milestone, done: str, artefacts: list[str], learnt: str = "") -> str:
        """The short account that replaces a closed milestone's messages."""
        m.record = (f"Milestone {m.id} (closed): {m.text}\nDone: {done.strip()[:400]}\n"
                    + (f"Files: {', '.join(artefacts[:12])}\n" if artefacts else "")
                    + (f"Learnt: {learnt.strip()[:300]}\n" if learnt.strip() else "")
                    + f"Checked: {m.evidence}")
        self.save()
        return m.record

    def resume_point(self) -> dict:
        """What a resumed run starts from: the closed milestones' records and the next one."""
        nxt = next((m for m in self.items if m.state in ("doing", "open")), None)
        return {"records": [m.record or f"Milestone {m.id} (closed): {m.text}. Checked: {m.evidence}"
                            for m in self.items if m.state == "closed"],
                "next": nxt.id if nxt else None, "next_text": nxt.text if nxt else "",
                "left": sum(1 for m in self.items if m.state in ("doing", "open"))}

    def done(self) -> bool:
        return bool(self.items) and all(m.state in ("closed", "skipped") for m in self.items)

    def board(self) -> str:
        """The milestones as the model and the person see them."""
        mark = {"closed": "[x]", "doing": "[>]", "open": "[ ]", "skipped": "[-]"}
        return "\n".join(f"{mark[m.state]} {m.id}. {m.text}" + (f"  ({m.spent}/{m.budget} steps)" if m.state == "doing" else "")
                         for m in self.items)
