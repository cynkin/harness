"""Where the budget went (/usage, docs/designs/usage.md): one report for the CLI and the app.

    report(session, config, root)   context, spend limit, spend by source, day and week totals

Nothing here writes; it reads runs/sessions/*/events.jsonl. A session's `end` events hold each
run's usage, children's included (Run.add_child); `child` events name the sub-agents' own
sessions; `usage` events are side chats and /compact (cuse/spend.py), `run: true` when a live
run's counters took them. A fork's log starts with its source's events: only what comes after
its `fork` event is its own.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .session import log_lines

SIDE_NAMES = {"aside": "side chats", "compact": "/compact"}


def _events(path: Path) -> list[dict]:
    out = []
    try:
        for line in log_lines(path.read_text(encoding="utf-8")):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                break
    except OSError:
        pass
    return out


def own(events: list[dict]) -> list[dict]:
    """The events after a fork's `fork` event (all of them for a session that is not a fork)."""
    at = next((i for i, e in enumerate(events) if e.get("type") == "fork"), None)
    return events if at is None else events[at + 1:]


def _tok(u: dict) -> int:
    return int(u.get("prompt") or 0) + int(u.get("completion") or 0)


def _last_end(events: list[dict]) -> int:
    """Where the last `end` stands (-1: none). It holds every side call before it: a live run's
    counters took it, or the next run did when it started (spend.pending)."""
    return max((i for i, e in enumerate(events) if e.get("type") == "end"), default=-1)


def session_total(events: list[dict], run=None) -> dict:
    """What a whole session has spent, every prompt of it: {cost, prompt, cached, completion, runs}.
    `run`: the live depth-0 Run, whose counters already hold the side calls since the last end."""
    events = own(events)
    last = _last_end(events)
    out = {"cost": 0.0, "prompt": 0, "cached": 0, "completion": 0, "runs": 0}
    for i, e in enumerate(events):
        if e.get("type") == "end":
            cost = (e.get("usage") or {}).get("cost")
            out["runs"] += 1
        elif e.get("type") == "usage" and i > last and not e.get("run") and run is None:
            cost = e.get("cost")
        else:
            continue
        out["cost"] += float(cost or 0)
        for k in ("prompt", "cached", "completion"):
            out[k] += int((e.get("usage") or {}).get(k) or 0)
    if run is not None:
        out["cost"] += float(run.cost)
        out["runs"] += 1
        for k in ("prompt", "cached", "completion"):
            out[k] += int(getattr(getattr(run, "usage", None), k, 0) or 0)
    out["cost"] = round(out["cost"], 6)
    return out


def _spent(events: list[dict]) -> dict:
    """cost, tokens and runs of the `end` events, plus side calls no run has counted yet."""
    out = {"cost": 0.0, "tokens": 0, "runs": 0}
    last = _last_end(events)
    for i, e in enumerate(events):
        if e.get("type") == "end":
            u = e.get("usage") or {}
            out["cost"] += float(u.get("cost") or 0)
            out["tokens"] += _tok(u)
            out["runs"] += 1
        elif e.get("type") == "usage" and i > last and not e.get("run"):
            u = e.get("usage") or {}
            out["cost"] += float(e.get("cost") or 0)
            out["tokens"] += _tok(u)
    return out


def sources(session, root: Path) -> list[dict]:
    """Rows {source, n, cost, tokens}: the main run (driver, checker, advice), sub-agents, forked
    sub-agents, side chats, /compact, and conversation forks (/fork, /rewind). Children's spend is
    already inside the main runs' ends, so it is taken out of the main row, not added twice."""
    events = own(session.events())
    total = _spent([e for e in events if e.get("type") == "end"])
    rows: dict[str, dict] = {}

    def add(key, cost, tokens, n=1):
        r = rows.setdefault(key, {"source": key, "n": 0, "cost": 0.0, "tokens": 0})
        r["n"] += n
        r["cost"] += cost
        r["tokens"] += tokens

    inside = {"cost": 0.0, "tokens": 0}        # what the ends already hold besides the driver
    last = _last_end(events)
    for i, e in enumerate(events):
        if e.get("type") == "child":
            kid = own(_events(Path(root) / str(e.get("session")) / "events.jsonl"))
            s = _spent([x for x in kid if x.get("type") == "end"])
            add("forked sub-agents" if e.get("kind") == "fork" else "sub-agents", s["cost"], s["tokens"])
            inside["cost"] += s["cost"]
            inside["tokens"] += s["tokens"]
        elif e.get("type") == "usage":
            u, c = e.get("usage") or {}, float(e.get("cost") or 0)
            add(SIDE_NAMES.get(e.get("source"), str(e.get("source") or "other")), c, _tok(u))
            if e.get("run") or i < last:
                inside["cost"] += c
                inside["tokens"] += _tok(u)
    main = {"source": "main run", "n": total["runs"],
            "cost": max(0.0, total["cost"] - inside["cost"]),
            "tokens": max(0, total["tokens"] - inside["tokens"])}
    out = [main] + [rows[k] for k in ("sub-agents", "forked sub-agents") if k in rows]
    out += [r for k, r in rows.items() if k not in ("sub-agents", "forked sub-agents")]
    forks = conversation_forks(session.id, root)
    if forks:
        out.append({"source": "conversation forks", "n": len(forks),
                    "cost": sum(f["cost"] for f in forks), "tokens": sum(f["tokens"] for f in forks)})
    for r in out:
        r["cost"] = round(r["cost"], 6)
    return out


def conversation_forks(sid: str, root: Path) -> list[dict]:
    """The sessions forked from `sid` by /fork or /rewind (not forked sub-agents), their own spend."""
    from . import tree
    try:
        nodes = tree.family(root, sid)
    except (ValueError, OSError):
        return []
    me = next((n for n in nodes if n.id == sid), None)
    out = []
    for kid in (me.children if me else []):
        ev = _events(Path(root) / kid / "events.jsonl")
        if ev and ev[0].get("type") == "start" and ev[0].get("kind") == "fork":
            continue                            # a forked sub-agent: counted as one already
        s = _spent(own(ev))
        out.append({"id": kid, **s})
    return out


def _week_start(now: float) -> tuple[float, float]:
    """The local midnights that start this week (Monday) and today."""
    lt = time.localtime(now)
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    return midnight - lt.tm_wday * 86400, midnight


def periods(root: Path, now: float | None = None) -> dict:
    """Spend of every session today and this week (Monday on), by when each run ended. Sub-agent
    sessions are skipped: their parents' ends hold them."""
    now = time.time() if now is None else now
    week, day = _week_start(now)
    out = {"today": {"cost": 0.0, "tokens": 0, "runs": 0, "sessions": 0},
           "week": {"cost": 0.0, "tokens": 0, "runs": 0, "sessions": 0}}
    root = Path(root)
    for d in root.iterdir() if root.is_dir() else []:
        f = d / "events.jsonl"
        try:
            if not f.is_file() or f.stat().st_mtime < week:
                continue
        except OSError:
            continue
        ev = _events(f)
        if not ev or (ev[0].get("type") == "start" and ev[0].get("parent")):
            continue
        for key, since in (("week", week), ("today", day)):
            mine = [e for e in own(ev) if float(e.get("t") or 0) >= since]
            s = _spent(mine)
            if s["cost"] or s["tokens"]:
                p = out[key]
                p["cost"] += s["cost"]
                p["tokens"] += s["tokens"]
                p["runs"] += s["runs"]
                p["sessions"] += 1
    for p in out.values():
        p["cost"] = round(p["cost"], 6)
    return out


def limit(session, config, run=None) -> dict:
    """The per-run spend limit and what the current or last run has used of it."""
    by = config.limit_by()
    cap = config.cost_cap()
    toks = config.limit("tokens") or 0
    ends = [e for e in session.events() if e.get("type") == "end"] if session else []
    last = (ends[-1].get("usage") or {}) if ends else {}
    live = None
    if run is not None:
        live = {"cost": float(run.cost), "tokens": run.usage.prompt - run.usage.cached + run.usage.completion}
    used = live or {"cost": float(last.get("cost") or 0),
                    "tokens": int(last.get("prompt") or 0) - int(last.get("cached") or 0) + int(last.get("completion") or 0)}
    return {"by": by, "cost_cap": cap, "token_cap": toks, "live": live is not None, **used}


def report(session, config, root, run=None) -> dict:
    """Everything /usage shows. `session` may be None (no run yet): then only the periods.
    `run`: the live depth-0 Run (spend.live_run), for the limit while a run goes."""
    root = Path(root)
    out = {"periods": periods(root), "limit": None, "context": None, "sources": [], "total": None}
    if session is None:
        return out
    from . import loop
    r = loop.context_report(session, config)
    out["context"] = {"used": r.get("used", r.get("total", 0)), "limit": r.get("limit") or 0,
                      "compact_at": r.get("compact_at", 80), "threshold": r.get("threshold") or 0}
    out["limit"] = limit(session, config, run)
    out["sources"] = sources(session, root)
    out["total"] = {"cost": round(sum(s["cost"] for s in out["sources"]), 6),
                    "tokens": sum(s["tokens"] for s in out["sources"])}
    return out
