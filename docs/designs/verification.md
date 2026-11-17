# Knowing when it is wrong: independent verification (17 Nov 2026)

The owner's held-out set scored 5 of 10. Every failure ended "done" within ten steps with a
wrong file or answer, and the checker agreed. The harness's own sets pass. So the tools work
and the judgement of "finished" does not.

## Why the present check agrees with a wrong answer

The checker is shown the request, the driver's answer and its evidence, and asked whether the
task is done. It reads the driver's account of the work, so it inherits the driver's mistake:
a misread requirement looks satisfied to both. A second reader of the same story is not a
second pair of eyes.

## The design

1. **An acceptance list, written at the start.** Before the first step the helper turns the
   request into a short list of what must be true at the end, quoting the request's own words:
   each output and where it goes, its exact form (names, columns, order, units, rounding,
   wording), every "do not" and "only", and what counts as "cannot be done". At most ten
   lines. It is stored in the session (`acceptance.json`), given to the driver with the plan,
   and never edited by the driver. A follow-up request adds its own lines.
2. **Constraints the harness can check itself are checked by code, not by a model:** a file
   the request says not to change is compared with its checkpoint; a file that must exist is
   looked for; a named output is read back and must parse in its format (CSV, JSON, a number).
   A failure here refuses `finish` with the fact, at no model cost.
3. **The reviewer.** When the driver calls `finish`, a sub-agent starts with:
   - the request and the acceptance list;
   - the list of files the run wrote or changed (from the log), and the answer text;
   - **not** the transcript, the plan, the driver's reasoning or its evidence;
   - read-only tools and a sandboxed shell in the working folder (it may run a script of its
     own to recompute a number from the source data; it may not change anything);
   - a budget of ten steps.
   It must judge each line of the list as met, not met or cannot tell, each with what it saw
   (a file and line, a value it recomputed). Where the request implies a computation (a count,
   a sum, a match, a difference), it recomputes it from the source and compares; it does not
   read the driver's number and nod.
4. **What happens with its verdict.**
   - All met: `done`.
   - Any not met: the driver gets exactly those lines with the reviewer's evidence and goes on.
     At most two rounds.
   - Still not met, or "cannot tell" on something that matters: the run ends as `doubted`, and
     the person is told which lines, in plain words. A wrong result is never reported as done.
5. **When it runs.** Whenever the run wrote a file or its answer states a computed or looked-up
   value. Not for a plain question answered from reading (one cheap check as today). The
   reviewer uses the `checker` role's chain; a different model from the driver's is better
   when one is configured, and the settings page says so.
6. **Honest status.** The session list and the header show `done`, `doubted` or `needs you`,
   never just a green tick. `doubted` counts as a failure in every bench.

## What this must not become

- Nothing in the prompts or the code may know a bench task, a file name or a format of any
  set. The acceptance list is made from the request alone.
- The reviewer may not be told the expected answer by any route, including the bench's checks.
- If the reviewer makes the designer's own sets worse (slower by more than a third, or a pass
  turned into a doubt), that is a finding to report, not something to tune away.

## Done when

- Unit tests: the reviewer's first message holds no text from the transcript; a planted wrong
  number in the driver's answer is caught by recomputation in a scripted run; a "do not modify"
  file that changed refuses the finish without a model call; two failed rounds end `doubted`.
- The files, mixed and hard sets: pass rate not lower than before, median time recorded.
- The owner's `custom` set, run once for the score only: reported as it is. The traces stay
  unread unless he says otherwise.
- `docs/status/verification.md` says what was run and what was not.
