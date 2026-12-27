"""A goal that keeps going: rounds (docs/designs/goal-rounds.md).

    n = planned(config, session)          # rounds wanted: 0 = off (today's behaviour)
    outcome = pursue(goal, n, config=config, session=session, state=state, run_kw=...)

A round is one loop.run. When it ends short of the goal for a reason another round can help
(out of steps, seconds or tokens; silent; the finish doubted), the next round resumes the same
session, with the dollar cap shared by all rounds. <session>/goal.json keeps the count, so the
person's `--resume` of an active goal carries on with the rounds left; nothing starts by itself.
"""
from __future__ import annotations

import copy

from . import limits as catalogue
import json
from pathlib import Path

GOAL_FILE = "goal.json"
# Why a round ended (state["round_box"]["end"], set by Run.round_end): another round may help these.
AGAIN = {"steps", "seconds", "tokens", "silent", "doubted"}


def _dir(config, session_id: str) -> Path:
    return Path(config.root) / "runs" / "sessions" / session_id


def read(config, session_id: str) -> dict:
    try:
        data = json.loads((_dir(config, session_id) / GOAL_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write(config, session_id: str, **record) -> None:
    path = _dir(config, session_id) / GOAL_FILE
    try:
        path.write_text(json.dumps(record, indent=1), encoding="utf-8")
    except OSError:
        pass                            # the rounds still run; only a later --resume loses the count


def planned(config, session=None) -> tuple[int, int, float]:
    """(rounds in all, the round to start at, USD spent already); (0, 0, 0) when off.
    A new run: [limits] goal.rounds above 1. A resume: the session's goal.json, if active."""
    # A session handed in before any run wrote to it (the terminal and app make their own) is new.
    fresh = session is None or not any(e.get("type") in ("system", "end") for e in session.events())
    if not fresh:
        g = read(config, session.id)
        if g.get("status") == "active" and int(g.get("round") or 0) < int(g.get("rounds") or 0):
            return int(g["rounds"]), int(g["round"]) + 1, float(g.get("spent") or 0.0)
        return 0, 0, 0.0
    from . import limits as catalogue
    n = int(catalogue.value(config, "goal.rounds") or 0)
    return (n, 1, 0.0) if n > 1 else (0, 0, 0.0)


HANDOVER = 16_000                       # characters of the last answer a fresh round is handed


def fresh(config) -> bool:
    """[limits] goal.fresh (agents-next.md 3): later rounds start a new session. Off by default."""
    from . import limits as catalogue
    return bool(int(catalogue.value(config, "goal.fresh") or 0))


def again(outcome, why: str) -> bool:
    """Another round may help: never after done, stopped, error, a plan, a chosen 'cannot',
    or the cost cap (cost is the one guard every round shares)."""
    if outcome.status == "out_of_budget":
        return why in ("steps", "seconds", "tokens")
    if outcome.status == "gave_up":
        return why == "silent"
    return outcome.status == "doubted"


def _capped(config, left: float):
    """A copy of config whose cost cap is what is left of the shared one."""
    c = copy.copy(config)
    c.limits = {**config.limits, "cost": round(max(0.0, left), 6)}
    return c


def pursue(goal: str, rounds: int, *, config, session=None, state: dict | None, start: int = 1,
           spent: float = 0.0, cancel=None, run_kw: dict):
    from . import loop
    from .session import Session
    base = dict(state or {})            # each round starts from what the caller handed in
    cap = config.cost_cap() if config.limit_by() in ("cost", "both") else 0.0
    k, last, out = start, "", None
    while True:
        if cap > 0 and spent >= cap:
            break
        box: dict = {}
        st = {**base, "round_box": box, **({"goal_round": (k, rounds, last)} if k > 1 else {})}
        if session is not None:         # a resume, or a later round: say the goal is still going
            write(config, session.id, goal=goal, rounds=rounds, round=k - 1, status="active", spent=spent)
        cfg = _capped(config, cap - spent) if cap > 0 else config
        out = loop.run(goal, config=cfg, session=session, state=st, cancel=cancel, rounds=0, **run_kw)
        spent += float((out.usage or {}).get("cost") or 0.0)
        why = box.get("end", "")
        more = (k < rounds and again(out, why) and not (cancel is not None and cancel.is_set())
                and not (cap > 0 and spent >= cap))
        write(config, out.session_id, goal=goal, rounds=rounds, round=k,
              status="active" if more else out.status, spent=round(spent, 6))
        if not more:
            break
        last = f"{out.status}" + (f" ({why})" if why else "")
        if fresh(config):
            # agents-next.md 3: a new session, handed the goal, the round and the last answer;
            # the files on disk are the memory. goal.json is written in the new one.
            previous = out.session_id
            session = Session.new(goal, root=Path(config.root) / "runs" / "sessions",
                                  workdir=run_kw.get("workdir") or Path.cwd())
            base = {**base, "goal_fresh": (k + 1, rounds, last, (out.answer or "")[:int(catalogue.value(config, "goal.fresh_chars") or HANDOVER)], previous)}
            session.append("goal_fresh", previous=previous, round=k + 1, rounds=rounds)
            # The goal moved on: a --resume of the old session must not run its rounds again.
            write(config, previous, goal=goal, rounds=rounds, round=k, status="continued", next=session.id,
                  spent=round(spent, 6))
            k += 1
            continue
        try:
            session = Session.load(out.session_id, root=Path(config.root) / "runs" / "sessions")
        except OSError:
            break
        k += 1
    if out is None:                     # the shared cap was spent before this resume
        return loop.Outcome("out_of_budget", "The goal's dollar cap was already spent by earlier rounds.",
                            0, 0.0, {"cost": spent}, getattr(session, "id", ""))
    out.usage = {**(out.usage or {}), "cost": round(spent, 10), "rounds": k}
    return out
