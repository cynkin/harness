# Design: native fields set through UI Automation

**Status: review before the 19th (round 1).** Builds on the 18th, after
`effects.md`. Model: Opus, high effort — `primitives.fill` and `select` are on
every run's path, browser runs included.

**Teaches:** the accessibility API as an actuator, not only a sensor; tiers of
actuation (set the value through the control's own interface, then keystrokes
at OS coordinates, then guessed pixels); verification by reading the value back
from the same interface; and a hit test as a general "is it in front" check.

## The problem, with evidence

Three live desktop-form runs, 0/3 (`docs/fable-plan.md`,
`runs/bench/desktop-form-graph-fail.log`,
`runs/trajectories/desktop-form-graph-0-17895823*.jsonl`). Two causes, both in
the acting layer, and one in what the planner is told.

1. **Keystrokes that mean "select all" in a browser do nothing in a WinForms
   text box.** Run 1 saved "Old NameAna", run 3 "Anald Name".
2. **The native dropdown**: typing "Express" jumped on each letter and landed
   on Standard (run 1). The Home/Down walk fixed that (runs 2–3), but a
   clicked dropdown stays open and covers the next fill (run 3).
3. **The planner asks to click an option of a closed dropdown** ("click: the
   Express option in the Delivery dropdown", runs 2–3), gets "not on screen ...
   look for Next or Continue", and reflection then invents a Next button (4/5
   on replay of the recorded prompt).

### Measured on the fixture, 17 September (Fable, UI Automation only, no mouse)

`tests/fixtures/desktop/form.ps1`, started as the bench starts it and closed by
its own process handle. Facts the design rests on:

| What | Result |
|---|---|
| `marks.enumerate_elements(root=window)` | Minimize, Maximize, Close [Button]; System [MenuItem]; **Name [Edit]; Name [Text]** (the label); **Delivery [ComboBox]; Open [Button]** (the arrow inside it); Delivery [Text]; Send me offers [CheckBox]; Save changes [Button]; (no label) [Text] (the status line) |
| Name `EditControl` patterns | **Value** (read and write, not read-only), LegacyIAccessible. No TextPattern, no Selection |
| `ValuePattern.SetValue("Ana")` on Name | reads back `'Ana'`; the window's own Save then reports `name=Ana` |
| Delivery `ComboBoxControl` (DropDownList) patterns | **Value** (read and write), LegacyIAccessible. ExpandCollapse and Selection report none |
| `SetValue("Express")` on Delivery | reads back `'Express'`; `SetValue("express")` → `'Express'` (case-insensitive); `SetValue("Overnight")` (not in the list) → stays `'Standard'` |
| Save changes `InvokePattern.Invoke()` | title `[cuse] Saved: name=Ana, delivery=Express, offers=no` — the whole task through UI Automation, no mouse or keyboard |
| Keystrokes, with the focus verified in the Name box holding "Old Name" | End, Ctrl+Shift+Home, Delete → `'ld Name'`; End, Shift+Home (keyDown/keyUp), Delete → `'ld Name'`; Ctrl+A, Delete → `'ld Name'`. Delete works; End, Home and Ctrl+A do nothing there under pyautogui. Cause not confirmed (pyautogui sending these keys without the extended-key flag is the leading suspect). **The design does not depend on the cause.** |
| `auto.ControlFromPoint(centre)` for Name, Delivery, Save changes | returns that very control: `GetRuntimeId()` equal, `NativeWindowHandle` equal. So a hit test at a control's centre says whether something is in front of it |

Live run 3 also showed grounding pick the **'Name' TextControl** (the label)
for "the Name text box": the walk lists the label beside the field under the
same name.

### Planner note, measured by replay (`qwen3:8b`, 5 asks each)

The recorded not-on-screen note at #4 of the run 3 trajectory replaced by:

`That is not on screen, but this page has a 'Delivery' dropdown. A dropdown's options are chosen with select, not clicked.`

| Record | Recorded prompt | With the dropdown note |
|---|---|---|
| #4 planner (repeat click on "the Express option") | 5/5 the same click | **5/5 `select: the Delivery dropdown = Express`** |
| #5 reflection | 4/5 "click the Next button" (there is none) | **5/5** "edit the Name field ... then select Express from the Delivery dropdown" |

The wording is pinned by a test below.

## Design

Actuation gets a first tier. Outside a browser, a text field or a dropdown that
offers a ValuePattern is set through it and read back; keystrokes remain the
fallback and the browser path is untouched.

### 1. Elements carry their control

`marks.Element` gets a `control` slot, the uiautomation control the walk saw,
`None` when an Element is built by hand (tests) or the walk did not keep one.
`enumerate_elements` stores `child`. Nothing else reads it yet.

### 2. `primitives.fill`, native path

Unchanged up to and including the click and the `Covered` check (the click
still shows where the caret went and still detects a field behind a backdrop).
Then:

- if `not _in_browser()` and `element is not None` and `element.control is not None`:
  `got = _set_value(element.control, text)`; if `got == text` (exact), print
  `  (native text box: set through UI Automation, reads back 'Ana')` and
  return the click point. Nothing is typed.
- otherwise, or when `got` is `None` (no pattern, read-only, exception) or
  differs from `text`: print
  `  (native text box: UI Automation could not set it (<why>); typing instead)`
  where `<why>` is `no value pattern`, `read-only`, `reads back '<got>'`, or
  the exception's class name, and run the existing keystroke path unchanged
  (Ctrl+A, Delete, Ctrl+End, Ctrl+Shift+Home, Delete, type).

`_set_value(control, text)` → the value read back after `SetValue`, or `None`
with the reason available to the caller (return `(value, why)`); it never raises.

Browsers stay on keystrokes: Chrome's inputs also expose a ValuePattern, but a
value set that way does not go through the page's own input events, and every
web task passes today. `_in_browser()` decides, as it does for the fallback keys.

### 3. `primitives.select`, native path

Before the current open-type-Enter path, when `not _in_browser()` and the
grounded element is a `ComboBoxControl` with a control:

- `_in_front(element)` — if `False`, raise `Covered(..., label=element.name)`
  exactly as a covered click does (this path never clicks, so it needs its own
  check; a value set behind a modal dialog is something a person cannot do).
  `None` (cannot be told) proceeds.
- `got, why = _set_value(element.control, unquote(option))`; if
  `_same_choice(got, option)`: print
  `  (native dropdown: set through UI Automation, reads back 'Express')` and
  return without clicking. The dropdown is never opened, so nothing is left
  open over the next field.
- otherwise print `  (native dropdown: UI Automation could not set it (<why>); opening it instead)`
  and continue with the existing path (click, type, Enter, then the Home/Down
  walk), which is unchanged.

`_in_front(element)`: `top = auto.ControlFromPoint(*element.center)` (screen
pixels: the walk's rects are screen pixels already); `True` if `top`'s runtime
id equals the element's, or the element's id is found walking `top`'s parents
up to 6 levels; `False` otherwise; `None` on any exception.

### 4. The label beside a field is not a target

`marks._drop_duplicate_labels(found)`: drop a `TextControl` entry whose name
equals (exact) the name of a non-Text entry in the same walk. Applied after
`_drop_nested_labels`, in every window. Grounding then cannot pick "Name
[Text]" for "the Name text box".

### 5. The planner is told about the dropdown

`primitives.NotThere` gets `dropdown=""`: when nothing matched, the name of the
ComboBox on the page the description most plausibly meant:

- the ComboBox whose `label_words(name)` shares a word with
  `label_words(description)`; else
- the only ComboBox on the page, if there is exactly one **and the description
  sounds like a dropdown** (`drop-down`, `select`, `option`, `menu`, `list`,
  `choose`, `combo`); else `""`. Without the second condition a Save button
  below the fold on a form with one dropdown would get this note instead of a
  scroll (Opus's round-1 report; narrowed in the review).

In `graph.act`'s `NotThere` handler, after the `onward` case and before the
scroll: if `e.dropdown`, the history line is exactly

`That is not on screen, but this page has a '<name>' dropdown. A dropdown's options are chosen with select, not clicked.`

and the handler returns without scrolling (the field is on this page).

## Tests (offline, before any live run)

`tests/test_native_controls.py` (extend; `Keys` and `screen` fixtures exist).
A stub control: `class Pattern` with `Value`, `IsReadOnly`, `SetValue(v)` and a
rule for what it accepts (`accepts=None` for anything, or a list of items
matched case-insensitively); `class Control` whose `GetValuePattern()` returns
it or raises. `_Field` gets a `control` attribute.

1. `test_a_native_text_box_is_set_through_ui_automation` — `keys.log == ["click"]`,
   the stub holds `"Ana"`, the transcript says `reads back 'Ana'`.
2. `test_a_native_text_box_without_a_value_pattern_is_typed_into` —
   `GetValuePattern` raises → the existing keystroke log
   `["click", "ctrl+a", "delete", "ctrl+end", "ctrl+shift+home", "delete", "type:Ana"]`
   and the transcript says `could not set it (no value pattern)`.
3. `test_a_read_back_that_differs_falls_back_to_typing` — the stub stores
   `"An"` → keystrokes follow, transcript says `reads back 'An'`.
4. `test_a_read_only_field_is_typed_into` — `IsReadOnly` true.
5. `test_a_browser_field_is_never_set_through_ui_automation` — `_in_browser`
   True and a working pattern: log `["click", "ctrl+a", "delete", "type:Ana"]`,
   `SetValue` never called.
6. `test_a_native_dropdown_is_set_without_opening_it` — combo stub accepting
   `["Standard", "Express"]`, `_in_front` → True: no `"click"` in the log, no
   `enter`, value `"Express"`; `select(... = "express")` also ends on `"Express"`.
7. `test_an_option_the_dropdown_does_not_have_opens_it_instead` — stub keeps
   `"Standard"` for `"Overnight"` → the existing path runs (reuse `_dropdown`),
   transcript says `could not set it (reads back 'Standard')`.
8. `test_a_native_dropdown_with_something_in_front_is_reported_covered` —
   `_in_front` → False: `Covered` raised with `label == "Delivery"`, `SetValue`
   never called.
9. `test_a_dropdown_the_hit_test_cannot_judge_is_still_set` — `_in_front` → None.
10. `test_in_front_walks_up_from_the_control_under_the_pointer` — `auto.ControlFromPoint`
    stubbed to return a child whose parent chain reaches the element's runtime id → True;
    an unrelated chain → False; a raising stub → None.

`tests/test_marks.py` (`FakeNode` exists for `enumerate_elements`):

11. `test_a_label_that_repeats_a_fields_name_is_dropped` — Name [Edit] + Name
    [Text] → one entry, the Edit; a Text with a name of its own is kept.
12. `test_elements_from_a_walk_carry_their_control` — the Element's `control`
    is the FakeNode it came from; a hand-built `Element` has `control is None`.

`tests/test_graph.py`:

13. `test_a_missing_option_of_a_dropdown_on_the_page_points_at_select` — `act`
    raises `NotThere("...", dropdown="Delivery")`: the history holds the pinned
    line exactly, and no scroll happened (no "Scrolled down" line; `screenshot`
    call count unchanged by `_look_further`).
14. `test_a_next_button_still_comes_first` — `NotThere(onward="Next", dropdown="Delivery")`
    → the onward note, not the dropdown one.

`tests/test_native_controls.py` or a small `tests/test_grounding.py`:

15. `test_locate_by_marks_names_the_dropdown_when_nothing_matches` —
    `marks.enumerate_elements` stubbed to a list with a Delivery ComboBox, and
    `vision.pick_mark` returning an index that is not in the list: `NotThere.dropdown == "Delivery"`
    for "the Express option in the Delivery dropdown"; `""` for two ComboBoxes
    ("Delivery", "Country") and a description naming neither; the only ComboBox
    when there is one and the description says just "the Express option".

All existing tests green; the two existing native-control tests need their
`_Field` to have `control = None` so they keep exercising the keystroke path.

## Measurements to run (offline)

1. `python scripts/replay.py runs/trajectories/desktop-form-graph-0-1789583329.jsonl --at 4 --reps 5 --prompt-file <edited>` with the not-on-screen note replaced by the pinned dropdown line: expected 5/5 `select: the Delivery dropdown = Express`. `--at 5` (reflection): expected no "Next" in any answer.
2. `python scripts/check_models.py --only recovery --only reflection` — no case that passed before may fail. Numbers before and after in the commit message.
3. The probe: rerun what the table above measured, from a script that starts
   `form.ps1` itself and kills only that process (see `scripts/bench.py`
   `open_app` / `close_app`); keep it as `scripts/probe_native.py` only if it
   stays under 60 lines and is useful to the course — otherwise the numbers in
   this design are the record.

## Live runs (ask the owner; 3 runs)

`py .\scripts\bench.py --task desktop-form --reps 3`

Expected per run: `(native text box: set through UI Automation, reads back 'Ana')`,
`(native dropdown: set through UI Automation, reads back 'Express')`, no
covered click, no reflection, title
`Saved: name=Ana, delivery=Express, offers=no`, under 45 seconds.

If a run fails, save the log and trajectory, replay the stuck decision
offline, and stop. A run that passes with the fallback path in the log (
`typing instead`, `opening it instead`) is a pass with a question for the
report: which control refused the pattern, and what it read back.

## Acceptance

- Tests 1–15 green; whole suite green.
- The pinned dropdown line unchanged (test 13).
- Offline measurements 1 and 2 as expected.
- desktop-form **3/3** live with the log lines above.
- The 23 web tasks are not run for this design alone (the full bench on the
  19th covers them); but the browser path is proven untouched by test 5.
- `docs/open-issues.md`: a new entry closing the three desktop-form runs with
  the passing run, and noting the keystroke facts as unexplained.
- Commit message: the concept (actuation tiers, read-back verification), and
  the two tables above.

## Not in scope, deliberately

- Checkboxes and buttons through patterns (Toggle, Invoke): clicks work on
  them, and a click is what a person does. Worth adding in phase B only if a
  fixture shows a click failing.
- Browsers through the ValuePattern.
- Why End/Home/Ctrl+A do nothing under pyautogui in that box. Recorded, not
  chased: the pattern path makes it moot for text; the dropdown walk still
  uses Home/Down as its fallback and worked live in runs 2–3.
- Replacing `_reached` (the focus check after a click) with `_in_front`. It
  is the better test and may replace it later; not both at once.
- Dropping "(look for Next or Continue)" from the generic not-on-screen note
  when the page has no such button (open issue 9's suggestion). Evidenced
  only indirectly here.

## Risks

- **A control whose ValuePattern accepts a value without the app reacting.**
  WinForms and Win32 edit boxes fire their change events on SetValue; WPF does;
  WinUI is unmeasured. The read-back would still match. The outcome check
  reads the screen afterwards, and the save records whatever the app holds, so
  a mismatch shows in the bench's verdict, not in a false claim.
- **`_in_browser()` misjudges an Electron app** (class `Chrome_WidgetWin`) as
  a browser: it stays on keystrokes, as today. No regression.
- **`element.control` goes stale** if the window re-creates its controls
  between the walk and the set (a second or two). `_set_value` catches the
  exception and the keystroke path runs.
