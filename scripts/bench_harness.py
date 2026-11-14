"""Measure the harness: run a task file through cuse.loop.run and check each result by code.

    python scripts/bench_harness.py --list
    python scripts/bench_harness.py                         every task once, headless browser
    python scripts/bench_harness.py --set web --repeat 2
    python scripts/bench_harness.py --only files-bugfix,web-login --driver deepseek:deepseek-flash
    python scripts/bench_harness.py --browser own           cuse's own (visible) Chrome

Each run gets a fresh scratch folder, runs/bench_harness/<stamp>/<task id>/, with the task's
setup files in it. The agent works there with every approval answered "once" and mode "goal".
Pass or fail is decided here, by the task's checks, never by a model:

    file_contains      path + patterns (all must match) + forbid (none may match)
    file_lacks         path + patterns: the file is missing, or none of them match
    file_equals_lines  path + lines: the file's non-empty lines, stripped, equal these
    file_exists        path or paths
    file_absent        path or paths
    answer_matches     patterns, all must match Outcome.answer
    shell_check        a PowerShell command run in the workdir that must exit 0 ({python} is
                       this interpreter)

A task also says which status it expects (`expect_status`, default "done"; "gave_up" for a goal
that cannot be done). Results: one JSON line per run in results.jsonl, then a table and totals.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import re
import statistics
import subprocess
import sys
import threading
import time
import tomllib
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASKS = ROOT / "bench" / "harness_tasks.toml"
OUT = ROOT / "runs" / "bench_harness"
SETS = ("files", "web", "mixed")


# ---------------------------------------------------------------- tasks

@dataclass
class Task:
    id: str
    set: str
    goal: str
    checks: list[dict]
    steps: int = 40
    seconds: int = 600
    expect_status: str = "done"
    files: dict[str, str] = field(default_factory=dict)
    serve: bool = False             # serve the workdir over http; {url} in the goal is its root


def load_tasks(path: Path = TASKS) -> list[Task]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    tasks = []
    for t in data.get("task", []):
        tasks.append(Task(id=t["id"], set=t["set"], goal=t["goal"].strip(), checks=list(t.get("check", [])),
                          steps=int(t.get("steps", 40)), seconds=int(t.get("seconds", 600)),
                          expect_status=t.get("expect_status", "done"), files=dict(t.get("files", {})),
                          serve=bool(t.get("serve", False))))
    ids = [t.id for t in tasks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"task ids used twice: {sorted(dupes)}")
    return tasks


def setup(task: Task, workdir: Path) -> None:
    workdir.mkdir(parents=True, exist_ok=True)
    for rel, content in task.files.items():
        p = workdir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="")


class Server:
    """The workdir over http on 127.0.0.1, on a free port, for as long as the task runs."""

    def __init__(self, directory: Path):
        handler = functools.partial(_QuietHandler, directory=str(directory))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


# ---------------------------------------------------------------- checks

FLAGS = re.I | re.M


def _paths(check: dict) -> list[str]:
    return list(check.get("paths") or [check["path"]])


def _read(workdir: Path, rel: str) -> str | None:
    p = workdir / rel
    if not p.is_file():
        return None
    return p.read_bytes().decode("utf-8-sig", "replace").replace("\r\n", "\n")


def run_check(check: dict, workdir: Path, answer: str) -> str:
    """"" when the check passes, else why not."""
    kind = check["kind"]
    if kind == "file_contains":
        text = _read(workdir, check["path"])
        if text is None:
            return f"{check['path']} does not exist"
        for pat in check.get("patterns", []):
            if not re.search(pat, text, FLAGS):
                return f"{check['path']} lacks /{pat}/"
        for pat in check.get("forbid", []):
            if re.search(pat, text, FLAGS):
                return f"{check['path']} has forbidden /{pat}/"
        return ""
    if kind == "file_lacks":
        text = _read(workdir, check["path"])
        for pat in check.get("patterns", []):
            if text is not None and re.search(pat, text, FLAGS):
                return f"{check['path']} has /{pat}/"
        return ""
    if kind == "file_equals_lines":
        text = _read(workdir, check["path"])
        if text is None:
            return f"{check['path']} does not exist"
        got = [line.strip() for line in text.split("\n") if line.strip()]
        want = [line.strip() for line in check["lines"]]
        if got != want:
            return f"{check['path']} lines {got[:8]!r} != {want[:8]!r}"
        return ""
    if kind == "file_exists":
        missing = [p for p in _paths(check) if not (workdir / p).exists()]
        return f"missing: {', '.join(missing)}" if missing else ""
    if kind == "file_absent":
        there = [p for p in _paths(check) if (workdir / p).exists()]
        return f"should not exist: {', '.join(there)}" if there else ""
    if kind == "answer_matches":
        for pat in check.get("patterns", []):
            if not re.search(pat, answer or "", re.I | re.S):
                return f"answer lacks /{pat}/"
        return ""
    if kind == "shell_check":
        command = check["command"].replace("{python}", sys.executable)
        try:
            proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                                  cwd=workdir, capture_output=True, text=True, timeout=120,
                                  encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            return "shell check timed out"
        if proc.returncode != 0:
            said = " ".join((proc.stdout + proc.stderr).split())[:200]
            return f"shell check exit {proc.returncode}: {check.get('why', '')} {said}".strip()
        return ""
    return f"unknown check kind {kind!r}"


def judge(task: Task, status: str, answer: str, workdir: Path) -> tuple[bool, str]:
    """(passed, reason). Every failing check is named, the wrong status first."""
    reasons = []
    if status != task.expect_status:
        reasons.append(f"status {status}, wanted {task.expect_status}")
    for check in task.checks:
        why = run_check(check, workdir, answer)
        if why:
            reasons.append(f"{check['kind']}: {why}")
    return not reasons, "; ".join(reasons)


# ---------------------------------------------------------------- one run

def record(task: Task, outcome, seconds: float, passed: bool, reason: str, workdir: Path, rep: int) -> dict:
    u = (outcome.usage if outcome else {}) or {}
    prompt, cached = int(u.get("prompt", 0)), int(u.get("cached", 0))
    return {
        "task": task.id, "set": task.set, "repeat": rep,
        "status": outcome.status if outcome else "crash",
        "passed": passed, "verified": getattr(outcome, "verified", "") if outcome else "",
        "steps": outcome.steps if outcome else 0,
        "seconds": round(seconds, 1),
        "prompt": prompt, "cached": cached, "completion": int(u.get("completion", 0)),
        "cache_hit": round(cached / prompt, 3) if prompt else 0.0,
        "cost": float(u.get("cost", 0.0)),
        "session": outcome.session_id if outcome else "",
        "answer": (outcome.answer if outcome else "")[:400],
        "reason": reason, "workdir": str(workdir),
    }


def _close_browser_too():
    """The loop closes the run's shell processes but not its browser (a headless Chrome per task
    would pile up until exit). Close it as well; a no-op once the loop does it itself."""
    from cuse import loop
    if getattr(loop.Run.close, "_bench", False):
        return
    original = loop.Run.close

    def close(self):
        original(self)
        try:
            from cuse.tools import browser
            browser.close(self.ctx)
        except Exception:
            pass
    close._bench = True
    loop.Run.close = close


def run_task(task: Task, workdir: Path, args, rep: int) -> dict:
    from cuse import config as config_module
    from cuse import loop
    from cuse.approve import AutoApprover

    server = None
    started = time.monotonic()
    outcome = None
    try:
        setup(task, workdir)
        goal = task.goal
        if task.serve:
            server = Server(workdir)
            goal = goal.replace("{url}", server.url)
        cfg = config_module.load()
        cfg.mode = "goal"
        cfg.browser["use"] = args.browser
        cfg.limits["steps"] = task.steps
        cfg.limits["seconds"] = task.seconds
        if args.driver:
            cfg.models["driver"] = [args.driver]
        outcome = loop.run(goal, config=cfg, approver=AutoApprover("once"), workdir=workdir, state={})
        passed, reason = judge(task, outcome.status, outcome.answer, workdir)
    except Exception as e:
        passed, reason = False, f"crash: {type(e).__name__}: {e}"
        traceback.print_exc()
    finally:
        if server:
            server.stop()
    return record(task, outcome, time.monotonic() - started, passed, reason, workdir, rep)


# ---------------------------------------------------------------- the table

def _median(xs):
    return statistics.median(xs) if xs else 0


def table(rows: list[dict]) -> str:
    lines = [f"{'task':<24} {'status':<14} {'pass':<4} {'steps':>5} {'secs':>6} {'tokens':>8} {'cache':>6} {'cost':>8}  reason"]
    for r in rows:
        lines.append(f"{r['task'][:24]:<24} {r['status'][:14]:<14} {'yes' if r['passed'] else 'NO':<4} "
                     f"{r['steps']:>5} {r['seconds']:>6.0f} {r['prompt'] + r['completion']:>8} "
                     f"{r['cache_hit']:>6.0%} {r['cost']:>8.4f}  {r['reason'][:90]}")
    lines.append("")
    lines.append(f"{'set':<8} {'passed':>8} {'rate':>6} {'med steps':>9} {'med secs':>9} {'med tokens':>10} {'cache':>6} {'cost':>8}")
    groups = {}
    for r in rows:
        groups.setdefault(r["set"], []).append(r)
    for name in [*sorted(groups, key=lambda s: SETS.index(s) if s in SETS else 99), "all"]:
        rs = rows if name == "all" else groups[name]
        if not rs:
            continue
        n_pass = sum(r["passed"] for r in rs)
        prompt = sum(r["prompt"] for r in rs)
        cache = sum(r["cached"] for r in rs) / prompt if prompt else 0.0
        lines.append(f"{name:<8} {f'{n_pass}/{len(rs)}':>8} {n_pass / len(rs):>6.0%} "
                     f"{_median([r['steps'] for r in rs]):>9} {_median([r['seconds'] for r in rs]):>9.0f} "
                     f"{_median([r['prompt'] + r['completion'] for r in rs]):>10.0f} {cache:>6.0%} "
                     f"{sum(r['cost'] for r in rs):>8.4f}")
    return "\n".join(lines)


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Run the harness bench.")
    ap.add_argument("--tasks", type=Path, default=TASKS)
    ap.add_argument("--set", choices=SETS)
    ap.add_argument("--only", help="task ids, comma separated")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--driver", metavar="PROVIDER:MODEL")
    ap.add_argument("--browser", default="headless", choices=("headless", "own"))
    ap.add_argument("--max-cost", type=float, default=0.60, help="stop the bench once this many USD are spent")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv)

    tasks = load_tasks(args.tasks)
    if args.set:
        tasks = [t for t in tasks if t.set == args.set]
    if args.only:
        wanted = [i.strip() for i in args.only.split(",") if i.strip()]
        unknown = set(wanted) - {t.id for t in tasks}
        if unknown:
            ap.error(f"no such task: {', '.join(sorted(unknown))}")
        tasks = [t for t in tasks if t.id in wanted]
    if args.list:
        for t in tasks:
            print(f"{t.id:<24} {t.set:<6} steps {t.steps:>3}  expect {t.expect_status:<7} {len(t.checks)} checks  {t.goal[:80]}")
        print(f"{len(tasks)} tasks")
        return 0

    _close_browser_too()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT / stamp
    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    rows, spent = [], 0.0
    print(f"bench {stamp}: {len(tasks)} tasks x {args.repeat}, browser {args.browser}, results in {results}")
    for rep in range(1, args.repeat + 1):
        for task in tasks:
            if spent > args.max_cost:
                print(f"stopped: ${spent:.4f} spent, over --max-cost ${args.max_cost:.2f}")
                break
            name = task.id if args.repeat == 1 else f"{task.id}-r{rep}"
            print(f"-> {name} ...", flush=True)
            row = run_task(task, out / name, args, rep)
            rows.append(row)
            spent += row["cost"]
            with results.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"   {'PASS' if row['passed'] else 'FAIL'} {row['status']} {row['steps']} steps "
                  f"{row['seconds']:.0f}s ${row['cost']:.4f} {row['session']} {row['reason'][:150]}", flush=True)
    print()
    print(table(rows))
    return 0 if rows and all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
