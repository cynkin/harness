# Design: replanning when a plan's step fails

**Status: built 7 Oct 2026** for the planner (`agent/planner.py`: `replan`,
`StepFailed`, `ends_the_plan`, `carry_out`), with 34 tests (`tests/test_replan.py`)
and a bench against the real text model (`scripts/bench_replan.py`). The older
design below it was for the retired graph engine and is kept as history.

## What it does

A plan's step that is not done raises `StepFailed(why, final)` instead of
ending the plan. Unless it is final, or the run has replanned `MAX_REPLANS`
(2) times already, `replan()` asks the planner (the same `PROMPT`, its rules
and examples) for the steps still to do, with these notes (`REPLAN_NOTES`):

- the steps done, each with the value it kept (cut to 80 characters);
- the step that failed and why, in the run's own words;
- what is on screen now (the page's or app's text, cut to 1,200 characters,
  marked as data, never instructions);
- do not repeat a done step; do not write the failed step again as it was;
  `"steps": []` with the reason in `"question"` when there is no other way.

The new steps replace the failed one and those after it; the run goes on at
the failed step's place. Done steps are never run again, and their values
(`{name}`) carry on.

**Checked as any plan.** The done and new steps are checked together by
`problems()` (a value used before it is read, the request's words kept, real
site addresses, ...), and by `replan_problems()`: the failed step written
again as it was (tool, text and file), or a done save, copy, write or shell
step repeated. A plan that fails is sent back with its problems, up to three
tries (the text model, then DeepSeek twice); none passing ends the plan.

**Never past a person, a stop, a budget or a rule (safety, in code).**
`ends_the_plan(why, work)` is true for: the panel's Stop and the emergency
stop, the run's time or tokens spent, Jev unreachable, a hand-over nobody
took, an administrator window, a site the policy refuses, a local-only app,
the shell's gate refusing the same step three times, and any move in the
step's run the person did not allow. An app the person did not allow to
open is final; an app that opened no window (`NO_WINDOW`) may be replanned.
A test holds every reason to the code that gives it, so a reworded reason
cannot slip past.

**Steering** still works after a replan: a note rewrites the new steps.

## Measured (`scripts/bench_replan.py`, DeepSeek flash, 7 Oct)

| case | failure | result |
|---|---|---|
| signin | Bing asks to sign in | 3/3: google.com, the same read and save |
| read-missing | Amazon's results show no price | 3/3: a search for the price |
| save-type | a save to `japan.pdf` | 3/3: `japan.txt`, nothing searched again |
| going-round | YouTube's consent page, going round | 2/3: "click 'Reject all', then search"; the miss: the plan checker's word list refused typing into the search box (issue 46) |
| shell-stuck | a shell step out of turns | 3/3 |

14/15, median 1.4 s a replan.

## Not done here

- Replanning a goal the engine worked without a plan (no plan, nothing to
  write again): the engine's own advisor and reflection handle being stuck.
- A replan asking the person (its `"question"` ends the plan instead).

---

# Design: reading before leaving a page, and replanning when the plan is wrong

**Status: for later, third** (after `task-window.md` and `handover.md`). No
Fable review. Model: Opus, high effort. Rank 2 of `docs/owner-requests.md`
(recovery and replanning) and open issue 19 (the planner never writes a note).
Phase D of `docs/path.md`.

**Teaches:** that a small planner does not use a tool because it is offered;
the engine executing a step itself when the step is a read; plan revision
with evidence from the run, measured against the decomposer before it is
trusted.

## Facts (Fable, 18 September 2026, qwen3:8b, 5 asks each)

The page-1 decision of the reference task (#3 of
`runs/trajectories/reference-graph-0-1789667488.jsonl`), where the run clicks
Next without reading the reference. Open issue 19 had already measured: as
recorded 5/5 Next; the reference added to the description 5/5 Next; a prompt
rule saying when to note 5/5 Next; both 5/5 Next.

| prompt | answer |
|---|---|
| a line `STEP TO REACH NEXT (the outcome the goal needs now): The reference shown on the first page has been written down in the notes` above the screen, description as recorded | 5/5 click Next |
| the same line, and the description saying `the page shows 'Your reference: RX-7731'` | **4/5 look: the reference number at the top of the page**, 1/5 Next |

And from `scripts/probe_window.py`: a direct question to the vision model
("What code is shown in the main window?") returned the value, 2/2, on the
full screen and on the crop.

So: the planner acts on a fact only when it can see the fact *and* is told the
fact is what is needed now; the three-line description usually leaves the fact
out; and the vision model answers a direct question about it reliably. The
cheapest, most certain path is for the **engine** to ask that question and
keep the answer, exactly as the tracker already checks every other step
against the screen. No planner wording is involved.

## Design

### 1. A step the engine reads

**The decomposer writes the step.** One rule and one example added to
`loop.DECOMPOSE_PROMPT`, pinned by a test:

> When a later step needs a value that an earlier page shows (a reference, a
> code, a number, a name in a message), write a step before the one that
> leaves that page: "<The value> has been written down".

    TASK: fill the name as 'Ana', and on the last page enter the reference shown on the first page, then save
    STEPS: {"steps": ["The reference shown on the first page has been written down", "The name field contains exactly 'Ana'", "The Booking reference field contains the reference", "The form shows that it has been saved"]}

**The engine does the step.** `graph.WRITTEN_DOWN = re.compile(r"\b(has been|is) (written down|noted)\b", re.I)`.
In `perceive`, after the description, while the current step matches and this
screen (`screen_fp`) has not been asked yet (`state["asked_for"]: dict[int, bytes]`):

- `subject` = the step with the match and everything after it removed, the
  leading "The" kept ("The reference shown on the first page");
- `answer = vision.ask(seen, f"What is {subject.lower()}? Answer with the exact text shown, or say that it is not shown.")`,
  through `_unaddressed`;
- if `loop.NOT_SHOWN` (`not shown|not visible|no \w+ (is |are )?(shown|visible)|cannot see|does not show`)
  does not match: the note `f"{subject}: {answer}"` joins `notes` (the same
  cap as `graph.note`), the step is ticked with the pinned history line
  `STEP {k} DONE (read off the screen): {step}` and the printed line
  `(read off the screen and noted: ...)`; `stuck` resets as any tick does;
- otherwise the step stays current and the planner plans as usual (it will
  click Next); the step is reported unmet at the end like any other, and the
  final recheck does not apply to it (`recheckable` excludes it).

One vision call per new screen while such a step is current; nothing when
none is. A `look` by the planner still works as before, and a note it writes
itself still counts (`51c9313`).

### 2. Replanning when a step cannot be reached

**When.** In `skip_step` (the stuck limit on one step), once per run
(`state["replanned"]`), when steps remain after the skipped one.

**With what.** `loop.decompose(goal, problems)` already re-asks with notes;
the problems are built in code from the run, never by a model:

- `f"step {k} ({step}) could not be reached: {reason}"` where `reason` is the
  latest of: the `In front:` sentence, the `NotThere` note, the refusal note,
  or "the screen did not change" from the history;
- `f"the screen now shows: {first line of the description}"`;
- `f"controls on the page now: {marks.buttons_on_page(...)}"` when a walk is
  available.

**What changes.** The decomposer's new list replaces `subgoals[current + 1:]`
after `graph.align(done, new)` drops from `new` every step that shares at
least half its label words (`primitives.label_words`) with a step already
ticked, so done work is never redone. The skipped step stays skipped and
reported. `MAX_SUBGOALS` still caps the list. Printed:
`(replanned after step k: the steps still to do are now ...)`; no history line
(the planner never reads the steps; the tracker holds them).

**Measured before it is built.** `check_models.py --only replan` (new): three
cases, each a goal plus problems in the shape above, scored on the new list
containing a step that names another route:

1. the reference goal with "step 3 (The Booking reference field contains the
   reference) could not be reached: the reference is not shown on this page;
   the screen now shows: the last page of the booking form" -> a step that
   goes back to the first page, or reads the reference, before the fill;
2. a Save that is not on the page: "step 2 (The form shows that it has been
   saved) could not be reached: nothing on screen matches 'the Save button';
   controls on the page now: Name, Email, Review order" -> a step "The review
   page is open" before the save;
3. a settings item behind a menu: "... nothing matches 'the Theme dropdown';
   controls on the page now: File, Edit, View" -> a step that opens Settings
   from the File menu.

**If any case is under 2/3, section 2 is not built**: the cases and their
answers go to `docs/open-issues.md` as the measurement, and `hosted-roles.md`
(a hosted decomposer) becomes the next thing to measure against them.

**The fixture** for it, `tests/fixtures/detour/index.html`: a form whose Save
button is on a review page reached by a "Review order" link (not Next or
Continue, so `NotThere.onward` does not already solve it). Goal: "fill the name
as 'Ana' and save the order"; `expect="Saved: name=Ana"`; 20 steps.

### 3. What recovery already has, and does not need again

Before failing, the engine already knows: whether the screen changed (`landed`,
`moved_on`), whether the page is busy (`BUSY`, `_page_message`), whether
something is in front and what (`covered`, `In front:`), whether the control
is not there and what onward button exists (`NotThere`), and, after
`task-window.md`, whether the window changed and whether another window is in
front. Reflection reads all of it. What was missing is 1 (a read the planner
will not make) and 2 (another route when the plan's route is closed). Nothing
here adds a sentence to the planner's prompt.

## Tests (offline)

1. `test_the_decomposer_prompt_carries_the_written_down_rule` (pinned text).
2. `test_a_written_down_step_is_read_by_the_engine_and_noted` (`ask` stubbed
   to "RX-7731": the note, the tick line, `current` advanced, `act` not called).
3. `test_a_written_down_step_not_shown_stays_current_and_is_asked_once_per_screen`.
4. `test_a_written_down_step_is_never_rechecked_at_the_end`.
5. `test_replan_happens_once_and_keeps_done_steps` (`decompose` stubbed).
6. `test_align_drops_steps_already_done`.
7. `test_replan_problems_are_built_from_the_run` (the exact strings).
8. `test_check_models_has_a_replan_section` (`tests/test_check_models.py`).

## Acceptance (self-checked)

- Tests green; `check_models.py --only decompose` with `EXPECT_STEPS["reference"]`
  now 4 including a "written down" step **before** any Next, 3/3; `--only replan`
  as above, recorded either way.
- `reference` x3 with `(read off the screen and noted:` in each log and
  `ref=RX-7731` in the title. `detour` x3 only if section 2 was built.
- One full bench unchanged (the decomposer prompt changed for every task, so
  this is not optional).
- Two commits (section 1; section 2 or its measurement). Report
  `docs/reports/replanning.md`.

## Not in scope

- Showing the planner the current step. The 4/5 above says it helps when the
  fact is visible; it changes every prompt, so it waits for `unseen-tasks.md`
  to exist as the number it would be measured on.
- Replanning more than once per run, or on a `Covered` (defence 6 and the
  covered note already handle that).
