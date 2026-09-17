# Report: launch-gate

commit: 759bf7a  (master fast-forwarded and pushed: yes)
tests: 535 passed (521 before). New, by name:
  tests/test_parsing.py: test_launch_needs_a_yes_unless_the_goal_names_the_app (the
  design's table, 6 cases), test_sign_in_clicks_are_risky_only_off_site,
  test_the_plain_loop_shares_the_launch_gate
  tests/test_graph.py: test_an_unnamed_launch_is_refused_unattended_with_a_note,
  test_an_unnamed_launch_is_put_to_the_person, test_a_launch_the_goal_names_goes_ahead_unasked,
  test_after_a_launch_the_window_in_front_is_named,
  test_after_leaving_the_site_a_sign_in_click_needs_a_yes,
  test_a_refused_leave_does_not_mark_the_run_off_site
  The two existing link_to_another_site tests pass unchanged.

offline measurements: none, as the design says (no prompt the planner reads
  changed beyond the new refusal note and the launch line).

live runs: none. The optional demo.py check was not run (it needs Chrome's
  first-run screen in front and a person to answer n). Tests 3–5 are the proof,
  as the design allows.

deviations from the design:
  - A launch the goal names is not returned as allowed outright: it falls
    through to the rest of needs_approval, so RISKY still outranks it (a
    "launch: Password reset tool" the goal names would still ask). Nothing in
    the table changes.
  - `_LAUNCH_VAGUE` is `_VAGUE` plus the seven launch words, so the article and
    filler words ("the", "my") are dropped too. `_VAGUE` also holds "email",
    "sign", "up": a goal "open the Email app" with `launch: Email` asks. That
    errs towards asking.
  - The window title goes through `_unaddressed(..., "the window title")`
    before it reaches the history, and is printed as `(the window in front is
    now '...')`. A browser's window title is the page's title, so it is page
    text; the design said the transcript shows it but not how.
  - The plain loop gets the reason (`!! LAUNCH: launch: Chrome`, refused
    unattended) through `loop.approve`, but its history note stays
    `REFUSED_NOTE`: the note is chosen inside `loop.run()`, which the handoff
    says stays frozen.
  - Test 8 uses a new grounding stub, `the_link_then_other_buttons`: the
    existing `link_to_another_site` grounds every click on the link, so the
    later Continue click would have been asked about the link again.
  - `test_a_reworded_click_on_a_refused_control_is_not_put_to_the_gate_again`
    stubs `needs_approval` with a fixed signature; it now passes `off_site` on.

open questions / things that looked wrong in the design:
  - **A yes to a sign-in click off-site does nothing (open issue 16).** It predates
    this design: after a yes to a RISKY click at `graph.approve`, the control
    gate re-judges the real control, gets RISKY again, never asks, and the
    click is refused with REFUSED_NOTE. Confirmed with a scratch test on a
    'Delete' button. The off-site rule inherits it: the person is asked about
    "the Sign in button", says yes, and the real 'Sign in' is refused. Safe,
    but the question is pointless. Test 7 resumes with False, so it does not
    show this. Left for a decision on how a yes carries into the gate.
  - `SIGN_IN` includes "allow": off-site, "Allow all cookies" now comes back
    RISKY rather than CONSENT, so the note and the profile's consent answer
    are skipped for it. Unattended it is refused either way.
  - `off_site` is set only by an attended yes: unattended, LEAVES is refused and
    the run never leaves, so the off-site rule never applies there.

time and cost: about 40 minutes of Opus 5; no GPU.
