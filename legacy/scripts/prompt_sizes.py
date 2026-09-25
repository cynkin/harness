"""How big the planner's prompts are, in the planner's own tokens.

    python scripts/prompt_sizes.py                      every recorded run
    python scripts/prompt_sizes.py --latest 30          the 30 newest bench runs
    python scripts/prompt_sizes.py runs/trajectories/wizard-graph-0-1789655835.jsonl

The planner runs at PLANNER_CTX tokens, and a prompt that outgrows it is cut
from the front without an error: the rules at the top of the prompt quietly
disappear. The budget is config.PLANNER_PROMPT_BUDGET, and anything added to the
prompt (notes, a history line) is measured against it here rather than guessed.

Ollama has no tokenize endpoint, so each prompt is sent with num_predict=1 and
its prompt_eval_count read back. Measured: the count is the whole prompt whether
or not Ollama had it cached.
"""
import argparse
import json
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent import config, ollama  # noqa: E402

TRAJECTORIES = ROOT / "runs" / "trajectories"


def tokens(prompt):
    """The prompt's length in planner tokens, as Ollama counts it, template included."""
    r = ollama._HTTP.post(f"{config.OLLAMA_URL}/api/generate", timeout=config.REQUEST_TIMEOUT,
                          json={"model": config.PLANNER, "prompt": prompt, "stream": False,
                                "think": False, "options": {"num_predict": 1,
                                                            "num_ctx": config.PLANNER_CTX}})
    r.raise_for_status()
    return r.json()["prompt_eval_count"]


def bench_runs(latest):
    """The newest `latest` recorded runs the bench judged (they end with a verdict)."""
    runs = sorted(TRAJECTORIES.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [p for p in runs if '"type": "verdict"' in p.read_text(encoding="utf-8")][:latest]


def main(argv=None):
    p = argparse.ArgumentParser(description="Planner prompt sizes against the budget.")
    p.add_argument("runs", nargs="*", type=pathlib.Path)
    p.add_argument("--latest", type=int, help="the newest N bench runs")
    args = p.parse_args(argv)
    runs = args.runs or (bench_runs(args.latest) if args.latest
                         else sorted(TRAJECTORIES.glob("*.jsonl")))

    sizes = []                                  # (tokens, run name, decision number)
    for run in runs:
        for line in run.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record.get("type") == "decision":
                sizes.append((tokens(record["prompt"]), run.name, record.get("n")))
    if not sizes:
        return print("no planner prompts found") or 1
    counts = sorted(n for n, _, _ in sizes)
    largest = max(sizes)
    budget = config.PLANNER_PROMPT_BUDGET
    print(f"{len(sizes)} planner prompts in {len(runs)} run(s): smallest {counts[0]}, "
          f"median {statistics.median_low(counts)}, "
          f"90th percentile {counts[int(0.9 * (len(counts) - 1))]}, largest {largest[0]} "
          f"({largest[1]} [{largest[2]}]); budget {budget}, "
          f"{'within it' if largest[0] < budget else 'OVER IT'}")
    return 0 if largest[0] < budget else 1


if __name__ == "__main__":
    sys.exit(main())
