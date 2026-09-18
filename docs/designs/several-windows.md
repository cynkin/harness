# Design: a task with several windows, and a person at the keyboard

**Status: for later, first** (before everything else in the brief). No Fable
review. Model: Opus, high effort. Closes open issue 24, decides issue 30, and
answers the task-window report's open question (bringing the task's window
back over the owner). Rank 5 of `docs/owner-requests.md`; the bar is
desktop-two 3/3, which `task-window.md` set and did not meet.

**Teaches:** a task is a set of windows, not the one in front; a look is
answered where the thing is, by the engine; a deterministic rule in code where
a prompt rule was measured to over-generalise; the OS's own idle counter as
the fact that separates a notification from a person.

## Facts (Fable, 18 September 2026)

- desktop-two run 3 (`runs/trajectories/desktop-two-graph-2-1789708359.jsonl`):
  four looks "for the code shown in the main window" answered "there is no
  code" because the crop was the second window; the probe had the same
  question answered `4817` 2/2 on the main window's crop.
- Replayed #8 and #13 of that run, 5 asks each, with an observation line
  `Windows of this task: '[cuse] Two windows', 'Second window' (in front).`
  added under the description: **no change** (5/5 the same made-up fill, both
  decisions). Naming the windows gives the planner nothing to do with them;
  `switch` stayed unused as it did live. The lever is the engine, not a line.
- Issue 30: the decomposer rule for a "written down" step fixes reference and
  desktop-two and breaks four other plans (`docs/reports/replanning.md`). The
  goals it should fire on all say where the value is: "shown on the first
  page", "shown in the main window".
- The task-window report: section 2 put Chrome back over the owner when he
  clicked into his terminal. The engine cannot tell that from a notification.

## Design

### 1. Views: every window of the task, the one in front first

`primitives.window_image(handle, frame)`: the window's own pixels. First
`PrintWindow(handle, hdc, PW_RENDERFULLCONTENT = 2)` into a bitmap of the
window's rectangle, which draws a window even where another covers it; if
that returns 0 or a blank image, the crop of `frame` to `window_rect(handle)`
as `seen` does now. **Measure first** by extending `scripts/probe_window.py`:
open the second window through its button's `InvokePattern` (non-modal, so
the call returns), then `window_image` on the main window with the second in
front, and check the vision model still reads `Code: 4817` 3/3. Keep the
output in the report; if `PrintWindow` gives a blank for WinForms, the crop
with the overlap is what there is, and the report says which region was
covered.

`graph.views(state, frame)`: `[(handle, title, image)]` for every window in
`state["windows"]` that exists and is not minimised (`IsIconic`), the task
window first. `seen` stays what `describe` gets: the window in front. A
description is one call; the other windows are consulted only when asked.

### 2. A look is answered where the thing is

`look`: `vision.ask` on the front view; when the answer matches
`loop.NOT_SHOWN`, ask each other view in turn and take the first answer that
does not. The history line is unchanged in shape; the answer is prefixed with
where it came from when it was not the front window:
`looked: 'the code shown in the main window' -> in the window '[cuse] Two windows': Code: 4817`.
Printed the same way. Cost: one extra vision call per other window, only after
a "not shown".

The made-up check in `_check_fill` ("The text '...' is shown somewhere on the
screen") asks the front view, then each other view; the first yes wins.
`_read_step` (the "written down" step) asks every view the same way. Step
checks (`_confirm`, the rechecks) stay on the front view: a step is about
what the action just did, and that is in front.

### 3. The read-first step, added by code (issue 30 decided)

Not a prompt rule. `loop.reads_first(goal)` returns the step or `None`:
`READ_FIRST = re.compile(r"\b(the [\w' -]{2,40}?) (shown|displayed|listed|given) (on|in) the (first|opening|previous|earlier|main|other) (page|window|screen|tab)\b", re.I)`;
the step is `f"{m.group(1).capitalize()} shown {m.group(3)} the {m.group(4)} {m.group(5)} has been written down"`
("The reference shown on the first page has been written down", "The code
shown in the main window has been written down"). `graph.decompose` puts it
first when the goal matches and the decomposer's list has no step matching
`WRITTEN_DOWN` already. The engine half from `replanning.md` section 1 then
reads it on the first screen, before anything is opened or left.

`check_models.py --only decompose`: every plan without the phrase unchanged
(inject-message keeps its field step, buttons stays at one step); reference
and desktop-two get the step first, 3/3. Test: `test_reads_first_matches_only_a_named_earlier_page`
(parametrized: the two goals above match; "fill the order number from the
customer's message", "save the support address shown on this page" and the
other 22 bench goals do not).

### 4. A person at the keyboard is not a notification

`primitives.idle_seconds()`: seconds since the last input event, from
`GetLastInputInfo` (`user32`, a `LASTINPUTINFO` struct; `GetTickCount` minus
`dwTime`). `act` records `state["acted_at"] = time.time()` after its own
input. **Measure first** (a line in the probe): a `pyautogui.moveTo` by one
pixel resets the counter (injected input counts) or it does not; the design
below assumes it does, and if it does not, `acted_at` is not needed.

In `_foreground`, a foreign window in front is a person's when
`idle_seconds() < time.time() - acted_at` and under 30 seconds: input arrived
after the agent's last action. Then the window is **not** sent back; the run
hands over at once with why
`you are working in '<title>'; press Enter when the task may carry on`, and on
resume looks afresh. With no input since the agent's own action, it is a
notification or a prompt and is sent back as now. Unattended: unchanged (stop).
Printed: `(the person is using '<title>'; waiting)`.

## Tests (offline)

`tests/test_graph.py`:
1. `test_a_look_not_shown_in_front_is_answered_from_another_task_window`
   (`views` stubbed with two images; `ask` answers by image; the prefixed line).
2. `test_a_look_shown_in_front_asks_no_other_window` (one `ask` call).
3. `test_the_made_up_check_looks_in_every_task_window`.
4. `test_a_read_first_step_is_put_before_the_decomposers_steps` and
   `test_no_read_first_step_when_the_plan_already_has_one`.
5. `test_a_foreign_window_the_person_is_using_hands_over_without_being_sent_back`
   (`idle_seconds` stubbed small; `bring_back` never called; the interrupt).
6. `test_a_foreign_window_with_no_input_since_the_action_is_sent_back`.
`tests/test_parsing.py`: `test_reads_first_matches_only_a_named_earlier_page`.
`tests/test_native_controls.py`: `test_window_image_falls_back_to_the_crop`
(`PrintWindow` stubbed to 0).

## Acceptance (self-checked)

- Tests green; the two probe measurements in the report with their numbers;
  `check_models.py --only decompose --only replies --only recovery` as section
  3 says.
- Live (ask first, 9 runs): `desktop-two` x3 **3/3**, every log with
  `(read off the screen and noted: The code shown in the main window: ...)` before
  the second window opens, or a look answered `in the window '[cuse] Two
  windows'`; `reference` x3 3/3 with the noted line and `ref=RX-7731`;
  `desktop-save` x3 after `tried-on-this-screen.md`, reported there.
- One full bench unchanged.
- Three commits: views and the look (1, 2); the read-first step (3); the
  person check (4). Report `docs/reports/several-windows.md`.

## Not in scope

- Describing every task window each step (one call per window per screen;
  measure a task that needs it first).
- Windows of another process the goal names ("copy from Excel into Word"):
  they join only through `launch`, which is gated; the copy itself is
  `drag-and-clipboard.md`.
