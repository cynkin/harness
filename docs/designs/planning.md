# Design: a goal in plain words made into a plan

**Status: built 27 Sept 2026** (`agent/planner.py`, `scripts/bench_planner.py`,
`tests/test_planner.py`). Not yet run live.

**Teaches:** plan-and-execute: a text model writes the plan once, and code
carries it out step by step. Also how to check a small model's output in
code, and hand it back to the same model with its mistakes named before
paying for a bigger one. And how an agent knows when to ask instead of guess.

## The problem

Jev picks one move from what the screen offers. It cannot plan. The owner's
examples (27 Sept) name no app, no page and no control:

- "Find out the population of Japan?"
- "Look up the exchange rate for USD to INR, open Calculator, and calculate how
  much ₹50,000 is in USD."
- "Find the official repository for cua, copy the installation command, and save
  it to a text file on the desktop."

The engine's checklist (`Run.checklist`) splits a goal at its commas, but it
can't say where to go first, and it can't carry a value from one app to the next.

## Design

**One plan, four tools.** The planner writes JSON: steps, each with a tool,
and an answer sentence for the terminal.

| tool | who does it | what it does |
|---|---|---|
| `app` | the engine (`engine_graph.run`, a sub-run with the step as its goal) | works one app or site: the only step that touches the screen |
| `read` | code plus a text model | reads one value off the screen in front; kept under a name only if the pages show it word for word |
| `copy` | code | puts a text on the clipboard |
| `save` | code | writes a text file on the Desktop or in Documents, never over an existing one |

Values flow in code: a step says `{rate}` and gets the text the read step
kept, not a model's memory of it. The page, and anything copied, go from
one sub-run to the next.

**Who plans.** qwen3:4b first (free, and it stays on the host). Its plan is
checked in code (`problems()`):

- a `{name}` used before a read step keeps it
- a number, quoted text, site or file name from the goal left out
- a copy or a save the goal asks for, left out
- a save the goal never asked for
- "Open Edge at b:github.com": an address that is not a site
- a thing or person the goal points at without naming it ("the document",
  "him", "the restaurant"), when the plan asks nothing

A plan that fails goes back to qwen with the problems listed, once. If it
fails again it goes to DeepSeek, which is what DeepSeek's credits are kept
for. If nothing passes, the goal is worked as it is, as before.

**Asking.** When the goal can mean two things, the plan comes back with a
question and 2 to 4 options (best guess first) instead of steps. The person
picks one, or types their own ("Something else"), and the goal is planned
again with the answer. At most two questions. If nobody is there, the best
guess is taken and logged. If there's no guess either, the run stops rather
than guessing.

**Where.** `scripts/demo.py` plans a goal that has several parts or asks to
be told something (`planner.worth_planning`). `--plan` and `--no-plan`
override that. `--dry` shows the plan and does nothing. The bench still calls
`engine_graph.run` directly, unplanned.

## Measured (`scripts/bench_planner.py`, 27 Sept, 11 cases, 2 reps)

| | right | by |
|---|---|---|
| qwen3:4b alone, first try | 8/10 on the first 10 cases | |
| + checks, DeepSeek on a failed check | 10/10 | qwen 6, DeepSeek 4 (all three of the owner's examples) |
| + qwen told its problems before DeepSeek | **22/22** | **qwen 22, DeepSeek 0**, median 1.3 s |

qwen's first-try mistakes, all caught by the checks: an answer using
`{population}` with no read step, a missing copy step, "b:github.com", and
not asking which document to rename.

## Not done yet

- **Replanning when a step fails.** Today the run stops and says which step
  failed. `replanning.md` has the idea for the older engine.
- **A live run.** Each `app` step is the engine as it already is, but the
  hand-offs between steps (the page, the clipboard) have only been tested
  with stand-ins.
- **Calculator typing.** "Open Calculator and type '50000 / {rate}'" depends
  on the engine typing into Calculator. That is untested live.
