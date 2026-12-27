# Agents, next: wait, a shared board, fresh rounds, a router, durable turns (7 Dec 2026)

From `internal notes` and the owner's list (7 Dec). Read in the reference
clones on 7 Dec; their shapes are summarised under each item.

## What there is

`cuse/tools/tasks.py`: `task_start` runs a child in the background with a budget and claims;
`task_list`, `task_result`, `task_send` (steer: the child reads it at its next step),
`task_cancel` (interrupt), `report` (child to parent). A child's end arrives in the parent's
inbox. `cuse/rounds.py`: rounds resume the same session. Roles (driver, helper, checker,
strong) are fixed per job. Resume works from the event log, between steps.

## 1. `task_wait` (DSH `wait_agent`)

`task_wait(ids?, mode "any"|"all", seconds)`: blocks until one (any) or every (all) listed
task has ended, or `seconds` pass (default 60, at most 600), or a message reaches the parent's
inbox (it returns at once so the parent can read it), or the run is stopped. Without ids it
waits on every running task. Returns the states, and the answers of those that ended. Consumes
nothing from the inbox. Effect `read`. Nothing changes for runs that do not call it.

## 2. A shared board children claim from (DSH agent-team, Hermes kanban)

A list of work items the parent and its tasks share for one session, in `Board.items`, each
change appended to `<session>/team.jsonl` (the app's board can read it later; no UI now).

- Item: `id`, `revision`, `subject` (200), `detail` (8000), `state` pending|claimed|done|dropped,
  `owner` (task label or "lead"), `after` (ids that must be done first), `result` (4000).
- Tools, toolset `agents`, offered to the parent and to children started by `task_start`:
  `team_add(subject, detail?, after?)`, `team_list(state?, mine?, ready?)`,
  `team_claim(id, revision)`, `team_done(id, revision, result)`,
  `team_release(id, revision)`, `team_drop(id, revision)` (the lead only).
- Claims: compare-and-set on `revision` under the board lock; a claim needs `pending` and every
  `after` item done. A stale revision is refused with the current one. Only the owner or the
  lead may release or mark done. No time-out reclaim: a task that ends releases what it holds.
- Results are stored on the item (Hermes), so a later item reads what an earlier one found.
- At most 200 items a session. Off nothing: the tools exist but nothing calls them unless the
  model does.

## 3. Ralph-style fresh rounds (DSH `tool-ralph`)

`[limits] goal.fresh` (switch, off): with rounds on, each round after the first starts a new
session instead of resuming. It gets the goal, its round number of the total, and the last
round's answer (at most 16,000 characters) as a hand-over; the files on disk are the memory.
The shared dollar cap, `again()` and `goal.json` (written in the new session) are unchanged.
`--fresh` on the command line sets it for one run. Off: rounds behave as today.

## 4. A per-request model router (pi virtual models)

pi routes with code an extension registers. cuse's plugins never run Python inside cuse (their
tools are sandboxed MCP servers), so the router is a hook instead, on the trusted hooks path:
a `route` hook (`[[hooks]] on = "route"`) gets `{step, reason ("first"|"next"|"retry"),
previous, last (the last three calls and whether they failed), prompt (tokens), images}` before
each driver call and may answer `{"model": "driver"|"helper"|"strong"}`. The first hook that
names a role wins; anything else means the driver. A retry (the last call failed) keeps the
model that failed without asking, as pi does, so its cache stays valid. A change of model is
logged as a `route` event, and every call is counted under its real model (`usage.models`,
`cache.md`). No route hook: the driver, as before.

## 5. Durable turns (pi-durable)

cuse logs each tool result after it runs; a crash between the model's reply and the results
loses the reply. Now:
- The model's reply (text and tool calls) is logged as soon as it arrives (event `reply`), and
  each call is marked `started` before it runs.
- On resume, a reply whose calls have no results is replayed from the log, not asked again:
  calls with effect `read` run again; any other call is given the result "interrupted by a
  crash before its result was stored; check before repeating it" and is not run again.
- Behind `[limits] run.durable` (switch, **off**: it changes what a resume does; asked 7 Dec).
  The resume path is the existing `--resume`; nothing starts by itself. With it on, a run that
  does not crash logs two extra small events a step; the model sees nothing new.

## Done when

- Tests: `tests/harness/test_task_wait.py`, `test_team_board.py`, `test_fresh_rounds.py`,
  `test_router.py`, `test_durable_turns.py`; each new behaviour off or unused leaves the
  existing tests unchanged.
- Live: a run that starts two tasks on a shared board and waits on them; a two-round fresh
  goal; a resume of a session cut after a reply.

## As built (7 Dec 2026)

- **1 `task_wait`** in `cuse/tools/tasks.py`, as designed. "A message" means one that is not a
  task's own end notice (task_wait reports those itself); a message already in the inbox when the
  wait starts does not end it. The inbox is peeked, never drained.
- **2 The board** is `cuse/tools/team.py` (`TeamBoard`; the name `Board` was already the task
  board in `tasks.py`). It lives in the lead's `ctx.state["team"]`; `task_start` hands the same
  object to each child and calls `release_owner` when the child's run ends. Children of
  `task_start` get `team_add`, `team_list`, `team_claim`, `team_done`, `team_release` added to
  their tools (never `team_drop`, never the rest of the agents set); `delegate` children and forks
  do not. Owner names are the task labels ("task 1"). `team_done` on a pending item is the
  lead's only; `team_list` shows results so later items read them. The six tools are in the
  `agents` set, so they are in every run's tool list that has that set.
- **3 Fresh rounds** in `cuse/rounds.py`: with `goal.fresh` on, a later round is a new session
  (`Session.new`, the same workdir), with a `goal_fresh` event naming the previous session and a
  `GOAL_FRESH` reminder carrying the round, how the last ended and its answer (16,000 characters
  at most). The old session's `goal.json` becomes `status: "continued"` with `next`, so a
  `--resume` of it does not run the rounds again. `--fresh` on the command line.
- **4 The router** is a `route` hook event (see `hooks.md`), not a plugin `ROUTERS` list: hooks
  already carried the person's own code. The sample is `examples/route_hook.py` (not enabled).
- **5 Durable turns**: the model's reply was already logged on arrival (the `assistant` event), so
  no `reply` event was added; with `run.durable` on, `Run.call_tool` logs `started` before each
  call, and on a resume or a follow-up `Run.replay_cut` finds a last reply with unanswered calls
  and nothing after it, logs `replayed`, gives the non-read calls (and `finish`, `ask_user`) the
  `INTERRUPTED` result and runs the read calls again through `act` (gate, hooks, journal). Off:
  those calls get the old "Not run" stub as before.

Live (7 Dec, deepseek-flash, mode goal): the board run added two items, started two helper tasks
that each claimed one, `task_wait` (all) returned when both ended, done in 10 steps, $0.0096; a
`--rounds 2 --fresh --steps 3` goal of six files made three files in round 1 and two more in a
new session in round 2 without redoing the first three (out of steps, as the cap meant);
a real session cut just after a reply holding `read_file` and `write_file`, resumed with
`run.durable` on: the read ran again, the write was marked interrupted, the model checked
`out.txt` was missing and wrote it, done.
