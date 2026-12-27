"""The app_*, screen_* and browser_* tools while the person has Control stopped (agent/native/stop.py)."""
from __future__ import annotations

from agent.native import stop

from ..types import Context, ToolResult


def unless_stopped(run):
    """A tool that works in windows or pages: it does nothing while the person has Control stopped and says so, also when the stop
    comes part way."""
    def wrapped(args: dict, ctx: Context) -> ToolResult:
        if stop.now():
            return ToolResult(f"Nothing was done: {stop.WHY}.", ok=False, changed=False)
        try:
            result = run(args, ctx)
        except stop.ControlStopped as e:
            stop.now()                  # control may have said it before this run had asked: the app then hears of it here
            return ToolResult(f"It ended part way: {e}. What was sent before may have arrived, so look before repeating it.", uncertain=True)
        if not result.ok and stop.now() and stop.WHY not in result.text:        # a failure that came of it says something else
            result.text += f"\nNothing more is done: {stop.WHY}."
        return result
    wrapped.held_by_stop = True
    return wrapped


def held(tool) -> ToolResult | None:
    """Asked before the gate: the refusal of a call to such a tool while the person has Control stopped, else None. So no window is read
    for the gate and nobody is asked about a call that would do nothing (issue 92)."""
    if getattr(tool.run, "held_by_stop", False) and stop.now():
        return ToolResult(f"Nothing was done: {stop.WHY}.", ok=False, changed=False)
    return None


def facts_unless_stopped(facts):
    """What the gate asks about a call, never read while the person has Control stopped: when the stop comes after `held`, the gate
    takes the error for a no."""
    if facts is None:
        return None

    def wrapped(args: dict, ctx: Context) -> dict:
        stop.refuse()
        return facts(args, ctx)
    return wrapped
