"""What side chats and /compact spend, counted toward the spend limit (compaction-next.md, part 2).

    charge(session, source, usage, cost, run=None)   a live run's counters, else a `usage` event
    pending(session)                                 (Usage, cost) not yet in any run's spend
    refusal(session, config, run=None)               "" or one plain line when the limit is used up
    live_run(control)                                the depth-0 Run behind a control dict, or None

A `usage` event is not a message: Session.messages() and the cached prefix do not change.
"""
from __future__ import annotations

from .types import Usage

FIELDS = ("prompt", "cached", "completion", "reasoning")


def _as_dict(usage) -> dict:
    if isinstance(usage, dict):
        return {k: int(usage.get(k) or 0) for k in FIELDS}
    return {k: int(getattr(usage, k, 0) or 0) for k in FIELDS}


def live_run(control):
    """The Run a depth-0 run left in its control dict (loop.Run sets and clears it), or None."""
    run = control.get("run") if isinstance(control, dict) else None
    return run if run is not None and hasattr(run, "charge") else None


def charge(session, source: str, usage, cost: float, run=None) -> dict | None:
    """Count one side call. With a live `run`, its counters take it and the event is marked
    `run: true` (written through the run's own session, so the seqs stay in step); otherwise the
    event waits for the next run. Nothing is written for a call with no usage and no cost."""
    u = _as_dict(usage)
    cost = float(cost or 0.0)
    if not any(u.values()) and not cost:
        return None
    if run is not None:
        run.charge(Usage(*(u[k] for k in FIELDS)), cost)
        return run.session.append("usage", source=source, usage=u, cost=round(cost, 6), run=True)
    return session.append("usage", source=source, usage=u, cost=round(cost, 6))


def pending(session) -> tuple[Usage, float]:
    """The usage events after the last `end` that no run counted yet."""
    events = session.events()
    last_end = max((e["seq"] for e in events if e["type"] == "end"), default=-1)
    total, cost = Usage(), 0.0
    for e in events:
        if e["type"] == "usage" and e["seq"] > last_end and not e.get("run"):
            total.add(Usage(*(int((e.get("usage") or {}).get(k) or 0) for k in FIELDS)))
            cost += float(e.get("cost") or 0.0)
    return total, cost


def totals(session) -> dict:
    """USD of every side call in this log, by source, and what no run counted yet."""
    out = {"aside": 0.0, "compact": 0.0}
    for e in session.events():
        if e["type"] == "usage":
            key = e.get("source") if e.get("source") in out else "compact"
            out[key] += float(e.get("cost") or 0.0)
    out["pending"] = pending(session)[1]
    return {k: round(v, 6) for k, v in out.items()}


def refusal(session, config, run=None) -> str:
    """One plain line when the spend limit is already used up (the live run's spend, or what is
    waiting for the next run), else "". The limit is [limits] cost when limit_by counts cost,
    else [limits] tokens (new tokens: cache hits do not count), as Run.budget reads them."""
    if config is None or not hasattr(config, "limit_by"):
        return ""
    if run is not None:
        usage, cost = run.usage, run.cost
    else:
        usage, cost = pending(session)
    by = config.limit_by()
    cap = config.cost_cap() if by in ("cost", "both") else 0
    if cap > 0 and cost >= cap:
        return (f"This chat has used its spend limit (${cost:.2f} of ${cap:.2f}); raise it in Settings > "
                "Limits or start a new chat.")
    if by in ("tokens", "both"):
        tokens_cap = int(config.limit("tokens") or 0)
        new = usage.prompt - usage.cached + usage.completion
        if tokens_cap > 0 and new >= tokens_cap:
            return (f"This chat has used its token limit ({new:,} of {tokens_cap:,}); raise it in Settings > "
                    "Limits or start a new chat.")
    return ""
