"""Turn recorded bench runs into a fine-tuning dataset for the planner.

    python scripts/make_dataset.py                          # every judged run
    python scripts/make_dataset.py --hold-out wizard popup  # keep tasks out, for testing

Reads runs/trajectories/*.jsonl (written by every graph run, see agent/trace.py)
and keeps the runs the bench judged a pass. From those it keeps each decision
labelled progress or neutral, never a dead end, and writes it as one chat
example: the planner's prompt, and the action it chose as the JSON reply it is
constrained to give.

Tasks named with --hold-out go to a separate test file. A fine-tuned planner has
to be measured on pages it never trained on, or all it shows is that it learned
these fixtures.

Output goes to runs/dataset/, which is never committed: the prompts contain the
person's details.
"""
import argparse
import json
import pathlib
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import config  # noqa: E402

KEEP = ("progress", "neutral")


def load(path):
    """(decisions, verdict line or None) from one recorded run."""
    decisions, verdict = [], None
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if record.get("type") == "decision":
            decisions.append(record)
        elif record.get("type") == "verdict":
            verdict = record
    return decisions, verdict


def example(decision):
    """One decision as a chat example: what the planner saw, and what it replied."""
    return {"messages": [
        {"role": "user", "content": decision["prompt"]},
        {"role": "assistant",
         "content": json.dumps({"verb": decision["verb"], "arg": decision["arg"]})},
    ]}


def build(folder, hold_out=()):
    """{"train": [...], "test": [...], "counts": Counter} from every run in `folder`."""
    train, test, counts = [], [], Counter()
    for path in sorted(pathlib.Path(folder).glob("*.jsonl")):
        decisions, verdict = load(path)
        if verdict is None:
            counts["runs not judged"] += 1
            continue
        if verdict.get("verdict") != "pass":
            counts["runs that did not pass"] += 1
            continue
        counts["runs that passed"] += 1
        into = test if verdict.get("task") in hold_out else train
        for decision in decisions:
            counts[f"decisions: {decision.get('outcome')}"] += 1
            if decision.get("outcome") in KEEP:
                into.append(example(decision))
    return {"train": train, "test": test, "counts": counts}


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--hold-out", nargs="*", default=[],
                   help="tasks to keep out of training, for testing")
    args = p.parse_args()

    source = config.RUNS_DIR / "trajectories"
    data = build(source, args.hold_out)
    out = config.RUNS_DIR / "dataset"
    out.mkdir(parents=True, exist_ok=True)
    for name in ("train", "test"):
        with (out / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for record in data[name]:
                f.write(json.dumps(record) + "\n")

    for key, value in sorted(data["counts"].items()):
        print(f"  {key:<28} {value}")
    print(f"  train examples               {len(data['train'])}   -> {out / 'train.jsonl'}")
    print(f"  test examples                {len(data['test'])}   -> {out / 'test.jsonl'}")


if __name__ == "__main__":
    main()
