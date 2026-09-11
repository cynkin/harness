"""Success rate across tiers of increasing difficulty. This is the number to move.

    python scripts/bench.py --reps 3
"""
import argparse, time, traceback
from agent import graph, run

TIERS = [
    ("T1 same-app 3 steps", "click the search bar, clear search bar, type 'distributed systems', press enter"),
    ("T2 same-app 6 steps", "search for 'raft consensus', then click the Images tab, then click the first image result"),
    ("T3 cross-app",        "launch Notepad and type 'hello from the agent' into it"),
]

p = argparse.ArgumentParser()
p.add_argument("--reps", type=int, default=1)
p.add_argument("--steps", type=int, default=20)
p.add_argument("--graph", action="store_true",
               help="use the LangGraph engine, which also tracks sub-goals")
args = p.parse_args()
runner = graph.run if args.graph else run
print(f"engine: {'langgraph' if args.graph else 'loop'}")

print("Switch to Chrome (Google homepage). Starting in...")
for i in range(5, 0, -1):
    print(i, end=" ", flush=True); time.sleep(1)
print()

results = []
for name, goal in TIERS:
    wins = 0
    for r in range(args.reps):
        print(f"\n===== {name} — run {r + 1}/{args.reps} =====")
        t0 = time.time()
        try:
            if runner(goal, max_steps=args.steps):
                wins += 1
        except Exception:
            traceback.print_exc()
        print(f"  ({time.time() - t0:.0f}s)")
        time.sleep(2)
    results.append((name, wins))
    print(f"\n##### {name}: {wins}/{args.reps} #####\n")

print("\n===== SUMMARY =====")
for name, wins in results:
    print(f"  {name:24} {wins}/{args.reps}")
