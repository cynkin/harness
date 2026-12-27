"""Compare bench runs per task: pass rate, median and worst seconds, driver replies, Jev calls,
replayed starts. Usage: bench_compare.py LABEL=runs/bench_harness/<stamp> [LABEL=...]"""
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def jev_calls(session: str) -> tuple[int, int]:
    """(driver replies, replies made without the driver: replay or Jev) from the session log."""
    path = ROOT / "runs" / "sessions" / session / "events.jsonl"
    driver = other = 0
    try:
        for line in path.open(encoding="utf-8"):
            e = json.loads(line)
            if e.get("type") == "assistant":
                if str(e.get("model", "")).startswith(("deepseek", "ollama")):
                    driver += 1
                else:
                    other += 1
    except OSError:
        pass
    return driver, other


def main(args):
    table = {}
    labels = []
    for a in args:
        label, _, where = a.partition("=")
        labels.append(label)
        for line in (ROOT / where / "results.jsonl").open(encoding="utf-8"):
            r = json.loads(line)
            d, o = jev_calls(r.get("session", ""))
            wall = (r.get("split") or {}).get("wall") or r.get("seconds")
            table.setdefault(r["task"], {}).setdefault(label, []).append(
                (bool(r.get("passed")), float(wall or 0), d, o))
    print("| task | setting | passed | median s | worst s | driver replies (median) | other replies |")
    print("|---|---|---|---|---|---|---|")
    totals = {}
    for task in sorted(table):
        for label in labels:
            rows = table[task].get(label) or []
            if not rows:
                continue
            ok = sum(p for p, *_ in rows)
            secs = [s for _, s, _, _ in rows]
            print(f"| {task} | {label} | {ok}/{len(rows)} | {statistics.median(secs):.1f} | {max(secs):.1f} | "
                  f"{statistics.median([d for *_, d, _ in rows]):g} | {sum(o for *_, o in rows)} |")
            t = totals.setdefault(label, [0, 0, []])
            t[0] += ok
            t[1] += len(rows)
            t[2] += secs
    print()
    print("| setting | passed | median s (all runs) | mean s |")
    print("|---|---|---|---|")
    for label in labels:
        ok, n, secs = totals.get(label, [0, 0, [0]])
        print(f"| {label} | {ok}/{n} | {statistics.median(secs):.1f} | {statistics.mean(secs):.1f} |")


if __name__ == "__main__":
    main(sys.argv[1:])
