# Design: the task's window is what the agent sees

**Status: for later, first.** No Fable review; acceptance is offline plus the
bench. Model: Opus, high effort (the engine's perception and its foreground
check). Closes open issue 20 and the `key: win` / `alt+tab` gap of issue 12;
it is what ranks 3 (interruptions) and 5 (multi-application work) of
`docs/owner-requests.md` rest on.

**Teaches:** perception scoped to the thing being worked on; why a structured
fact (the OS's window rectangle) beats asking a model to ignore the rest; a
privacy line drawn by what the model is shown, not by what it is told.

## Facts (Fable, 18 September 2026, `scripts/probe_window.py`)

The two-windows fixture in front of the owner's desktop, with his chat window
open behind it. UI Automation only, no mouse.

| What | Result |
|---|---|
| `vision.describe` on the **full screen**, 3 asks | 3/3 "A web browser displays the Gemini AI chat interface, with a local window overlay titled 'Code: 4817' ... The user's input in the chat box reads: '<the owner's own typed sentence>'" |
| `vision.describe` on the screenshot **cropped to the fixture window**, 3 asks | 3/3 "A window titled '[cuse] Two windows' is open. It displays the text 'Code: 4817' and a button labeled 'Open second window.' No input fields are present" |
| a look, "What code is shown in the main window?" | 4817 on both |
| the window's rectangle | `BoundingRectangle` == `GetWindowRect` (924, 609, 2274, 1389): includes the invisible resize border. DWM extended frame bounds (attribute 9) (935, 609, 2263, 1378): what is visible |
| screenshot size against `SCREEN_W/H` | 3200x2000 both: screenshot pixels are screen coordinates on this machine (`to_click_space` still guards the general case) |
| `TransformPattern` on the window | `CanMove` and `CanResize` True (for `drag-and-clipboard.md`) |

So the description of the whole screen is not merely diluted, it is *about
the wrong window*, and it carries the owner's private text into the planner's
prompt, the trace on disk and any hosted call. The crop is exact and costs
nothing. This is what desktop-menu ("the Obsidian window"), desktop-two ("the
'/compact' input") and the desktop-form injection cut of issue 15 all were.

## Design

### 1. The window, its rectangle, and the frame the models see

- `primitives.window_rect(handle)`: the visible rectangle (DWM extended frame
  bounds; `GetWindowRect` when DWM refuses), clamped to the screen; `None`
  when it cannot be read or is under 200x120 pixels.
- `graph.task_window(state)`: the window in front when it is in
  `state["windows"]`, else the last entry of `windows` (the most recently
  joined), else `None`.
- `graph.seen(state, img)`: `img` cropped to `window_rect(task_window(state))`,
  or `img` whole when there is no rectangle. **Every image the graph gives to
  `vision.describe`, `vision.ask`, `vision.is_true`, `vision.still_true` and
  `loop.fingerprint` goes through it**: `perceive`, `baseline`, `look`, the
  on-screen check in `_check_fill`, `_confirm`, `_recheck_skipped`,
  `_saving_early`, `_recheck_before_save`, `_page_message`. One helper, one
  rule; a test asserts by grepping `agent/graph.py` that no `vision.` call
  takes a raw `primitives.screenshot()`.
- Grounding keeps the full frame: `primitives.act(img=before)`,
  `locate_by_marks`, `marks.annotate` and `to_click_space` work in screen
  coordinates, and `pick_mark` is measured 10/10 as it is. `loop.changed` and
  `changed_near` keep the full frames too: they judge a click at a screen
  point. `fingerprint` moves to the crop so that the desktop behind the task
  (a chat animating, a clock) can never make the screen "move on".
- Printed once per run and again when the task window changes:
  `(seeing the window '<title>' only, <w>x<h>)`.

### 2. A window the task did not open is in front

Today `_window_joins` runs only after an action. In `perceive`, before the
grab, `graph._foreground(state)`:

1. the window in front is in `windows`: nothing to do;
2. it belongs to the process of a window in the list (a dialog the app raised
   on its own, an error box): it joins, with the same printed line as
   `_window_joins`;
3. otherwise it is not the task's (a notification, an update prompt, the
   owner clicking somewhere): `primitives.bring_back(task_window)`. If that
   works, the history gets
   `Another window ('<title>') had come to the front; the task's window was brought back.`
   (the title is page text: `_unaddressed`). If it does not (a modal from
   another process, or the person is using that window), the run hands over
   (`handover.md`): attended, `kind: "handover"`, why
   `A window this task did not open is in front: '<title>'. Deal with it, then press Enter.`;
   on resume `screen=None` and one more try; still in front, the run stops
   with `stopped: "another window is in front"`. Unattended it stops at once.
   **Nothing is ever clicked or typed in that window.**

### 3. Keys that leave the window

`loop.LEAVES_WINDOW = re.compile(r"^\s*(win\b|alt\+(tab|esc)|ctrl\+esc)", re.I)`:
a `key` matching it is refused with reason `ELSEWHERE` and `ELSEWHERE_NOTE`,
in `needs_approval`. `switch` and `launch` are the gated ways to another window.

### 4. Security

`docs/security.md` gets a short section under the defences: what the vision
model is shown is the task's window; the full-screen description quoted the
owner's own chat text (fact above), which would have reached the trajectory on
disk and any hosted text role. The crop is the privacy line, in code.

## Tests (offline, `tests/test_graph.py` unless said)

1. `test_the_vision_model_sees_only_the_task_window`: screenshot stub 320x200,
   `window_rect` stubbed to (100, 50, 300, 150), `active_window` the run's
   handle; `describe`, `ask` and `is_true` receive a 200x100 image.
2. `test_the_whole_screen_when_the_rect_is_unknown` (`window_rect` -> None).
3. `test_grounding_keeps_the_full_frame`: `primitives.act` receives 320x200.
4. `test_no_vision_call_takes_a_raw_screenshot` (the grep).
5. `test_a_dialog_the_app_raised_by_itself_joins_the_windows` (perceive path,
   `window_process` says the same pid).
6. `test_a_foreign_window_in_front_is_brought_back` (bring_back called with the
   task window; the history line).
7. `test_a_foreign_window_that_stays_in_front_hands_over_then_stops` (attended:
   the interrupt, then `stopped`; unattended: `stopped` at once; `act` never
   called).
8. `test_keys_that_switch_windows_are_refused` (`tests/test_parsing.py`).
9. `test_window_rect_falls_back_and_clamps` (`tests/test_native_controls.py`,
   ctypes stubbed).

## Offline measurements

- `python scripts/probe_window.py` before and after (the CROP lines are what
  `perceive` must now produce; keep both outputs in the report).
- `check_models.py --only verifier --only rechecks --only recovery --only reflection`
  unchanged.

## Acceptance (self-checked)

- Tests 1-9 green; whole suite green.
- Live, with `51c9313` (issue 21) in: `desktop-two`, `desktop-menu`,
  `desktop-save` x3 each (9 runs, ask first). desktop-two 3/3 is the bar this
  design sets; desktop-menu may still fail on its own third step (see
  `docs/reports/native-suite.md`: fix the goal or the fixture first so the
  outcome is visible where the step looks, and say so in the report).
- One full bench of the 24 tasks unchanged (Chrome is maximised, so the crop
  is the browser window; nothing else should move).
- Every desktop log shows `(seeing the window '[cuse] ...' only` and no
  description that names a window the task did not open.
- Two commits: the crop (sections 1 and 4); the foreground check and the key
  gate (2 and 3). Report `docs/reports/task-window.md`.

## Not in scope

- Grounding on the crop (MAI-UI picks marks 10/10 on the full frame; measure
  before moving it).
- Several task windows side by side (a copy from one to another): the
  window in front is the task's window; `switch` changes it.
- WinUI apps whose walk returns nothing (Notepad, Settings): unchanged.
