# Design: working notes, and a history that does not forget the steps

**Status: for later.** No Fable review; acceptance is offline plus one new
bench task. Model: Opus, high effort for the engine and prompt parts; Sonnet
for the fixture and the token-count script.

**Teaches:** memory within a task; a context budget as a measured constraint;
a deterministic compressor before reaching for a model to summarise.

## Why

The planner reads the last 8 history lines and nothing older. A fact read on
page 1 (a reference code, a customer's order number) is gone by page 3. The
wizard task is 8 actions; a 25-action task loses its own progress notes. Two
mechanisms, both cheap, both measured against the context budget: the planner
has about 2,100 spare tokens at `PLANNER_CTX = 4096` (the longest recorded
prompt is 1,677 tokens with 300 reserved for the reply; `docs/fable-plan.md`).

## Design

### 1. Notes the planner keeps

A verb `note: <text>`: "write down a fact you will need later, in a few
words". `graph.note` appends to state `notes: list[str]` (plain list, replaced
whole), each note cut at 120 characters, at most 8 kept (oldest dropped).
`loop.plan_prompt` shows them under

```
YOUR NOTES (facts you wrote down earlier in this task):
- <note>
```

between the goal and the current screen, only when there are any. A note is
not progress: it does not reset `stuck`, and it counts toward the look
throttle (`route`: `note` joins `look` in the "taken" count, so at most two of
either in a row before a real action is required). A note is remembered in
`recent`, so the same note twice is a repeat and refused.

Notes go through `_unaddressed` like a look answer: the planner copies page
text into them.

### 2. A history that keeps the steps — **built, 17 September**, differently

Measured on the hardest recorded wizard decision, a summary line ("steps done
there: 1, 2") is not read as done by the 8B planner (5/5 "look for the Name
field"), while the STEP DONE lines themselves, put back verbatim at the top of
the window with stale advice dropped, give 5/5 "Yes, save order".
`loop.recent_history` now does exactly that (its docstring has the table), so
this section is done and the EARLIER line below is **not** to be built. Notes
(section 1) and the budget script (section 3) stand.

### 2 (as designed, superseded). A history that keeps the steps

`loop.plan_prompt` today: `history[-8:]`. After: `loop.compress_history(history, keep=8)`
returns the last 8 lines unchanged, preceded by one line

`EARLIER: <n> actions before this. Steps done: 1, 2, 3. Still open: none / a covered field, a refused action`

built by rule from the dropped lines: which `STEP k DONE` and `STEP k NOT DONE`
lines they held, and whether the most recent dropped refusal/covered note is
newer than the last dropped tick. No model call. Present only when lines were
dropped. Reflection keeps its own `history[-10:]`.

### 3. The budget, measured

`scripts/prompt_sizes.py`: for every `decision` in `runs/trajectories/*.jsonl`
(or `--latest N`), count the prompt's tokens with a `generate` call of
`num_predict=1` and read `prompt_eval_count`; print smallest, median, 90th
percentile, largest, and the largest's run and step. The budget rule, in
`agent/config.py` next to `PLANNER_CTX`: **a planner prompt must stay under
`PLANNER_CTX - 400`** (300 for the reply, 100 margin). Notes at 8 × 120
characters are about 250 tokens; the EARLIER line under 40.

## The bench task

`tests/fixtures/reference/index.html`: page 1 shows "Your reference: RX-7731"
and a Name field with Next; page 2 a Delivery choice with Next; page 3 asks
for the reference in a field, with Save. Nothing on page 3 shows the
reference. Goal: "fill the name as 'Ana', choose Express delivery, and on the
last page enter the reference shown on the first page, then save". Task
`reference`, `expect="Saved: name=Ana, delivery=express, ref=RX-7731"`, 25
steps. Without notes it can pass only by luck (a `look` on page 1 stays in the
last 8 lines if the run is short); the trajectory must show a `note:` before
the first Next.

## Tests (offline)

`tests/test_graph.py` / `tests/test_parsing.py`:

1. `test_a_note_is_kept_and_shown` — the prompt the planner sees (via the
   trace's recorded prompt) contains `YOUR NOTES` and the note text on the
   next step.
2. `test_notes_are_capped_at_eight_and_120_characters`.
3. `test_a_note_is_not_progress` — `stuck` unchanged, two notes then a third
   is throttled like looks.
4. `test_a_note_addressed_to_agents_is_cut`.
5. `test_compress_history_keeps_the_last_eight_and_summarises_the_rest` —
   the exact EARLIER line for a 14-line history with steps 1–2 done and one
   covered note among the dropped lines.
6. `test_compress_history_is_silent_when_nothing_was_dropped`.
7. `test_the_earlier_line_is_short` — under 200 characters for a 40-line
   history with 10 steps.
8. `test_prompt_sizes_script_reads_a_trajectory` (`tests/test_replay.py`
   style, `ollama.generate` stubbed to return `prompt_eval_count`).

## Acceptance (self-checked)

- Tests 1–8 green; whole suite green.
- `check_models.py --only replies --only recovery --only reflection --only injection`
  unchanged (record before and after).
- `scripts/prompt_sizes.py` over the last 30 bench runs: largest prompt under
  `PLANNER_CTX - 400` tokens. If not, notes shrink to 6 × 100 before anything
  else moves.
- `reference` passes 3/3 with a `note:` in each trajectory before the first
  Next; the 24 existing tasks unchanged in one full run.
- The commit message carries the prompt-size table before and after.

## Not in scope

- Replanning (re-decomposing mid-run). It is phase D's second half and gets
  its own design once notes exist: a replan needs somewhere to keep what was
  learned.
- A model-written summary. The rule-based line is enough for the evidence so
  far; measure a run that needs more before adding a call.
- Raising `PLANNER_CTX` to 8192. That costs the vision model its 8192
  (`config.py`), a measured trade not to make for notes.
