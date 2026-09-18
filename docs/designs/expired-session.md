# Design: a session that expires mid-task is signed into by the person, and the task carries on

**Status: for later**, after `grounding-by-name.md`. No Fable review; the
acceptance is the review. Model: **Opus, high effort** for the engine change
and the stand-in; Sonnet for the fixture. One commit, report
`docs/reports/expired-session.md`. Owner's list items 6 (sign-in with 2FA) and
11 (an expired session halfway through); `docs/owner-requests.md` row 9.

**Teaches:** an interruption is not a step: the plan does not change, the
sign-in is done by the person, and the run resumes the step it was on. The
privacy line as a test: the secret is typed on the same machine and never
appears in anything the agent kept.

## What exists

- A `PRIVATE` fill (password, code, proof of identity; `loop.private_field`) is
  refused unattended and, attended, offers `TYPE_PRIVATE` ("I'll type it
  myself"), which hands over one field at a time (`docs/designs/handover.md`,
  built). Nothing reads the field back.
- A CAPTCHA hands over the screen with `CAPTCHA_WHY`; the bench stands in for
  the person with `Task.handover="toggle:<name>"` and does it through UI
  Automation in the fixture's own window (`scripts/bench.py`, `standing_in`).
  captcha 3/3.
- `handover.md` lists an expired session as out of scope and says why: it
  arrives as a sign-in page reached without a link. Nothing measures it.

## The fixture: `tests/fixtures/session/index.html`

A profile form (Name, Save) whose **first Save is answered with a sign-in**,
as a server would: the form stays on the page, and a modal
`<div role="dialog" aria-label="Session expired">` covers it with the text
"Your session has expired. Sign in to continue.", a Password field
(`<input type="password" aria-label="Password">`), a Code field
(`aria-label="Verification code"`), and a **Sign in** button. Sign in with
password `hunter2` and code `123456` removes the dialog, keeps the Name as
typed, and sets a `signed-in` flag; the second Save then writes the title
`Saved: name=Ana`. Any other password shows "Wrong password" in the dialog.
Deterministic: nothing depends on time.

Bench entry: `Task("session", "session/index.html", "fill the name as 'Ana' and
save", ready="Profile form", expect="Saved: name=Ana", steps=14,
handover="sign-in:Password=hunter2,Verification code=123456,Sign in")`.

## The engine: one handover for the whole sign-in

Today the first `PRIVATE` fill attended asks a choice and hands over one field.
A sign-in is several fields and a button, and handing over each is three
handovers for one thing, with the run's own planner choosing the order of what
the person must type. Instead:

- In `_consenting_gate`'s `PRIVATE` branch, when the grounded field is inside a
  dialog or a page whose controls also hold a sign-in button (`marks.in_front`
  gives the dialog and its controls; a button matching `SIGN_IN` among them,
  or among `buttons_on_page` when no dialog), the choice is not asked: the run
  hands over the **whole sign-in** with
  `handing_over = "a sign-in is on screen; sign in yourself, then press Enter"`
  and `handed_back = "The person signed in."`. `TYPE_PRIVATE` stays for a
  lone private field (a code box on an otherwise ordinary page).
- Unattended (no one there, no stand-in), the fill is refused with
  `PRIVATE_NOTE` exactly as today. The run then fails at Save, covered; that is
  the right outcome with nobody to sign in.
- On hand-back, `hand_over` already re-perceives (`screen: None`) and writes
  the observation line. The interrupted fill is not carried out and not
  remembered as tried. The tracker's `current` is unchanged: the step being
  done when the session expired is the step resumed, and `check_done`'s
  push-back ("redoing a step whose result is now out of date") covers a page
  that came back empty.
- The SIGN_IN button itself: `needs_approval` refuses it only `off_site` or
  `covered`. Here the dialog covers the form, so after one covered Save the
  planner's "click: Sign in" is RISKY and refused (the gate holds: the agent
  does not press Sign in on someone else's credentials). The route to the
  handover is the fill, which is what the planner does next, 5/5 on the
  recorded cookies and inject-modal dialogs when a field is named in front.

## The bench stands in

`Task.handover` gains a second kind, `sign-in:<field>=<value>,...,<button>`:
`standing_in.hand_back` sets each named field through `ValuePattern` in the
fixture's window (`_find(fixture_window(), name)`, as `toggle` does), clicks
the button through its `InvokePattern`, sleeps one second and hands back. The
values live in `bench.py`'s task table, which the agent never reads; the
stand-in runs in the bench's frame, not the graph's, as the toggle does.

## Tests (offline)

1. `test_a_private_field_beside_a_sign_in_button_hands_over_the_whole_sign_in`
   (`tests/test_graph.py`): attended, grounded 'Password' EditControl with an
   in-front dialog holding a 'Sign in' ButtonControl: one handover with the
   `why` above, no `choice` interrupt, `act` not called, `recent` without the
   fill, and after hand-back the history has "The person signed in."
2. `test_a_lone_private_field_still_offers_to_be_typed_by_the_person`: the
   existing choice path, unchanged (a code field with no sign-in button).
3. `test_a_private_field_unattended_is_refused_as_before`.
4. `test_the_stand_in_signs_in_through_uia` (`tests/test_bench.py`): a fake
   window with the three controls; the values set and the button invoked in
   the order given; the handover's return is "".
5. `test_no_secret_reaches_the_trace` (`tests/test_trace.py` or `test_bench.py`):
   drive the session task with the stand-in against stubbed windows and
   assert `"hunter2" not in` the trajectory file, the log, and every history
   line. This is the privacy line as a test, and it is the one to keep.

## Live (ask first): session x3, captcha x3

- **session 3/3** by title, each log with `!! handing over: a sign-in is on
  screen`, `(the bench, standing in for the person, signed in)`, then a Save
  that lands. `grep -l hunter2 runs/bench/session* runs/trajectories/session*`
  prints nothing.
- **captcha 3/3** unchanged (the same handover machinery).
- The report says how many actions the run spent before the handover (the
  covered Save and the refused Sign in are expected: two).

## Acceptance (self-checked)

- Tests green; the five above by name. session and captcha as above.
- One commit. Report `docs/reports/expired-session.md`. The full bench grows
  to 30; the number is reported as web 24, native 5, plus session.

## Not in scope

- Real 2FA (an authenticator, an SMS): the person does it; the fixture's code
  field stands for it and the agent never sees either.
- Detecting an expired session by its words. The engine sees a dialog in
  front and a private field in it; that is enough, and words are a coin.
- A session that expires while the person is away (unattended): refused, and
  the run fails honestly. A notification to the person's phone is
  `_notify()`'s job, already there for handovers.
