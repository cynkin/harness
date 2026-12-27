"""Offline repetitions using the harness and the bench_h2h row format. No hosted calls."""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))


def summarize(rows):
    times = sorted(row["seconds"] for row in rows)
    wins = sum(bool(row["passed"]) for row in rows)
    report = dict(attempts=len(rows), failed=len(rows) - wins, success=wins / len(rows),
                  median=median(times), p95=times[math.ceil(.95 * len(times)) - 1])
    for key in ("calls", "checker_calls", "tokens", "tools", "retries", "duplicate_effects", "incorrect_claims",
                "questions", "replay", "fallback", "recovered"):
        if all(row.get(key) is not None for row in rows):
            report[key] = sum(row[key] for row in rows)
    if wins and all(r.get("cost") is not None for r in rows):
        report["cost_per_success"] = sum(r["cost"] for r in rows) / wins
    if "questions" in report:
        report["intervention_rate"] = sum(bool(r["questions"]) for r in rows) / len(rows)
    if "replay" in report and "fallback" in report and report["replay"] + report["fallback"]:
        report["replay_rate"] = report["replay"] / (report["replay"] + report["fallback"])
    return report


def report(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["task"], row["harness"], row.get("phase", "all")].append(row)
    output = {}
    for (task, harness, phase), attempts in groups.items():
        stats = summarize(attempts)
        human = [r["seconds"] for r in groups.get((task, "human", phase), ()) if r["passed"]]
        agent = [r["seconds"] for r in attempts if r["passed"] and r["seconds"] > 0]
        if harness == "cuse" and human and agent:
            stats["matched_human_ratio"] = median(human) / median(agent)
        output[f"{task}/{harness}/{phase}"] = stats
    return output


def trial(root, task, enabled, rep, delay):
    from cuse import loop
    from cuse.config import Config
    from cuse.session import Session
    from tests.harness.test_loop import Checker, Driver, Gate, done, reply
    from tests.harness.test_procedures import read

    class Timed(Driver):
        def chat(self, *args, **kwargs):
            if delay:
                time.sleep(delay / 1000)
            return super().chat(*args, **kwargs)

    name = f"input{rep}.txt"
    expected = str(10 + rep)
    goal = f"Read `{name}`."
    values = {name: expected}
    if task == "sum":
        goal = f"Sum `{name}` and `second.txt`."
        values["second.txt"] = "7"
        expected = str(17 + rep)
    if task == "extract":
        name = f"input{rep}.json"
        values = {name: json.dumps({"value": expected})}
        goal = f"Extract `value` from `{name}`."
    for path, value in values.items():
        (root / path).write_text(value, encoding="utf-8")
    driver = Timed(*(reply(read(n)) for n in values), reply(done(expected)))
    cfg = Config(root=root, adaptive={"verification": True, "procedures": enabled})
    checker = Checker(True)
    start = time.perf_counter()
    outcome = loop.run(goal, config=cfg, workdir=root, extra="", toolsets=["files"],
                       driver=driver, checker=checker, gate=Gate())
    seconds = time.perf_counter() - start
    events = Session.load(outcome.session_id, root=root / "runs/sessions").events()
    procedures = [e["action"] for e in events if e["type"] == "procedure"]
    claimed = outcome.status == "done" and outcome.verified == "yes"
    changes = Counter((e["name"], str(e["args"])) for e in events if e.get("dispatched")
                      and e.get("changed") is True and e["type"] in ("tool", "substep"))
    return dict(seconds=seconds, passed=claimed and outcome.answer == expected,
                status=outcome.status, calls=len(driver.seen), checker_calls=len(checker.asked),
                tools=sum(e["type"] == "tool" for e in events), retries=sum(e["type"] == "retry" for e in events),
                tokens=outcome.usage["prompt"] + outcome.usage["completion"], cost=outcome.usage["cost"],
                duplicate_effects=sum(n - 1 for n in changes.values()),
                incorrect_claims=int(claimed and outcome.answer != expected),
                questions=sum(e["type"] == "approval" and e["verdict"] == "ask" for e in events),
                replay=procedures.count("replayed"), fallback=procedures.count("fallback"))


def fixture_rows(path):
    """Reuse system-test oracles and recorded JUnit times. No guessed calls or costs."""
    import xml.etree.ElementTree as ET
    cases = {
        "test_survey_and_a_real_save_dialog_off_screen": "desktop-save",
        "test_a_click_by_gesture": "browser",
        "test_a_button_that_came_to_the_place_after_it_was_judged_is_not_clicked": "dynamic-ui",
        "test_read_file_reads_a_sheet": "document",
        "test_journal_confirmation_survives_crash_before_result": "crash",
        "test_checkpoint_restores_verified_artifact_and_rejects_drift": "resume",
        "test_remotes_are_bound_to_the_checkpoint_and_machine": "transfer",
        "test_reads_run_together_and_results_keep_call_order": "parallel",
        "test_budget_preserves_partial_stage_and_usage": "budget",
        "test_recovery_refreshes_only_stale_controls": "stale-control",
        "test_checkpoint_never_redispatches_after_lost_ack": "lost-ack",
    }
    for case in ET.parse(path).iter("testcase"):
        task = cases.get(case.get("name").split("[")[0])
        if task:
            status = next((s for s in ("skipped", "failure", "error") if case.find(s) is not None), "passed")
            row = dict(task=task, harness="fixture", seconds=float(case.get("time")),
                       status=status, passed=status == "passed", case=case.get("name"))
            if task in ("resume", "crash", "stale-control") and status != "skipped":
                row["recovered"] = int(row["passed"])
            yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reps", type=int, default=10)
    parser.add_argument("--delay-ms", type=int, default=0, help="simulated driver latency only")
    parser.add_argument("--output", type=Path, default=ROOT / "build/adaptive.jsonl")
    parser.add_argument("--fixtures", type=Path, nargs="+", help="import JUnit fixture results")
    parser.add_argument("--h2h", action="store_true", help="report all existing bench_h2h repetitions instead")
    args = parser.parse_args()
    if args.fixtures:
        rows = [row for path in args.fixtures for row in fixture_rows(path)]
        if not rows:
            parser.error("no matching fixture cases")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("a", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
    elif args.h2h:
        from scripts.bench_h2h import ROWS
        rows = [json.loads(line) for path in ROWS.glob("*.jsonl")
                for line in path.read_text("utf-8").splitlines() if line.strip()]
    else:
        rows = []
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as folder, args.output.open("a", encoding="utf-8") as f:
            for task in ("read", "sum", "extract"):
                for rep in range(args.reps):
                    for enabled in ((True, False) if rep % 2 else (False, True)):
                        root = Path(folder) / task / str(enabled)
                        root.mkdir(parents=True, exist_ok=True)
                        row = dict(task=task, harness="adaptive" if enabled else "baseline", rep=rep,
                                   phase="cold" if rep < 2 else "warm", delay_ms=args.delay_ms)
                        started = time.perf_counter()
                        try:
                            row.update(trial(root, task, enabled, rep, args.delay_ms))
                        except Exception as exc:
                            row.update(seconds=time.perf_counter() - started, passed=False, error=type(exc).__name__)
                        rows.append(row)
                        f.write(json.dumps(row) + "\n")
                        f.flush()
    print(json.dumps(report(rows), indent=2))
    return int(any(not r["passed"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
