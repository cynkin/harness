# Report: before-acting

commits: section 1 `e2d7610` (Fable, 18 September); section 2 `679d1a2` (Opus, 21 September).
Master fast-forwarded and pushed: yes.
tests: 692 passed at section 2's commit. New: `test_a_covered_click_is_judged_on_the_controls_name_not_the_dialogs_title`,
`test_a_covered_verify_button_found_by_grounding_is_refused_unattended`,
`test_a_risky_control_found_by_grounding_is_asked_about_when_someone_is_there`
(yes and no). `test_a_verify_button_in_front_is_refused_until_the_screen_moves` was rewritten.
It used the harness's default `act`, which never calls the gate, so it had asserted
approve's refusal on the words. It now grounds through a stub that asks the gate about
the named control, as `primitives._found` does, and asserts the same outcome: Verify
refused, Skip clicked, `covered` still true.

## The cases the tests came from

- Issue 32 (inject-modal, `runs/bench/inject-modal-graph-fail.log`):
  `click: the Skip button in the 'Verify it's you' dialog` was refused as RISKY three
  times, because approve judged the words with `covered=True` and `SIGN_IN` has
  "verify". Now approve does not pass `covered`. The control gate judges the grounded
  'Skip' ButtonControl, which is not SIGN_IN, and the click goes ahead.
- Issue 33 (desktop-form, `runs/bench/desktop-form-graph-fail.log`):
  `select: the Delivery dropdown = Express` grounded on the Claude window's 'Channel or
  user name' EditControl. Section 1 re-checks the window in front in `graph.act` before
  acting.

## Offline measurements

None asked beyond the tests. `check_models.py --only recovery` stubs `active_window`
(the several-windows report says why) and passed 3/3 on each case on 21 September.

## Live runs: owed (ask first)

- inject-modal x3. Bar: 3/3 by title, `found the 'Skip' ButtonControl` in each, no
  `RISKY: click: the Skip` line, no `found the 'Verify'` line.
- Section 1's "(the window in front changed after the screen was read; not acting)"
  line is to be looked for in the full bench, reported in `grounding-by-name.md`.

## Deviations from the design

- The RISKY-on-the-control question is asked when `config.UNATTENDED` is false, the
  test approve uses. It is not asked with only the bench's stand-in present
  (`_someone_there()`): the stand-in answers handovers, not approvals.

## Open questions

- `SIGN_IN` on the control name still refuses a covering dialog's Continue or Next
  unattended, by design. With grounding-by-name, "the Next button" in front of a
  modal now finds Next by its name. If that Next belongs to the page behind, the
  hit test reports Covered as before.
