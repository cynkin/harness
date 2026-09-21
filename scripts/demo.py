"""Watch the agent do one task end to end.

    python scripts/demo.py
    python scripts/demo.py "search for raft consensus" --dry

--dry sends no input events, so nothing on screen ever changes and the first
screen description is cached for the whole run. That makes it good for checking
the first action or two, and useless for judging a multi-step sequence — the
planner is reasoning about a screen that never advances. Judge full runs live.
"""
import argparse, time
from agent import config, graph, run

# One string. Adjacent literals join; a comma between them would make a tuple,
# and the goal would reach the planner with its parentheses and quotes attached.
DEFAULT = ("click the search box on the Google page, clear it, type 'hello world', "
           "press enter, then go to page 2 of the search results, "
           "then launch notepad and type 'good evening'")

# DEFAULT = "launch notepad"

p = argparse.ArgumentParser()
p.add_argument("goal", nargs="?", default=DEFAULT)
p.add_argument("--dry", action="store_true", help="plan only, send no input events")
p.add_argument("--loop", action="store_true",
               help="run the plain while-loop engine instead of the LangGraph one, "
                    "which tracks outcomes and reports what it could not do")
p.add_argument("--steps", type=int, default=20)
p.add_argument("--workspace", help="a folder the agent may read, write and run commands in "
                                   "(docs/designs/tools-beyond-gui.md); off without it")
args = p.parse_args()
config.WORKSPACE = args.workspace

print(f"GOAL: {args.goal}\nSwitch to Chrome (Google homepage). Starting in...")
for i in range(5, 0, -1):
    print(i, end=" ", flush=True); time.sleep(1)
print()

runner = run if args.loop else graph.run
print(f"engine: {'loop' if args.loop else 'langgraph'}")
runner(args.goal, max_steps=args.steps, dry=args.dry)
