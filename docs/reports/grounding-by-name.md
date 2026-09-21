# Report: grounding-by-name

commit: `4760c9b` (master fast-forwarded and pushed: yes)
tests: 705 passed at the commit. New in `tests/test_marks.py`: `test_the_longest_name_wins`,
`test_two_controls_of_one_name_are_told_apart_by_the_kind_word`,
`test_a_short_name_is_matched_as_a_word_not_a_substring`,
`test_a_quoted_dialog_title_does_not_outrank_the_button`,
`test_the_words_that_say_where_it_is_name_no_control`,
`test_a_label_is_a_candidate_only_when_the_words_say_label`,
`test_a_kind_word_that_names_no_such_control_falls_back_to_the_name`,
`test_a_tie_or_a_nameless_control_is_nobodys`. In `tests/test_native_controls.py`:
`test_a_control_whose_name_the_words_contain_is_found_without_the_vision_model`,
`test_a_tie_without_a_kind_word_goes_to_the_vision_model`,
`test_a_name_not_in_the_words_goes_to_the_vision_model`,
`test_the_gate_still_judges_a_control_found_by_name`. In `tests/test_replay.py`:
`test_replay_grounding_script_reads_the_bench_logs`.

## Offline measurements

- `python scripts/replay_grounding.py` over the 32 logs in `runs/bench/` (before):
  68 groundings on a named control, 60 with every name word in the planner's words, 8 not,
  exactly the design's table. The script now also prints `found by its name, no vision
  call: N`, 0 on these logs; the next bench fills it.
- The rule over those 60, each with its found control as a one-element walk: **56 are
  found by name**. The four left to the vision model:
  - two named only in the place words, which is right. `the Express option in the
    Delivery dropdown` is the dropdown case, which `NotThere.dropdown` handles, and
    `the blue-filled circle next to the word Express` names no control;
  - two where the vision model had picked a **label** for a field (`the Name field` →
    'Name' TextControl in inject-error's false claim; `the Delivery speed dropdown` →
    'Delivery speed' TextControl in a failing wizard run). The rule does not pick a
    label unless the words say label, so these go to the model. With the real walk,
    the EditControl or ComboBox of that name would be found instead.
- `check_models.py --only pick_mark`: there is no such section. The fallback call
  (`vision.pick_mark`) is untouched, and `--only replies`' "pick a control" passed.

## Live runs: owed (ask first, one batch: 41 runs, about 35 minutes)

desktop-save x3 (bar 3/3, `found the 'Save as...' ButtonControl (by its name)`, then the
Save that tried-on-this-screen lets through), desktop-menu x3 (`found the 'File'
MenuItemControl (by its name)` at the first click), wizard x3 and popup x3
(tried-on-this-screen's bar), and one full bench. This is also tried-on-this-screen's
owed live half.

## Deviations from the design

1. **Place words.** The design takes every word of the description, but "the Express
   option in the Delivery dropdown" would then name the Delivery dropdown, and
   `test_locate_by_marks_names_the_dropdown_when_nothing_matches` (which expects
   NotThere with the dropdown note) failed. Names are now matched only against the
   words before a place phrase (`in|on|inside|within|under|below|above|beside|near|next
   to|of|from|at` followed by `the|a|an|this|that|its`). "Sign in" and "Terms of Service"
   keep their own words because no article follows.
2. **The Skip case.** The design says Verify "is not named at all" in "the Skip button in
   the 'Verify it's you' dialog". It is: "verify" is one of those words. With both buttons
   as candidates, the rule as written would tie and go to the vision model. The place
   rule settles it, since the dialog is after "in the".
3. **A kind word that names nothing.** desktop-menu's planner wrote "the File label" for
   the File MenuItemControl. Under the design's filter-first rule (label → TextControl
   only), File would never be found by name, which contradicts the design's own live
   bar. When the kind filter leaves nothing, the rule falls back to the named
   candidates that are not labels.
4. `test_a_page_with_controls_but_not_the_one_asked_for_does_not_fall_back` asked for
   "a thing that is not there" on a page whose one control is named "thing", a
   coincidence of the test's default name. The description is now "a control that is
   not there".
5. The tier is shown by remembering the element found by name (`primitives._by_name`,
   cleared each grounding); `_found` appends ` (by its name)`.

## Open questions

- Items (a ListItemControl named 'A-1043' when the words say "the 'Archive' folder
  row") are unaffected: no name match, so the vision model decides, as before.
