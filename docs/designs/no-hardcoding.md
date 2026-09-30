# Design: no hard-coded judgement, and a cheaper step

**Status: written 30 Sept 2026, before the code; built the same day (see
"What was built").** Not yet run live or on the Jev bench: the session that
wrote it had no Jev, DeepSeek or Ollama key. See "What still needs a run".

**The owner's rules (30 Sept):** Jev decides every move. qwen3:4b is the light
text model, DeepSeek the heavy one when qwen fails. No hard-coded procedure or
word list decides behaviour: when something needs judging (what a goal is, how
a thing is done, which gesture a step needs), a model judges it, as the
reference repos do. Safety gates (consent, passwords, risky actions) stay
deterministic.

## 1. What is hard-coded today

Each item: where it is, what it decides, and whether it is a **safety gate**
(kept deterministic: it keeps the agent from doing something the person did
not agree to) or **judgement** (what the goal means or how a thing is done: a
model's to decide).

### The engine (`agent/engine.py`)

| Item | What it decides | Kind | Now |
|---|---|---|---|
| `ASKS_DOUBLE`, `ASKS_HOVER`, `ASKS_DRAG`, `ASKS_RIGHT`, `ASKS_TRIPLE`, `ASKS_CTRL`, `ASKS_SHIFT` | whether each gesture is offered to Jev at all, from the goal's (and the advisor's) words; "each of" / "several" offered Ctrl+click | judgement | **replaced**: every gesture offered where the surface can make it; Jev chooses |
| `View`: `point` controls (boxes drawn to be pointed at) dropped unless a gesture word is in the goal | what Jev may see | judgement | **replaced**: offered whenever the surface can gesture |
| `View`: double-click offered in an app's lists and trees, not on the web | a procedure | judgement | **replaced** (offered everywhere) |
| `KEYBOARD_ONLY` | "without clicking" / "with the keyboard": no click of any kind offered, Tab and Enter instead | judgement | **replaced**: Jev's goal question `keyboard_only` |
| `SAVING` (`View.saving`, `goal_file_name`) | SAVE_FILE offered in an app; WRITE_FILE offered for a text file the goal names | judgement | **replaced**: goal question `saves_file` (the file name itself is still found by `FILE_NAME`, an extraction, not a judgement) |
| `TYPING` | TYPE_ON_PAGE (typing test) offered | judgement | **replaced**: goal question `types_shown_text` |
| `COPYING` in `View` | COPY offered, and the copy blocks shown, only when the goal says copy/paste | judgement | **replaced**: COPY offered whenever the page has blocks; the block list asked only when COPY is chosen |
| `COPYING` in `write_file` | a written file holds what was copied | judgement | **replaced**: goal question `moves_text` |
| `advisor.ASKS` at DONE | a goal that asks to be told something is done when the answer is on the page | judgement | **replaced**: goal question `asks_to_know` |
| `DISMISS_ORDER` | which of a pop-up's declining buttons the engine clicks ("No thanks" before "Close" before "Cancel") | judgement | **replaced**: Jev's `dismiss_<n>` choice among them |
| `DISMISS` | only a declining button ("No thanks", "Close", "Reject all", "×") is ever clicked by the engine on its own in a layer the goal does not ask about | **safety** | kept: code never accepts anything on its own |
| `SHOW_LESS` | "Show fewer" is never offered unless the goal says so (booking.com) | judgement, site-specific | **removed**: the generic rule (a click is not offered again on a page it already led away from, `stale`) and reflection cover going round |
| `RULES` | 16 rules sent with every question | prompt | kept, but sent once (below) |
| `RUNS_SOMETHING` | a double-click on an .exe/.bat/... only when the goal names it | **safety** | kept |
| `SIGNING_IN`, `passwords.allowed` | a password is typed only when the goal says to sign in | **safety** (owner's rule, 26 Sept) | kept |
| `FILE_PATH`, `goal_files` | only files the goal names by path are uploaded | **safety** (browser-use's `available_file_paths`) | kept |
| `goal_parts`/`PARTS` | the goal split at commas and "then" into the checklist Jev ticks | judgement | open (docs/open-issues.md): the planner already splits goals with a model; the checklist should take its steps |
| `ANY_VALUE`, `EXAMPLES` | "a valid email" with none given: `cuse.test@example.com` | judgement | open: a value the model writes, checked by `loop.value_source` |
| `fits` | an email field needs an @, a phone digits | validation of a value | kept (checks, does not decide) |
| `NAME`, `MONTH`, `QUOTED` in `value_candidates` | which strings of the goal are offered as a field's values | extraction | kept: Jev chooses among them |

### The loop's gates (`agent/loop.py`)

| Item | What it decides | Kind |
|---|---|---|
| `BLOCKED` (bot checks), `CONSENT`, `_VAGUE`, `_GENERAL_CONSENT`, `SIGN_IN` after leaving a site, `RISKY_TICK`, `GOAL_CAN_ALLOW`, `LEAVES_WINDOW`, `SITE_IN_GOAL`/`leaves_site`, `PRIVATE_FIELD`, `MENTIONS_AGENTS`/`ADDRESSED` (injection) | consent, a person's yes, leaving the site, private fields, text addressed to agents | **safety**: all kept |
| `PLAIN_FACTS`, `WRITTEN_FOR_A_SITE` (`might_differ`) | whether to ask a model if a profile value might differ for this site | judgement, but only skips a model call; the privacy side is kept | open |

### The planner (`agent/planner.py`)

| Item | What it decides | Kind | Now |
|---|---|---|---|
| The prompt's rules and four examples (bing.com for search, gmail, outlook, chatgpt) | how a plan is shaped | prompt text | kept: examples teach the format; the bing default is a stated preference |
| `sort_goal` fallback `advisor.ASKS` | with no text model, whether a goal asks something | judgement | **replaced**: with no model the goal is not sorted (no plan can be written without one anyway); the sorter also says `rows` now |
| `problems()` checks: `FILE_JOB`, `ON_THE_WEB`, `LOOKS_UP`, `BY_HAND`, `ALREADY_OPEN`, `SEARCHES`, `CHANGES`, `TYPES`, `WANTS_ANSWERS`, `POINTED`, `COPIED`, `COPIES`/`SAVES` (were `engine.COPYING`/`SAVING`), `advisor.ASKS` for a goal never sorted | whether a plan qwen wrote is sent back for another try | judgement (a checker of a model's work, not a decider of moves) | open (issue 46): moving them to the model needs `bench_planner.py`, which needs qwen and DeepSeek; the engine no longer uses any of them |
| `OPEN_STEP`, `SWITCH_STEP`, `SEARCH_STEP`, `CALCULATE`, `SEARCH_URL` (bing, google, github, youtube, wikipedia, chatgpt) | the model's own step text carried out in code, without Jev: open the app, go straight to a search URL, type a sum | a procedure (fast path) | open: kept for speed (60 decisions to search Bing live); they parse the model's words, they do not judge the goal |

### Others

| Item | What it decides | Kind | Now |
|---|---|---|---|
| `advisor.answer`: `ASKS` | whether an answer is read at the end | judgement | **replaced**: the caller says (`asks=`), from the goal question or the goal sorter; the prompt itself answers null for a goal that asks nothing |
| `advisor.extract`: `TABULAR` | whether rows are extracted | judgement | **replaced**: `rows=` from the caller: goal question `wants_rows`, or the goal sorter |
| `reader.reads_only`: `ASKS`, `DOES`, `THEIRS`, `FILE` | whether a goal is one page read without a browser | judgement | open (issue 46); its answer no longer re-judges the goal (`asks=True`) |
| `advisor.MOVE` | a reply is a move only if it starts with a verb | validation of a model's reply | kept |
| `keys.named`, `COMBO`, `PRESS` | the keys a goal names | extraction | kept |
| `keys.AFTER_FILL`, `keys.IN_APP` | which extra keys are offered | judgement (fixed lists) | open: offer them always once PRESS_KEY's head is cheap |
| `surface.NEVER_OPENED`, `BROWSER_PROCESSES` | programs never opened from a goal's path; which processes are browsers | **safety** / facts | kept |
| `observe.js`: `STILL_WRITING`, `cc-`/`one-time-code` | a reply still being written; card and one-time-code fields | facts / **safety** | kept |

## 2. How the reference repos do it

**Offering actions.** None of them gates an action by the goal's words.

- *typesafe-computer-use* (`decide.py`): one `kind` Choice over a fixed list
  (`click_item`, `type_text`, `press_enter`, `press_escape`, `go_back`,
  `scroll_*`, `wait`, `done`, `none`, `use_browser`), always the same, and
  **one** `item` Choice shared by every kind that needs a target. Each item is a
  one-line criterion: `button 'Buy' (top right; in the row of 'Coldplay')`.
  Options the loop cannot execute are never offered; everything it can is.
- *jev-ultrafast* (`model.py`): the operations are whatever the page's
  candidates allow (CLICK, TYPE_TEXT, SELECT, and a few page controls) plus
  DONE/BLOCKED; one target head per operation, each with only the compatible
  elements, as compact rows (`"element": "[12] Search"`, current value, role).
  Never more than four heads.
- *browser-use*: the LLM is given the whole tool list (click, input, scroll,
  send_keys, select, upload, extract, ...) every step, with the indexed tree; it
  writes the action. No gating by goal words.
- *Agent-S / UI-TARS*: the model writes the action as code or text from the
  full action space (`agent.click(..., button="right")`, `drag_and_drop`,
  `hotkey`, ...). The action space is fixed and complete.
- *cua*: the agent loop per model family passes the full computer tool
  (click with any button, double-click, drag, keypress, scroll, type).

**Keeping per-step cost down.**

- *jev-ultrafast*: the state is `page.text`, compact `elements` and the last
  10 actions; about 3,500 input tokens a request on Google Flights (90,558
  over 26 requests, `docs/performance.md`). Rules go once per head as a short
  paragraph; the target heads get a four-line TARGET rule.
- *typesafe-computer-use*: a flat item list with one line per item, the
  previous 8 actions, and the actions already tried on this screen. About
  4,800 input tokens a request (README). Three or four questions a request.
- *browser-use*: an indexed tree, new elements since the last step starred,
  occluded nodes dropped by paint order, text trimmed; the system prompt and
  tool list are stable so the provider's prompt cache holds them.
- *UI-TARS / Agent-S*: one screenshot and a trimmed history; Agent-S keeps
  only the last few turns' images.

**What cuse sends.** Measured with `scripts/measure_requests.py` (new: each
bench browser task's first Jev request, built on its fixture page, no model
asked; plus a made-up results page the size of a live one: 200 controls, the
4,000-character text cap):

| | fixtures, median | fixtures, max | the live-sized page |
|---|---|---|---|
| state (characters) | 837 | 1,774 | 29,011 |
| questions (characters) | 9,523 | 14,328 | 36,775 |
| questions per request | 8 | 15 | 9 |
| tokens (characters / 4) | 2,606 | 3,897 | 16,446 |

The questions are ten times the state. Two reasons:

1. `RULES` (2,162 characters) went into the operation question **and** into
   `click_target`, `type_text_target` and every gesture head: three to nine
   copies a request.
2. Every target head repeated the whole row of each control the state already
   holds (`index`, `where: "in view"`, `in_row_of`, ...): on the live-sized
   page `click_target` alone was 28,144 characters, the state's 24,587 of
   controls sent again with the rules. A gesture the goal named added another
   full copy per gesture.

Live runs showed about 40k input tokens a Jev call on real pages, which is this
shape at a larger size (more text, `in_row_of` on every repeated button).

## 3. The design

**Offer everything the surface can do; let Jev choose.** Every gesture
(double, right, triple, Ctrl, Shift click, hover, drag) is in the operation
question wherever the page or window can make it (`can_gesture`), as
typesafe's and cua's action spaces always are. The operation list grows by
seven short lines.

**Ask a rare operation's target only when it is chosen.** A gesture's target
head, and COPY's block list, are not sent with every request. When Jev chooses
one of those operations, a second, small request asks only its head (the
same state). The common path (CLICK, TYPE_TEXT, SELECT, keys) is one request
as before; a gesture costs one more round trip, only on the step that makes it.
This is jev-ultrafast's per-operation head, without paying for heads nobody
reads.

**What the goal is, judged once, by Jev.** A few things really are properties
of the goal, not of the page: work without the mouse; save a file; type the
text a page shows; be told something; a list of rows; carry copied text into a
file. These go to Jev as yes/no questions (Noul), in one small request whose
state is only the goal, once per goal (cached for the process; a plan's steps
repeat goals). About 150 input tokens. This is `planner.sort_goal`'s pattern,
with Jev instead of qwen because Jev is always there when a move is made,
answers in ~200 ms and never writes free text. Code combines the answers:
keys only turns clicks off, as `KEYBOARD_ONLY` did.

Outside a run (the reader, a caller of `advisor.answer`/`extract` with no
judgement to hand), the planner's goal sorter says it (qwen, once per goal);
it now also says `rows`.

**Which button closes a pop-up, by Jev.** The engine still clicks only a
declining button on its own (`DISMISS`, the safety gate); which of several is
Jev's `dismiss_<n>` choice, asked in the same request only when a layer offers
more than one.

**Send less each step.**

- `RULES` once, in the operation question. The target heads get
  `TARGET_RULES`, the six rules about choosing a control (already filled, already
  ticked, below the fold, not offered, refused before, the focus), as
  jev-ultrafast's TARGET does.
- Target rows compact: the key is the index, so a row is the control's name
  and kind, plus only what tells it apart or says its state (value, ticked,
  where when not in view, in the row of, part of, new). The full row stays in
  the state, once.
- State rows drop `where: "in view"` (the default).
- Goal questions cached per goal; the answer read at the end asked only for a
  goal that asks something.

Not done here (docs/open-issues.md): a diff of the page since the last step
(browser-use's starred new elements are already `new: true`); cutting the
page text below its 4,000-character cap; the checklist from the planner's
steps instead of `goal_parts`.

## What was built

- `engine.goal_traits` and `GOAL_QUESTIONS`: six Noul questions to Jev, state
  `{"goal": ...}`, once per goal (`keyboard_only`, `saves_file`,
  `types_shown_text`, `asks_to_know`, `wants_rows`, `moves_text`).
- `View`: every gesture offered where `can_gesture`; `point` controls
  whenever `can_gesture`; COPY whenever there are blocks; `decliners` and the
  `dismiss_<n>` question; `later(op)` for the targets asked afterwards;
  `gesture_rows`; `_target_row`.
- `Run.next_move`: the goal's traits before the view; the second request
  when the chosen operation needs one, its state without the control list;
  `view.answers` for `dismiss`.
- `TARGET_RULES`; `RULES` in the operation question only; `where` left out
  of a row when it is "in view".
- `advisor.answer(asks=)`, `advisor.extract(rows=)`; `planner.sort_goal`
  says `rows` and judges nothing with no model.
- Removed: `ASKS_*`, `KEYBOARD_ONLY`, `SAVING`, `TYPING`, `COPYING`,
  `SHOW_LESS`, `DISMISS_ORDER` from the engine, `TABULAR` from the advisor.
- `scripts/measure_requests.py`: the measurement below, no model needed.

## The numbers, before and after

`python scripts/measure_requests.py`, 30 browser tasks of the bench (their
first request) and the made-up live-sized page, with two goals. Tokens are
characters / 4, and include the once-per-goal request where a task's goal
was not asked before (the bench's tasks share some goals).

| | before | after |
|---|---|---|
| fixtures: questions, median characters | 9,523 | 6,900 |
| fixtures: state, median characters | 837 | 805 |
| fixtures: tokens a request, median (mean) | 2,606 (2,681) | 2,252 (2,381) |
| fixtures: tokens, all 30 first requests | 80,424 | 71,433 |
| live-sized page, plain goal: tokens a request | 16,446 | 14,422 |
| live-sized page, a goal naming a hover and a right-click: tokens a request | 30,491 | 14,433 |
| the same, on the step that makes the gesture | 30,491 (one request) | 13,935 + 6,390 (two) |
| the goal's own questions, once per goal | none | about 500 |

The gesture goal is where live runs spent most: every gesture the goal named
sent the whole control list again with all 16 rules. A step that makes no
gesture now pays for none.

What these numbers are not: Jev's own token count. The ledger
(`runs/ledger.jsonl`, `scripts/ledger.py`) has it for live runs, and the
state is assumed to be counted once a request (jev-ultrafast's 3,500 a
request on Google Flights says so; if Jev counted it once a question, the
saving here would be larger, since the questions fell and the state did
not grow). A live run before and after is the check (issue 48).
