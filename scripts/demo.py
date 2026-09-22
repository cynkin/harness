"""Watch the agent do one task end to end.

    python scripts/demo.py "fill the name as 'Ana', then click Save changes"
    python scripts/demo.py "..." --graph        # the vision-and-planner graph, for comparison
    python scripts/demo.py "..." --loop         # the plain while-loop

By default the agent is agent/engine_graph.py: it works in the window in front
when the countdown ends. For a web page that is cuse's own Chrome, read over
CDP — start it with `python -m agent.browser` and open the page there. Any other
window, including an everyday Chrome, is read through UI Automation.

--dry (graph and loop only) sends no input events: good for checking the first
action or two, useless for judging a whole run.
"""
import argparse
import time

from agent import engine_graph, graph, run

# One string. Adjacent literals join; a comma between them would make a tuple,
# and the goal would reach the planner with its parentheses and quotes attached.
DEFAULT = ("click the search box on the Google page, clear it, type 'hello world', "
           "press enter, then go to page 2 of the search results, "
           "then launch notepad and type 'good evening'")

p = argparse.ArgumentParser()
p.add_argument("goal", nargs="?", default=DEFAULT)
p.add_argument("--graph", action="store_true", help="the vision-and-planner LangGraph agent")
p.add_argument("--loop", action="store_true", help="the plain while-loop agent")
p.add_argument("--dry", action="store_true", help="graph and loop: plan only, send no input events")
p.add_argument("--steps", type=int, default=20)
args = p.parse_args()

print(f"GOAL: {args.goal}\nSwitch to the window to work in. Starting in...")
for i in range(5, 0, -1):
    print(i, end=" ", flush=True)
    time.sleep(1)
print()

if args.loop or args.graph:
    print(f"engine: {'loop' if args.loop else 'graph (vision and planner)'}")
    (run if args.loop else graph.run)(args.goal, max_steps=args.steps, dry=args.dry)
else:
    print("engine: engine_graph (Jev)")
    engine_graph.run(args.goal, max_steps=args.steps)
