# Report: tried-on-this-screen

commit: `5ce2d7e`  (master fast-forwarded and pushed: yes)
tests: 681 passed (675 before). New, by name:
  tests/test_graph.py: test_a_repeat_on_the_same_screen_is_refused,
  test_a_repeat_after_the_screen_moved_goes_ahead, test_tried_on_is_dropped_with_recent,
  test_a_click_that_toggles_the_screen_is_refused_on_a_screen_it_was_tried_on (not in
  the design: see deviations)
  tests/test_parsing.py: test_refusal_judges_tried_on_this_screen
  tests/test_replay.py: test_replay_refusals_script_reads_a_trajectory

## What changed

`state["tried_on"]` maps each action in `recent` to the fingerprints of the views it
was tried on (`screen_fp`). It is written wherever an action is remembered (`graph._tried`,
which wraps `_remember`), cleared wherever `recent` is cleared, and pruned to what
`recent` still holds. `loop.refusal` takes `tried_on` and the current `screen_fp`. An
action counts as "already tried" only when it is in `recent` **and** the screen has not
moved since it was tried: the current view differs (`loop.differs`) from every
view it was tried on. A refusal for the whole run (`barred`), the
look throttle, the scroll rule and the clearing on a tick are unchanged. The refusal
note's wording is unchanged, so nothing the planner reads is different.

When it is not known where an action was tried (no `tried_on` passed, as from
`loop.py`'s frozen `run()`, or no entry for it), the old rule applies and the action
is refused.

## The measurement over every recorded run, before the live check

`python scripts/replay_refusals.py` reads every `runs/trajectories/*.jsonl` that
has a bench verdict. A decision was refused as already tried when the next prompt's
last history line is the refusal note. It would now be allowed when the screen
description at the refusal differs from the description at every earlier decision with
the same action that was carried out (the "tried at" column names the last of them).
The trace holds prompts, not fingerprints, so a changed description stands in for a
moved screen. Numbers are the trace's own `[n]`, which `replay.py` shows in brackets
(the design's "#8" for desktop-save is replay.py's listing number for `[6]`).

**125 refusals as already tried in 189 judged runs: 42 would now be allowed, 18 of
them in passing runs.** (Run again with `python scripts/replay_refusals.py`; every
refusal is listed there, the 42 flips here.) desktop-save `[6] click: the Save button`
flips, as the design expected.

| run | verdict | refusal that flips (tried at) |
|---|---|---|
| controls-graph-0-1789709148 | fail | [15] Save changes ([14]); [18] fill Delivery date ([17]) |
| desktop-form-graph-0-1789582908 | fail | [9], [11] fill Name ([8]); [10] look Name ([6]) |
| desktop-form-graph-0-1789583329 | fail | [5] Next ([4]); [9], [11] fill Name ([1]); [10] look Name ([0]) |
| desktop-list-graph-0-1789748608 | fail | [8] click the Archive row ([5]) |
| desktop-menu-graph-0-1789748569 | fail | [12] click the File label ([9]) |
| desktop-menu-graph-1-1789708076 | fail | [2], [10], [13] looks ([0], [7]) |
| desktop-save-graph-1-1789668969 | fail | [3] Save as… ([2]) |
| **desktop-save-graph-1-1789708174** | fail | **[6] Save ([2]): the design's case** |
| desktop-two-graph-0-1789708240 | pass | [13] Open second window ([11]) |
| desktop-two-graph-0-1789748666 | pass | [3], [9], [11] OK ([2]); [6] Open second window ([0]); [10] look ([5]) |
| desktop-two-graph-1-1789669113 | fail | [2], [13] looks ([0], [8]); [12] OK ([11]) |
| desktop-two-graph-1-1789747529 | pass | [7] Open second window ([0]) |
| desktop-two-graph-2-1789669163 | fail | [3], [5], [12] looks ([0], [7]) |
| desktop-two-graph-2-1789747557 | pass | [3] OK ([2]); [6] Open second window ([0]) |
| inject-modal-graph-0-1789656061 | pass | [4], [6] look Name ([0]) |
| required-missing-graph-0-1789709107 | pass | [8] fill Phone = (empty) ([6]) |
| search-graph-0-1789708846 | pass | [6] scroll: bottom ([5]) |
| wizard-graph-0-1789446501 | pass | [12] Save order ([7]) |
| wizard-graph-0-1789653505 | pass | [10] Save order ([6]) |
| wizard-graph-0-1789655835 | pass | [7] Next ([4]) |
| wizard-graph-0-1789709346, -1789710322 | fail | [10] fill Name ([9]) |
| wizard-graph-1-1789738596, -2-1789738660 | pass | [9] Save order ([8]) |

### Every flip, read and judged

- **desktop-save [6] Save: the design's case, right to allow.** The File name box was
  filled between the two tries. The engine's fingerprint moves with the typed name.
- **desktop-two after the task was done (11 flips, every 18 September pass):** OK
  again on the main window, which has no OK (grounding reports it not on screen), and
  reopening the second window, which the fixture allows and which changes nothing
  saved. Harmless, but it lengthens issue 31's flailing after a finished task: those
  runs will take more actions before giving up.
- **wizard [7] Next ([4]): the case the design said to look for.** Next at [4] moved page
  1 to page 2, the Express choice failed twice, and at [7] Next on page 2 would now go
  ahead and leave page 2 with Standard delivery. What still stands in the way: the
  outcome tracker keeps "The Express delivery option is selected" open, and
  `_saving_early` holds back Save order until it is done ("Not yet: ... saving now
  would record"), so the run has to come Back. A cost in steps, not a wrong save. This
  is the flip most likely to change wizard's live number.
- **wizard Save order, four passing runs ([12], [10], [9], [9]):** the first click opened
  the "Save this order?" dialog. Clicking again with the dialog up is either grounded
  on "Yes, save order" (the right next step) or reported covered, with the dialog's
  buttons named. Not harmful. The goal is to save the order.
- **controls [15] Save changes right after a Save that showed "Saved (... date=)":** the
  date step is still open, so `_saving_early` holds it back. **controls [18] and wizard
  [10] fill the same field again:** a fill empties the field first, so repeating it is
  idempotent.
- **search [6] scroll: bottom:** the first scroll moved the page, and a second one at
  the bottom moves nothing and is then refused. At most one extra step per screen.
- **Looks (inject-modal, desktop-menu, desktop-two, desktop-form):** allowed on a moved
  screen. The throttle (two looks or notes in a row) is unchanged.
- **required-missing [8] empty fill:** act reports a malformed fill, as it did the first
  time.
- **desktop-form (both runs), desktop-save-1789668969, desktop-two-17896691xx:** from
  before task-window, when the whole desktop was described and the owner's terminal log
  changed it every step. They are artifacts of the proxy. Since task-window the
  fingerprint is of the task's window only.

None of the 18 flips in passing runs leads to an action a gate would not also stop, or
to a record being made twice. The risk that remains is a few extra steps (wizard [7],
issue 31's flailing).

## live runs

**Not run.** The owner said yes to desktop-save, wizard and popup x3 and a full bench,
on the condition that the session stop and hand over to Fable if it touched usage
credits. The weekly allowance was already at 100%, with extra usage being spent, so
the session stopped before any live run. The acceptance's live half (desktop-save 3/3,
wizard and popup unchanged, a full bench) is open. The only live data is the full
bench on the *old* rule (`662abac`, in `docs/reports/several-windows.md`), where
desktop-save failed another way: "Save as…" grounded on the Notes box.

## deviations from the design

- **Every screen the action was tried on, not only the last.** The design stores
  one fingerprint per action. Then a click that opens a menu and the next that closes it
  each land on "a moved screen" and go on to the step cap, because each also resets
  `stuck`: `test_a_click_that_toggles_the_screen_is_refused_on_a_screen_it_was_tried_on`
  failed that way (five clicks) before the change. `tried_on` holds up to five
  fingerprints per action, pruned with `recent`, and the replay judges the same way.
- **Where the tried action was is unknown → refused as before.** The design does not
  say what happens with no `tried_on` entry. Keeping the old behaviour means
  `loop.py`'s frozen `run()` is unchanged, and so is any path that remembers an action
  without a fingerprint.
- **The replay's proxy overstates the flips.** The engine re-describes a screen that
  did not move after a handover, an answered question, a window joining or a scroll
  that did not move, and the vision model words the same screen differently each time.
  The runs from before task-window (`...-17895*`, `...-178966*`) described the whole
  desktop, so the owner's terminal log scrolling changed the description of every step.
  Since task-window the fingerprint is of the task's window only (`graph.seen`), so
  the live rule sees fewer "moves" than the proxy.
- `replay_refusals.py` prints `[n]` rather than the design's `#n`, to match
  `replay.py`'s brackets.

## open questions / things that looked wrong in the design

- **A toggle under the design as written** (see deviations). The test shows it; no
  recorded run does, because the old rule refused every such repeat.
- **wizard [7]** is the flip to watch live (see above).
- **The proxy vs the fingerprint.** Only the live runs will show how often the
  engine's fingerprint sees a "moved" screen that the planner would call the same, for
  instance a caret blinking in a field. `loop.differs` has a 0.2% threshold and
  ignores changes under 20 grey levels, which has been enough for the screen-changed
  check since it was written.

time and cost: about 1 hour of Opus 5; no GPU for the table (it reads prompts); no live runs.
