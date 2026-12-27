# Speed on the screen and in apps (10 Dec 2026)

The owner wants cuse to be the fastest computer-use agent, with visible (non-headless) work
first. "Fast" means one thing here: **every bench task is done faster than the owner does it by
hand, with the same pass rate.** This design is built from the focused measurements of 10 Dec,
and every number in it comes from those runs.

## The rule that shapes everything

**One model reply should carry as much work as can safely be checked by code.** In the
measured runs, model replies were 70% of the time on screen tasks. Tools did one small thing
per reply, and each action in an app spent about 1.35 s waiting and re-reading. A fix
counts only when a focused test shows it: one behaviour, run 5 to 10 times, median and spread,
before and after. The full bench is run only to confirm the targets in "Done when".

## Where things stand (measured 10 Dec, DeepSeek flash driver, MAI-UI-8B Q8_0 on gpubox)

| Test | Runs | Pass | Median | Where the time went |
|---|---|---|---|---|
| Vision click by description (`scripts/bench_sight.py --desktop own`) | 18 clicks | 17/18 | 0.73 s | text route (OCR) 0.7 s, 12/12; marks route (MAI-UI) 2.0-2.3 s, 5/6, 3.0 s cold |
| screen-buttons (choose a colour, Apply, read) | 5 | 5/5 | 17 s | 8 replies of about 1.2 s = 70%; tools 25%; gate and waits < 5% |
| app-editor-save | 5 | 5/5 | 21 s | about 8 replies |
| app-calculator | 5 | 4/5 | 23 s (two runs 42 s and 56 s) | one `do_steps` of 13 `app_click`s took 27.5-29.7 s |

Inside that `do_steps`, every app click took 2.1 s: settle wait **0.901 s on all 13 clicks**
(the wait always ran to its cap and never ended on a signal), the re-read 0.45 s, and about 0.75 s of
other work. A person presses a button in 0.3-0.5 s.

A typical screen-buttons run: `app_list` → `app_read` → `screen_find` → `screen_click` →
`screen_find` → `screen_click` → `screen_read` (VLM, 2.1 s) → `finish`, one tool per reply.
`screen_click` already takes a description and does the find itself, so each `screen_find` before it
cost a model reply for nothing.

The old h2h result (screen-buttons 67 s, failed; both app tasks failed) was taken with MAI-UI
off. It is not a baseline.

Existing pieces this builds on:
- `do_steps` and `replay` (`cuse/steps.py`), the per-call split (`agent/timing.py`,
  `cuse stats`, `cuse timeline`), quick settle inside plans for the browser (bridge.md §3).
- The app settle loop `_settle` in `cuse/tools/app.py` (poll `apps.poll` 0.15 s, stop on two
  equal fingerprints, at least `apps.unchanged_wait` 1.0 s while unchanged, cap
  `apps.settle_cap` 2.5 s; `cuse/limits.py`).
- The driver's reply already streams (`cuse/loop.py`, "O1").
- Real pointer moves are already instant (`agent/primitives.py`, `pyautogui.moveTo` with no
  duration). The browser's drawn pointer glides 0.25 s ("on") or 0.08 s ("fast")
  (`agent/web/page.py` `POINTER_GLIDE`).
- The person's timed run of a bench task: `scripts/bench_h2h.py manual --harness person`.

## 1. App actions settle on a signal, not the cap

What: find why `_settle` ran 6 polls (0.90 s) after every Calculator press, then make it end
when the window has changed.
- First a probe: one script clicks 10 buttons in a stock app and logs each read's fingerprint,
  how long the read took, and when the visible text changed. It is run 5 times. The probe decides
  between two causes: the first reads still match the old fingerprint (the window updates late),
  or the fingerprint keeps changing (a part of the tree that never settles).
- Fix by what the probe shows. Candidates: a fingerprint that leaves out parts that never stop
  changing; a UI Automation property or structure event that ends the wait; and inside `do_steps`, the
  quick settle the browser has (quiet 0.05 s, cap 0.4 s) with one full settle at the end.
- The re-read after each step inside `do_steps` reads only what changed: the control acted on
  and the text elements around it. The full read happens once, at the end (`read_after`).
- Fails safe: a step whose change cannot be seen still gets the full settle and the ladder in
  `_act` (pattern, then real pointer). A step that reports "nothing changed" stops the list, as now.
- Target: median per app click inside `do_steps` ≤ 0.5 s (was 2.1 s).

**As built (10 Dec).** The probe (`scripts/probe_settle.py`) showed the settle was not the
cause: the window had already changed at its first read. Two fixed sleeps were:
- `uiautomation`'s pattern calls (`Invoke`, `Toggle`, `Select`, `Expand`, `Collapse`,
  `SetActive`) sleep 0.5 s after each call by default. They are now called with `waitTime=0`
  wherever a settle, poll or own wait follows (`agent/native/window.py`, `agent/native/posted.py`,
  `cuse/tools/app.py`). `Window._front` waits on the app actually coming forward (cap 0.5 s).
- Giving the person's window back (`primitives.bring_back`, 3 times per click) was refused by
  Windows' foreground lock every time and waited its 0.3 s cap. So the person's window never
  came back, and each click lost 0.9 s. Now, when the first try is refused, a tap of an unassigned key
  (VK 0xE8) unlocks the foreground and the window comes back in 0.01 s (a lone Alt would
  open the menu bar of the window in front). The person-input watch skips injected input.
- Probe result: 12 Calculator presses, median **0.47 s** (was 1.85 s), max 0.56 s.
- Bench (5 runs each): app-calculator passing runs median 17 s (was 23 s). app-editor-save and
  screen-buttons are unchanged within noise (their time is model replies: parts 2 and 3).
  The three fails were not timing: two Calculator answers in Indian grouping (70,06,561), which the
  check now accepts, and one editor run that saved the right file, then rewrote it out of doubt
  about line endings.

## 2. Several screen actions in one reply

What: the driver sends a whole short sequence ("click Emerald, click Apply, read the window")
as one `do_steps` with an `expect` for each step. Code runs the steps and checks each one against
the screen. The model is called again only when an expectation fails or the list ends.
- `cuse/steps.py`: screen steps check `expect` with the OCR change summary
  (`cuse/tools/screen.py` `change_summary`), with no VLM call. A failed check stops the list
  and returns the screen as it is.
- Tool texts (`cuse/tools/screen.py`, `cuse/tools/core.py`) and the system prompt's item 2 say:
  `screen_click` takes a description, so it needs no `screen_find` first; and a sequence of
  steps you can predict goes in one `do_steps`.
- Several tool calls in one reply keep working as they do now (the loop already runs them
  in order and skips the rest after a failed action).
- Fails safe: each step still goes through `Run.prepare` / `Run.permit` (the gate) one by
  one, exactly as single calls do.

## 3. The run starts already looking

What: the first message of a run that has the `app` or `screen` toolset carries the open
windows (title, app, which one is in front) and a short read of the window in front. This saves
the `app_list` and `app_read` replies that every measured run spent first (about 2.5 s).
- Where: the observation added in `cuse/loop.py` where the first user turn is built. It
  uses the same functions as `app_list` and `app_read` (no new reader), and the same gate
  check as a read.
- Fails safe: if the read fails or takes over 0.5 s, the run starts without it, as now.

## 4. Reads take the cheap route first

What: `screen_read` of a window's text uses Windows OCR first (0.1-0.7 s) and asks MAI-UI
only when the question is about something other than text (a colour, a shape, a layout),
or when OCR finds nothing. Measured: a VLM read 2.1 s, an OCR click 0.7 s.
- Where: `cuse/tools/screen.py` (`screen_read`).
- While the driver is thinking, the next screenshot of the window in use is taken and kept
  for at most 0.5 s. A tool that needs a capture uses it if the window has not changed since.

## 5. Start the first tool while the reply is still arriving

What: when the streamed reply has finished the arguments of its first tool call, that call
goes to the gate and runs while the rest of the reply streams. Only for tools that read, and
for actions when the reply holds one call. Measure the saving with a focused test first: the
reply's tail after the first call closes. If that tail is under 0.2 s at the median, do not build it.
- Where: `cuse/loop.py`, the stream's `on_delta` path.

## 6. Replay without the model

What: a task whose steps were recorded on a passing run is run again from those steps. The model is
called only when a step's `expect` fails, and then it gets the screen and the rest of the plan.
`replay` exists (`cuse/steps.py`). This part makes it the first choice when a saved skill or
recording matches the goal, and records the steps of passing screen and app runs.
- Fails safe: every replayed step goes through the gate. A failed expectation hands back to
  the model and never skips ahead.

## 7. Pointer: instant or eased, a setting

What: a setting `pointer.motion` with `instant` (default) or `eased`. `eased` moves the real
pointer along a curved path at a person's speed (about 0.25-0.4 s for a move across the screen,
following Fitts's law, not the current slow glide). The browser's drawn pointer follows the same
setting: instant draws no glide, eased uses the faster person-speed glide.
- Where: `cuse/limits.py` (the setting, in Settings with the others), `agent/primitives.py`
  (the eased path), `agent/web/page.py` (`POINTER_GLIDE`).
- Approved by the owner, 10 Dec. Instant stays the default for real input.

## 8. The checker off the critical path

What: the checker's question (`cuse/gate.py` `_raise`) for steps that can be undone (a read,
moving between fields or tabs, scrolling) runs alongside the step instead of before it. A late
"yes" stops the run before its next action and tells the person. Steps that cannot be undone
(send, delete, buy, submit, install, anything `gate.py` marks as a change) still wait for
the answer. Approved by the owner, 10 Dec.
- Measured: the gate took 0.5-0.6 s in a whole screen-buttons run. This part comes last and
  is built only if a focused test with the checker up shows it costs more.
- Tier 1 (`gate.py`): the gate-change skill and a second Opus review.

## 9. Local models

- MAI-UI-8B Q8_0 on gpubox stays the pointing and seeing model. It is kept loaded during a
  run (Ollama `keep_alive`) so the 3.0 s first call happens before the run, not inside it.
- Gemma 4 on laptop2 (reasons better than MAI-UI, worse than DeepSeek, weak on GUIs): it is
  measured when laptop2 is on. Candidate roles are the checker's fallback and the cheap helper
  for mechanical steps (bridge.md item 7). It is never the pointer and never the driver unless
  a focused test shows it is faster at the same pass rate.

## Safety

- No gate verdict changes. Every step of a list or a replay goes through the gate one by one.
- Part 8 is the only tier-1 change. It never lets a step that cannot be undone run before the
  checker answers.
- `expect` checks only make a list stop earlier, never later.

## Not doing

- No change to which model drives. DeepSeek flash stays the driver.
- No rule names a bench task, app or site (`no-hardcoding.md`). The probe uses a stock app only
  as a test surface.
- No skipping of the re-read after an action that changes something. It is made cheaper, not removed.
- Headless browser speed is in `bridge.md` §3. Only the shared pieces (parts 2, 5, 6) touch it.

## Build order

1. Probe and fix of the app settle (part 1): `cuse/tools/app.py`, `cuse/limits.py`, a probe
   script in `scripts/`. Opus.
2. Screen steps in `do_steps` with OCR `expect`, and the tool and prompt texts (part 2):
   `cuse/steps.py`, `cuse/tools/screen.py`, `cuse/tools/core.py`, the system prompt. Opus.
3. The first look (part 3) and OCR-first reads plus the prefetch (part 4): `cuse/loop.py`'s first
   turn, `cuse/tools/screen.py` (after job 2). Sonnet.
4. Pointer setting (part 7): `cuse/limits.py`, `agent/primitives.py`, `agent/web/page.py`. Sonnet.
5. Person timing: the owner runs `scripts/bench_h2h.py manual --harness person` on the `screen`,
   `app` and `speed` sets, and the bench table gets a "vs person" column. About 15 minutes of
   the owner's time.
6. Measure, then decide: part 5 (streaming start) and part 8 (checker alongside, tier 1).
7. Replay first (part 6). Gemma 4 roles (part 9) when laptop2 is on.

## Done when

- Each part has unit tests in `tests/harness/test_app_tools.py`, `tests/harness/test_steps.py` and
  `tests/harness/test_screen_tools.py`, and the full suite passes.
- Focused tests, 5 runs each, median:
  - app click inside `do_steps` ≤ 0.5 s (was 2.1 s), measured by the probe;
  - screen-buttons ≤ 7 s, 5/5 (was 17 s);
  - app-calculator ≤ 10 s, 5/5 (was 23 s, 4/5, with 42 s and 56 s outliers);
  - app-editor-save ≤ 10 s, 5/5 (was 21 s).
- The full `screen`, `app` and `speed` sets, run twice: every task's median is below the owner's
  own time for it, with a pass rate no lower than before.
- `internal notes` holds the before and after tables, and each part above has an
  "As built" note.

## As built, parts 2 and 3 (10 Dec, branch `speed`)

- Part 2: `screen._settled` captures every `sight.poll` (0.06 s) and ends once two captures
  agree and differ from before; an unchanged window still gets the whole `sight.settle`. The
  `screen_click` and `do_steps` texts and the system prompt's item 2 say a click by words needs
  no `screen_find`, and that steps you can predict go in one list with expect words (prompt
  493 words, under its 500 cap). An expect matches numbers whatever their digit grouping
  (`steps._norm`). The bench's `log_event` on tools counts steps inside `do_steps`.
- Part 3: `Run.opening_look` (`cuse/loop.py`) puts `app_list`'s result in the first message of
  a main run offered `app_list`, through `permit` like a call; `steps.opening_look` turns it off.
- Safety fix found live: once the person's window really came back (part 1), an app the
  foreground lock kept behind it could have had real input sent to the person's terminal.
  `primitives.bring_forward` brings an app forward through the lock, and
  `Window._front_for_real_input` refuses real input ("nothing was sent") unless the app is in
  front. Windows worked only at points (`bring_to_front=False`) are unchanged.
- Multi-line field values are reported line by line (`browser_render.quote_value`): the old
  quote read line breaks as spaces, and the model retyped correct text.
- Measured, 5 runs each, after: screen-buttons 14 s 5/5 (was 17); app-calculator 21 s 5/5, worst
  23 s (was 23, 4/5, worst 56); app-editor-save 22 s 5/5 (was 21). The time left is model
  replies: 5 to 12 per task at 1.2 to 2.8 s each.

## 10. Models, thinking and Jev (added and built 10 Dec, the owner)

Measured on replayed driver turns (`scripts/probe_models.py`): DeepSeek flash with thinking off
0.98 s median a reply; Gemma 4 12B Q4 on laptop2 2.2 s, 17-22 s on a run's first turn, 1/17 the
same call and 5 broken calls (not a driver); Jev 0.26 s, 6/6 right on yes/no and pick-one
questions over a window's controls. Pictures need the `TypeSafe-Danger-Zone-Images: true`
header and an `assets` map (docs.typesafe.ai/images); without them a picture was read as text.
With them (`scripts/probe_jev_images.py`, drawn pictures only, 3 rounds, jev-1.14.0): yes/no,
pick-one (one of 48 buttons by meaning), before/after and read-a-number all right, 0.26-0.32 s,
about 3,000 tokens a picture. Box (where is X, as fractions of the picture): every answer with
confidence 0.57 or more was on the button, every miss was under 0.3; usable at 0.5 with the
present route behind it. Not used yet: it would send the person's screen to TypeSafe, which
the owner has to agree to first.
- Thinking: hosted models default to think "plan" (`llm.HOSTED_DEFAULTS`): on for the first
  step and after a failed call, a stall or a refused finish. DeepSeek refuses thinking after
  turns made without it unless each has a reasoning_content, so those get an empty one in the
  request (`_body_openai`).
- Plan once: `app_click`, `app_fill` and `app_select` take a `label` instead of an id. One exact
  match is used; otherwise Jev picks (`Checker.pick`, `apps.label_options`), and only a pick at
  0.8 or above is acted on. One resolution per read serves both the gate's facts and the
  action. The `do_steps` text says to plan the whole task as one list.
- Jev judges an `expect` that is not there word for word (`steps.expect_sure`, 0.8).
- Inside a list an app press settles on the first read that shows a change: 0.19 s a press
  (was 0.48). `app_key`'s text says typing beats clicking button by button.
- Bench, 5 runs each: thinking "plan" 15/15 (screen-buttons 14 s, calculator 19, editor 21);
  plan once with Jev 15/15 (15, 18, 19); list settling 14/15 (13, 10, 19), the miss answered
  from a Calculator window an earlier probe left open. The driver used labels in 2 of 15 runs.

## 11. Jev finds targets on screen (10 Dec, the owner)

Measured in `internal notes`: local > Jev list > Jev Box was right 81/84 in a median
of 0.23 s; MAI-UI took about 2 s. The owner agreed to window screenshots going to TypeSafe.

- Where: `cuse/tools/screen.py` `_find`. After the structure and text routes:
  1. A text hit that only shares words with the ask (not equal to it) is no longer trusted
     when Jev is on. It goes to step 2, and is used as before only if Jev is not sure.
  2. **jev-list**: Jev picks among the window's listed regions (names, OCR words, shapes),
     with no picture. Taken at `sight.jev_sure` (0.5) or above.
  3. **jev-box**: a Box question on the window's picture, asked again on a close-up when the
     window is wider or taller than Jev's 1,568 px (its answer has 1% resolution). Taken at
     `sight.jev_sure`. Only when a picture may leave the PC (`[screen] send` is not "never", and
     the password check ran).
  4. The `vision` role's marks and grounding (MAI-UI) as before: the offline fallback.
- Switch: `sight.jev` (1 on). Without a TypeSafe key, or with the switch off, nothing changes.
- The gate still judges from the last look only (no model before the gate), as for the marks
  and grounding routes; a target found by Jev is judged by the words of the ask.
- Not here yet: one Jev request for all the targets of a `do_steps` list (8 cost 0.27 s).

Done when: tests for each step, including partial words, unsure answers, no key and
`send = "never"`; the sight bench on the own desktop, 3 rounds, at least the present 17/18 and
faster; screen-buttons 5 runs, no slower than 13 s.

As built, part 11 (10 Dec): `screen._jev_find` asks the list pick and Box at once and waits
only for Box when the list is not sure. Pictures go through cuse's own Jev provider
(`Checker.jev_ask`, `Model._post(extra_headers=)`), so the key lock and the key service apply.
`agent/jev.py` only supplies the image helpers. Tests keep TypeSafe keys out of the
environment (tests/conftest.py). Sight bench, own desktop, 3 rounds: 18/18 (was 17/18). Shapes
by Jev Box take 0.75-0.9 s per click (marks took 1.3-1.8 s); text targets 0.43 s as before.
screen-buttons 5/5, median 14 s (13 s before, range 9-16 s): its targets are words and mark
numbers, so Jev is rarely asked. The slow step there is now `screen_read` with a question
(1.6-2.1 s): it goes to the `vision` role, DeepSeek flash.
Correction (10 Dec, later): DeepSeek flash does see pictures. On drawn pictures it read colour
and number 6/6 and pointed 2-5 px off in 0.56-1.0 s; MAI-UI on gpubox read 3/3 and pointed
6-16 px off in 0.8-0.9 s, 36 s on its first (cold) call. The `vision` role stays DeepSeek.

## 12. Where the time goes now, and the next gains (measured 10 Dec, evening)

One run each, `bench_harness.py --only screen-buttons,app-calculator,app-editor-save`, 3/3 passed
(per-call timelines from `runs/sessions/<id>/events.jsonl`):

| Task | Wall | Model replies | Model time | Other big items |
|---|---|---|---|---|
| app-editor-save | 16.3 s | 9 | 9.5 s | the click that opens Save As: 3.5 s reading the dialog |
| app-calculator | 7.7 s | 4 | 3.9 s | `app_open`'s gate: 1.1 s (Jev questions, first of the run) |
| screen-buttons | 13.5 s | 5 | 8.2 s | `look` with a question: 2.75 s (the vision model describes what marks and OCR already list) |

A reply costs 0.8-1.0 s even at 40 output tokens with 15k of 16k prompt tokens cached: it is
latency, so only fewer replies help. The final reply costs 1.5-2.4 s because it writes a long
answer and evidence (342 tokens). Seen in these runs:
- The editor run planned nothing: fill, Save As, file name and Save went one reply each; then
  three checks the results had already shown (`app_read`, `list_dir`, `read_file`); then a reply
  with no tool (a reminder, 1.1 s) before `finish`.
- screen-buttons: `do_steps` stopped at its second click because the marks were renumbered after
  the first (an OCR mark appeared at the top; "Apply" went from 11 to 10): one more reply.
- Calculator: an `app_read` after `app_key` whose result already held the display.

Next gains, largest first (estimated per task from the runs above):
1. Fewer driver replies: finish in the same reply as the last list, run only if every step's
   expect held and Jev agrees the goal is met (1-2 s every task); a reply with an answer and no
   tool taken as a finish attempt (1-2 s when it happens); results that say "already checked"
   so the driver does not re-read (1-3 s); lists that run on into a dialog by labels (up to 4 s).
2. Marks that survive a renumbering: a mark whose text is unique in the new marks is used,
   instead of failing the step (about 2 s when it happens).
3. Slow observations: the dialog read after a click (3.5 s), `look` and `screen_read` sending
   a question to the vision model when marks and OCR already answer it (2.3 s).
4. The gate's Jev questions in one request, and Jev and DeepSeek connections opened at run
   start (about 0.8 s on the first action of a kind).
5. A short final answer (about 1 s).
6. Replay without the model for a task done before: only the actions' own time is left.

## 13. Fewer driver replies, and Jev as a partial driver (10 Dec, the owner)

A driver reply costs 0.8-1.0 s whatever it says (section 12); Jev answers a fixed question in
0.25-0.33 s. Everything here takes driver replies away. Jev never writes text: every value it
acts with (text to type, a file name, keys) comes from the driver's own words.

### Parts 1-7 (default on, one switch each in limits.py)

1. **Finish after a list in the same reply** (`run.finish_with_list`, 1). The `do_steps` text and
   the system prompt say: when the result is predictable, send `finish` in the same reply after
   the list. `Run.act` already skips the calls after a list that stopped; the finish is checked
   as any finish (verify.py, Jev). Nothing new may end a run unchecked.
2. **An answer without a tool is a finish attempt** (`run.text_finish`, 1): a reply with text and
   no tool call, after at least one action of this run, goes through `Run.finish` as
   status "done", the answer its text, the evidence the last three results. Refused: the reminder
   says so, as a refused finish does. Not on the first reply (a question back is not an answer).
   Results that already show the state say so ("this is the check: no need to read again") in
   app and screen results after a list's `read_after`.
3. **Lists that run on into a dialog** by labels: `do_steps` resolves a step's `label` against
   the window worked in when the step runs (a dialog the list opened becomes that window). The
   text says so and shows one example with a dialog. No app is named.
4. **Marks that survive a renumbering**: `screen_click`/`screen_drag`/`screen_scroll` with a mark
   number whose marks are stale use the same text in the new marks when it is there exactly
   once, instead of failing ("the window changed since the marks were made").
5. **Shorter observations and answers**: the dialog read after a click that opens a dialog is
   capped like the main window's read (`app.dialog_read_seconds`, 0.8 s, then what was read so
   far plus "read more with app_read"); `look`/`screen_read` text says a question costs about
   2 s and marks and text come without one; the finish text asks for a one- or two-line answer
   and short evidence.
6. **The gate's Jev questions at run start**: in `goal` mode the run asks the goal questions
   that need no place or host ("message", "overwrite", "download") in one Jev request, in the
   background while the driver writes its first reply, and fills the gate's per-run cache
   (`Gate.prefetch`, tier 1). The connections to the driver's and Jev's servers are opened in
   the same thread. A failed prefetch leaves the cache empty (the gate asks as before).
7. **Replay a finished task without the model** (`run.replay_runs`, 1): after a run that ended
   `done` and verified "yes", its actions (labels, not ids or coordinates, where the tools had
   them) are kept by the goal's exact text in `~/.cuse/replays/`. A later run with the same goal
   text first replays them as one `do_steps` list with each step's expect from the first run's
   result; the first surprise hands over to the driver with what ran. Secrets are never kept
   (masked args are not saved). The finish answer is the driver's, after the replay (one reply).

### Two experiments: Jev as part of the driver (`[driver] jev = "off" | "exec" | "co"`)

Shared piece, `cuse/jev_steps.py`: **ground one step in words to one action**. Input: a step
such as `type "eggs" into the text field`, and the window worked in (its controls with labels,
from the last read). Candidates: for each control, the actions its kind allows (click; fill with
each quoted string of the step; select each quoted string); plus `app_key` with each quoted
key string; plus "none of these". Jev picks with one choice question (state: the goal, the step,
the controls). Acted on only at `jev.exec_sure` (0.8) or above; otherwise the step goes to the
driver. Each action goes through `Run.prepare`/`Run.permit`/`Run.call_tool` like every call
(the gate sees it).

- **A, "exec": DeepSeek plans, Jev calls the tools.** A new core tool `plan_words(steps:
  [str], finish_answer: str = "")`: the driver writes the whole task as steps in words, once.
  The harness runs them one by one with the shared piece, reading the window after each, and
  asks Jev after each "did this step take effect?" (the step, the result). The first unsure
  pick or failed check stops the list and gives the driver what ran and the window as it is.
  With `finish_answer` and every step done, Jev is asked "is the goal met?" and the finish goes
  through `Run.finish` (checked as always).
- **B, "co": Jev drives the routine turns.** The driver works as now, keeping its plan with
  `update_plan`. Before each driver call, when the plan's step in progress is an action on the
  window worked in, the shared piece tries it; Jev then asks "did it take effect, and is the
  plan's next step now in progress?" A sure yes marks it done and loops; anything else calls
  the driver as now (cost of a miss: one 0.3 s Jev call).

### Not doing
- Jev writing text, choosing coordinates outside its Box answers, or deciding a finish alone.
- Any rule that names an app, a site or a bench task.

### Build order
- Coder 1 (worktree): parts 4 and 5 (screen.py, app.py, their tests).
- Coder 2 (worktree): parts 1, 2, 3 (loop.py's finish/no-tool path, prompts.py, core.py/steps.py
  texts, tests).
- Opus subagent (worktree): the shared piece and experiments A and B (cuse/jev_steps.py,
  a core tool, a hook in `Run._go`, tests).
- The lead, after the merge: parts 6 (gate.py: Opus review) and 7; the bench.

### Done when
- Unit tests for each part and each experiment pass; the whole fast suite passes.
- The bench, 5 runs each of screen-buttons, screen-map-text, app-calculator, app-editor-save,
  app-settings-dialog, in four settings: before (baseline), parts 1-7, A, B. A table of pass
  rate, median and worst seconds, median driver replies, Jev calls. A setting is kept as the
  default only at the same pass rate and a lower median.

### As built, experiments A and B (10 Dec, branch `speed`; bench not run yet)
- `cuse/jev_steps.py`. `ground(run, step, controls)`: candidates are click for click controls,
  fill with each quoted string for text fields, select with each quoted string that matches one
  of a dropdown's options (all of them when its options are not listed), app_key with each
  quoted string app_key would take as keys, and "none". The args name the control by `label`
  when that label is unique in the window, else by `id`, so the gate's facts are a driver call's.
  At most `jev.exec_options` (40, like `apps.label_options`) choices: the controls whose words
  share most with the step's words first, window order breaking ties. Acted on at
  `jev.exec_sure` (0.8). `took_effect(step, result)`: one `jev_p`.
- A: `plan_words` (core, in `STEP_TOOLS`; `loop.run` drops it unless `[driver] jev = "exec"`).
  The window worked in is read (app_read controls) only when its last read is not of it; each
  step goes through `Steps.inner` (prepare, gate, call_tool, substep log, hooks); stops at the
  first unsure pick, refusal, failure, unchanged result or unsure check; one read at the end.
  With `finish_answer`, every step done and Jev sure the goal is met, the finish is queued and
  sent at the top of the next turn as a recorded call (an assistant message model "jev" with
  the finish call, then `Run.act` -> `Run.finish`): no driver reply, and a refusal goes to the
  driver as any refused finish.
- B: `jev_steps.before_driver(run)` at the top of each driver turn (the one hook in `Run._go`).
  The step in progress is tried once (per plan reply) when nothing has acted since the reply
  that set the plan; when the driver already acted, Jev is asked once per new result whether
  the step is done, and a sure yes moves the plan on, so the next step is Jev's. Jev's calls
  and its `update_plan` are recorded as assistant messages (model "jev", `jev` field) followed
  by their results, through `Run.act`. At most `jev.co_max` (10) Jev turns in a row.
- Profiles `bench-jev-exec` and `bench-jev-co`: `benchmark`'s settings, the switch, and a brief
  line on writing steps with quoted values. `stats.summarize` (the bench's split) leaves Jev's
  recorded calls out of `replies` and counts them as `jev_turns`.
- Probe (`scripts/probe_jev_ground.py`, text only): 8/8 steps grounded right in 0.23-0.54 s over
  18 controls; took_effect 3/4 (a click that opened a dialog scored 0.79, under 0.8).

### As built and measured: the comparison (10 Dec, evening, branch `speed`)

Parts 1-5 as designed. Part 6 changed after measuring: `app_open`'s 1.1 s gate time was the
Start menu read (`Get-StartApps`, a PowerShell process per call), not a Jev question; that list
is now kept on disk and refreshed in the background (`Desktop.start_apps(cached=True)`), with a
fresh read when a name is not in it. The gate prefetch and connection warming were not built:
the gate asked no Jev question in these tasks, and the first Jev call is only about 0.2 s slower
than later ones. Part 7 (`cuse/replay_runs.py`): kept by the goal's text in `runs/replays/`;
the window the first run read is kept by its title and found again through `app_list`; controls
by label from the action's own result line; actions that changed nothing are left out. Profiles
may now set any catalogued limit (`profiles/bench-no-replay.toml`).

Bench, 5 tasks x 5 runs each (screen-buttons, screen-map-text, app-calculator, app-editor-save,
app-settings-dialog), seconds of a run's wall time (`scripts/bench_compare.py`):

| Setting | Passed | Median | Mean | Driver replies (median per task) |
|---|---|---|---|---|
| Before (baseline) | 25/25 | 11.3 | 11.2 | 4-7 |
| Parts 1-6 (no replay) | 24/25 | 9.7 | 10.0 | 3-8 |
| Parts 1-7 (replay on; runs 2-5 replay run 1) | 25/25 | 4.4 | 5.4 | 1 (calculator, settings, buttons, map), 3 (editor) |
| A: Jev "exec" (no replay) | 20/25 | 10.9 | 11.9 | 2-7 |
| B: Jev "co" (no replay) | 25/25 | 11.4 | 15.1 | 5-15 |

Per task, median seconds (before -> parts 1-6 -> parts 1-7 -> A -> B): calculator 8.5 -> 9.0 ->
4.3 -> 13.6 -> 18.2; editor 15.1 -> 14.2 -> 7.2 -> 14.2 -> 29.2; settings 8.3 -> 6.8 -> 3.9 ->
9.6 -> 11.2; buttons 12.4 -> 11.5 -> 4.4 -> 10.9 -> 10.1; map 8.9 -> 6.3 -> 3.3 -> 7.7 -> 9.3.

Seen:
- The misses of parts 1-6 (1) and A (5, all screen-map-text) did the work right but through
  `app_click` on OCR'd controls; the task requires the screen tools. A grounds only to app tools.
- The first parts 1-7 bench had editor 0/5: run 1's driver typed `\r` line breaks, `app_fill`
  said "3 lines", Jev's finish check agreed, and replay then repeated it four times. `app_fill`
  now writes a bare `\r` as `\n`; rerun 5/5, median 7.2 s. A replay repeats a mistake its
  first run's check missed: the finish check is the only guard of what is kept.
- The driver still does not plan a list into a dialog (parts 1 and 3 change little); the dialog
  read after Save As is 2.8 s in one read, which the part 5 cap cannot cut.
- A: the driver wrote 24 `plan_words` lists in 25 runs; 9 ran to the end, 15 handed back (9 at
  a pick under 0.8, 5 at a took-effect check under 0.8, 1 with no window read), so the driver's
  replies were not saved and each step added Jev calls. B: Jev's 65 turns came on top of the driver's 186 replies (31 Jev turns in the calculator runs), so it was
  slower everywhere but screen-buttons.
- Kept as defaults: parts 1-7. A and B stay off (`[driver] jev = "off"`).

## 14. A click that opens a dialog (10 Dec, night; the owner)

Section 13 said the Save As dialog read took 2.8 s "in one read". Measured again
(`scripts/probe_file_dialog.py`, `scripts/probe_dialog_click.py`), that was wrong: a settled Save
As dialog reads in 0.33 s (144 elements in one cache request). The click that opened it took
3.0 s because after the click `_settle` kept reading the window *under* the dialog until two
reads agreed: three reads of 0.5-0.8 s (2.1 s), which the report then never shows, since a
dialog the action opened becomes the window worked in and is read whole.

The rule: once an action has opened a new window of its app (the same test `_report` uses,
`_new_windows`), the old window's settle ends. `_settle(..., before_windows=)` checks before each
read and after it; the state is then the last read taken, or None when none was (every caller
and `_report` treat None with the window still there as "read the new window"). All eight action
callers pass their `before_windows`.

Not doing: taking a new dialog's first read without a second one to agree (0.45 s more, but a
half-filled dialog would cost a driver reply); a file dialog walked by fixed ids.

Done when: the probe's click falls from about 3.0 s to about 1.5 s; `test_a_settle_ends_when_the_
action_opened_a_window`; the app dialog tasks bench at least as well as parts 1-6.

### As built and measured (10 Dec, night)

Probe, 3 rounds each: 3.00 / 3.01 / 2.89 s -> 1.56 / 1.41 / 1.47 s (one read of the main window,
then the dialog's two reads of 0.33 s).
Bench, replay off (`bench-no-replay`, 5 runs each, 20261210-221850 against parts 1-6's
20261210-210101): editor save 14.2 -> 11.2 s median (5/5), settings dialog 6.8 -> 5.8 s (5/5).

### Replay after its Opus review (10 Dec, night)

An Opus review of part 7 found replay could carry what the gate would have stopped, and keep a
mistake. Fixed in `cuse/replay_runs.py` and `Run.keep_replay` / `replay_first` / `end`:
- Text a replay types, fills, opens or presses (`text`, `value`, `url`, `query`, `keys`, `path`)
  must use only the goal's words (key names and the working folder aside). Text read from a page or
  a file would come back from the replay file as text of unknown origin, past the gate's
  `from_content` question; such a run is not kept.
- A page's numbered elements (`browser_*` with `id`, `ids` or `fields`) are not kept: a page
  changes between visits. A fill into a password field is not kept.
- The window is found again by its title and its app (`window_number(listing, title, app)`).
- The working folder is matched with either slash and any case; a step that still names another
  absolute path is not kept.
- A control's label is taken whole from the result's data (`data["label"]`, set by `_act`), not
  from its shortened quote; a label cut short ("…") with no data is not kept.
- After a replay, the run is never learned again. A run that does not end `done` with a "yes"
  check forgets the replay. So does a run where the driver had to act after the replay. Such a
  run's steps come back the next time from a run that does the whole task itself.
- `_settle` always takes one read before it stops for a new window, so a window that came and
  went leaves a state (the review's note on the first version).

The review found no gap in gate routing (every replayed step goes through `run.prepare`). It
found none in label resolution either: `control_facts` and the press share one cached pick.
Tests: `test_review_text_not_in_the_goal_page_ids_passwords_and_other_folders_are_never_kept`,
`test_a_replay_the_driver_had_to_fix_is_forgotten`,
`test_a_replay_whose_run_does_not_end_checked_is_forgotten`, `test_a_clean_replay_stays_kept`.
- Found by the first bench after the review (20261210-222448, 24/25, median 7.0 s): screen
  replays never chose their window (the first run chose it with `look`, which was not learned),
  and a check after a clean replay (a failed `bash_run`) counted as the driver "fixing" it, so
  replays were forgotten every other run. Now `look` is learned as `screen_find` on the window's
  title and app; a run that chose no window first (and opened none) is not kept; only a window,
  screen or page action that ran counts as a fix. A list also carries on into a dialog when the
  next step is an app step that names no control by number and no other window
  (`app_file_dialog`), not only a step by label (`steps.py` `_into_dialog`).
- The editor run that failed was the gate: the Save As path held the bench folder's stamp
  (`20261210-222448\...-r5`), which passes the Luhn check, so `app_fill` was refused as a card
  number. Fixed with the owner's yes (`gate.py` `STAMP`, tier 1, second Opus review: ship, no
  must-fix): a date-time stamp (YYYYMMDD, an optional space or dash, HHMMSS, valid fields, no digit
  beside it, not right after "digit, separator") is blanked before the card scan. No card number
  starts with 19 or 20; digits next to a stamp are still judged. Left: epoch milliseconds (13
  digits) still trip it one time in ten.

Bench after the fixes (20261210-223458, all five tasks, 5 runs each, replay on, starting with no
replays kept): 25/25, median 4.4 s, mean 6.0 s (parts 1-7 before the review: 4.4 s; baseline
11.3 s). Per task: calculator 3.9, editor save 8.6, settings 4.1, buttons 4.5, map 3.5.
Editor save alone after the last fix (20261210-224054): 5/5, runs 2-5 all replayed, median 8.2 s
(the driver still checks the file after the replay: about 3 more replies).

## 15. First-time runs, and the end of a replay (11 Dec; the owner)

Measured on the 10 Dec benches (replay off): editor save 12.8 s in the run, 7 driver replies (the
first only reads the window the goal names; three rewrite the plan, about 150 tokens each; one
re-reads the window and the file after the save already showed it); settings 6.1 s (a read, a
list, a separate finish); the map task's `look` with a question 2.75 s although its OCR text and
marks held the answer. After a clean replay, the driver still spends two replies (about 3 s)
re-checking before its finish.

The owner chose (11 Dec): the harness ends a clean replay itself; the other three are built as
switches and benched against each other, and the faster setting becomes the default.

1. **The harness finishes a replay that ran through** (`run.replay_finish`, 1). After the replay
   list ran every step, the harness sends `finish` (status done, a fixed answer saying the earlier
   run's steps were repeated, evidence the list's result with the window read after it) as a
   logged call of model "replay" through `Run.act`, so it is checked as any finish. A refusal
   (a goal that asks a question, a check that is not sure) gives the driver its turn with the
   reason, as any refused finish. No driver reply when the check agrees. The harness's refused
   finish uses none of the driver's own refusals or review rounds (`run.max_refusals`,
   `run.max_rounds`) and never ends the run (23 Dec).
2. **The opening read** (`steps.opening_read`: `off`, `named`, `front`). After the opening window
   list and before the driver's first reply, the harness reads one window with `app_read` (mode
   both): `named` the one listed window whose title (at least 4 characters; a title cut with "…"
   by its kept part) the goal contains, any case; `front` that one, or else the first listed.
   Logged as a call of model "harness" through `Run.act` (the gate sees it), so the replay learns
   the window from it. Not on a replayed run, a resumed run, a sub-agent, or with `plan_first`.
3. **Short plans** (`run.short_plans`, 0/1). On, the system prompt's rule 1 asks for a plan only
   when a task needs more than one `do_steps` list or about six steps.
4. **Text first** (`sight.text_first`, 0/1). On, a question to `screen_read` (and `look` with a
   window, which goes through it) is answered by the driver from the OCR text and marks, without
   the vision model, unless it asks how something looks (`screen.visual_question`: colour, shape,
   icon, picture, chart and the like; positions are not, the marks give them) or no text was read.

No rule names an app, a site or a bench task. Every call the harness makes goes through the gate.

### Done when
- Unit tests: `test_a_checked_run_is_replayed_with_no_reply`,
  `test_a_replay_finish_the_check_refuses_goes_to_the_driver`,
  `test_the_opening_read_is_a_logged_call_before_the_first_reply`,
  `test_opening_window_is_the_one_the_goal_names`, `tests/harness/test_speed_first_runs.py`.
- Bench, first-time runs (replay off), 5 tasks x 5 runs in five profiles: `bench-first-base`,
  `-named`, `-front`, `-plans`, `-text`; then the winners together; then replay on with
  `run.replay_finish`. A setting becomes the default only at the same pass rate and a lower median.

## 16. Four losses found in the section 15 benches (11 Dec, night)

Measured by each run's own seconds (the `end` event; the bench's `seconds` adds the task's setup
and check, 2-5 s), the section 15 benches (3 runs a task, replay off) gave run medians: base 8.3 s,
named 7.4, front 6.4, short plans 7.3, text first 7.0. Four losses cost more than any setting:

1. **`look` with a question pictured the whole screen**, whatever `window` it named. In 2 of 15
   calculator runs the bench's terminal covered the calculator, the vision model said it saw a
   terminal, and the driver spent 8-10 s on screenshots and reads. Now a question with `window`
   (0 included) is asked of that window's own picture, through `screen_find` then
   `screen_read` (as `mode="screenshot"`), so `sight.text_first` applies to it too. Window 0
   with no window in use still pictures the screen (`cuse/tools/system.py` `look`).
2. **A step that changed nothing stopped the driver's list**: a "Clear" on a display already at
   0 stopped 2 of 15 calculator lists (a reply and a second list, about 3 s). With
   `steps.unchanged_goes_on` (0/1) such a step lets the list go on when it gave no `expect` and
   is not the last step; the line says it changed nothing. A step with an `expect`, the last
   step, any step of a replay (a macro or a kept run) and any later failure still stop
   (`cuse/steps.py` `_goes_on`). Benched with the other section 15 switches; the faster setting
   becomes the default, as the owner chose for section 15.
3. **The driver checked a saved file with other tools** (2-3 replies, about 3 s, in most
   first-time editor runs, and after every replay before section 15). A file dialog that closes
   after a full path was typed into its file-name field (`app_fill`, `app_file_dialog`) now says
   what is at that path: there or not (waiting up to `app.saved_file_wait`, 1 s), its size,
   whether it was written in the last minute, and inside the working folder its first 12 lines;
   then "This is the check of the file: no need to read it again." Outside the working folder no
   content is shown (`cuse/tools/app.py` `_file_after_dialog`).
4. **The harness's own finish after a replay gave no value** where the goal asks one ("tell me
   what it shows"): 2 of 5 calculator replays failed the bench, and the finish check let them
   through. The answer now adds the TEXT part of the read at the end (OCR lines left out, 10
   lines, 600 characters) (`cuse/loop.py` `replay_answer`). Open: the finish check accepted an
   answer without the value the goal asked for.

### As built and measured (11 Dec, night)

Run seconds (the `end` event), 5 tasks x 5 runs, replay off unless said:

| Profile | Passed | Median | Mean | Editor | Calculator | Settings | Buttons | Map |
|---|---|---|---|---|---|---|---|---|
| `bench-first-base` (20261211-021539) | 25/25 | 7.2 | 7.9 | 10.8 | 6.8 | 5.4 | 8.6 | 5.5 |
| all on, front read (022151) | 21/25 | 6.6 | 7.0 | 10.4 | 7.7 | 4.9 | 6.6 | 4.2 |
| + saved-file report (022910) | 24/25 | 7.3 | 6.9 | 8.1 | 9.4 | 4.7 | 7.3 | 4.8 |
| `bench-first-all`, named read (023510) | 22/25 | 6.4 | 6.4 | 8.3 | 7.1 | 4.6 | 6.9 | 4.2 |
| `bench-replay-all`, replay on (024100) | 23/25 | 3.8 | 4.4 | 3.5 | 6.5 | 2.6 | 5.3 | 2.3 |
| + replay answer (024630) | 25/25 | 3.8 | 4.2 | 3.4 | 5.4 | 2.6 | 3.8 | 2.2 |

- The "front" read cost the calculator about 2 s (it read an unrelated window; the driver then
  worked there first); "named" does not.
- Every map "failure" with all on was the task done right and faster (4.2 s against 5.5 s): the
  named read listed the map's OCR words as controls, the driver pressed "Old Town" with
  `app_click`, the state check passed, and only the bench's check that `screen_click` was used
  failed. Whether that check should accept any click on the right place is the owner's call.
- Replay on, after the first run of each task every run made no driver reply: editor 3.4 s
  (8.2 s on 10 Dec), settings 2.6 s, map 2.2 s.
- Defaults left as they are: `run.replay_finish` 1 and `steps.opening_read` "named" (section 15),
  `run.short_plans`, `sight.text_first` and `steps.unchanged_goes_on` 0 until the owner decides
  (the pass rate is not the same while the map check counts tools).

### Done when
- `test_a_question_about_a_window_looks_at_that_window_not_the_screen`,
  `test_a_step_that_changed_nothing_lets_the_list_go_on_only_when_switched_on`,
  `test_a_file_dialog_that_closed_says_what_is_at_the_path_typed`,
  `test_the_replay_answer_says_what_the_window_shows_now`.
- Bench, first-time runs, 5 tasks x 5 runs, back to back: `bench-first-base` against
  `bench-first-all` (front read, short plans, text first, unchanged steps go on).

## 17. Everyday apps in the bench: Clock, File Explorer, Excel, Word (11 Dec, night; the owner)

The owner also chose (11 Dec): the map check accepts `app_click` on an OCR word as a click by
sight, and `run.short_plans`, `sight.text_first` and `steps.unchanged_goes_on` are on by default.

Four tasks in `bench/harness_tasks.toml` (set `app`): `app-clock-world` (Tokyo's time from the
World clock, checked against the PC's own time zone data within 5 minutes), `app-explorer-move`
(a folder made and a file moved in File Explorer), `app-excel-budget` (three rows and a SUM
formula, saved as .xlsx, read back from the file's XML), `app-word-notes` (a Heading 1 and a
line, saved as .docx, read back the same way). A shell or file call counts against a task only
when it ran and made or moved the output (a refused `ls`, a read-back is not doing it another
way). The bench (`scripts/bench_harness.py`): `close_new_windows` closes the windows a task opened
before its checks run (a process started during the task and still open 5 s later is stopped
by its id; one that was running before, as the desktop's explorer, never is); Excel and Word
tasks are skipped while the app is already running (`needs = "idle:..."`), so the person's own
documents are never touched; a `shell_check` gets the answer in `BENCH_ANSWER`.

The first runs failed all four, on losses any app can show. Fixed, no rule names an app:
1. **A point another app covers** (the bench's terminal over the Clock) refused every
   `screen_click`; the window is now brought forward and the point checked again, as a person
   would. A window in another process that this one owns (a popup host; until 24 Dec any window of the same program) is the app's own
   surface (`screen.py` `_covered`).
2. **A field that ignored a value set by its pattern** (an address bar back at "D:\") was taken
   as a field that cut the text; a result under half the text typed and its start is now tried
   at the real keyboard (`app.py` `_fill_field`). A key pressed right after `app_fill` goes to
   the field filled (an Enter after typing an address), not where the focus was (`_focus_filled`).
3. **A tile or row selected by its pattern that wants a click to open** (a start screen's blank
   document tile): the real click is the next rung, as for a posted click (`_act`). A button
   whose pattern press changed nothing is pressed with the real pointer when the driver clicks it
   again (it was so only after a posted click).
4. **A capital letter sent with `app_key` came out small** ("Rent" saved as "rent"); a single
   letter keeps its case (`_keys`). A word sent as keys is told to use `app_fill` or `screen_type`.
5. **`screenshot(target="window")` saved the window in front** (the terminal), not the window in
   use (`system.py` `screenshot`).

### Measured (11 Dec, night; 20261211-032342, first-time runs, 3 runs a task)

The five earlier tasks: 15/15 with the defaults on (editor 8.3 s, calculator 7.4, settings 4.6,
buttons 5.0, map 4.4). The four everyday apps: 0/12, every run out of its step budget (Clock 25,
Explorer 30, Excel and Word 35 steps; 45-110 s). The fixes above removed the first blockers; what
is left differs run to run and needs work of its own:
- Text into a document body or a sheet's cells: `app_key` takes key names only and `app_fill`
  replaces a whole field, so the driver mixes `screen_type`, the clipboard and cell-by-cell fills.
  A typing tool for the window in use (text at the keyboard focus, with Tab and Enter) is likely
  the largest single gain.
- Office's own Save panel (not the system dialog): its Save button goes stale after the file name
  is filled; the driver reaches the system dialog only through "More options" and "Browse".
- File Explorer: a new folder's name box, and drag or cut-and-paste of a file into a folder.
- Clock: the add-city box and its suggestion popup (another process of the same app).

## 18. Two Office losses from the 11 Dec afternoon bench

Bench 20261211-144428 (app-excel-sales, app-excel-budget, app-word-notes, 2 runs each): 4/6,
median 51 s. Both losses came from a tool answer that sent the driver the wrong way:
1. **A Name Box the driver could not click.** `app_click` on a text field was refused ("app_fill
   replaces what it holds"), so the driver typed "A1" with `app_type`; the keyboard was in the grid,
   "A1" landed in cell A1, the table one row low, and the repairs ran out of steps. Now
   `app_click` on a text field puts the keyboard in it by its pattern (`_click_field`) and marks it
   as `app_fill` does, so the next `app_type` or `app_key` goes there (Name Box, then Enter).
   Refused when the focus does not take, and in a window run as administrator.
2. **A saved .docx shown as zip bytes.** The closed file dialog's check of the saved file printed
   its first bytes ("PK..."), so the driver unzipped the file in a shell to see the heading's style,
   which an in-app task forbids. A Word, Excel or PowerPoint file is now shown as
   `office_text` reads it (paragraphs with their styles, cells with formulas; 40 lines, 2000
   characters); another binary file shows its size only.

### Done when

- Tests: `test_clicking_a_text_field_puts_the_keyboard_in_it_for_the_typing_after`,
  `test_a_saved_office_file_is_shown_as_its_paragraphs_and_styles_not_zip_bytes`.
- The same bench again: 6/6, median 43 s (20261211-150940). Done.
