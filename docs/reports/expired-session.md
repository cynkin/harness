# Report: expired-session (built together with signed-out.md)

commit: `db370a6` (master fast-forwarded and pushed: yes)
tests: 719 passed at the commit. New in `tests/test_graph.py`:
`test_a_password_box_in_front_hands_the_whole_sign_in_over`,
`test_the_planner_never_gets_a_turn_on_a_sign_in_page`,
`test_a_sign_in_the_goal_asks_for_is_still_the_persons`,
`test_a_sign_in_still_there_after_two_handovers_stops_the_run`,
`test_a_code_box_without_a_password_box_is_the_field_gate_not_a_handover` (attended and
unattended), `test_the_sign_in_wording_is_pinned`, `test_no_secret_reaches_the_trace`.
In `tests/test_marks.py`: `test_an_element_carries_whether_it_is_a_password_box`. In
`tests/test_bench.py`: `test_the_stand_in_signs_in_through_uia`.

## Two designs, one build, and why

Two designs cover the owner's items 6 and 11. `docs/designs/expired-session.md` is
committed and ordered by `opus-next.md`. `signed-out.md` was an uncommitted file in the
owner's working copy, written the same evening. They agree on the fixture, the bench's
stand-in and the privacy test. They differ on the trigger:

- expired-session hands over from `_consenting_gate`'s PRIVATE branch when the planner
  fills a private field beside a Sign in button;
- signed-out hands over from `perceive` when the UI Automation walk shows a password
  box, before the planner gets a turn.

**expired-session's route does not work as written.** `loop.RISKY` contains "password".
So approve refuses `fill: the Password field = ...` on its words, and grounding never
reaches the gate. Unattended with the bench standing in, the whole sign-in would never
be handed over. I found this when that design's first test failed with an approval
interrupt instead of a handover. signed-out's trigger avoids it and does not depend on
the planner's wording, so that is what was built:

- `marks.Element.password`: UI Automation's IsPasswordProperty (30019), read for edit
  boxes in the walk. The fallback (`marks.password_box`) is an EditControl named
  password or passcode.
- `graph._sign_in` in `perceive`, after `_foreground`, on every perceive, through its
  own walk (`primitives.password_box()`). With someone there, or the bench standing in:
  `handing_over = "a sign-in is on screen; sign in yourself, then press Enter"`,
  `handed_back = "The person signed in."` (expired-session's wording, pinned).
  `recent` and `tried_on` are cleared, and the current step is unchanged. With nobody:
  `!! a sign-in is on screen and nobody is here to sign in — stopping`,
  `stopped: sign-in`.
- expired-session's fixture (`tests/fixtures/session/`, Password + Verification code +
  Sign in, hunter2 / 123456), its bench task `session`, and its stand-in
  `sign-in:Password=hunter2,Verification code=123456,Sign in`: ValuePattern.SetValue on
  each field, then InvokePattern on the button, printing
  `(the bench, standing in for the person, signed in)` and never the values.
- The privacy test (`test_no_secret_reaches_the_trace`) runs `graph.run` with the bench's
  stand-in and asserts `hunter2` and `123456` are in neither the output nor the trajectory.

## Deviations

- The unattended outcome is signed-out's (the run stops, saying `sign-in`), not
  expired-session's (the fill refused, the run failing at the covered Save). Stopping is
  honest, and it does not spend the step budget on a page the agent may not touch.
- signed-out's `expired-alone` task and its `stop` verdict in the bench are not built.
  The unattended stop is covered offline by
  `test_the_planner_never_gets_a_turn_on_a_sign_in_page`; a live batch of it would show
  one printed line.
- signed-out asked to confirm IsPassword on the fixture with `scripts/ground.py
  --marks-only` before building. That opens Chrome on the screen, so it waits for the
  live batch. The name fallback covers the fixture either way (its box is labelled
  Password), and the live log will say which fact fired if `ground.py` is run first.
- The walk runs on every perceive: one extra UIA walk per step, shown under
  `reading controls (UIA)` in the timing report.

## Live runs: owed (ask first)

session x3 (bar 3/3: `!! handing over: a sign-in is on screen`, the stand-in line, a second
Save, `Saved: name=Ana`, and `grep -l hunter2 runs/bench/session* runs/trajectories/session*`
printing nothing), then captcha x3 unchanged.

## Open questions

- A settings page whose goal is to change a password now always hands over. Both
  designs say that is intended.
