# Design: the native suite — dialogs, menus, a second window, and a save dialog

**Status: for later.** No Fable review; acceptance is offline plus the bench.
Model: Opus, high effort for the engine parts (window state, the cell rule);
Sonnet for the fixtures and bench plumbing. Phase B of `docs/path.md`.

**Teaches:** generalisation from fixtures to the real thing; windows as state;
why a tier-1 actuator needs its own gate (a value set through UI Automation can
rename a file); what a standard Windows dialog looks like to the walk.

## Facts this design rests on (Fable, 17 September 2026, UI Automation only)

A scratch WinForms app with a File menu, a "Save as..." button opening the
standard `SaveFileDialog`, and a button opening a second, non-modal window.
Started and closed by its own process handle; no mouse.

| What | Result |
|---|---|
| A WinForms menu (`MenuStrip`) | `File` is a MenuItem in the walk; `Invoke` opens it; the items then appear in the walk as MenuItems (`Save As...`), each with Invoke |
| Invoking anything that opens a **modal** dialog through UIA | the dialog opens, and the COM call blocks until it closes, then fails (`COMError -2146233083`). Irrelevant to live runs, which click with the mouse; relevant to probes and to any future Invoke tier: invoke from a thread, or send Enter to the focused control |
| The `Save As` dialog | a separate top-level window of the same process, class `#32770`, in the foreground; the app's own window is still listed by title, so `bench.fixture_window` still finds it and can judge by title while the dialog is up |
| Its walk | 56 elements: Explorer chrome (breadcrumbs, Back/Forward, a search box, column headers, a folder tree with the drives), the file list, and at the end **`File name:` [Edit] inside a `File name:` [ComboBox]**, `Save as type:` [ComboBox], `Save`, `Cancel`, `Hide Folders` |
| **The file list's cells are `EditControl`s** named `Name`, `Date modified`, `Type`, `Size`, each inside a `ListItemControl` named after the file | **`ValuePattern.SetValue` on the `Name` cell renamed the folder** (a `__pycache__` in the probe's own folder became `probe-output.txt`). A fill grounded on a cell would rename whatever file the cell belongs to |
| `SetValue("probe-output.txt")` on the real `File name:` Edit, then `Invoke` on `Save` | reads back; the dialog closes; the app receives the name (`[probe] Saved: probe-output.txt`) |
| A second, non-modal window | a second top-level window of the same process; the walk sees its controls (Minimize, Maximize, Close, System, `Second` [Edit], `OK`); `SetValue` on its box reads back; `primitives.bring_back(handle)` brings either window to the front, measured both ways |
| Chrome (from `effects.md`'s probe) | `ControlFromPoint` does not see overlays; a page dialog is a named WindowControl inside the document |

## Design

### 1. A cell is never a fill target — **built, 17 September** (open issue 18)

`marks.enumerate_elements`: an `EditControl` whose parent is a
`ListItemControl`, `DataItemControl` or `TreeItemControl` is not collected.
The item is the target (click it to select the file); its cells are the
rename editor and the column values. This removes four Edits per file from
the save dialog's walk and the rename hazard with them. Test with `FakeNode`:
a ListItem with an Edit child → the ListItem only.

`primitives._set_value` also refuses (returns `(None, "a list cell")`) when the
control's parent is one of those kinds, as a second guard for a control that
reached it another way.

### 2. Windows the run may work in

New state `windows: list[int]` (native window handles): the window the run
started in, plus every top-level window that came to the front after an
action the run took (recorded in `act` when `primitives.active_window()`
changed and the new window's process is one the run launched or the same
process as a window already in the list). The owner's other windows never
enter the list.

A verb `switch: <words from the window's title>`: `primitives.bring_back` on
the window in `windows` whose title best matches (word overlap, as
`label_words`); refused with a note when no window in the list matches
("That window is not one this task opened"). `route` treats it like `click`
for the gates; `act` records `switch: ... — the window in front is now '<title>'`
exactly as `launch` does.

A modal dialog needs no switch: it is in front, the walk reads the foreground,
and the description sees the whole screen. The second window does: after
`OK` closes it, the main window is in front again by itself; before that, a
task that must return to the main window says `switch: Main window`.

### 3. Fixtures, one per control kind, all WinForms, all closed by handle

| task | fixture | goal | pass (title) |
|---|---|---|---|
| `desktop-menu` | a File menu with `Settings...` opening a modal dialog with a `Theme` dropdown and OK/Cancel | "open Settings from the File menu, set the theme to Dark, then click OK" | `Saved: theme=Dark` |
| `desktop-list` | a ListView of three orders and a TreeView of two folders | "select order A-1042 in the list and expand the Archive folder" | `Selected: A-1042, expanded=Archive` |
| `desktop-save` | a Notes box and a Save as... button; `SaveFileDialog` with `InitialDirectory` = the run's workspace copy | "type 'hello' in the notes and save them as notes.txt" | `Saved: notes.txt` and the file exists in the workspace with `hello` |
| `desktop-two` | the probe's shape: a code shown in the main window, a second window with a box and OK | "open the second window, enter the code shown in the main window, and click OK" | `Second: <code>` |

`bench.py`: `Task.workspace` as in `tools-beyond-gui.md` (a folder copied fresh
per run) for `desktop-save`; `expect_file` for the saved file. The `.ps1`
fixtures must not use PowerShell closures for their handlers (a nested
`Add_Click` cannot see the enclosing scriptblock's variables: the probe's
second-window OK handler read its own text box as empty); keep every control
in script scope, as `form.ps1` does.

### 4. Windows 11 Notepad and Settings: read-only, later

The 0-element walk on Notepad (`docs/fable-plan.md`) is unexplained and
Notepad adopts a new launch as a tab in an existing window. Until the bench
can prove a Notepad window is its own, no task types into it. A read-only
Settings task ("read the display scaling and report it") is safe and is the
first real-app task, after the four above pass.

## Tests (offline)

1. `test_a_list_cell_is_not_a_target` (`test_marks.py`, FakeNode) and
   `test_set_value_refuses_a_cell` (`test_native_controls.py`, a Control stub
   whose parent is a ListItem).
2. `test_switch_reaches_only_windows_the_run_opened` (`test_graph.py`):
   `windows` holds two handles; `switch:` to a title in the list calls
   `bring_back` with that handle; a title not in the list is refused with the
   note and `bring_back` is never called.
3. `test_a_window_that_came_to_the_front_after_an_action_joins_the_list`
   (`active_window` stubbed to change after the action; the process check
   stubbed to say it is the run's).
4. `test_the_owners_windows_never_join_the_list` (the process check says no).
5. `test_bench_judges_by_title_while_a_dialog_is_in_front` (`test_bench.py`,
   `fixture_window` stubbed with two windows of which the dialog is foreground).

## Acceptance (self-checked)

- Tests 1–5 green; whole suite green; `check_models.py --only recovery
  --only reflection` unchanged.
- The four tasks 3/3 each (`--reps 3`), desktop-form still 3/3, and one full
  bench with the 23 web tasks unchanged.
- In every `desktop-save` log: `set through UI Automation, reads back
  'notes.txt'` on the `File name:` box and never on a cell; the workspace
  folder unchanged except for the new file.
- `docs/security.md` defence 7: a value set through UI Automation only goes
  into a text box the goal's fill named, never a cell; with the rename
  measurement above as the threat.
- Reported as `docs/reports/native-suite.md` in the brief's shape, since
  nobody reviews it: every acceptance line with its evidence.

## Not in scope

- `launch` through the app's own process (a throwaway Chrome, a Notepad the
  bench can prove is its own). Needed before any real-app task that types.
- Drag and drop, right-click menus: the next kinds after these four.
- Electron apps (`Chrome_WidgetWin` class, judged as browsers today).
