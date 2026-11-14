"""The finish check: does the answer meet the goal?

"Done" is not the driver's say-so. The checker role (a calibrated yes/no model) gets the
goal, the answer, the evidence, the plan and notes, and a fresh read of the surface the run
last touched, and answers yes or no. When no checker can be reached the run is accepted as
"unverified" rather than held hostage by an outage; the outcome records that.
"""
from __future__ import annotations

from .tools.core import render_plan
from .types import Context

try:
    from .llm import ProviderError
except Exception:                       # cuse.llm not there (yet): a stand-in with the same meaning
    class ProviderError(Exception):
        """Every model in a chain failed."""

SURFACE_CHARS = 4000
QUESTION = ("Is the goal fully met by the answer, with every value in the answer supported by "
            "the evidence, the notes or the surface as it is now?")
UNVERIFIED = "unverified"


def facts(goal: str, answer: str, evidence: str, ctx: Context) -> str:
    """What the checker is shown, as plain text."""
    parts = [f"Goal: {goal}", f"Answer: {answer}", f"Evidence: {evidence or '(none given)'}"]
    if ctx.state.get("plan"):
        parts.append("Plan:\n" + render_plan(ctx.state["plan"]))
    if ctx.state.get("notes"):
        parts.append("Notes:\n" + "\n".join(f"- {n}" for n in ctx.state["notes"]))
    read = ctx.state.get("surface_read")
    if read:
        try:
            surface = str(read() or "")
        except Exception as e:          # a closed tab, a gone window: say so, do not fail the check
            surface = f"(could not be read: {type(e).__name__}: {e})"
        if len(surface) > SURFACE_CHARS:
            surface = surface[:SURFACE_CHARS] + " ...(cut)"
        parts.append("Surface now:\n" + surface)
    return "\n\n".join(parts)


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
