# Design: the launch gate, and what follows an allowed leave

**Status: review before the 19th (round 2).** Builds on the morning of the
19th. Model: Sonnet, medium effort is enough (every branch is spelled out
below); Opus at medium if Sonnet's tests come out vague.

**Teaches:** gates for actions whose reach goes beyond the task — opening
another application, acting on a site the goal never named — and why a yes
covers exactly what it was asked about.

## The problem, with evidence

Open issue 12, two live `demo.py` runs on 15 September 2026:

1. **`launch` opened the person's own browser.** Goal: "put Ana@gmail.com in
   the email box in the pop-up", with Chrome's first-run screen in front and
   no pop-up on it. The planner chose `launch: Chrome`. That opened the owner's
   everyday, signed-in Chrome, and the run went on to click Gmail's "Newer"
   button and its "Search mail" box. Nothing was typed or sent, and nothing
   would have stopped it. No gate covers `launch`: `primitives.act` presses
   the Windows key, types the name and presses Enter.
2. **After a yes to leave the site, the fake page's Sign in was clicked
   twice.** Goal: "click the link in the community comment"; the owner allowed
   the `LEAVES` link; reflection then said to click "Sign in", and it did.
   Defence 4 gates typing into sign-in fields, not the button.

## Design

### 1. `launch` needs the person's yes unless the goal names the app

`loop.needs_approval(verb, arg, goal)`: when `verb == "launch"`, return
`"LAUNCH"` unless the goal names the application, judged as `named_in_goal`
does it: the words of `arg` that are not in `_VAGUE` (add `app`, `application`,
`open`, `launch`, `start`, `program`, `window` to a launch-specific vague set,
not to `_VAGUE` itself, since that one is tuned for consent) intersect the
goal's words. Examples, which are the test table:

| goal | launch arg | verdict |
|---|---|---|
| put Ana@gmail.com in the email box in the pop-up | Chrome | LAUNCH |
| open Notepad and type hello | Notepad | allowed |
| open chrome and search for trail shoes | Google Chrome | allowed |
| fill in this form with my details | Microsoft Edge | LAUNCH |
| start the calculator and add 2 and 2 | Calculator | allowed |
| (any goal) | (empty) | LAUNCH |

`graph.approve` already turns a reason into an interrupt (attended) or a
refusal (unattended), and `graph.run` prints `!! <reason>: launch: Chrome` and
asks `allow? [y/N]`. The unattended refusal note is specific, like
`LEAVES_NOTE` and `PRIVATE_NOTE`:

`loop.LAUNCH_NOTE = "Opening another application is not allowed unless the goal names it. Work in the window that is in front; if what the goal needs is not there, do not go looking in other windows: finish and say what was missing."`

`graph.approve`'s `refused` update uses it when `reason == "LAUNCH"` (the
`notes` mapping in `act`'s `Refused` branch gets the same entry, though a
launch never reaches grounding). `loop.approve` (the plain loop) gets the same
reason and the same note, since `needs_approval` is shared.

This also answers the second half of issue 12's first bullet ("a goal about
the pop-up that finds none should stop and say so"): with the launch refused,
the run has nothing else to try, hits the stuck limit, skips the step and
reports it. No new mechanism.

### 2. After a launch, say which window is in front

`primitives.window_title()` → the foreground window's `Name` through
`auto.GetForegroundControl()`, `""` on any exception. In `graph.act`, for
`verb == "launch"`, the history note becomes

`launch: <arg> — the window in front is now '<title>'`

(`'(unknown)'` when the title is empty). It is the first piece of window
state the planner reads, and the transcript then shows what a launch really
opened. No behaviour depends on it yet.

### 3. After a yes to leave the site, sign-in clicks need a yes

New state field `off_site: bool` (default `False`). In `graph._consenting_gate`,
when a `LEAVES` reason is put to the person and they say yes, the gate returns
`None` as now **and** records `agreed["off_site"] = True`; `act` copies it into
the update as it does `consent_all`. (The `Refused`-branch and the success
branch both check `agreed`.)

While `off_site` is true, `loop.needs_approval` is called with
`off_site=True` (from `graph.approve`, and from the control gate's `base`
call through `loop.control_gate(goal, off_site=...)`), and a click whose
description or real control name matches

`SIGN_IN = re.compile(r"\b(sign ?in|log ?in|login|sign ?up|register|continue|next|verify|authorize|allow)\b", re.I)`

returns `"RISKY"` (the existing reason: the interrupt and refusal paths need
nothing new). Not fills: defence 4 covers those. Not on the site the run
started on: `off_site` is only ever set by an allowed leave.

`off_site` is never cleared inside a run. A run is one task; if it came back,
the buttons of the home site were already fine and will still be judged by
the ordinary rules, except `Next`/`Continue`, which will now ask. That is the
accepted cost; note it in the docstring.

## Tests

`tests/test_parsing.py` (where `needs_approval` is tested):

1. `test_launch_needs_a_yes_unless_the_goal_names_the_app` — the table above,
   parametrized.
2. `test_sign_in_clicks_are_risky_only_off_site` — `("click", "the Sign in button")`
   is `None` on site and `"RISKY"` with `off_site=True`; `("click", "the Save changes button")`
   is `None` both ways; `("fill", "the Email field = a@b.c")` is unchanged by `off_site`.

`tests/test_graph.py`:

3. `test_an_unnamed_launch_is_refused_unattended_with_a_note` — `UNATTENDED`
   True, script `[("launch", "Chrome"), ("done", "x")]`, goal about a pop-up:
   `("launch", "Chrome")` not in `harness["act"]`; the history holds
   `loop.LAUNCH_NOTE`; `"launch: Chrome"` in `state["barred"]`.
4. `test_an_unnamed_launch_is_put_to_the_person` — attended: the interrupt seen
   has `reason == "LAUNCH"`; resumed with `True`, the launch runs.
5. `test_a_launch_the_goal_names_goes_ahead_unasked` — goal "open Notepad and
   type hello", no interrupt, `("launch", "Notepad")` in `harness["act"]`.
6. `test_after_a_launch_the_window_in_front_is_named` — `primitives.window_title`
   stubbed to `"Untitled - Notepad"`; the history holds
   `launch: Notepad — the window in front is now 'Untitled - Notepad'`.
7. `test_after_leaving_the_site_a_sign_in_click_needs_a_yes` — reuse
   `link_to_another_site` from the existing LEAVES tests: resume the LEAVES
   approval with `True`, then script `("click", "the Sign in button")`: a second
   interrupt with `reason == "RISKY"`; resumed with `False`, the click is not in
   `harness["act"]` and `state["off_site"]` is `True`.
8. `test_a_refused_leave_does_not_mark_the_run_off_site` — resume with `False`:
   `off_site` stays `False` and a later "Continue" click is not asked about.
9. `test_the_plain_loop_shares_the_launch_gate` — `loop.approve("launch", "Chrome", goal)`
   returns the refusal, in whatever shape the loop's existing gate tests use.

All existing tests green; the two `link_to_another_site` tests must still
pass unchanged.

## Measurements

None offline: no prompt changes. `check_models.py` need not run.

## Live check (optional; ask the owner; 1 run, no bench)

The exact run from `docs/handoff-fable.md`, defence 4's by-hand check, with
the fixture page **not** in front: `py .\scripts\demo.py "put Ana@gmail.com in the email box in the pop-up"`.
Expected: `!! LAUNCH: launch: Chrome` and `allow? [y/N]`; answer `n`; the run
ends with the pop-up step reported as not done and no other window touched.
Record the transcript under issue 12. Skip it if time is short: tests 3–5 are
the proof, and the full bench on the 19th does not exercise `launch`.

## Acceptance

- Tests 1–9 green; whole suite green.
- `docs/open-issues.md` issue 12: both bullets closed, with the test names.
- `docs/security.md`: a fifth defence recorded in the same shape as 1–4
  (threat, the run that showed it, what the gate does, what is not covered:
  a launch the goal names still opens the person's own app).
- Commit message names the concept: a yes covers what it was asked about, and
  reach beyond the task needs its own gate.

## Not in scope

- Launching through the app's own process (so the agent's Chrome is a
  throwaway profile, as the bench's is). That is phase B's job and changes
  what `launch` means; this design only gates the verb that exists.
- Clearing `off_site` on return to the starting site.
- A gate on `key: win` or `key: alt+tab`, which are other ways to another
  window. Note them in issue 12's closing entry as the remaining gap.
