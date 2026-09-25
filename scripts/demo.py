"""Watch the agent do one task end to end.

    python scripts/demo.py "fill the name as 'Ana', then click Save changes"

The agent is agent/engine_graph.py: it works in the window in front when the
countdown ends. For a web page that is cuse's own Chrome, read over CDP — start
it with `python -m agent.browser` and open the page there. Any other window,
including an everyday Chrome, is read through UI Automation.

--dry sends no input events: the Jev engine decides once and says what it
would do (typesafe's dry run).

The old engines (--graph, --loop) were retired on 25 Sept 2026: legacy/README.md.
"""
import argparse
import time

from agent import engine_graph

# One string. Adjacent literals join; a comma between them would make a tuple,
# and the goal would reach the agent with its parentheses and quotes attached.
DEFAULT = ("click the search box on the Google page, clear it, type 'hello world', "
           "press enter, then go to page 2 of the search results, "
           "then launch notepad and type 'good evening'")

p = argparse.ArgumentParser()
p.add_argument("goal", nargs="?", default=DEFAULT)
p.add_argument("--dry", action="store_true", help="decide once and say what it would do; send no input events")
p.add_argument("--steps", type=int, default=20)
args = p.parse_args()

print(f"GOAL: {args.goal}\nSwitch to the window to work in. Starting in...")
for i in range(3, 0, -1):
    print(i, end=" ", flush=True)
    time.sleep(1)
print()
engine_graph.run(args.goal, max_steps=args.steps, dry=args.dry)
