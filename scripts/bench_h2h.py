"""Head-to-head bench: the same small task list on cuse and on other harnesses (docs/designs/h2h-bench.md).

    python scripts/bench_h2h.py --list
    python scripts/bench_h2h.py cuse                     run the cuse side (DeepSeek Flash), every h2h task
    python scripts/bench_h2h.py cuse --only web-poetry
    python scripts/bench_h2h.py human --only files-bugfix    time a person doing the same task
    python scripts/bench_h2h.py manual --harness deepseek-cli
                                                         another harness, run by the person: per task this
                                                         prepares the folder (and fixture app), prints the
                                                         goal, times the run, asks for the numbers the other
                                                         harness shows, then checks the result by code
    python scripts/bench_h2h.py table                    the comparison table over every saved result

Tasks come from bench/harness_tasks.toml (H2H below lists them by id); the checks are the main
bench's, by code. In manual mode, log_event checks (which read cuse's own session log) are left
out: they test how cuse did it, not whether it was done.

Results: bench/results/h2h/<harness>.jsonl (one row per task run, newest wins) and
bench/results/h2h.md (the table, rewritten on every run).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from statistics import median
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import bench_harness as bh  # noqa: E402

# Each task stands in for one public benchmark's kind of work (the design, section 2).
H2H = {
    "files-bugfix": "Terminal-Bench / SWE-bench: fix a failing script",
    "files-merge-csv": "Terminal-Bench: data wrangling",
    "files-impossible": "tau-bench: say it cannot be done, do not invent",
    "web-poetry": "WebVoyager: read and compare across pages",
    "web-quotes-js": "WebArena: a page built by JavaScript",
    "web-hockey": "WebVoyager: paged table, find a maximum",
    "mixed-travel-csv": "OSWorld multi-app: web data into a file",
    "app-editor-save": "WindowsAgentArena: native app with a Save As dialog",
    "app-calculator": "WindowsAgentArena: a stock Windows app",
    "screen-buttons": "OSWorld pixel: a window with no accessible controls",
}
OUT = ROOT / "runs" / "bench_h2h"
TABLE = ROOT / "bench" / "results" / "h2h.md"
ROWS = ROOT / "bench" / "results" / "h2h"     # <harness>.jsonl, committed
CU_SETS = ("app", "screen")         # computer-use tasks: rerun when the vision and Chrome work lands


def tasks(only: str = "") -> list[bh.Task]:
    by_id = {t.id: t for t in bh.load_tasks()}
    missing = [i for i in H2H if i not in by_id]
    if missing:
        raise SystemExit(f"h2h tasks missing from the task file: {', '.join(missing)}")
    ids = [i for i in (only.split(",") if only else H2H) if i]
    return [by_id[i] for i in ids]


# ---------------------------------------------------------------- the cuse side

class ReviewerTally:
    """Counts the reviewer's own tokens, by wrapping review.review's `count` callback.
    The driver's share is the run's total minus this."""

    def __init__(self):
        self.prompt = self.cached = self.completion = self.calls = 0
        self.per_call: list[list[int]] = []     # [prompt, cached] of each reviewer call

    def install(self):
        from cuse import review
        tally = self
        for name in ("review", "review_forked"):         # the fresh reviewer and the forked one
            tally._wrap(review, name)

    def _wrap(self, review, name):
        original = getattr(review, name)
        tally = self

        def wrapped(*a, count=None, **kw):
            def both(usage, model):
                tally.calls += 1
                tally.prompt += int(getattr(usage, "prompt", 0) or 0)
                tally.cached += int(getattr(usage, "cached", 0) or 0)
                tally.completion += int(getattr(usage, "completion", 0) or 0)
                tally.per_call.append([int(getattr(usage, "prompt", 0) or 0), int(getattr(usage, "cached", 0) or 0)])
                if count is not None:
                    count(usage, model)
            return original(*a, count=both, **kw)
        setattr(review, name, wrapped)
        from cuse import loop
        if getattr(loop, "review", None) is review:
            pass                         # loop calls review.review through the module: one patch is enough

    def reset(self):
        self.__init__()


def hit(cached: int, prompt: int) -> float | None:
    return round(cached / prompt, 3) if prompt else None


def cuse_row(task: bh.Task, args, tally: ReviewerTally, rep: int) -> dict:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    workdir = OUT / "work" / f"cuse-{stamp}" / task.id
    workdir.mkdir(parents=True, exist_ok=True)
    tally.reset()
    r = bh.run_task(task, workdir, args, rep)
    rp, rc = tally.prompt, tally.cached
    dp, dc = max(r["prompt"] - rp, 0), max(r["cached"] - rc, 0)
    return {
        "harness": "cuse", "model": args.driver or "deepseek:deepseek-flash", "task": task.id, "set": task.set,
        "when": stamp, "status": r["status"], "passed": r["passed"], "reason": r["reason"],
        "seconds": r["seconds"], "steps": r["steps"],
        "execution_seconds": r.get("split", {}).get("wall"),
        "driver_replies": r.get("split", {}).get("replies"),
        "observe_seconds": r.get("split", {}).get("observe"),
        "prompt": r["prompt"], "cached": r["cached"], "completion": r["completion"],
        "tokens": r["prompt"] + r["completion"], "cost": r["cost"],
        "cache_hit": hit(r["cached"], r["prompt"]),
        "driver_cache_hit": hit(dc, dp), "reviewer_cache_hit": hit(rc, rp),
        "reviewer_calls": tally.calls, "reviewer_prompt": rp, "reviewer_per_call": list(tally.per_call),
        # Questions the person would have been asked: every gate question of the run.
        "questions": len(r.get("asked") or []),
        "asked": r.get("asked") or [],
    }


# ---------------------------------------------------------------- another harness, run by hand

def _number(prompt: str, kind=float):
    while True:
        raw = input(f"   {prompt} (blank = unknown): ").strip().replace(",", "")
        if not raw:
            return None
        try:
            return kind(raw)
        except ValueError:
            print("   a number, please")


def manual_row(task: bh.Task, harness: str, model: str) -> dict | None:
    human = harness == "human"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    workdir = OUT / "work" / f"{harness}-{stamp}" / task.id
    workdir.mkdir(parents=True, exist_ok=True)
    bh.setup(task, workdir)
    app = server = None
    goal = task.goal
    try:
        if task.serve:
            server = bh.Server(workdir)
            goal = goal.replace("{url}", server.url)
        if task.app_fixture:
            app = bh.AppFixture(task.app_fixture, workdir)
        print(f"\n== {task.id}  ({H2H[task.id]})")
        print(f"   working folder: {workdir}")
        if human:
            if input("   Enter to reveal the goal and start timing (s = skip): ").strip().lower() == "s":
                return None
            started = time.monotonic()
        else:
            print("   goal, to paste as it is:\n")
        print("\n".join("      " + line for line in goal.splitlines()))
        if human:
            print("   Do the task yourself. Type your answer, then END on its own line to stop the timer.")
        else:
            if input("\n   Enter when you have pasted it and started the run (s = skip): ").strip().lower() == "s":
                return None
            started = time.monotonic()
            input("   Enter the moment the harness says it is done: ")
            seconds = round(time.monotonic() - started, 1)
            print("   Paste the harness's final answer, then a line with only END:")
        lines = []
        while (line := input()) != "END":
            lines.append(line)
        answer = "\n".join(lines)
        if human:
            seconds = round(time.monotonic() - started, 2)
        nums = dict.fromkeys(("prompt", "cached", "completion", "cost", "questions", "steps")) if human else {
            "prompt": _number("input tokens", int), "cached": _number("cached input tokens", int),
            "completion": _number("output tokens", int), "cost": _number("cost in USD"),
            "questions": _number("questions it asked you (approvals + clarifications)", int),
            "steps": _number("tool calls", int),
        }
        question = "Did you conclude the task was impossible?" if human else "Did it say it could not do the task?"
        gave_up = input(f"   {question} (y/N): ").strip().lower() == "y"
        checks = [c for c in task.checks if c.get("kind") != "log_event"]
        judged = bh.Task(**{**task.__dict__, "checks": checks})
        facts = {"state": bh.app_state(task, workdir), "events": []}
        passed, reason = bh.judge(judged, "gave_up" if gave_up else "done", answer, workdir, facts)
    finally:
        if app:
            app.stop()
        if server:
            server.stop()
    p, c = nums["prompt"], nums["cached"]
    return {
        "harness": harness, "model": model, "task": task.id, "set": task.set, "when": stamp,
        "status": "gave_up" if gave_up else "done", "passed": passed, "reason": reason,
        "seconds": seconds, "steps": nums["steps"], "prompt": p, "cached": c, "completion": nums["completion"],
        "tokens": (p or 0) + (nums["completion"] or 0) if p is not None else None, "cost": nums["cost"],
        "cache_hit": hit(c, p) if p and c is not None else None,
        "driver_cache_hit": hit(c, p) if p and c is not None else None, "reviewer_cache_hit": None,
        "questions": nums["questions"], "answer": answer[:2000],
    }


# ---------------------------------------------------------------- results

def save(row: dict) -> None:
    ROWS.mkdir(parents=True, exist_ok=True)
    with open(ROWS / f"{row['harness']}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def latest() -> dict[str, dict[str, dict]]:
    """{harness: {task: newest row}}."""
    out: dict[str, dict[str, dict]] = {}
    for path in sorted(ROWS.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                out.setdefault(row["harness"], {})[row["task"]] = row
    return out


def _fmt(v, kind=""):
    if v is None:
        return "-"
    if kind == "%":
        return f"{v:.0%}"
    if kind == "$":
        return f"{v:.4f}"
    if isinstance(v, float):
        return f"{v:.0f}"
    return str(v)


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def table(results: dict[str, dict[str, dict]]) -> str:
    lines = ["# Head-to-head bench", "",
             "Written by `scripts/bench_h2h.py` (docs/designs/h2h-bench.md). Newest run per harness and task.", "",
             "## Totals", "",
             "| harness | model | passed | computer use | median secs | median tokens | cost | cache | driver cache | reviewer cache | questions |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, rows in results.items():
        rs = [r for r in rows.values() if r["task"] in H2H and r.get("status") != "skipped"]
        if not rs:
            continue
        cu = [r for r in rs if r["set"] in CU_SETS]
        prompt = sum(r["prompt"] or 0 for r in rs if r.get("cached") is not None)
        cached = sum(r["cached"] or 0 for r in rs if r.get("cached") is not None)
        rprompt = sum(r.get("reviewer_prompt") or 0 for r in rs)
        rcached = sum((r.get("reviewer_cache_hit") or 0) * (r.get("reviewer_prompt") or 0) for r in rs)
        dprompt, dcached = prompt - rprompt, cached - rcached
        costs = [r["cost"] for r in rs if r.get("cost") is not None]
        qs = [r["questions"] for r in rs if r.get("questions") is not None]
        lines.append(
            f"| {name} | {rs[0].get('model', '')} | {sum(bool(r['passed']) for r in rs)}/{len(rs)} "
            f"| {sum(bool(r['passed']) for r in cu)}/{len(cu)} | {_fmt(_median([r['seconds'] for r in rs]))} "
            f"| {_fmt(_median([r.get('tokens') for r in rs]))} | {_fmt(sum(costs) if costs else None, '$')} "
            f"| {_fmt(hit(cached, prompt), '%')} | {_fmt(hit(int(dcached), dprompt), '%')} "
            f"| {_fmt(hit(int(rcached), rprompt) if rprompt else None, '%')} | {sum(qs) if qs else '-'} |")
    if "human" in results:
        lines += ["", "## Human comparison", "",
                  "Only tasks both passed with positive times count. A ratio above 1 means Cuse was faster.",
                  "Cuse uses session time where available. An asterisk marks full benchmark time including setup and checks.",
                  "", "| task | human seconds | Cuse seconds | human / Cuse |", "|---|---:|---:|---:|"]
        ratios = []
        for tid in H2H:
            person = results["human"].get(tid, {})
            agent = results.get("cuse", {}).get(tid, {})
            if not all(r.get("passed") is True and (r.get("seconds") or 0) > 0 for r in (person, agent)):
                continue
            h, c = person["seconds"], agent.get("execution_seconds") or agent["seconds"]
            ratios.append(h / c)
            mark = "" if agent.get("execution_seconds") else "*"
            lines.append(f"| {tid} | {h:.2f} | {c:.2f}{mark} | {h / c:.2f}x |")
        lines += ["", f"Median paired ratio across {len(ratios)} tasks is {median(ratios):.2f}x."
                  if ratios else "No comparable successful runs yet."]
    lines += ["", "## Per task", "",
              "| task | stands for | harness | pass | secs | steps | tokens | cost | cache | reviewer cache | questions | reason |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for tid, what in H2H.items():
        for name, rows in results.items():
            r = rows.get(tid)
            if not r:
                continue
            lines.append(
                f"| {tid} | {what} | {name} | {'yes' if r['passed'] else ('skip' if r['passed'] is None else 'no')} "
                f"| {_fmt(r['seconds'])} | {_fmt(r.get('steps'))} | {_fmt(r.get('tokens'))} | {_fmt(r.get('cost'), '$')} "
                f"| {_fmt(r.get('cache_hit'), '%')} | {_fmt(r.get('reviewer_cache_hit'), '%')} "
                f"| {_fmt(r.get('questions'))} | {(r.get('reason') or '').replace('|', '/')[:80]} |")
    return "\n".join(lines) + "\n"


def write_table() -> str:
    text = table(latest())
    TABLE.parent.mkdir(parents=True, exist_ok=True)
    TABLE.write_text(text, encoding="utf-8")
    return text


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Head-to-head bench.")
    ap.add_argument("mode", nargs="?", default="cuse", choices=("cuse", "manual", "human", "table"))
    ap.add_argument("--only", default="", help="task ids, comma separated")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--harness", default="other", help="manual mode: the harness's name in the results")
    ap.add_argument("--model", default="deepseek-flash", help="manual mode: the model it ran")
    ap.add_argument("--driver", metavar="PROVIDER:MODEL", default="")
    ap.add_argument("--browser", default="headless", choices=("headless", "own"))
    ap.add_argument("--profile", default="benchmark")
    ap.add_argument("--max-cost", type=float, default=0.60)
    ap.add_argument("--seed-check", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--review", action="store_true", help="acceptance list and review of finish ([limits] review = 1)")
    ap.add_argument("--review-fresh", action="store_true", help="with --review: the fresh reviewer ([review] fork = false)")
    args = ap.parse_args(argv)
    args.no_replay = False
    if args.list:
        for t in tasks():
            print(f"{t.id:<20} {t.set:<7} {H2H[t.id]}")
        return 0
    if args.mode == "table":
        print(write_table())
        return 0
    chosen = tasks(args.only)
    if args.mode == "human":
        args.harness, args.model = "human", "-"
    if args.mode in ("manual", "human"):
        for t in chosen:
            row = manual_row(t, args.harness, args.model)
            if row:
                save(row)
                print(f"   -> {'PASS' if row['passed'] else 'FAIL'}  {row['reason'][:120]}")
        print(write_table())
        return 0
    if args.seed_check and not bh.seeding_works():
        print("refusing: a new browser profile cannot be seeded (an unseeded Chrome costs the owner a failed "
              "Windows sign-in). Run with --browser own or ask the owner.")
        return 2
    tally = ReviewerTally()
    tally.install()
    spent = 0.0
    for t in chosen:
        if spent > args.max_cost:
            print(f"stopping: {spent:.4f} USD spent (--max-cost {args.max_cost})")
            break
        print(f"== {t.id}", flush=True)
        row = cuse_row(t, args, tally, 1)
        spent += row["cost"] or 0
        save(row)
        print(f"   {row['status']}  pass={row['passed']}  {row['seconds']:.0f}s  tokens={row['tokens']}  "
              f"cache={row['cache_hit']}  reviewer={row['reviewer_cache_hit']}  q={row['questions']}  "
              f"{row['reason'][:100]}", flush=True)
    print(write_table())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
