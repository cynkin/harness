"""The finish check: does the answer meet the goal?

"Done" is not the driver's say-so. The checker role (a calibrated yes/no model) gets the
goal, the answer, the evidence, the plan and notes, and a fresh read of the surface the run
last touched, and answers yes or no. When no checker can be reached the run is accepted as
"unverified" rather than held hostage by an outage; the outcome records that.

What it is shown is evidence the run cannot talk its way around: the head of a file the goal
names that the run read or wrote, else the run's last few tool results. Every part is capped
so the whole question stays under QUESTION_CHARS; a long answer or page never pushes the rest out.
"""
from __future__ import annotations

import json
from pathlib import Path

from .tools.core import render_plan
from .types import Context

try:
    from .llm import ProviderError
except Exception:                       # cuse.llm not there (yet): a stand-in with the same meaning
    class ProviderError(Exception):
        """Every model in a chain failed."""

SURFACE_CHARS = 4000
QUESTION_CHARS = 6000                   # the whole question: facts plus QUESTION
CAPS = {"goal": 600, "answer": 1500, "evidence": 1200, "plan": 500, "notes": 500}
FILE_CHARS = 700                        # the head of one file the goal names
FILES = 2
RESULT_CHARS = 300                      # one of the last tool results
RESULTS = 3
QUESTION = ("Is the goal fully met by the answer, with every value in the answer supported by "
            "the evidence, the notes or the surface as it is now?")
UNVERIFIED = "unverified"


def _cap(text, n: int) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[:n] + " ...(cut)"


def _named_files(goal: str, ctx: Context) -> list[str]:
    """The heads of files this run read or wrote (ctx.state["files_read"], kept by the file
    tools) whose name the goal contains: the file a "write X" goal asked for. A name is matched
    as it is, no reading of the goal's wording."""
    low = goal.lower()
    out = []
    for path in sorted(ctx.state.get("files_read") or ()):
        p = Path(path)
        if len(out) >= FILES or not p.name or p.name.lower() not in low:
            continue
        try:
            data = p.read_bytes()[:FILE_CHARS * 4]
            size = p.stat().st_size
        except OSError:
            continue                    # gone since: nothing to show
        if b"\0" in data:
            head = f"(a binary file, {size:,} bytes)"
        else:
            head = _cap(data.decode("utf-8", errors="replace"), FILE_CHARS)
        out.append(f"{p} ({size:,} bytes), its head:\n{head}")
    return out


def _last_results(ctx: Context) -> list[str]:
    """The run's last few tool results from the session log, newest last."""
    session = getattr(ctx, "session", None)
    try:
        events = session.events() if session is not None else []
    except Exception:
        return []
    tools = [e for e in events if e.get("type") == "tool" and e.get("name") != "finish"][-RESULTS:]
    return [f"{e.get('name')}({_cap(json.dumps(e.get('args') or {}, ensure_ascii=False), 120)}) -> "
            f"{'ok' if e.get('ok', True) else 'failed'}: {_cap(e.get('content'), RESULT_CHARS)}"
            for e in tools]


def facts(goal: str, answer: str, evidence: str, ctx: Context) -> str:
    """What the checker is shown, as plain text, under QUESTION_CHARS with the question."""
    parts = [f"Goal: {_cap(goal, CAPS['goal'])}", f"Answer: {_cap(answer, CAPS['answer'])}",
             f"Evidence: {_cap(evidence, CAPS['evidence']) or '(none given)'}"]
    if ctx.state.get("plan"):
        parts.append("Plan:\n" + _cap(render_plan(ctx.state["plan"]), CAPS["plan"]))
    if ctx.state.get("notes"):
        parts.append("Notes:\n" + _cap("\n".join(f"- {n}" for n in ctx.state["notes"]), CAPS["notes"]))
    if files := _named_files(goal, ctx):
        parts.append("Files the goal names, as they are now:\n" + "\n\n".join(files))
    elif results := _last_results(ctx):
        parts.append("The run's last tool results:\n" + "\n".join(results))
    read = ctx.state.get("surface_read")
    budget = QUESTION_CHARS - len(QUESTION) - len("\n\n".join(parts)) - 40
    if read and budget > 200:
        try:
            surface = str(read() or "")
        except Exception as e:          # a closed tab, a gone window: say so, do not fail the check
            surface = f"(could not be read: {type(e).__name__}: {e})"
        parts.append("Surface now:\n" + _cap(surface, min(SURFACE_CHARS, budget)))
    text = "\n\n".join(parts)
    return _cap(text, QUESTION_CHARS - len(QUESTION) - 10)


def check(goal: str, answer: str, evidence: str, ctx: Context, checker) -> tuple[bool, str]:
    """(ok, reason). ok with reason "unverified" when no checker could answer."""
    if checker is None:
        return True, UNVERIFIED
    try:
        yes, _confidence, reason = checker.yes_no(QUESTION, facts(goal, answer, evidence, ctx))
    except ProviderError:
        return True, UNVERIFIED
    if yes:
        return True, reason or "the checker agrees the goal is met"
    return False, reason or "the checker does not find the goal met by this answer and evidence"
