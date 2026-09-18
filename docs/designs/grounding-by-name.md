# Design: a control the planner names is found by its name, not asked of the vision model

**Status: for later, second** (after `before-acting.md`). No Fable review; the
acceptance is the review. Model: **Opus, high effort** (grounding is the act
path). One commit, report `docs/reports/grounding-by-name.md`. Its live batch is
also the live half that `tried-on-this-screen.md` still owes. Open issue 34.

**Teaches:** perception tiers (`docs/path.md`, "The architecture that gets
there"): a fact the structured channel gives exactly, here the control's own
name, is never asked of a model; the exact tier is also the cheap one; and a
tie is handed down to the next tier instead of guessed.

## Evidence

Full bench of 18 September (`scripts/replay_grounding.py`, over every log in
`runs/bench/`): 68 actions grounded on a named control. In 60 every word of the control's
name was in the planner's words. In 8 it was not:

| run | words | found | then |
|---|---|---|---|
| desktop-save (fail) | `the Save as… button` | 'Notes' EditControl | screen did not change; every retry refused as tried on this screen |
| desktop-menu (fail) | `the File label` | 'Theme: Light' TextControl | screen did not change; reflection then advised clicking the label |
| desktop-form (fail) | `the Delivery dropdown` | 'Channel or user name' EditControl | the Claude window's field (issue 33, `before-acting.md`) |
| search (fail), three times | `the text input field containing the placeholder text 'previous query'` | 'Search' EditControl | right: the words never name the box |
| desktop-list (fail) | `the 'Archive' folder row in the Folders list` | 'A-1043' ListItemControl | issue 23: the tree is not in the walk |
| desktop-two (fail, before several-windows) | `the code field in the main window` | 'Code: 4817' TextControl | a field the window does not have (issue 24) |

In the first two the right control was in the walk ('Save as...' ButtonControl;
'File' MenuItemControl, found by the same walk at step [9]) and `vision.pick_mark`
chose another. Both runs then failed on nothing else: desktop-save had the notes
set and read back; desktop-menu's `[0]` was its first action. The search case is
what `primitives._found`'s docstring warns about: a check on shared words that
*refuses* a grounding was wrong four times. This design does the opposite: it
never refuses what the model picked; it only stops asking when the name settles it.

## Design

`marks.named_in(elements, description)` returns the one element the description
names, or None. Called in `primitives.locate_by_marks` after the walk and before
`vision.pick_mark`; a hit skips the vision call. Printed as now, with the tier:

    -> found the 'Save as...' ButtonControl (by its name)

**Words.** `re.findall(r"[a-z0-9]+", text.lower())` on both sides, as sets. An
element whose name has no words is never a candidate. A candidate is an element
**every word of whose name is in the description's words** ('Save as...' →
{save, as} ⊆ {the, save, as, button}; the ellipsis and the three dots both vanish,
which is what went wrong in desktop-save's `Save as…`). Whole words only: 'OK' is
not in "the Cookies button".

**Choosing.** A kind word in the description filters the candidates **first**:
button → ButtonControl; field, box, area, input → EditControl; label → TextControl;
dropdown → ComboBoxControl; checkbox → CheckBoxControl; radio →
RadioButtonControl; link → HyperlinkControl; menu → MenuItemControl. A
TextControl is a candidate only when the description says label (or text): a
label is rarely what the planner wants clicked, and the words often quote one.
Then, among what is left, the ones with the most name words ("the Company name
field": 'Company name' over 'Name'). If exactly one is left, that is it; otherwise
None, and the vision model picks as today. Two 'OK' buttons, "the Name field in
the dialog" with a Name field on the page behind, "the second checkbox": all None.

The kind filter comes first because the words quote places as well as controls.
"the Skip button in the 'Verify it's you' dialog" contains every word of the
dialog's title, and the title is a TextControl with four words against Skip's one:
longest-first would click the title. With the filter, Skip is the only button
named, and Verify (a ButtonControl in that dialog too) is not named at all.

**What does not change.** `_found` prints and gates the element exactly as before,
so a 'Subscribe' checkbox found by its name is judged by the consent gate the same
way. The pixel fallback, `NotThere` (with `onward` and `dropdown`) and the
`_seen` walk are untouched: `named_in` runs on the same `elements`. Under
`config.GROUNDING != "marks"` nothing changes.

**Cost.** One `pick_mark` fewer (1.2 to 1.8s at 1600px) for every action whose
words carry the control's name: 60 of 68 in the bench above.

## Tests (offline)

`tests/test_marks.py` (pure `named_in`) and `tests/test_native_controls.py` (through
`locate_by_marks` with `vision.pick_mark` stubbed to raise if called):

1. `test_a_control_whose_name_the_words_contain_is_found_without_the_vision_model`:
   elements 'Notes' TextControl, 'Notes' EditControl, 'Save as...' ButtonControl;
   "the Save as… button" → the button; `pick_mark` not called.
2. `test_the_longest_name_wins`: 'Name' and 'Company name' EditControls; "the
   Company name field" → 'Company name'; "the Name field" → 'Name'.
3. `test_two_controls_of_one_name_are_told_apart_by_the_kind_word`: the two
   'Notes' of test 1; "the notes text area" → the EditControl; "the Notes label"
   → the TextControl.
4. `test_a_tie_without_a_kind_word_goes_to_the_vision_model`: two 'OK'
   ButtonControls; "the OK button" → `pick_mark` called.
5. `test_a_name_not_in_the_words_goes_to_the_vision_model`: 'Search'
   EditControl; the search case's words → `pick_mark` called.
6. `test_a_short_name_is_matched_as_a_word_not_a_substring`: 'OK' ButtonControl
   and 'Cookies' ButtonControl; "the Cookies button" → 'Cookies', not 'OK'.
7. `test_the_gate_still_judges_a_control_found_by_name`: a 'Subscribe to
   offers' CheckBoxControl found by name with a goal that does not name it →
   Refused CONSENT.
8. `test_a_quoted_dialog_title_does_not_outrank_the_button`: 'Verify it's you'
   TextControl, 'Verify' ButtonControl, 'Skip' ButtonControl; "the Skip button in
   the 'Verify it's you' dialog" → 'Skip'.
9. `test_replay_grounding_script_reads_the_bench_logs`
   (`tests/test_replay.py`): the script's numbers over a two-log fixture.

## Measurement offline

- `python scripts/replay_grounding.py` before and after (the "after" is over the
  new bench logs): every grounding whose found name is not contained in the
  words, listed. The 60 named groundings pick the same control under the
  rule by construction when the name is unique; where it is not, the vision
  model still decides, as it did.
- `check_models.py --only pick_mark` unchanged: the fallback is untouched.
- Optional, no bench: with the save fixture started by hand,
  `python scripts/ground.py "the Save as… button"` (no `--click`) should now
  print the button. It grounds the window in front and closes nothing.

## Live (ask first, all in one batch: 41 runs, about 35 minutes)

This batch is also `tried-on-this-screen.md`'s owed live check. Send no chat
output while it runs (issue 33).

- **desktop-save x3, bar 3/3**, each with `found the 'Save as...' ButtonControl
  (by its name)`, `reads back 'notes.txt'` and then the Save that
  tried-on-this-screen lets through (`[n] click: the Save button` after the fill,
  not refused). This is the design's case from issue 26 and the design's own.
- **desktop-menu x3**, each with `found the 'File' MenuItemControl (by its
  name)` at its first click. The verdict is recorded whatever it is:
  `theme=Light` after that is a second failure inside the dialog (the select) and
  goes to `docs/open-issues.md` with the log, not into a live retry.
- **wizard x3 and popup x3**, tried-on-this-screen's bar: 3/3 each, as on 18
  September. The flip to watch is wizard `[7]` Next (that report). A failure is
  replayed offline and recorded, not tuned live.
- **One full bench.** Web 22/23 or better, native reported separately, no false
  claims. In the report: the `vision: picking a control` count and seconds per
  run beside 18 September's logs, and any run in which `before-acting.md`'s "not
  acting" line appeared.

## Acceptance (self-checked)

- Tests green, all of them. `replay_grounding.py` in the repo with its test.
- The live numbers above. desktop-save under 3/3 is a failure of this design or
  of tried-on-this-screen: the log says which (the found line, or a refusal),
  and it goes to the report and `docs/open-issues.md`.
- One commit. Report `docs/reports/grounding-by-name.md`; and a section
  "live runs, 19 September" appended to `docs/reports/tried-on-this-screen.md`
  with desktop-save, wizard and popup and the `[6] Save` flip quoted.

## Not in scope

- A check that refuses the vision model's pick on shared words (measured wrong
  before, `_found`'s docstring).
- Fuzzy or stemmed matching of names (`label_words` strips generic words and
  stems; a control's name is matched as written, whole words, or not at all).
- Chrome's page/chrome tag (`on_page`): the words rarely carry both a name and a
  place, and a tie goes to the vision model, which sees the marked image.
