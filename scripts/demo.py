"""Watch the agent do one task end to end.

    python scripts/demo.py
    python scripts/demo.py "search for raft consensus" --dry
"""
import argparse, time
from agent import run

# DEFAULT = ("click search bar, clear search bar, type 'hello world', press enter, "
#            "go to page 2 of the search results")

DEFAULT = "launch notepad"

p = argparse.ArgumentParser()
p.add_argument("goal", nargs="?", default=DEFAULT)
p.add_argument("--dry", action="store_true", help="plan only, send no input events")
p.add_argument("--steps", type=int, default=20)
args = p.parse_args()

print(f"GOAL: {args.goal}\nSwitch to Chrome (Google homepage). Starting in...")
for i in range(5, 0, -1):
    print(i, end=" ", flush=True); time.sleep(1)
print()

run(args.goal, max_steps=args.steps, dry=args.dry)
