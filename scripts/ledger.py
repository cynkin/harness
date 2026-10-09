"""The run ledger as tables: every run cuse was given, and the text models' hand-offs.

    python scripts/ledger.py            the last 20 runs, and the totals
    python scripts/ledger.py --all      every run
    python scripts/ledger.py --stuck    each run's moves that did not work, too
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent import ledger, prices  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--all", action="store_true")
ap.add_argument("--stuck", action="store_true")
args = ap.parse_args()

rows = []
if ledger.LEDGER.exists():
    rows = [json.loads(line) for line in ledger.LEDGER.read_text(encoding="utf-8").splitlines() if line.strip()]
shown = rows if args.all else rows[-20:]


def cost(r):
    """The run's hosted models in dollars (agent/prices.py); runs from before 9 Oct
    have none written, "+" when a hosted model had no price."""
    if r.get("cost") is None:
        return "-"
    return prices.dollars(r["cost"]) + ("+" if r.get("unpriced") else "")


priced = [r["cost"] for r in rows if r.get("cost") is not None]
if priced:
    print(f"spent on hosted models: {prices.dollars(sum(priced))} over the {len(priced)} runs priced")
print(f"{len(rows)} runs in {ledger.LEDGER}\n")
for r in shown:
    models = ", ".join(f"{m} x{v['calls']}" for m, v in r.get("models", {}).items())
    outcome = "done" if r.get("done") else ("ERROR" if r.get("error") else "not done")
    waited = f" (+{r['waited']:.0f}s waiting for you)" if r.get("waited") else ""
    print(f"{r['started']}  {outcome:<8} {r['seconds'] - r.get('waited', 0):>6.1f}s  {r.get('moves', 0):>3} moves  "
          f"{r['tokens']['in'] + r['tokens']['out']:>7} tok  {cost(r):>9}  {r['goal'][:70]}{waited}")
    print(f"{'':21}models: {models or 'none'}")
    for task, by in r.get("tasks", {}).items():
        print(f"{'':21}{task}: " + ", ".join(f"{m} x{n}" for m, n in by.items()))
    if r.get("qwen_failed"):
        print(f"{'':21}qwen failed {len(r['qwen_failed'])}x, DeepSeek did {r.get('deepseek_rescued', 0)} of those")
    if r.get("error"):
        print(f"{'':21}error: {r['error']} ({r.get('error_at', '?')})")
    elif not r.get("done"):
        print(f"{'':21}why: {r.get('why', '')[:120]}")
    if args.stuck:
        for s in r.get("stuck", []):
            print(f"{'':23}- {s.get('action', s.get('task', ''))} {s.get('on', '')!r}: {s.get('result', '')[:100]}")
    print()

if ledger.STATS.exists():
    s = json.loads(ledger.STATS.read_text(encoding="utf-8"))
    print(f"qwen3:4b: {s.get('qwen_ok', 0)} tasks done, {s.get('qwen_failed', 0)} failed; "
          f"DeepSeek did {s.get('deepseek_rescued', 0)} of the failed ones, "
          f"failed {s.get('deepseek_failed', 0)} tasks itself")
    for task, t in s.get("by_task", {}).items():
        print(f"  {task:<16} " + ", ".join(f"{k} {v}" for k, v in t.items()))
