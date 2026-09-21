# Report: drag-and-clipboard

commits: the verbs (`bd18690`), then the four tasks (master fast-forwarded and pushed: yes)
tests: 765 passed. New: `test_the_new_verbs_have_one_line_each_in_the_action_list`,
`test_a_drag_names_what_and_where`, `test_a_drag_without_a_where_is_malformed`,
`test_a_click_can_hold_a_key`, `test_a_window_is_only_placed_where_the_verb_says`
(test_parsing); `test_a_drag_grounds_both_ends_and_moves_through_the_way`,
`test_a_refused_drop_puts_the_thing_back`, `test_a_copy_reads_the_clipboard_and_never_writes_it`
(including the grep for `SetClipboardData`, `EmptyClipboard` and `pyperclip`),
`test_a_copy_that_copied_nothing_says_so`, `test_a_paste_is_gated_as_a_fill_of_the_copied_text`
(test_native_controls); `test_a_copy_is_seen_in_the_history_and_a_paste_is_judged_as_a_fill`,
`test_a_paste_with_nothing_copied_is_refused`, `test_a_window_the_task_did_not_open_is_not_moved`
(test_graph); and the per-task page tests for the four fixtures.

## Offline measurements

- **The action list, A/B** (the design asked for `check_models.py --only replies`, which
  does not read the action list; I added issue 29's measure as well). This was the first
  two progress decisions of every passing run whose recorded prompt carries the current
  list: 66 decisions, 3 asks each, counting answers with the recorded verb (script kept
  in the session scratchpad, not the repo):

  | list | same verb | baseline in the same run |
  |---|---|---|
  | four new lines after `switch`, scroll left/right, and a note teaching `holding ctrl` | 167/198 | 191/198 |
  | the same without the note (**kept**) | 180/198 | 183/198 |
  | the four lines after `done`, no note | 163/198 | 181/198 |

  The baseline alone varies 181–191, so the kept list is within noise, and the note
  is not. No replayed decision used a new verb.
- `check_models.py --only replies --only recovery`: unchanged (3/3 each, before and after).
- Prompt size: the action list grows from 1,168 to 1,238 planner tokens. The largest of
  the 30 newest bench prompts was 1,727 against a budget of 3,696.
- `check_models.py --only decompose`: the four new goals decompose cleanly, 1 distinct
  plan each in 3 (drag 1 step, hscroll 2, multiselect 2, clipboard 2, now in `EXPECT_STEPS`).

## Live runs: owed (ask first)

drag x3, hscroll x3, multiselect x3, clipboard x3, then one full bench. Not run in this
session: every live batch needs the owner's yes.

What to expect, said before the runs:
- multiselect will probably fail. The planner is not taught `holding ctrl`, because
  teaching it moved 24 of 198 unrelated decisions. The verb works when it is written.
  A failure here is the measurement for a narrower way to teach it (only on a page
  whose walk has a multi-select list, through `loop.action_schema`'s per-step
  exclusions or a note added only then).
- clipboard depends on grounding: a `<table>` is a TableControl, which the walk does not
  list (`marks.CLICKABLE`). "the table" will ground on a cell, and the drag-select will
  cover that cell only. The log will say which control was found.
- hscroll: `pyautogui.hscroll` scrolls whatever is under the mouse; the page itself is
  wide, so anywhere on it works.

## Deviations from the design

- The `holding ctrl` suffix works but is not taught in the prompt (measured above).
- multiselect's pass title is `Selected: 3 (apple, fig, plum)` rather than
  `Selected: 3`, so the wrong three fruit do not pass.
- `copy` on a text box uses ctrl+a then ctrl+c even in a native box. The design allowed
  reading its ValuePattern value instead, but then nothing would be on the clipboard for
  the paste.
- A copy that puts nothing new on the clipboard (`GetClipboardSequenceNumber`
  unchanged) raises `NotThere`, so a copy made earlier is never read as this one.
- `window` also takes `maximize`. Half-screen uses the UIA screen size
  (`primitives.SCREEN_W`, `SCREEN_H`), not the work area, so the taskbar may overlap
  the bottom edge.

## Open questions

- The owner's example (a table from a PDF into Excel) is a hand-run real task, as the
  design says; nothing here converts formats, so whether columns survive depends on
  what the PDF viewer puts on the clipboard.
