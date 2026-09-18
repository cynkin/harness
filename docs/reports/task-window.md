# Report: task-window

commits: `b529c27` (sections 1 and 4: the crop, defence 8), `9d00139` (sections 2 and
  3: the foreground check, the key gate), `85e6fab` (desktop-menu fixture wording,
  asked for by the design before its live runs). master fast-forwarded and pushed: yes.
tests: 610 passed (592 before). New, by name:
  tests/test_graph.py: test_the_vision_model_sees_only_the_task_window,
  test_the_whole_screen_when_the_rect_is_unknown, test_grounding_keeps_the_full_frame,
  test_no_vision_call_takes_a_raw_screenshot, test_a_dialog_the_app_raised_by_itself_joins_the_windows,
  test_a_foreign_window_in_front_is_brought_back,
  test_a_foreign_window_that_stays_in_front_hands_over_then_stops,
  test_a_key_that_switches_windows_is_refused_without_asking (not in the design: the
  approve path of section 3)
  tests/test_parsing.py: test_keys_that_switch_windows_are_refused (9 cases)
  tests/test_native_controls.py: test_window_rect_falls_back_and_clamps
  Changed: test_routing_is_data_and_can_be_drawn (the `hand_over` node); the graph
  harness stubs `window_rect` (None) and `bring_back` (True).

## offline measurements

1. `scripts/probe_window.py`, 18 September. The owner's Obsidian window was behind the
   fixture this time (Fable's run had his Gemini chat).
   Before (the probe as Fable left it):

       UIA rect: (924, 609, 2274, 1389)  visible: (935, 609, 2263, 1378)
       FULL describe 1-3: "The Obsidian note-taking application is open, displaying a
         document titled 'OPUS' ... A modal dialog titled 'Two windows' ..." (3/3 about Obsidian)
       FULL look: 4817
       CROP describe 1-3: "A window titled '[cuse] Two windows' is open. It displays the
         text 'Code: 4817' and a button labeled 'Open second window.'" (3/3)
       CROP look: 4817

   After, with one line added to the probe that crops through the graph's own helper:

       graph.seen: (1328, 769)  same pixels as CROP: True

   So what `perceive` now gives the vision model is exactly the probe's CROP.
2. `check_models.py --only verifier --only rechecks --only recovery --only reflection`
   after the change: every check that must pass did (verifier 11 ok + the known
   limit 0/3 as always; rechecks 4 ok; recovery 3/3; reflection popup, wizard,
   cookies, modal 3/3). These sections run on recorded screenshots, so they check that
   nothing else in the models' inputs moved.
3. Replays of this batch's failures, 5 asks each, qwen3:8b:
   - desktop-save run 2, #3 (Save As open, description says the File name box is
     empty): recorded `click: the Save button`; replayed **5/5 click: the Save button**.
   - desktop-menu run 3, #4 (Settings dialog open, Theme showing Light): recorded
     `click: the OK button`; replayed **5/5 look: the Theme dropdown options**. The live
     OK was a draw at temperature 0.2.

## live runs

`py .\scripts\bench.py --task desktop-two --task desktop-menu --task desktop-save --reps 3`,
run by the owner on 18 September. **3 of 9 passed, no false claims.**

| task | before (native-suite, 17 Sept) | now |
|---|---|---|
| desktop-two | 0/3 (one an error) | **2/3** (61s, 52s) |
| desktop-menu | 0/3 | **1/3** (26s) |
| desktop-save | 1/3 | **0/3** |

What the acceptance asked to see:
- Every log shows `(seeing the window '[cuse] ...' only, WxH)` at the start, and again
  each time the window changed: `'Settings' only, 758x439`, `'Save As' only, 1577x988`,
  `'Second window' only, 818x439`, and back to `'[cuse] Saved: theme=Light'` after the
  dialog closed.
- No description names a window the task did not open. Checked in all 9 trajectories:
  no Obsidian, Gemini, PowerShell, terminal, chat or `/compact` in any prompt (the only
  "browser" hits are the planner's fixed instructions).
- **desktop-two 3/3 is not met.** The failing run is issue 24 (below).
- The desktop-menu fixture change did what it was for: step 3 ("The Settings window
  shows that changes have been saved") was confirmed on screen in both runs that
  clicked OK. Run 3 saved theme=Light because it clicked OK without choosing Dark.
- Section 2 did not fire live: no window the task did not open came to the front
  during a run. The owner saw the terminal sit between the two fixture windows at one
  point. That is behind, not in front: the crop is of the window in front, so it does
  not reach the models.
- The full bench was run afterwards: see the next section. 19/23, and the four
  failures are not from the crop.

## The full bench, 18 September (owner-run)

The 23 original tasks (24 less the one the owner's working copy of `bench.py` drops),
one run each: **19/23, no false claims**, against 23/24 on 17 September. Failed:
controls, cookies, wizard, misclick. Re-run: cookies 0/1, wizard 0/1, misclick 1/1;
controls was stopped by the owner at step 19.

**The crop did not change what the web tasks were shown.** Every Chrome log says
`seeing the window '... - Google Chrome' only, 3200x2000`: Chrome is maximised over the
whole 3200x2000 screen, so the crop is the whole frame, pixel for pixel. No foreign-window
line and no ELSEWHERE refusal appears in any web run. What did change for every web task
since the last full bench is the planner's action list: `note:` (working-notes,
`91cf2e7`) and `switch:` (native-suite, `811c758`), neither of which was ever
bench-tested. Measured by replay, 5 asks each:

- **cookies** (`cookies-graph-0-1789710291.jsonl`, #5): after reflection's advice
  "Close the 'Cookie settings' dialog by *selecting* 'Reject non-essential cookies'",
  the planner answers `select: the Reject non-essential cookies ...` 5/5 as recorded,
  5/5 with the note and switch lines removed, and **`click:` 5/5 with "selecting"
  changed to "clicking"**. A `select` without `=` is a malformed action, so the button is
  never pressed. The 17 September passes had reflection say "Click 'Reject...'". Not
  the new lines; reflection's verb (issue 28). The cookie rule itself is unchanged and
  lets the agent press "Reject non-essential cookies" freely.
- **wizard** (`wizard-graph-0-1789709346.jsonl`, #1, the first decision): as recorded,
  3/5 look for the Express option first (the out-of-order start that became the
  failure); with the note and switch lines removed 0/5 (4/5 look at Name and Email,
  1/5 fill Name); with the 17 September screen description (which says the Next button
  is disabled) 0/5. Weak evidence that the new lines, and the description's variance,
  both push the first move (issue 29).
- **controls** failed on the date field again ("5 October 2026" into a dd-mm-yyyy box,
  then "05-10-2026" refused as already tried) and the Express radio (issue 2, the known
  flaky one). **misclick** passed on the re-run.

**Section 2 fired live for the first time**, in the controls re-run:
`(another window, 'Windows PowerShell', had come to the front; brought the task's back)`.
That was the owner clicking into his terminal, most likely to stop the run: the engine
did what it was built to do and put Chrome back over him. See the open question below.

## Why the six failures failed

- **desktop-two run 3: the crop hid the main window (issue 24), and the person's
  answer was refused (issue 25).** This run opened the second window before reading the
  code. From then on the models were shown the second window only, so
  `look: for the code shown in the main window` answered "there is no code shown in the
  main window" twice. The made-up check looked at the same crop. The planner then
  used `ask`; the owner typed 4817 twice, and both fills were refused as made up,
  because `value_source` counts look answers and notes but not an answer to `ask`.
  `switch` was never used. Runs 1 and 2 read the code first and passed.
- **desktop-save, 3 of 3: the planner clicks Save before filling the File name box
  (issue 26).** The description says the box is empty. Replayed 5/5 the same. The plan
  has no step for the file name. In run 2 the fill did happen afterwards, and the Save
  after it was refused as "already tried": `recent` is not cleared when a different
  action changes the screen. Runs 1 and 3 said `done` and the step was skipped. The
  17 September pass filled the box first; with 3 runs either side I cannot tell whether
  the crop changed the odds. The description of the Save As dialog is correct in all
  three runs.
- **desktop-menu run 2:** `look: for the File menu item to open Settings -> not visible`
  on the main window's crop, then after clicking File (`new on screen: Settings...
  (items)`) the planner looked again and clicked File again, both refused as already
  tried, and never clicked Settings.... Two reflections sent it looking for a theme
  control that was not open. **Run 3:** OK clicked before Dark was chosen (a draw, see
  replay 3), and nothing then reopened the dialog.

## deviations from the design

- **The handover is its own graph node, `hand_over`, not an interrupt inside
  `perceive`.** LangGraph answers an interrupt by running the node that raised it again
  from the top. From inside perceive's check, the second pass can find the task's window
  already back in front and never reach the interrupt, so the "screen=None, one more
  try" after a handover would depend on timing. perceive sets `handing_over` (the why);
  `check_budget` routes to `hand_over`, which always interrupts, then tries once more and
  either continues to `perceive` or stops with `stopped: "another window is in front"`.
  `graph._handover(request)` (notify, `!! handing over: <why>`, Enter) and the history
  line `The person took over for a moment (<why>) and has handed back.` are written as
  `handover.md` section 1 specifies, so that design builds on them rather than beside them.
  The interrupt carries the task's window, and `run()` brings that window back after
  the handover, not whatever was in front.
- **`_settle` still compares whole frames.** The design moves fingerprints to the crop
  and lists where; `_settle` is not on the list. The window can change during settling
  (a dialog opening outside the old window's rectangle), and a whole frame sees that.
  The cost is waiting out an animation behind the task, as before. `moved_on` and
  `_look_further`'s "did the page scroll" use the crop.
- In `act`, the crop after an action uses the window list *including* a window that
  action just made join, so a dialog the click opened is what gets checked and described.
- Test 9 stubs `primitives._frame_rect` / `_outer_rect` rather than ctypes itself: the
  two OS calls are split out so the fallback and the clamping can be tested without a
  fake `windll` that writes into a `byref`.
- The ELSEWHERE key refusal prints `(refused: key: ... would take the keyboard to another
  window)`; the design names only the reason and the note.
- The grep test is an AST walk: each `vision.` call's first argument is `seen(...)` or a
  name that function assigned from `seen(...)`, so `view = seen(state, frame)` followed by
  a loop of checks is allowed and a raw frame is not.

## open questions / things that looked wrong in the design

- **Bringing the task's window back can fight the person.** When the owner clicks into
  his own terminal during a run (to stop it, or to answer something), section 2 puts the
  task's window back over it. That is right for a notification and wrong for a person
  at the keyboard, and the engine cannot tell them apart. The emergency stop (pointer
  in a corner) and Ctrl+C in the terminal still work. Worth a sentence in the design's
  successor: perhaps a foreign window that the *mouse* just clicked is a person, and
  hands over rather than being sent back.

- **The window in front is not always the only window the task needs.** The design put
  "several task windows side by side" out of scope, and set desktop-two 3/3 as the bar,
  and desktop-two is exactly a task that needs to read one window while another is in
  front. `switch` exists but the planner did not use it, and nothing tells it which
  windows it has. Issue 24 has two ideas to measure.
- The acceptance's desktop-two bar is judged on the title, and runs 1 and 2 "passed"
  while the run itself reported two steps it could not do, because the plan had two
  steps no screen can show (issue 27). The number is honest about the page and says little
  about the run.
- desktop-save got worse (1/3 to 0/3) for reasons that look like the planner and the
  repeat rule, not the crop. I am not sure of that with three runs, and it is the first
  thing the full bench will not tell us either, since it has no native tasks beyond
  desktop-form.
- Things that should be watched in the full bench: whether cropping Chrome to its
  window changes any web description (the taskbar and the clock were in every screen
  description before), and whether a web task ever sees a foreign-window line (it
  should not).

time and cost: about 2 hours of Opus 5; GPU about 6 minutes offline (two probe runs,
  check_models, three replay batches); live 9 runs, about 6 minutes, run by the owner.
