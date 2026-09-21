"""Put a recorded decision or reflection back to the real model, several times.

    python scripts/replay.py runs/trajectories/wizard-graph-1-1789446573.jsonl
        lists what the run recorded, numbered
    python scripts/replay.py <run> --at 9 --reps 5
        asks the model again what it chose at #9, five times, and counts the answers
    python scripts/replay.py <run> --at 9 --show > prompt.txt
        writes the prompt out, to edit
    python scripts/replay.py <run> --at 9 --prompt-file prompt.txt --reps 5
        asks with the edited prompt instead: what would a changed note have done?
    python scripts/replay.py <run> --at 9 --planner qwen3-cuse
        another planner

A live failure is one run of a model at temperature 0.2. Asking again from the
exact prompt it saw shows whether the wrong turn was bad luck or what the model
does from there, and an edited prompt tests a fix without a live run. The
screen cannot be replayed, only what the planner was told about it: the vision
model is not asked again.
"""
import argparse
import collections
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import config, loop  # noqa: E402


def load(path):
    """The run's decisions and reflections, in order."""
    records = []
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if record.get("type") in ("decision", "reflection"):
            records.append(record)
    return records


def listing(records):
    lines = []
    for at, r in enumerate(records, 1):
        if r["type"] == "decision":
            what = f"{r.get('verb')}: {r.get('arg')}   ({r.get('outcome') or 'unlabelled'})"
        else:
            what = f"REFLECTION -> {r.get('next') or '(nothing usable)'}"
        lines.append(f"#{at:<3} [{r.get('n')}] {what}")
    return "\n".join(lines)


def replay(record, reps, prompt=None):
    """Ask again, `reps` times. Returns the answers as strings."""
    prompt = prompt if prompt is not None else record["prompt"]
    answers = []
    for _ in range(reps):
        if record["type"] == "decision":
            try:
                verb, arg = loop.plan_from_prompt(prompt, tuple(record.get("excluded") or ()))
                answers.append(f"{verb}: {arg}")
            except ValueError as e:
                answers.append(f"(unparseable: {e})")
        else:
            said = loop.reflect_from_prompt(prompt)
            answers.append(said[1] if said else "(nothing usable)")
    return answers


def main(argv=None):
    p = argparse.ArgumentParser(description="Ask the model again from a recorded prompt.")
    p.add_argument("run", type=pathlib.Path, help="a runs/trajectories/*.jsonl file")
    p.add_argument("--at", type=int, help="the record number from the listing")
    p.add_argument("--reps", type=int, default=5)
    p.add_argument("--show", action="store_true", help="print the recorded prompt and stop")
    p.add_argument("--prompt-file", type=pathlib.Path, help="ask with this prompt instead")
    p.add_argument("--planner", help="try this planner instead of config.PLANNER")
    p.add_argument("--reflect-model", choices=("local", "hosted"),
                   help="replay a reflection on the local or the hosted model (hosted-roles.md)")
    args = p.parse_args(argv)
    config.PLANNER = args.planner or config.PLANNER
    config.REFLECT_MODEL = args.reflect_model or config.REFLECT_MODEL

    records = load(args.run)
    if not args.at:
        print(listing(records))
        return 0
    if not 1 <= args.at <= len(records):
        p.error(f"--at must be 1 to {len(records)}")
    record = records[args.at - 1]
    if args.show:
        print(record["prompt"])
        return 0

    prompt = args.prompt_file.read_text(encoding="utf-8") if args.prompt_file else None
    recorded = (f"{record.get('verb')}: {record.get('arg')}" if record["type"] == "decision"
                else record.get("next") or "(nothing usable)")
    print(f"#{args.at} {record['type']}, {config.PLANNER}, "
          f"{'edited prompt' if prompt is not None else 'recorded prompt'}")
    print(f"  recorded: {recorded}")
    counts = collections.Counter(replay(record, args.reps, prompt))
    for answer, n in counts.most_common():
        print(f"  {n}/{args.reps}  {answer}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
