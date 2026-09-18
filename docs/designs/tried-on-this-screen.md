# Design: "already tried" means tried on this screen

**Status: for later, second** (after `several-windows.md`). No Fable review.
Model: Opus, high effort (a refusal rule; measured over every recorded run
before it goes live). Closes open issue 26. desktop-save 3/3 is the bar.

**Teaches:** a guard against loops has a scope, and the scope is the screen;
measuring a rule change against the whole recorded history, not one run.

## Facts

- desktop-save run 2 (`runs/trajectories/desktop-save-graph-1-1789708174.jsonl`):
  Save clicked with the File name box empty (nothing happened), the box then
  filled and read back `notes.txt`, and the Save that would have worked was
  refused as `already tried`. `recent` holds the last five actions and is
  cleared only by a tick or a scroll.
- The Save-first click itself is the planner's, 5/5 as recorded and 5/5 with
  the effects line rewritten to name the dialog's fields first (Fable, 18
  September). No observation moves it; the outcome tracker already catches it
  (nothing saved), and the rule below is what lets the run recover.
- The rule exists for a reason: a planner repeating a click that did nothing
  (a live search run spent 7 of 17 steps that way). That case is a repeat on
  the **same** screen.

## Design

`state["tried_on"]: dict[str, bytes]`: for each action in `recent`, the
fingerprint of the view (`screen_fp`) when it was tried, written wherever
`_remember` is called with the action, and dropped with it. `loop.refusal`
takes `tried_on` and the current `screen_fp` beside `recent`: an action is
"already tried" only when it is in `recent` **and** `loop.differs(tried_on[action], screen_fp)` is
false, that is, the screen has not moved since. Everything else about `recent`
(the look throttle, the scroll rule, the clearing on a tick) is unchanged;
`barred` is unchanged (a refusal is about the action, not the screen).

The refusal note is unchanged in wording. Nothing the planner reads changes.

## Offline measurement, before any live run

`scripts/replay_refusals.py` (new, small): over every `runs/trajectories/*.jsonl`
with a bench verdict, find each decision the engine refused as already tried
(the history line `That action was already tried and changed nothing` in the
next prompt, or the recorded outcome) and decide under the new rule whether
it would have been allowed: allowed when the description in the prompt at the
refusal differs from the description at the tried action (the trace holds
prompts, not fingerprints; a changed description is the proxy for a moved
screen). Print per run: verdict, the action, allowed-before / allowed-after.
The report carries the table. Expected: desktop-save #8 flips to allowed;
refusals in passing web runs that flip are the risk, and each one is read
and named (a Next that had already moved the page and would now be pressed
again is the case to look for; the outcome tracker and the "screen changed"
history line are what still stand in the way of it).

## Tests (offline)

`tests/test_graph.py`:
1. `test_a_repeat_on_the_same_screen_is_refused` (the fingerprint unchanged).
2. `test_a_repeat_after_the_screen_moved_goes_ahead` (a fill changed the
   view; the earlier click is allowed once and remembered again).
3. `test_tried_on_is_dropped_with_recent` (a tick clears both).
`tests/test_parsing.py`: `test_refusal_judges_tried_on_this_screen`.
`tests/test_replay.py`: `test_replay_refusals_script_reads_a_trajectory`.

## Acceptance (self-checked)

- Tests green; the measurement table in the report with every flipped
  refusal named and judged.
- Live (ask first): `desktop-save` x3 3/3 with `reads back 'notes.txt'` before
  the passing Save in each; `wizard` x3 and `popup` x3 unchanged (the tasks
  where a repeated click is the known danger). One full bench unchanged.
- One commit. Report `docs/reports/tried-on-this-screen.md`.

## Not in scope

- A plan step for the file name in desktop-save (the decomposer folds "save
  them as notes.txt" into one step; the tracker still judges the file).
- Any wording that would stop the Save-first click: measured, nothing moves it.
