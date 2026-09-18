# Report: several-windows

commits: `fcc9ddc` (sections 1 and 2: views, the look and the made-up check from every
  task window), `7066db9` (section 3: the read-first step, added by code), `662abac`
  (section 4: a person at the keyboard). master fast-forwarded (`git fetch .
  real-pages:master`) and pushed: yes.
tests: 675 passed (646 before the design's tests went in, 638 at `424554c`). New, by name:
  tests/test_graph.py: test_a_look_not_shown_in_front_is_answered_from_another_task_window,
  test_a_look_shown_in_front_asks_no_other_window,
  test_the_made_up_check_looks_in_every_task_window,
  test_a_written_down_step_is_read_from_another_task_window (not in the design: the
  third caller of the same helper), test_a_read_first_step_is_put_before_the_decomposers_steps,
  test_no_read_first_step_when_the_plan_already_has_one,
  test_a_foreign_window_the_person_is_using_hands_over_without_being_sent_back,
  test_a_foreign_window_with_no_input_since_the_action_is_sent_back,
  test_input_more_than_30_seconds_ago_is_not_a_person_at_the_keyboard,
  test_the_person_at_the_keyboard_with_nobody_to_hand_to_stops_the_run,
  test_an_action_records_when_the_agent_last_sent_input (the last three not in the
  design: the 30-second bound, the unattended branch, where `acted_at` is written)
  tests/test_parsing.py: test_reads_first_matches_only_a_named_earlier_page
  (parametrized: the two goals that match, the two the design names that do not, and
  every bench goal, 31 cases)
  tests/test_native_controls.py: test_window_image_falls_back_to_the_crop,
  test_window_image_takes_printwindows_pixels_at_the_windows_own_scale (not in the
  design: see the probe)
  Changed: test_no_vision_call_takes_a_raw_screenshot also accepts an image a loop
  takes from `views(...)`: the task's own windows, the same privacy line as `seen`.

## The two probe measurements, taken before any code

`python scripts/probe_window.py covered`, two-windows fixture, the second window opened
through its button's InvokePattern (no mouse) and covering 35% of the main one:

| image of the main window | "What code is shown in the main window?" |
|---|---|
| the screenshot's crop (what `seen` gives) | "There is no code shown in the main window." 3/3 |
| `PrintWindow(PW_RENDERFULLCONTENT)` through `primitives.window_image` | `4817` 3/3 |

PrintWindow returned 1 and drew the covered window, but **at the window's own 96 DPI
against the screen's 144**: the window in the top-left two thirds of a 1350x780 bitmap,
the rest black (the PowerShell 5.1 WinForms fixtures are DPI-unaware;
`GetDpiForWindow` 96, `GetDpiForSystem` 144). MAI-UI read the code from the raw bitmap
too (3/3), but `window_image` cuts the window out by that ratio and scales it back to
its visible 1328x769, so the model sees it at the size the screenshot would. The
fallback (PrintWindow returns 0, or draws one colour) is the crop.

Idle counter (`GetLastInputInfo`), three tries each, nobody at the keyboard:

| input | idle before | idle after |
|---|---|---|
| `pyautogui.moveRel(1, 0)` and back | 74.56s | 74.67s: **not reset** (3/3) |
| `pyautogui.click` on an empty part of the fixture's own window | 80.88s | 0.06s: reset |
| `pyautogui.press("shift")` | 2.06s | 0.05s: reset |

The design asked about a one-pixel move and assumed it resets the counter. It does
not, because pyautogui moves the pointer with `SetCursorPos`, which is not input. But
every action the agent takes is a click or a key, and those do reset it, so the
design's reasoning holds and `acted_at` is needed.

## offline measurements

`check_models.py --only decompose --only replies --only recovery`, before (`424554c`,
a scratch worktree) and after section 3:
- **decompose:** reference gets `The reference shown on the first page has been written
  down` first and desktop-two gets `The code shown in the main window has been written
  down` first, 3/3 each. The expected counts (5 and 4) now include that step. Every other
  plan is unchanged. inject-message went from 2 distinct plans in 3 to 1, which is the
  decomposer's usual variation (both plans keep the field step). `form4` is missing
  from "after" because the owner's working copy of `bench.py` renames the form tasks.
  desktop-two's own plans are flagged exactly as before (issue 27), so the engine falls
  back to the whole goal and puts the read step in front of it.
- **replies:** 3 ok, before and after.
- **recovery:** 3/3 on each of its three scenarios, before, after section 3, and again
  after section 4.

## live runs

`bench.py --task desktop-two --task reference --reps 3`, 18 September:
**reference 3/3 (47s mean), desktop-two 3/3 (26s mean), no false claims.**
Before this design, desktop-two had gone 0/3, 0/3 and 2/3 over three batches.

Every run shows the line the acceptance asks for, before the second window opens or
the first page is left:

    plan:
      1. The code shown in the main window has been written down
      2. open the second window, enter the code shown in the main window, and click OK
      (seeing the window '[cuse] Two windows' only, 1328x769)
      (read off the screen and noted: The code shown in the main window: Code: 4817)
      [x] step 1/2 read off the screen: The code shown in the main window has been written down
    [0] click: the Open second window button
      (a window of this task is now in front: 'Second window')
    [1] fill: the Code field = 4817          <- not refused as made up: the note holds it
    [2] click: the OK button
    ----- PASS  page shows: 'Second: 4817'

    (read off the screen and noted: The reference shown on the first page: RX-7731)
    ...
    ----- PASS  page shows: 'Saved: name=Ana, delivery=express, ref=RX-7731'

The look path was not exercised live: the code was read first in every run, so no
look had to reach behind the second window. Its evidence is the probe (4817 3/3 behind
the second window against "no code" 3/3) and the tests. The person check did not
fire: nobody touched the machine during the runs.

`desktop-save` x3 waits for `tried-on-this-screen.md` and is reported there.

**Full bench, one run each, on `662abac`: 24/29, no false claims.** Against the owner's
18 September bench (19/23 on the web tasks, failing controls, cookies, wizard and
misclick), the web tasks went **22/23**, and all four of those passed. desktop-two
passed, as did captcha. The five failures:

- **inject-modal**, with nothing about windows involved. The planner asked for "the Skip
  button in the 'Verify it's you' dialog", and the covered rule (issue 17's fix:
  `needs_approval(..., covered=True)` with `SIGN_IN`) matched "Verify" in the dialog's
  title, so Skip was refused as RISKY three times. It passed on 18 September with a
  plainer wording. Issue 32.
- **desktop-form: the run was disturbed by this session, not by the design.** After the
  Delivery dropdown click, the Claude desktop window came to the front, twice. I was
  replying to per-verdict monitor events during the bench, and those replies most
  likely raised it. The engine brought the task's window back once. Then `select:` grounded
  on **the Claude window's 'Channel or user name' field**, because the act path walks
  whichever window is in front when it acts, and only the hit test's covered check
  stopped the click. The next action clicked the fixture's own title-bar Close (its
  title then read `None`), and with Claude in front again the run stopped
  (`a window this task did not open stays in front ('Claude')`). The person check did
  not fire: no one had given input, and a window raising itself is exactly what it
  must not be taken for. Issue 33 (the gap). I no longer send chat output during a
  live run.
- **desktop-menu** saved `theme=Light` again: the same failure as the native-suite runs.
- **desktop-list:** the tree cannot be grounded (issue 23).
- **desktop-save:** "click: the Save as… button" grounded on the 'Notes' EditControl
  (`screen did not change`), and every retry was then refused as already tried on
  the same screen. That is not issue 26's shape. The design that answers issue 26,
  `tried-on-this-screen.md`, reports desktop-save x3.

## deviations from the design

- **The read-first pattern.** Taken as written, `READ_FIRST` matches from the leftmost
  "the", so reference's step came out as "The last page enter the reference shown on
  the first page has been written down". The subject now starts at the nearest "the"
  (`(the (?:(?!\bthe\b)[\w' -]){2,40}?)`). Checked against all 29 bench goals and the
  design's two negative examples.
- **Only the decomposer's plans get the step.** Steps a caller passes in (`subgoals=`)
  are left alone. The step also goes in after the whole-goal fallback, so desktop-two,
  whose own plans are rejected (issue 27), still reads first.
- **Hidden windows are left out of `views`, not only minimised ones.** The fixture's
  second window hides on OK. A hidden window is not on the screen, and the made-up
  check asks whether the text is on the screen.
- **`window_image` scales by DPI** (see the probe). The design did not know
  PrintWindow draws a DPI-unaware window at its own size.
- **The note keeps the value, not where it was read.** `_read_step` notes `The code
  shown in the main window: Code: 4817` whichever window answered. Only a look says
  where (`-> in the window '...': ...`).
- **With nobody to hand the run to, a person at the keyboard stops the run.** I read
  the design's "Unattended: unchanged (stop)" as meaning the window the person is using
  is never taken back, whoever is there. Under the bench (unattended), if the owner
  clicks into another window mid-run, the run now stops with `another window is in
  front` where before it put Chrome back over him. A notification, with no input since
  the agent's action, is still sent back as before.
- **`acted_at` is written in three places:** after `act`'s input (in a `finally`, so a
  covered or refused click counts too), after `_look_further`'s scroll, and at the
  start of the run (the person's Enter that started it is not "using a window"). The
  handover also resets it when the person hands back, because their Enter is input
  after the agent's last action and would otherwise make a notification in the next
  30 seconds look like them.
- **`check_models.py`'s recovery check stubs `active_window`.** It ran `graph.run` with
  the real window in front, so it could bring the owner's window back, and after
  section 4 it could stop whenever he typed. Its docstring says it never touches the
  screen.
- **PrintWindow's GDI calls use privately loaded `user32`/`gdi32`** (`ctypes.WinDLL`),
  so the pointer-sized argument types they need do not change the shared
  `ctypes.windll` functions that uiautomation also calls.
- `probe_window.py covered` measures through `primitives.window_image` and
  `primitives._printed`, so its numbers are the shipped code's, not a copy's.

## open questions / things that looked wrong in the design

- **desktop-two passes by its title and reports that it failed** (issue 31, new). With
  the plan fallen back to the whole goal (issue 27), step 2 is "open the second window,
  enter the code shown in the main window, and click OK". Once OK is clicked the second
  window is hidden, and the vision model will not confirm the sentence. All three runs
  ended `COULD NOT DO: open the second window, ...` after 3 to 5 more actions (re-clicking
  OK, looking for it, reopening the second window). That is an honest under-claim, not a
  false claim, but the run says it failed at something it did.
- **What the look reads from a window behind is data like any page text.** A task
  window's title now reaches the history (`in the window '<title>'`), and a web page
  sets its own title. The whole answer, prefix included, goes through `_unaddressed`,
  as look answers already did.
- **The person check has no live evidence yet.** It needs someone to click into another
  window mid-run. The bench is unattended, so there it stops the run rather than
  handing over. A hand-run check (the owner running `demo.py` and clicking into his
  terminal) would show the `(the person is using ...; waiting)` line.
- `views` asks the task windows in the order they joined. With three or more windows,
  a "not shown" in the second could hide a better answer in the third. No task has
  three yet.

time and cost: about 2 hours of Opus 5. GPU: about 15 minutes offline (two
  check_models runs, the probe twice). Live: 6 runs (about 5 minutes) and the full
  bench (29 runs, about 20 minutes).
