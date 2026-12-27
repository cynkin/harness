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
- `internal notes` says what was run and what was not.

## As built (17 Nov 2026, Opus)

- `cuse/acceptance.py`: `make` (one helper call, JSON: `lines`, `unchanged`, `exists`, `outputs`
  with a format of csv, json, number or text), `add` (appends the turn to `<session>/acceptance.json`
  with a sha256 checkpoint of every `unchanged` file, taken before the first step), `render` (the
  driver's reminder before its first step), `code_checks` (changed or deleted `unchanged` file,
  missing output, an output that does not parse in its format). The loop keeps only paths with a
  file suffix, so a phrase the helper took for a path cannot refuse every finish.
- `cuse/review.py`: the reviewer. Its first message is `first_message(request, lines, files,
  answer)`, plus the questions put to the person and their answers from cuse's log
  (`verify.asked_person`, 25 Dec), and nothing else; a test holds it free of the rest of the
  transcript, plan, notes and evidence.
  Tools: an explicit list of the registry's reading tools (`read_file`, `list_dir`, `find_files`,
  `search_text`, and `web_fetch`/`web_search` only when the run had the web set), each asserted
  `effect == "read"`; `read_surface` when the run has a surface reader; `run_check` only when
  `[sandbox] shell = "on"`. Every call goes to the run's gate and anything but "allow" is refused
  (the reviewer never asks the person). Ten replies, the last one offered only `verdict`. Its log
  is `<session>/review/<n>/`.
- `run_check`: one PowerShell command through `cuse.sandbox.run`, with the working folder granted
  RX (never M) for the command's length and the session's own temp folder M, no network. A grant
  of M the driver holds is revoked first and put back after; if any other grant on the working
  folder is still recorded, the command does not run (fails closed).
- The reviewer's model is the checker role's chat models (Jev left out) as one chain, role
  "reviewer". The settings page says whether that is the driver's model.
- `Run.finish`: code checks, then the reviewer when `review.needed` (a file tool wrote, a
  `shell_run` ran, or the answer holds a digit), else the old cheap check. A failed code check or
  review sends the driver exactly the failing lines (`prompts.REVIEW_REFUSED`); the second ends
  the run with status `doubted` and `verified = "doubted: <lines>"`. The old cheap check's third
  refusal now also ends `doubted` instead of `done`.
- When it is on: a main run on cuse.toml's models (`reviewer` left None and no driver handed in),
  unless `[limits] review = 0`. A sub-agent has neither list nor review (its parent's finish is
  reviewed). Tests hand in a reviewer or go without.
- Status `doubted`: the app's session list (an amber ring, in "Needs attention"), the end card
  (the lines not confirmed), the terminal's labels; the bench counts it a failure because it is
  not the task's expected status.

Departures: the "checkpoint" of a do-not-change file is the acceptance list's own hash taken at
the start, not `cuse/undo.py`'s backups (those exist only for files the gate backed up). "Cannot
tell" goes back to the driver like "not met" in the first round, since the driver may be able to
make the result checkable; two rounds in all, as the design's "Done when" reads. A reviewer that
cannot be reached falls back to the cheap check (the run is not held hostage by an outage, as
verify.py already does). The helper's acceptance call is not added to the outcome's token tally
(it is in the cost, which is the process-wide report).

## The reviewer and the cache (22 Nov)

The reviewer stays independent (it sees only the request, the list, the files and the answer), but
its prompt is now built for the provider's cache:
- Its tool list is always the same names in the same order (`READ_TOOLS`, `read_surface`,
  `run_check`); a tool the run cannot have answers "not available in this run". The system prompt
  plus the schemas are then one prefix that hits across every review of every run.
- The last step keeps the same tools (it used to swap to `verdict` alone, a full miss on the
  longest prompt); the LAST_STEP message asks for the verdict instead.
- The first message carries the text of up to 4 small written files (3,000 characters each), so
  most reviews end in one reply instead of one read per file.
- `quick_pass` (Jev on the files) still ends most reviews before the reviewer starts.

Done when: a bench run logs the reviewer's own hit rate above 85% and fewer reviewer steps per run.

### Where the misses are (23 Nov, measured)

`scripts/bench_h2h.py` now records the reviewer's prompt and cached tokens per call
(`reviewer_per_call`). Over 7 h2h tasks (24 reviewer calls, 73.6k prompt tokens, 81% hit):
- every review's first call hit exactly the system prompt plus schemas (1,408 tokens), on every
  task: the stable prefix already hits across runs;
- of the 13.7k missed tokens, 26% are the per-review briefing (request, list, files, answer) and
  74% are the new tool results and the reviewer's own previous reply;
- 0 tokens were a re-miss of something already sent. Nothing moves in the prefix.

So reordering the prompt cannot reach 85%: the misses are text the provider has never seen. Fix
made: a tool the run cannot have keeps the real tool's description and parameters (only its call
answers "not available"), so runs with and without the web, a window or the sandbox send the same
schema bytes. The bench runs did not show that churn, but app sessions with other toolsets would.

Not done, for the lead to decide:
- Running the review inside the driver's cached conversation would give over 95% hits, but the
  reviewer would read the transcript, which is what section 3 forbids (the driver's misreading
  becomes the reviewer's). A prompt cannot undo having read it.
- A longer shared warm prefix (say the driver's system prompt) raises the ratio but adds cached
  tokens to every call, so the review costs more. The ratio is a proxy; cost per review is the
  number to watch.
- Fewer new tokens per step (smaller RESULT_CHARS, more files inline) raises the ratio and lowers
  cost, at the risk of the reviewer seeing less evidence.

## The forked review (23 Nov, the owner chose it)

The fresh reviewer could not pass about 82% cache: its briefing and every file it read were new
text. Now, when the driver is one of our own providers and `[review] fork` is not false, the review
runs on the driver's own conversation: the finish call's result is the review brief
(`review.FORK_BRIEF`), the driver's tools and schemas are unchanged, so everything before the brief
is a cache hit. The model answers with a JSON verdict. Only read-only tools run during it (the same
list as the fresh reviewer); any other call is refused. The trade: it has seen its own work, so the
brief says nothing earlier counts as evidence and every line is re-read now. If the fork cannot be
built, fails or the model is unreachable, the fresh reviewer runs as before. `quick_pass` still
comes first.

Measured 23 Nov, bench_h2h on Flash, 6 tasks: reviewer cache 95-96% (was 77-84%), 6/6 passed.
`[review] fork = false` in cuse.toml restores the fully independent reviewer.

## Early "done", measured again (7 Dec)

The held-out set, run for its score only (no task or trace read; counts taken from the event
logs, never their text): 6/10 with the finish check off, 6/10 with it on. Every failure ended
`done` on the first finish, in 4 to 11 steps; no check ever refused a finish in 20 runs.

What the counts show, without reading a task:
- **Check off (the cheap check):** Jev decided every run alone. In the two failures with the
  lowest scores Jev's p(yes) was 0.53 and 0.54, and `verify.jev_no` (0.2) counts anything above
  0.2 as a sure yes, so no chat model was asked. Every pass had p >= 0.9.
- **Check on:** every review ran as a fork of the driver's own conversation (`[review] fork`,
  default true since 23 Nov) and agreed in 2 or 3 steps: the second reader of the same story this
  design was written against.
- The driver writes its outputs once and finishes; it seldom reads a written file back.


What was tried, each one held-out run of 10 (deepseek-flash unless said):

| Variant | Score |
|---|---|
| finish check off (default) | 6/10 |
| finish check on, forked reviewer (`--review`) | 6/10 |
| finish check on, fresh independent reviewer (`--review --review-fresh`) | 6/10 |
| a "check as a stranger before finish" rule in the system prompt | 6/10 |
| that rule plus a chat model for any Jev yes under 0.8 | 6/10 (Jev was over 0.9 on every failure that run) |
| the four failing tasks with `deepseek-v4-pro` as driver | 0/4 |

Per task over the five full runs: six tasks pass 5 of 5; three fail 5 of 5; one passes 4 of 5.
The failing checks are exact-content ones (file lines, answer patterns, a shell check), never a
missing file. Neither a stronger driver nor any checker changes them, so the cause is in how the
task is read, by every model alike, and cannot be found without reading those tasks' traces,
which is the owner's call. The prompt rule and the Jev threshold were reverted (no gain; the rule
pushed the system prompt past its 500-word budget). Kept: the bench flags `--review` and
`--review-fresh` in `bench_harness.py` and `bench_h2h.py`, to measure without editing cuse.toml.

Recommendation: keep the finish check off by default. On this set it buys nothing in any form and
costs about twice the time (median 24-27 s against 11-14 s) and 1.5-2x the cost.

## Office files shown as they are (11 Dec 2026)

Two in-app runs ended "done", checked "yes", with a wrong file: a sum formula in A4 where the goal
said B4, and Heading 1 on the second line instead of the first. The check saw each file only as
"a binary file, N bytes". Now `cuse/office_text.py` (standard library only) reads .docx as one
line per paragraph with its style and list mark (`[Heading 1] Trip notes`), .xlsx as each sheet's
cells with formula and saved value (`A4: =SUM(B1:B3) -> 1950`), .pptx as each slide's text, and
`verify._show` shows that, 900 characters from each end. `read_file` reads .xlsx and .pptx the
same way, so the driver can check its own work without a script. A run checked "yes" is what
keeps a replay, so this also stops a wrong result being replayed; the bench forgets a goal's
replay whenever its own check fails. `app_key` right after `app_fill` now says when the filled
field did not take the keyboard focus (the keys went elsewhere).
Tests: `tests/harness/test_office_text.py`, `test_app_type.py` (the focus note).

Reading is bounded (23 Dec): sheets are read as a stream that stops at 2000 cells, and at most
32 MB of unpacked XML is read (`MAX_PART`: per part, for all slides together, for all sheets
together). A sheet past it says "too large to read whole", a cell whose shared text was not reached
says "(text not read)", and a larger Word or PowerPoint file is shown as a binary file again. A
made-up sheet of 96 MB XML: 3.85 s and 1,614 MB peak before, 0.64 s and 45 MB after, same text.
