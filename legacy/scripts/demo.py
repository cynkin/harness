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

The cuse panel (agent/panel, docs/designs/panel.md) opens with the run: its
log, what it is doing, its step, time and token budgets, and the questions and
yeses it needs. --no-panel keeps all of that in this terminal.

--shell works the goal with commands alone (agent/shell.py): files, folders,
scripts, processes, and no window touched, so there is no countdown. A plan's
"shell" steps do the same. --sandbox puts either in a made-up home folder
(agent/sandbox.py) instead of the person's own.

    python scripts/demo.py --shell --sandbox "Find duplicate files in Downloads and list them"

The old engines (--graph, --loop) were retired on 25 Sept 2026: legacy/README.md.
"""
import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))     # the repository, for legacy/

from agent import panel  # noqa: E402
from legacy.agent_engine import engine_graph, planner, sandbox  # noqa: E402
from legacy.agent_engine import shell_agent as shell  # noqa: E402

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
p.add_argument("--shell", action="store_true", help="work the goal with commands only, no window")
p.add_argument("--sandbox", action="store_true", help="in a made-up home folder, runs/sandbox/home, "
                                                      "not the person's own; kept as it is between runs")
p.add_argument("--no-panel", action="store_true", help="no cuse panel: follow and answer the run here, "
                                                       "in the terminal")
p.add_argument("--fresh-sandbox", action="store_true", help="rebuild runs/sandbox/home from the sample files first "
                                                            "(anything added to it is lost)")
args = p.parse_args()
if args.no_panel:
    # Not asked in an open panel either: its Stop, pressed for an earlier run,
    # stopped every later --no-panel run at its first question (8 Oct).
    os.environ["CUSE_PANEL"] = "0"
# The cuse panel (agent/panel): the run's log, what it does now, its budgets and
# its questions, in a window always on screen. Started here if it is not open.
if not args.no_panel and panel.connect():
    panel.tee()
    print("the cuse panel shows this run, and asks its questions")
planning = planner.worth_planning(args.goal) if args.plan is None else args.plan
home = sandbox.make() if args.fresh_sandbox else sandbox.keep_or_make() if args.sandbox else None

if args.shell:
    shell.run(args.goal, home=home, ask=planner._terminal_ask)
    sys.exit()
print(f"GOAL: {args.goal}\nSwitch to the window to work in. Starting in...")
for i in range(3, 0, -1):
    print(i, end=" ", flush=True)
    time.sleep(1)
print()
if planning:
    planner.run(args.goal, max_steps=args.steps, dry=args.dry, home=home)
else:
    engine_graph.run(args.goal, max_steps=args.steps, dry=args.dry)
