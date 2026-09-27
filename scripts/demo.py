"""Watch the agent do one task end to end.

    python scripts/demo.py "fill the name as 'Ana', then click Save changes"

The agent is agent/engine_graph.py: it works in the window in front when the
countdown ends. For a web page that is cuse's own Chrome, read over CDP — start
it with `python -m agent.browser` and open the page there. Any other window,
including an everyday Chrome, is read through UI Automation.

--dry sends no input events: the Jev engine decides once and says what it
would do (typesafe's dry run). With a plan, --dry shows the plan and stops.

A goal with several parts, or one that asks to be told something, is planned
first (agent/planner.py): qwen3:4b writes the steps, DeepSeek when qwen's plan
fails its checks, and each step is carried out in turn. --plan plans any goal;
--no-plan works it as it is.

    python scripts/demo.py "Find out the population of Japan" --dry

The old engines (--graph, --loop) were retired on 25 Sept 2026: legacy/README.md.
"""
import argparse
import sys
import time

from agent import engine_graph, planner

# A goal or an answer can hold ₹ or é; the Windows console codepage cannot.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# One string. Adjacent literals join; a comma between them would make a tuple,
# and the goal would reach the agent with its parentheses and quotes attached.
DEFAULT = ("click the search box on the Google page, clear it, type 'hello world', "
           "press enter, then go to page 2 of the search results, "
           "then launch notepad and type 'good evening'")

p = argparse.ArgumentParser()
p.add_argument("goal", nargs="?", default=DEFAULT)
p.add_argument("--dry", action="store_true", help="decide once and say what it would do; send no input events")
p.add_argument("--steps", type=int, default=20)
p.add_argument("--plan", action=argparse.BooleanOptionalAction, default=None,
               help="plan the goal into steps first (default: when it has several parts or asks something)")
args = p.parse_args()
planning = planner.worth_planning(args.goal) if args.plan is None else args.plan

print(f"GOAL: {args.goal}\nSwitch to the window to work in. Starting in...")
for i in range(3, 0, -1):
    print(i, end=" ", flush=True)
    time.sleep(1)
print()
if planning:
    planner.run(args.goal, max_steps=args.steps, dry=args.dry)
else:
    engine_graph.run(args.goal, max_steps=args.steps, dry=args.dry)
