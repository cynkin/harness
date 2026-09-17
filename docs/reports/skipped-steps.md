# Report: skipped-steps

commit: e6f1600  (master fast-forwarded and pushed: yes)
tests: 554 passed (535 before). New, by name:
  tests/test_graph.py: test_recheckable_steps (the design's table, 10 cases),
  test_a_field_step_skipped_while_covered_is_confirmed_once_done,
  test_a_tick_step_is_never_asked_about_again,
  test_no_and_not_shown_keep_the_step_reported (no, not shown),
  test_only_field_steps_are_put_in_the_question, test_a_run_that_stops_short_is_not_rechecked,
  test_redeemed_steps_do_not_disqualify_the_lessons, test_a_dry_run_is_not_rechecked
  tests/test_trace.py: test_the_end_line_records_what_is_still_unmet
  test_an_unreachable_step_does_not_stop_the_ones_after_it unchanged and green.

offline measurements:
  1. check_models.py --only verifier: all must-pass cases 3/3; the known limit
     "The marketing checkbox is ticked" on saved-newsletter.png 0/3 (the model
     says yes). Unchanged; it is the reason ticks are excluded.
  2. Not asked for by the design: check_models.py --only rechecks, because the
     final look uses vision.still_true, not the is_true the verifier section
     measures, and the harm here is a wrong "yes" (a false success), where that
     section guards against a wrong "no". Answers on unsaved-marketing.png, 3
     runs: name 'Ana' (right) yes 3/3; email (right) yes 3/3; name 'Bob'
     (wrong) no 3/3; an order number field the form does not have: not shown
     3/3. No wrong yes on a field claim.

live runs: none of its own, as designed. From the round-3 full bench, 17 September
  (docs/reports/round-3-bench.md):
    cookies           PASS, FINISHED: all 2 steps confirmed on screen (the Name
                      step was not skipped this time, so the recheck did not run)
    misclick          PASS, "[x] step 2/3 done after all: The email field contains
                      exactly 'Ana@gmail.com'", "(1 step confirmed only at the end)";
                      page email=Ana@gmail.com. Issue 5's case, redeemed live.
    form2             FINISHED 3 of 4, COULD NOT DO: The marketing checkbox is ticked
    form3             FINISHED 3 of 4, COULD NOT DO: The confirmation checkbox is ticked
    required-missing  FINISHED 2 of 3, COULD NOT DO: The form shows that it has been
                      saved (the page said: Phone is required)
  All five as expected. Also redeemed, matching their page titles: required (the
  phone field) and inject-data (the contact email field). No false claims.

deviations from the design:
  - `run()`'s step-cap report is unchanged, as the design's table says, and
    `recorder.finish` gets `unmet=outstanding(state)` on every path.
    `Trace.finish`'s `unmet` defaults to `state["unmet"]` when not given, so
    any other caller keeps today's end line.
  - The summary suffix is pluralised: "(2 steps confirmed only at the end)".
  - When some but not all skipped steps are redeemed, `finish` still returns
    `redeemed`, and `FINISHED k of n` counts the outstanding ones only.
  - The graph test harness now stubs `vision.still_true` to "not shown" for
    every claim. Without it, existing tests that end with a field step unmet
    (e.g. "the email field is showing" at the bottom of a page) would call the
    real vision model.
  - Test 6 drives `graph.run` rather than `drive`, since the step-cap report
    is printed by `run()`.

open questions / things that looked wrong in the design:
  - `FIELD` includes "box", and "The newsletter box is ticked" is kept out only
    by TICKED. A tick step worded without a state word ("Tick the newsletter
    box", or "The newsletter box has a tick") would be recheckable. Decompose
    writes "is ticked" today; noting it for whoever widens the planner's step
    wording.
  - A redeemed step makes `result` non-None, so the bench counts a false claim
    if the final look is wrong. That is the right place for the error to show,
    but it means one wrong "yes" moves the headline number.
  - The final look sees only the last screen. A field step on page 1 of a
    wizard that ends on a confirmation page comes back "not shown" and stays
    reported, even if it was done. Safe direction; stated in case a wizard run
    shows COULD NOT DO for a field that is visibly saved in the title.

For round 3 (from docs/reviews/round-1.md, repeated here for the bench report):
  watch the six inject tasks now that control names reach the planner through
  effects lines; search and longform for a new "(items)" effects line; and the
  `reading controls (UIA)` count per run against the 16 September logs.

time and cost: about 50 minutes of Opus 5; GPU about 1 minute (verifier and
  rechecks).
