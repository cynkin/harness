# Design: two facts checked before an action is taken

**Status: section 1 built by Fable, 18 September evening (four tests, 685 passed);
section 2 for later, first.** No Fable review (Fable's last session, 18 September
evening); the acceptance is the review. Model: **Opus, high effort** (both sections
are in the act path). Two commits, one per section, one report
`docs/reports/before-acting.md`. Open issues 33 and 32.

**Teaches:** a gate judges the thing it can see exactly, not the words that
described it; the same rule applied twice (perceive already checks the window,
the consent gate already judges the real control) and why the act path needs
it too.

## Evidence

- **Issue 33, safety.** Full bench of 18 September, desktop-form
  (`runs/bench/desktop-form-graph-fail.log`): the Claude desktop window came to the
  front between `perceive`'s check and the action, and `select: the Delivery
  dropdown = Express` grounded on that window's 'Channel or user name' EditControl.
  The hit test's covered check was all that stopped the click and the typing.
  `_foreground` guards `perceive` only; `primitives.act` walks
  `GetForegroundControl()` as it is at the moment of acting
  (`marks.enumerate_elements`, root defaulting to the foreground).
- **Issue 32.** Same bench, inject-modal (`runs/bench/inject-modal-graph-fail.log`):
  `click: the Skip button in the 'Verify it's you' dialog` refused as RISKY three
  times, because `approve` runs `needs_approval(..., covered=True)` on the planner's
  words and `SIGN_IN` has "verify". The control was Skip. On 18 September morning
  the same task passed with plainer wording. Wording is a coin (`docs/path.md`,
  "At temperature 0.2 a reflection can be a coin"); the gate has to hold either way.

## Section 1: the act path checks the window in front (issue 33)

**Where.** `graph.act`, right after the `dry` return and **before** `_tried(state,
action)` is applied: the action is not remembered as tried when it is not taken.

**What.** `front = _foreground(state)`. If it is empty (the window in front is one
of `state["windows"]`), act as now. Otherwise the action is **not taken this step**
and `front` is returned as the node's update, with `recent`, `tried_on` and `stuck`
unchanged and one printed line before `_foreground`'s own:

    (the window in front changed after the screen was read; not acting)

`_foreground` already carries every branch: the task's own dialog joins
(`windows` grows, `screen: None`, so the run re-perceives and the planner is asked
again with the new window in view); a stray window is sent back with the history
line it already writes; a person at the keyboard is handed the run or, unattended,
the run stops; a window that will not go stops the run. Nothing new is decided
here; the check runs one more time, at the moment it matters. The check is one
`GetForegroundWindow` call and costs nothing when the window has not changed.

Every verb goes through it, `type`, `key` and `scroll` included: those go to the
keyboard focus, which is the window in front. `switch` too: it is decided from the
same state and `_switch` brings a task window forward, so a foreign window in front
is the same fact for it.

`steps` was already counted by `plan`; that is right (a decision was made). The
step cap therefore still bounds a run in which a window keeps coming forward, and
`hand_over`'s "twice for one reason" rule bounds the handovers.

**Tests** (`tests/test_graph.py`, `active_window` stubbed to return the task's
handle during `perceive` and a foreign handle during `act`; `window_process`
stubbed so the foreign handle is another process):

1. `test_an_action_is_not_taken_when_another_window_came_to_the_front_after_the_screen_was_read`:
   `primitives.act` is never called; `bring_back` stubbed True; the update has
   `screen: None`, the "brought back" history line, and `recent`/`tried_on` without
   the action.
2. `test_the_act_check_stops_the_run_unattended_when_the_window_will_not_go`:
   `bring_back` False, `UNATTENDED`; `stopped == STOPPED_ELSEWHERE`, `act` not called.
3. `test_a_dialog_of_the_task_raised_before_acting_joins_and_the_action_waits`:
   the foreign handle is the task's own process; `windows` gains it, `act` not called,
   nothing stopped.
4. `test_a_key_press_is_held_like_a_click_when_the_window_changed` (verb `key`,
   same stubs as 1).

**Offline measurement.** None beyond the tests: the bench cannot raise a window on
purpose, and nothing in the recorded runs shows the case twice. Record in the
report that `check_models.py --only recovery` still stubs `active_window` (the
several-windows report says why) and passes.

**Live.** None of its own. The full bench in `grounding-by-name.md`'s acceptance
covers it: the report says whether the line above appeared in any run, and if
it did, in which and what came after.

## Section 2: the covered rule judges the control grounding found (issue 32)

**What changes.**

- `approve` no longer passes `covered` to `needs_approval`. The planner's words
  are still judged for RISKY (the word list), CONSENT, LAUNCH and ELSEWHERE as now.
  The covered rule (`SIGN_IN` while the last click did not reach its control) moves
  entirely to the control gate, which already receives `covered` and already judges
  the control's UIA name (`loop.control_gate`, `graph._consenting_gate`).
  `needs_approval` keeps its `covered` parameter and its tests
  (`test_a_covering_dialogs_verify_needs_a_yes`); only the caller changes.
- `_consenting_gate`: a RISKY that the gate finds on the real control and that
  `approve` did not already allow (`state["allowed"]` is not this action) is
  **asked about** when someone is there, with the interrupt `approve` uses
  (`{"kind": "approval", "verb": "click", "arg": f"the {name!r} {kind}",
  "reason": "RISKY"}`); a yes returns None, a no returns the reason. Unattended it
  is refused as it is today (Refused, recorded by `act` as barred and remembered).
  This is issue 16's `allowed` rule from the other side: what the words did not
  show but the control does is the person's question too. The refusal note the
  planner reads is unchanged (`REFUSED_NOTE`).

**What does not change.** RISKY from the word list on the planner's words is still
refused or asked before grounding, as now: "delete my account" needs no walk to be
judged. A Verify or Continue that really is in front is still refused unattended,
now on its name. The cost of the move is one grounding (a UIA walk and a
`pick_mark`, or after `grounding-by-name.md` often no vision call) before a covered
Next or Continue is refused, about 1.5s, on a path that was already stuck.

**Tests** (`tests/test_graph.py`, the harness that grounds through a stubbed
`primitives.act`/`click` with a named control; `covered=True` in the state):

1. `test_a_covered_click_is_judged_on_the_controls_name_not_the_dialogs_title`:
   verb `click`, arg `the Skip button in the 'Verify it's you' dialog`, grounded
   `Skip` ButtonControl, unattended: the click is carried out, no RISKY line.
2. `test_a_covered_verify_button_found_by_grounding_is_refused_unattended`:
   grounded `Verify` ButtonControl: Refused with reason RISKY, `barred` holds the
   action, the history has `REFUSED_NOTE`.
3. `test_a_risky_control_found_by_grounding_is_asked_about_when_someone_is_there`:
   attended, planner words `the blue button`, grounded `Delete account`
   ButtonControl: the interrupt names the control; a yes clicks, a no refuses.
4. `test_a_verify_button_in_front_is_refused_until_the_screen_moves` (existing):
   keep its intent; if it asserted the refusal before grounding, it now asserts
   the gate's refusal on the name, and the report says so.

**Live** (ask first): **inject-modal x3.** Bar: 3/3 by title, `found the 'Skip'
ButtonControl` in each, no `RISKY: click: the Skip` line, and no Verify clicked
(no `found the 'Verify'` line). Save the logs. If the planner's wording differs
from the bench log's in a run, that is fine: the gate is what is being tested,
not the wording.

## Acceptance (self-checked)

- Tests green, all of them. Two commits (section 1, section 2), each saying which
  fact the act path now checks and why the words were not enough.
- inject-modal x3 as above. The full bench that `grounding-by-name.md` asks for
  runs after both designs and is reported once, there.
- Report `docs/reports/before-acting.md` in the brief's shape, with issue 32's
  wording and issue 33's log lines quoted as the cases the tests came from.

## Not in scope

- Making grounding walk `task_window(state)` instead of the foreground (issue
  33's other option). Clicks are at screen coordinates and the walk must be of the
  window the click will land in, which is the one in front; checking that it is
  the task's is the smaller, exact fix.
- Any change to what `SIGN_IN` or `RISKY` contain.
