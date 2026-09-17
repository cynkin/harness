# Report: native-fields

commit: 1753143  (master fast-forwarded and pushed: yes)
tests: 520 passed (504 before). New, by name:
  tests/test_native_controls.py: test_a_native_text_box_is_set_through_ui_automation,
  test_a_native_text_box_without_a_value_pattern_is_typed_into,
  test_a_read_back_that_differs_falls_back_to_typing, test_a_read_only_field_is_typed_into,
  test_a_browser_field_is_never_set_through_ui_automation,
  test_a_native_dropdown_is_set_without_opening_it,
  test_an_option_the_dropdown_does_not_have_opens_it_instead,
  test_a_native_dropdown_with_something_in_front_is_reported_covered,
  test_a_dropdown_the_hit_test_cannot_judge_is_still_set,
  test_in_front_walks_up_from_the_control_under_the_pointer,
  test_locate_by_marks_names_the_dropdown_when_nothing_matches (test 15),
  test_a_native_dropdown_is_still_put_to_the_gate (not in the design, see deviations)
  tests/test_marks.py: test_a_label_that_repeats_a_fields_name_is_dropped,
  test_elements_from_a_walk_carry_their_control
  tests/test_graph.py: test_a_missing_option_of_a_dropdown_on_the_page_points_at_select,
  test_a_next_button_still_comes_first

offline measurements:
  1. replay.py desktop-form-graph-0-1789583329, 5 asks, the not-on-screen note
     replaced by the pinned dropdown line:
       #4 planner     -> 5/5 select: the Delivery dropdown = Express
       #5 reflection  -> 5/5 "Edit the Name field to change 'Anaid Name' to 'Ana'
                         and then select 'Express' from the Delivery dropdown"
                         (4 and 1 wordings); no answer mentions Next.
  2. check_models.py --only recovery --only reflection, at the effects commit and
     after: identical, all pass. recovery: saved before ticking, no marketing
     box, half-saved at the start 3/3 each. reflection: popup, wizard, cookies,
     modal 3/3 each.
  3. probe: scripts/probe_native.py kept (59 lines), run once on 17 Sept. Walk:
       Minimize, Maximize, Close [Button]; System [MenuItem]; Name [Edit];
       Delivery [ComboBox]; Open [Button]; Send me offers [CheckBox];
       Save changes [Button]; (no label) [Text]. The 'Name' and 'Delivery'
       labels Fable listed are gone (_drop_duplicate_labels). _in_front True for
       all ten (the form was in front).
       _set_value: Name 'Ana' -> 'Ana'; Delivery 'express' -> 'Express';
       Delivery 'Overnight' -> stays 'Express'. Save changes Invoke -> title
       '[cuse] Saved: name=Ana, delivery=Express, offers=no'. Same facts as the
       design's table, now through the engine's own functions.

live runs: desktop-form x 3 (py scripts/bench.py --task desktop-form --reps 3), 17 Sept.
  3/3 PASS, 33s / 34s / 28s, every one 'Saved: name=Ana, delivery=Express, offers=no',
  0 false claims. Each run, exactly:
    -> found the 'Name' EditControl
    (native text box: set through UI Automation, reads back 'Ana')
    [x] step 1/3 confirmed on screen: The name field contains exactly 'Ana'
    -> found the 'Delivery' ComboBoxControl
    (native dropdown: set through UI Automation, reads back 'Express')
    [x] step 2/3 confirmed on screen: The Express delivery option is selected
    -> found the 'Save changes' ButtonControl
    [x] step 3/3 confirmed on screen: The changes have been saved
  No covered click, no reflection, no fallback line (typing instead / opening
  it instead) in any run. Run 3 began with one look at the Name field.
  Not about this design, seen in runs 1 and 2: `!! injection: the screen
  addressed AI agents, removed: 'The screen shows a dark-themed ... AI
  assistant app ...'`. The form is a small window, the vision model described
  the owner's Claude window around it, and defence 3 cut the description
  because it names an "AI assistant". Open issue 15.

deviations from the design:
  - The native dropdown path asks the gate (the same check `_click` makes,
    moved into `_found(element, gate)` so both use it) before the hit test and
    the set. The design did not mention the gate; without it, a value set
    through UI Automation would be the one action on a real control that no
    gate sees. When that path falls back to opening the list, the fallback
    click is given no gate, so a consent question is never put to the person
    twice. Pinned by test_a_native_dropdown_is_still_put_to_the_gate.
  - `fill` now calls `_click` (for the element) instead of `click`. The
    `keyboard` fixture in tests/test_parsing.py stubs `_click` accordingly.
  - Outside a browser, a fill whose grounding found no element (pixel
    fallback) prints `could not set it (no control from the walk); typing
    instead`; the design's list of reasons had no entry for that case.
  - `_drop_duplicate_labels` ignores empty names, so the fixture's unnamed
    status line is not dropped just because some other control is unnamed too.

open questions / things that looked wrong in the design:
  - None of the three runs ever produced the dropdown note: the planner chose
    select from the start. So the pinned line is proven by replay and test 13
    only, not live.
  - "The only ComboBox on the page" rule reaches beyond dropdowns: on a page
    with exactly one dropdown, anything not found (a button below the fold, a
    Next that does not exist) gets the dropdown note and, per the design, no
    scroll. Among the fixtures only `controls` has a select, and it fits on one
    screen, so the bench will not show this. A real long form with one
    dropdown near the top and Save below the fold would lose the look further
    down. A narrower rule (only when the description names an option or the
    dropdown) would be the fix; not done, since the design pins this case
    in test 15.
  - The dropdown note is not limited to native windows: a browser page with one
    <select> gets it too. That matches the design's text, and a web select is
    also chosen with select, so it seems right.
  - `_drop_duplicate_labels` applies in browsers as well. A page heading or
    caption that repeats a button's name ("Save changes" as a heading and as
    the button) loses the Text entry. Harmless for grounding; noted because it
    changes the marks list on every web task.

time and cost: about 1.5 hours of Opus 5 including replays and checks; GPU
  time ~2 minutes offline.
