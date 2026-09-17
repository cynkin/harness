# Report: native-suite

commit: 811c758  (master fast-forwarded and pushed: yes), plus the list fixture
  fix below. Section 1 (the list-cell rule) was already built as `afb44f3`.
tests: 592 passed (579 before). New, by name:
  tests/test_graph.py: test_switch_reaches_only_windows_the_run_opened,
  test_a_window_that_came_to_the_front_after_an_action_joins_the_list,
  test_the_owners_windows_never_join_the_list
  tests/test_bench.py: test_bench_judges_by_title_while_a_dialog_is_in_front,
  test_a_saved_file_is_part_of_the_verdict, and the four new tasks through the
  existing per-task tests (page exists, marked titles, no stalling goal).

offline measurements:
  check_models.py --only recovery --only reflection, before and after the
  `switch` line went into the schema: identical, all pass (recovery 3 scenarios
  3/3; reflection popup, wizard, cookies, modal 3/3).
  The four goals decompose to 3, 2, 2, 3 steps, 2/2 each, no flags.

live runs, 17 September: a smoke check of the four fixtures (UIA only, no mouse),
  then desktop-menu, desktop-save and desktop-two x 3, and desktop-list x 1.
  **1 of 10 passed.** The design's "four tasks 3/3 each" is not met, and the full
  bench and desktop-form x3 were not run.

| task | runs | result |
|---|---|---|
| desktop-save | 3 | **1 pass** (36s), 2 fail |
| desktop-menu | 3 | 0 pass; one run saved `theme=Light` (the wrong theme, through the dialog) |
| desktop-two | 3 | 0 pass; 1 of them an **error** (see issue 22) |
| desktop-list | 1 | fail; the tree cannot be grounded at all (issue 23) |

## What worked, with the evidence the design asked for

desktop-save run 1, every line the acceptance names:

    [0] fill: the input field at the bottom = hello
      (native text box: UI Automation could not set it (no value pattern); typing instead)
      [x] step 1/2 confirmed on screen: The notes field contains exactly 'hello'
    [1] click: the Save as… button
      -> found the 'Save as...' ButtonControl
      (a window of this task is now in front: 'Save As')
    [2] fill: the File name field = notes.txt
      -> found the 'File name:' ComboBoxControl
      (native text box: set through UI Automation, reads back 'notes.txt')
    [3] click: the Save button -> [x] step 2/2 ... FINISHED
    ----- PASS (36s) page shows: 'Saved: notes.txt'

- `reads back 'notes.txt'` on the `File name:` box and **never on a cell**: no
  `set through UI Automation` line names anything but that box in any run.
- The workspace check passed: `notes.txt` held exactly `hello` and `readme.txt`
  was untouched (a wrong file or wrong text turns the title pass into a fail;
  `files_ok`).
- The Save As dialog joined the run's windows live (`a window of this task is now
  in front: 'Save As'`), which is section 2 working outside a test.
- The dialog's own `Save as type:` ComboBox was set through UI Automation in run 2
  (`reads back 'Text files (*.txt)'`): the native dropdown path on a real Windows
  dialog, not a fixture.

`switch` was never used by the planner in any run, so it has no live evidence.

## Why the rest failed

**The description is of the whole screen, not of the task's window (issue 20).**
This is the cause behind most of the failures. The fixture windows are small, so
the vision model describes the owner's desktop around them: it called the
settings window "the Obsidian window", read "a dark input field with the text
'/compact'" (this session's own terminal) as the field to fill, and reflection
then advised "Use the chat input to type '/theme dark'". desktop-form passes
because its two fields are all the task needs; a menu, a dialog and a second
window need the agent to know which window it is in.

**desktop-menu:** the first click on "the File menu" grounded on the window's
'System' menu (the icon menu), and after a later click on the real File item the
dropdown's `Settings...` never reached the planner: it is in the walk only while
the menu is open, and the next description was written from a stale screen. One
run did open the dialog and clicked OK with the theme left on Light.

**desktop-two:** the code is read correctly (`look: the code shown in the main
window -> 4817`) and then the fill is refused as a made-up value (issue 21): a
value from a look answer does not count as read from the screen. One run then
used `ask`, which stopped the bench with an EOFError (issue 22).

**desktop-list:** on this machine (PowerShell 5.1, .NET Framework WinForms) a
TreeView exposes its nodes as unnamed copies of the tree itself — `TreeControl
'Folders'` twice, taking the name from the label beside it, role outline — so
`Current` and `Archive` are not in the walk and cannot be grounded by name
(issue 23). Removing the tree's AccessibleName did not change it. The list half
works: the run selected a row (the wrong one, A-1043). PowerShell 7 is not
installed, so the fixture cannot be moved to modern .NET here.

## deviations from the design

- `tests/fixtures/desktop/list.ps1` no longer sets `AccessibleName` on the tree
  (it made every node report that name). It did not help; kept because the label
  beside it says "Folders" anyway.
- desktop-list was run once, not three times: the tree cannot be reached at all,
  and three runs of it would have taken the screen for nothing.
- Section 4 (a read-only Settings task) was not started: it is "after the four
  above pass".

## open questions / things that looked wrong in the design

- The design assumed the agent knows which window it is working in. Nothing in
  it scopes perception to that window, and on a real desktop the description is
  dominated by whatever else is open. `switch` moves windows but does not change
  what the planner is told about them. This is the first thing to fix before
  these four tasks are worth running again (issue 20).
- `desktop-menu`'s third step ("The Settings window shows that changes have been
  saved") cannot be true: the dialog is closed by then and the main window shows
  the result. The goal or the fixture should make the outcome visible where the
  step looks for it.
- `desktop-two`'s third step is "The OK button is clicked", an action rather than
  an outcome, and `plan_problems` did not flag it.
- The effects line in the Save As dialog names Explorer's chrome ("Search,
  Previous Locations, Refresh ... and 31 more"). Accurate, and it did not stop
  the passing run, but it is 6 names of nothing useful.

time and cost: about 1.5 hours of Opus 5; GPU about 3 minutes offline; live 10
  runs, about 8 minutes.
