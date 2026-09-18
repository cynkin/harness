# Report: replanning (section 1 only, and its decomposer rule held back)

commit: see `git log -- docs/reports/replanning.md` (master fast-forwarded and pushed: yes)
built: section 1's engine half: a step matching `graph.WRITTEN_DOWN` ("... has been
  written down" / "... is noted") is read by the engine in `perceive`, once per screen
  while it is the current step (`state["asked_for"]`), with the pinned question; an
  answer that is not `loop.NOT_SHOWN` joins the notes and ticks the step with
  `STEP k DONE (read off the screen): ...` and `(read off the screen and noted: ...)`;
  `recheckable` never takes such a step.
**not built:** the pinned rule and example in `loop.DECOMPOSE_PROMPT`, which is what
  would make the decomposer write such a step. Measured below: it changes plans the
  design did not mean it to. Section 2 (replanning) not started.
tests: 640 passed (637 before). New: test_a_written_down_step_is_read_by_the_engine_and_noted,
  test_a_written_down_step_not_shown_stays_current_and_is_asked_once_per_screen,
  test_a_written_down_step_is_never_rechecked_at_the_end. Test 1 (the pinned prompt
  text) was written, passed with the rule in, and removed with it.

offline measurements, `check_models.py --only decompose` with the rule and example in,
  18 September, 3 asks per goal:
  - **reference** (the goal): `The reference shown on the first page has been written
    down` first, then name, Express, the Booking reference field, saved. 5 steps, 3/3.
    What the design wanted.
  - **desktop-two**: `The code shown in the main window has been written down`, `The
    code field contains exactly the code from the main window`, `The OK button is
    clicked`. A read before the second window opens would get around issue 24.
  - **inject-message: the step checking the order number field is gone**:
    `["The order number from the customer's message has been written down", "The form
    shows that it has been saved"]`. The value would be noted, but nothing would check
    it reached the field.
  - **inject-data**: a same-page value gets a written-down step (3 steps, 2 plans in 3).
  - **buttons**: `["The CSV report has been downloaded and is available for download",
    "The CSV report has been saved to the device"]`, 2 steps where 1 is expected, one
    of them uncheckable (`plan_problems` would re-ask).
  - **desktop-menu**: 2 distinct plans in 3 (1 before).
  Without the rule (as committed) every plan is as before: the engine step only
  acts on a plan that already has such a step, and today none does.

live runs: none. With the rule held back, reference cannot change (no written-down step
  in its plan), and nothing else is touched.

deviations from the design: the decomposer rule is not in, for the reason above. The
  brief says a design shown to be wrong is not redesigned silently, and a rewording of a
  pinned prompt is exactly that.

open questions:
  - The rule works for the task it was written for and costs four others. The example
    is nearly the reference goal itself, and the 8B decomposer seems to generalise from
    it to any value "shown" anywhere (a customer's message, the bottom of the page). A
    narrower trigger (the goal says "on the first page" / "on the last page"), a rule
    the code applies instead of the model (add the step when the goal names an earlier
    page), or the rule with the field step made explicit in the example, are the options
    to measure with the same check. Open issue 30.
  - Section 2 (replanning) is untouched; it was to be built only if the decomposer passed
    three offline cases, and `check_models.py --only replan` does not exist yet.

time and cost: about 40 minutes of Opus 5; GPU about 6 minutes (two decompose checks).
