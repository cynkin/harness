"""The Harness views' data (docs/designs/app-controls.md, section 2): session `end` events and
the bench's result files, read as they are. Nothing here is made up: what is missing is said.

  sessions   <home>/runs/sessions/<id>/events.jsonl        (the app's and the CLI's runs)
  bench      <repo>/bench/harness_tasks.toml               (the suites: [[task]] with a set)
  results    <repo>/runs/bench_harness/<stamp>/results.jsonl   (one JSON row per task run)
  gates      [harness.gates] in <home>/cuse.toml: pass_rate, false_claim_rate, median_seconds

An installed copy has no bench/ folder: suites and runs then say so, the rest still works.
"""
from __future__ import annotations

import json
import re
import statistics
import sys
import time
from pathlib import Path

from ..session import log_lines
from .runs import Refused

try:
    import tomllib
except ImportError:                     # Python 3.10
    import tomli as tomllib             # type: ignore

STAMP = re.compile(r"^\d{8}-\d{6}$")


class Missing(Refused):
    """Answered as a 404 by the server."""

    def __init__(self, message: str):
        super().__init__(message, 404)


def repo() -> Path:
    return Path(__file__).resolve().parents[2]


def _tasks_file() -> Path:
    return repo() / "bench" / "harness_tasks.toml"


def _results_root() -> Path:
    return repo() / "runs" / "bench_harness"


def _median(xs):
    return round(statistics.median(xs), 2) if xs else None


# ---------------------------------------------------------------- sessions

def _ends(sessions_root: Path, since: float) -> list[dict]:
    """Per session that ended after `since`: its last end event, and whether any finish was
    refused by the checker (a verify event with ok false)."""
    out = []
    if not sessions_root.is_dir():
        return out
    for folder in sessions_root.iterdir():
        log = folder / "events.jsonl"
        try:
            if not log.is_file() or log.stat().st_mtime < since:
                continue
            end, refused = None, False
            with open(log, encoding="utf-8") as f:
                for line in f:
                    if '"type": "end"' in line or '"type": "verify"' in line:
                        try:
                            e = json.loads(line)
                        except ValueError:
                            continue
                        if e.get("type") == "end":
                            end = e
                        elif e.get("type") == "verify" and e.get("ok") is False:
                            refused = True
        except OSError:
            continue
        if end and float(end.get("t") or 0) >= since:
            out.append({**end, "session": folder.name, "refused": refused})
    return out


def overview(cfg, runs, days: int = 30) -> dict:
    since = time.time() - days * 86400
    ends = _ends(Path(runs.root), since)
    total = len(ends)
    done = sum(e.get("status") == "done" for e in ends)
    verified = sum(e.get("verified") == "yes" for e in ends)
    refused = sum(e["refused"] for e in ends)
    costs = [float((e.get("usage") or {}).get("cost")) for e in ends if (e.get("usage") or {}).get("cost") is not None]
    trend: dict[str, dict] = {}
    for e in ends:
        day = time.strftime("%Y-%m-%d", time.localtime(float(e.get("t") or 0)))
        d = trend.setdefault(day, {"day": day, "runs": 0, "done": 0})
        d["runs"] += 1
        d["done"] += e.get("status") == "done"
    recent = sorted(ends, key=lambda e: -float(e.get("t") or 0))[:5]
    bench_runs = runs_list = []
    try:
        runs_list = _bench_runs()
        bench_runs = runs_list[:1]
    except Missing:
        pass
    return {
        "days": days, "total": total, "done": done, "verified": verified, "refused": refused,
        "pass_rate": round(done / total, 4) if total else None,
        "median_seconds": _median([float(e.get("seconds") or 0) for e in ends]),
        "median_cost": _median(costs),
        "trend": [trend[k] for k in sorted(trend)],
        "recent": [{"session": e["session"], "status": e.get("status"), "verified": e.get("verified", ""),
                    "seconds": e.get("seconds"), "t": e.get("t"), "answer": str(e.get("answer") or "")[:160]}
                   for e in recent],
        "gates": gates(cfg, bench_runs[0] if bench_runs else None),
        "bench": bool(runs_list) or _tasks_file().is_file(),
    }


# ---------------------------------------------------------------- the bench

def _read_rows(path: Path) -> list[dict]:
    rows = []
    try:
        for line in log_lines(path.read_text(encoding="utf-8")):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and "task" in row:
                rows.append(row)
    except OSError:
        pass
    return rows


def _summary(rid: str, rows: list[dict]) -> dict:
    ran = [r for r in rows if r.get("passed") is not None]
    passed = sum(bool(r.get("passed")) for r in ran)
    done = [r for r in ran if r.get("status") == "done"]
    false_claims = sum(not r.get("passed") for r in done)
    return {"id": rid, "sets": sorted({str(r.get("set", "")) for r in rows}),
            "date": f"{rid[:4]}-{rid[4:6]}-{rid[6:8]} {rid[9:11]}:{rid[11:13]}:{rid[13:15]}",
            "tasks": len(rows), "ran": len(ran), "passed": passed,
            "pass_rate": round(passed / len(ran), 4) if ran else None,
            "false_claim_rate": round(false_claims / len(done), 4) if done else None,
            "median_seconds": _median([float(r.get("seconds") or 0) for r in ran]),
            "seconds": round(sum(float(r.get("seconds") or 0) for r in rows), 1),
            "cost": round(sum(float(r.get("cost") or 0) for r in rows), 4)}


def _bench_runs() -> list[dict]:
    root = _results_root()
    if not root.is_dir():
        if not _tasks_file().is_file():
            raise Missing("This copy has no bench folder; bench runs are only in a development checkout.")
        return []
    out = []
    for d in sorted(root.iterdir(), reverse=True):
        if STAMP.match(d.name) and (d / "results.jsonl").is_file():
            rows = _read_rows(d / "results.jsonl")
            if rows:
                out.append(_summary(d.name, rows))
    return out


def runs(cfg) -> dict:
    try:
        return {"runs": _bench_runs(), "note": ""}
    except Missing as e:
        return {"runs": [], "note": str(e)}


def run(cfg, rid: str) -> dict:
    if not STAMP.match(rid or ""):
        raise Missing("No such bench run.")
    path = _results_root() / rid / "results.jsonl"
    rows = _read_rows(path)
    if not rows:
        raise Missing("No such bench run.")
    keep = ("task", "set", "repeat", "status", "passed", "verified", "steps", "seconds", "cost", "session", "reason")
    return {**_summary(rid, rows), "rows": [{k: r.get(k) for k in keep} for r in rows]}


def compare(cfg, a: str, b: str) -> dict:
    """The tasks whose pass, status or steps differ between runs a and b (task ids in both, or
    in one only)."""
    ra, rb = run(cfg, a), run(cfg, b)
    ka = {(r["task"], r.get("repeat")): r for r in ra["rows"]}
    kb = {(r["task"], r.get("repeat")): r for r in rb["rows"]}
    changed = []
    for key in sorted(set(ka) | set(kb), key=lambda k: (str(k[0]), k[1] or 0)):
        x, y = ka.get(key), kb.get(key)
        if x and y and (x.get("passed"), x.get("status")) == (y.get("passed"), y.get("status")):
            continue
        changed.append({"task": key[0], "a": x and {k: x.get(k) for k in ("passed", "status", "steps", "seconds", "cost")},
                        "b": y and {k: y.get(k) for k in ("passed", "status", "steps", "seconds", "cost")}})
    return {"a": {k: ra[k] for k in ra if k != "rows"}, "b": {k: rb[k] for k in rb if k != "rows"}, "changed": changed}


def _sets_and_tasks() -> dict[str, list[dict]]:
    path = _tasks_file()
    if not path.is_file():
        raise Missing("This copy has no bench folder; suites are only in a development checkout.")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    sets: dict[str, list[dict]] = {}
    for t in data.get("task", []):
        sets.setdefault(str(t.get("set", "")), []).append(
            {"id": t.get("id"), "goal": " ".join(str(t.get("goal", "")).split())[:160],
             "needs": t.get("needs", ""), "fixture": t.get("fixture", ""), "serve": bool(t.get("serve"))})
    return sets


def suites(cfg, running: bool = False) -> dict:
    try:
        sets = _sets_and_tasks()
        history = _bench_runs()
    except Missing as e:
        return {"suites": [], "note": str(e), "running": running}
    out = []
    for name, tasks in sets.items():
        ids = {t["id"] for t in tasks}
        last = None
        for rid in (r["id"] for r in history):
            rows = [r for r in _read_rows(_results_root() / rid / "results.jsonl") if r.get("task") in ids]
            if rows:
                last = {**_summary(rid, rows), "tasks": len(rows)}
                break
        browser = any(t["fixture"] or t["serve"] or name in ("web", "mixed", "hard") for t in tasks)
        out.append({"name": name, "count": len(tasks), "tasks": tasks, "last": last, "browser": browser,
                    "estimate": last and last["cost"]})
    return {"suites": out, "note": "", "running": running}


def suite_command(cfg, name: str) -> list[str]:
    try:
        sets = _sets_and_tasks()
    except Missing as e:
        raise Missing(str(e)) from None
    if name not in sets:
        raise Missing(f"No suite {name!r}.")
    script = repo() / "scripts" / "bench_harness.py"
    if not script.is_file() or getattr(sys, "frozen", False):
        raise Missing("The bench script is only in a development checkout.")
    return [sys.executable, str(script), "--set", name]


# ---------------------------------------------------------------- release gates

GATES = (("pass_rate", "Pass rate", "at least"), ("false_claim_rate", "False-claim rate", "at most"),
         ("median_seconds", "Median time", "at most"))


def gates(cfg, last: dict | None) -> dict:
    """[harness.gates] compared with the last bench run: {set: bool, rows: [...], run}."""
    wanted = {}
    try:
        data = tomllib.loads((Path(cfg.root) / "cuse.toml").read_text(encoding="utf-8"))
        wanted = dict((data.get("harness") or {}).get("gates") or {})
    except (OSError, ValueError):
        pass
    rows = []
    for key, label, how in GATES:
        if key not in wanted:
            continue
        try:
            limit = float(wanted[key])
        except (TypeError, ValueError):
            continue
        value = last.get(key) if last else None
        ok = None if value is None else (value >= limit if how == "at least" else value <= limit)
        rows.append({"key": key, "label": label, "how": how, "limit": limit, "value": value, "ok": ok})
    return {"set": bool(rows), "rows": rows, "run": last and last["id"]}
