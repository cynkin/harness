# Design: a skipped field step is looked at once more before the run reports it

**Status: review before the 19th (round 2).** Builds on the morning of the
19th, after `launch-gate.md`. Model: Opus, high effort — it changes what the
run reports, which is the number the bench and the course trust.

**Teaches:** the difference between "could not do" and "could not do yet"; why
the one step that must stay reported is excluded by rule rather than by
judgement; and append-only state (`unmet`) versus a derived view of it.

## The problem, with evidence

Open issues 5 and 6. A step the engine gives up on stays reported as not done
even when the run does it later.

- **cookies** (issue 6): the Name fill was covered by the cookie backdrop four
  times, the step was skipped at the stuck limit, the planner then rejected
  the cookies and filled the name, the page saved `name=Ana, cookies=rejected`
  and the run reported `COULD NOT DO: The name field contains exactly 'Ana'`.
  The bench scores that a pass; a person reading the report is told the
  opposite of what happened.
- **misclick** (issue 5, intermittent): the email was typed, the check straight
  after said no (the page was still redrawing its suggestion list), the second
  look in `_saving_early` said no, the step was skipped, a later look saw the
  email in the field. Page: `Saved: name=Ana, email=Ana@gmail.com`; report:
  `COULD NOT DO: The email field contains exactly 'Ana@gmail.com'`.

Why it is not simply "look at every skipped step again at the end": the one
skip that must stay reported is a consent box the form does not have
("The marketing checkbox is ticked" on a form with only a newsletter box), and
the vision model is known to answer yes to exactly that claim
(`check_models.py --only verifier`, the "known limit" case). Ticks are where
the verifier is wrong in the dangerous direction.

## Design

At the end of a run that reached its last step, the skipped steps that
describe a **field's contents** are put to the vision model once more, in one
call, against the screen as it is then. A "yes" redeems the step: it is not
reported as unmet. "no" and "not shown" leave it reported. Tick, choice and
record steps are never asked about.

### Which steps qualify

`graph.recheckable(step)` → `True` when the step text mentions a text field
and does not describe a tick or a choice:

- must match `FIELD = re.compile(r"\b(field|text ?box|input|search box|box)\b", re.I)`,
- must not match `loop._TICKABLE`, nor `loop.CONSENT`, nor
  `TICKED = re.compile(r"\b(ticked|unticked|checked|unchecked|selected|chosen|enabled|disabled)\b", re.I)`,
- must not match `graph.RECORD`.

The test table:

| step | recheckable |
|---|---|
| The name field contains exactly 'Ana' | yes |
| The email field contains exactly 'Ana@gmail.com' | yes |
| The order number field contains 'A-1042' | yes |
| The search box contains 'hello world' | yes |
| The marketing checkbox is ticked | no |
| The newsletter box is ticked | no |
| The Express delivery option is selected | no |
| The changes have been saved | no |
| The Reviews tab is open | no |
| The delivery date field is set to 5 October 2026 | yes |

### Where and when

In `finish`, before anything is printed. `finish` is reached only when every
step has been reached (`after_progress`) or nothing was to do (baseline).
Runs that end at the step cap or the stuck limit go through `run()`'s own
report and are **not** rechecked: those runs stopped short, and a step they
gave up on is not "done later" in any sense the report should claim.

```
def _recheck_skipped(state) -> list[str]:
    unmet = state.get("unmet") or []
    steps = state.get("subgoals") or []
    asked = [s for s in unmet if recheckable(s)]
    if not asked or not _tracking(state):
        return []
    answers = vision.still_true(primitives.screenshot(), asked)
    redeemed = [s for s, a in zip(asked, answers) if a == "yes"]
    for s in redeemed:
        print(f"  [x] step {steps.index(s) + 1}/{len(steps)} done after all: {s}")
    return redeemed
```

`vision.still_true`, not `is_true`: it answers "yes", "no" or "not shown" and
its docstring's rule already holds here — doubt never changes a step.

### Append-only `unmet`, and the view that subtracts

`unmet` is `Annotated[list[str], operator.add]`: an update can only append
(`docs/fable-plan.md`, the plan-state table). Rather than change its reducer
and touch every writer, a second field `redeemed: list[str]` (plain, replaced
whole) holds what the final look confirmed, and one function gives the
outstanding list:

```
def outstanding(state) -> list[str]:
    done = set(state.get("redeemed") or [])
    return [s for s in state.get("unmet") or [] if s not in done]
```

Every reader of `unmet` that decides what the run *reports* uses it:

| reader | today | after |
|---|---|---|
| `finish` | `state.get("unmet")` | `redeemed = _recheck_skipped(state)`; `unmet = outstanding({**state, "redeemed": redeemed})`; returns `{"redeemed": redeemed, ...}` |
| `proven_lessons(state, result)` | `state.get("unmet")` | `outstanding(state)` |
| `run()`'s step-cap report | `state.get("unmet")` | unchanged (`redeemed` is empty there) |
| `trace.Trace.finish(state, result)` | writes `state["unmet"]` | takes `unmet=` explicitly; `run()` passes `outstanding(state)`; `bench.py` and `view_run.py` read the end line as before |
| `_pass_still_done`, `_recheck_before_save`, `_saving_early` | `unmet` as a set of skipped texts | unchanged: they run before `finish`, when `redeemed` is empty |

`finish`'s result: with everything redeemed, the run is complete and the
summary is the ordinary one (the planner's `done` text, or "all N steps
confirmed on screen"), with ` (1 step confirmed only at the end)` appended so
the transcript says it was not a clean run.

### Cost

One vision call, only in runs that end with a recheckable step unmet. About
1.8s.

## Tests (offline)

`tests/test_graph.py`. `screen_shows` and `drive` exist; `vision.still_true`
needs a stub that records the claims it was asked and returns scripted
answers.

1. `test_recheckable_steps` — the table above, parametrized.
2. `test_a_field_step_skipped_while_covered_is_confirmed_once_done` — the
   cookies shape. Subgoals `["The name field contains exactly 'Ana'", "The form shows that it has been saved"]`.
   `act` raises `Covered(label="Name")` for the first four fills (that is
   `STUCK_LIMIT`), so the step is skipped; the planner then clicks Reject,
   fills the name (now succeeding), and presses Enter, which `screen_shows`
   makes the save. `still_true` → `["yes"]`. Assert: the transcript holds
   `done after all`; `state["redeemed"] == ["The name field contains exactly 'Ana'"]`;
   `graph.outstanding(state) == []`; `state["result"]` is not `None` and ends
   with `(1 step confirmed only at the end)`; no `COULD NOT DO` in the transcript.
3. `test_a_tick_step_is_never_asked_about_again` — subgoals
   `["The marketing checkbox is ticked", "the form is saved"]`, skipped by an
   insisted `done` (as `test_an_unreachable_step_does_not_stop_the_ones_after_it`
   does it); `still_true` stubbed to return `"yes"` to anything and to record
   its claims. Assert the stub was **never called**, `outstanding(state)` still
   holds the tick step, `result is None`.
4. `test_no_and_not_shown_keep_the_step_reported` — parametrized over
   `"no"` and `"not shown"`: the step stays outstanding, `COULD NOT DO` printed.
5. `test_only_field_steps_are_put_in_the_question` — two unmet steps, one
   field and one tick: the stub's recorded claims are the field step alone.
6. `test_a_run_that_stops_short_is_not_rechecked` — step cap reached with a
   recheckable step unmet: `still_true` never called, the cap report lists it.
7. `test_redeemed_steps_do_not_disqualify_the_lessons` — a run with a
   reflection whose only unmet step is redeemed: `proven_lessons` returns it.
8. `test_the_end_line_records_what_is_still_unmet` (`tests/test_trace.py`) —
   `Trace.finish(state, result, unmet=[...])` writes that list, not
   `state["unmet"]`.
9. `test_a_dry_run_is_not_rechecked`.

All existing tests green. `test_an_unreachable_step_does_not_stop_the_ones_after_it`
asserts on `state.get("unmet")` and stays true: `unmet` itself never shrinks.

## Measurements

- `python scripts/check_models.py --only verifier` — unchanged (nothing about
  the verifier changes; the run confirms the "known limit" case still says yes,
  which is why ticks are excluded).
- No replay: the planner reads nothing new.

## Live runs

None dedicated. The full bench on the 19th afternoon covers it: **cookies**
and **misclick** must pass with no `COULD NOT DO` line when the title shows the
saved values, and **form2**, **form3**, **required-missing** must still report
their genuinely missing step. The report lists those five verdicts and lines.

## Acceptance

- Tests 1–9 green; whole suite green.
- The five bench lines above as expected.
- `docs/open-issues.md`: issues 5 and 6 closed; the exclusion rule and its
  reason (the verifier's known limit on ticks) recorded there in two lines so
  nobody widens it without measuring.
- Commit message: the concept ("could not do" against "could not do yet";
  exclusion by rule where the model is known wrong).

## Not in scope

- Rechecking at the step cap or the stuck limit.
- Re-queuing a skipped step for another attempt once the covering thing is
  gone (doing it, rather than noticing it was done). `effects.md` makes the
  planner likelier to do it on its own; measure that first.
- Changing `unmet`'s reducer.
