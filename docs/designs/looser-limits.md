# Looser limits (DSH comparison, Phase A)

From 24 Nov 2026 cuse favours better results over minimal tokens. It relies on the prefix cache and late
compaction for cost (`internal notes`). Phase A removes the restraints that cut runs short or make the
model re-read things, and keeps one real cost guard. Nothing in here touches `gate.py`, `approve.py`,
`hooks.py`, `mcp.py` or `sandbox/`.

Phases B (tools loaded mid-run without a cache break, fork sub-agents, measuring reasoning) and
C (programmatic tool calls behind the gate) have their own designs later.

## 1. Budgets: one cost guard, no step or time cap by default

Today a run stops at 60 steps, 900 s or 2M tokens. The token count adds cache hits at full weight, so a run
that is 95% cache hits "uses" 2M tokens while costing little. That is what stopped the owner's DSH run.

New behaviour:
- A limit of `0` means **off**. That applies to `steps`, `seconds` and `tokens`. `budget()` skips a budget
  whose cap is 0, both for stopping and for the 80% warning.
- New defaults: `steps = 0`, `seconds = 0`.
- The `tokens` budget counts **new tokens**: the prompt minus its cache hits, plus completion.
  - Its default stays 2,000,000.
  - Settings labels it "New tokens (cache hits not counted)".
- `limit_by` default becomes `"cost"`, with a default `cost = 2.00` USD per run (the app's top-level run,
  children included as today).
- **At least one guard is always on.** If the run is priced at zero (unpriced or local models), or
  `limit_by = "cost"` has no cap, the `tokens` budget applies even when `limit_by` says cost. With every
  cap at 0, `tokens` falls back to its default.
- Unchanged:
  - Out of budget still ends with the no-tools summary call (`out_of_budget`).
  - The person's approval waits still do not count toward seconds.
  - Stalls and the drift check remain the guard against a run that loops.
- Children: a budget that is off is not shared out (`Run.left` gives None for it), and a child's
  limits narrow the parent's with 0 meaning off (`agents._narrow`); a child still has at most
  `CHILD_STEPS` steps.
- `step_tokens` (the cap on one reply) goes from 4000 to 16000. With thinking on, 4000 can cut a reply
  that is mostly reasoning.

## 2. Results: a larger cap, and old results trimmed, not stubbed

Today:
- Each result over 6000 characters keeps a head and a tail of about 1.7k tokens; the full text goes to a
  file.
- Stage 0 then stubs old results to one line at half the context limit, even though that breaks the cache.
- Stage 1 stubs every result over 400 characters outside the newest 12 messages.

New behaviour:
- **Cap per result**: `result_chars` default 40000 (about 11k tokens, close to DSH's 12.5k).
  - The cut is the same shape: 2/3 head, 1/4 tail, and the `CUT` notice with the file path.
  - A provider's or profile's own `result_chars` still wins, so local models keep 2500.
  - Reading back a file the harness saved under the session's `out/` folder is never cut again: `record`
    leaves a `read_file` result alone when its path is inside `session.out`. The read tool's own paging
    still bounds it.
- **Stage 0 is removed.** `context.early`, `Run.early_at` and `CACHE_HITTING` go. The prefix is rewritten
  only when the context is actually over its limit.
- **Stage 1 trims, it does not stub, long results.** For a result outside the newest `KEEP` messages:
  - Up to `TRIM_OVER = 8192` characters: left alone.
  - Longer: becomes its first `TRIM_HEAD = 4096` characters, the `TRIMMED` notice naming the file with the
    full text, then the last `TRIM_TAIL = 1024` characters.
  - Old observations (every view but the latest per surface) still become one-line stubs as today. A stale
    screen or page view has no value once a newer one exists.
- The person's "Drop from context" (`context.drop`) still makes a one-line stub.

## 3. Compaction trigger per model

- `context_tokens` default 256,000 (was 128,000).
- A model may state its window:
  - `num_ctx` (local) or a new provider or model setting `window` (tokens, hosted).
  - With a window known, the limit is `min(context_tokens, 0.8 * window)`. Today the factor is 0.7; 0.8
    is DSH's.
  - With no window known, `context_tokens` alone applies.
- Why not DSH's 800k by default: every step re-sends the whole context. At cache-hit price that is still
  linear in size, accuracy falls on very long contexts, and latency grows. The person can raise
  `context_tokens`.
- Compaction itself is unchanged from `6531a28`: stage 1, then the summary on the driver's cached prefix.

## 4. Old defaults already written to settings files

The app writes every limit into `cuse.toml`, so new defaults would never reach an existing install. As with
the 60000 mapping of 23 Nov, `config.load` maps a value that equals an **old app default** to the new
default:

| key | old value | new value |
|---|---|---|
| steps | 60 | 0 |
| seconds | 900 | 0 |
| result_chars | 6000 | 40000 |
| step_tokens | 4000 | 16000 |
| context_tokens | 60000 or 128000 | 256000 |

- A different number is the person's own choice and stays.
- `store.DEFAULT_TOML` writes the new defaults.
- **Profiles are exempt.** A profile's or provider's own `result_chars` is never mapped, so local models
  keep 2500.
- A project file may still only narrow. That means `0` (off) in a home file cannot be "narrowed" by a
  project file into another 0; a project's positive number does narrow it.

## 5. Waiting on the model, and a context that is too long

- **Silence timeout.** `Model.timeout` (seconds of silence between streamed chunks) default 300
  (was 120), as DSH's idle watchdog. A long thinking pause is not cut and re-sent at full price.
- **Context too long.** A 400 whose text says the context is too long is caught in `Run.ask`. Matching
  is on the provider's error text, case-insensitive: `context length`, `context_length`,
  `maximum context`, `too many tokens`, `prompt is too long`. Then:
  - Compact once with `limit` set to half the current limit, ignoring the no-progress guard.
  - Ask again once.
  - A second overflow ends the run with the error, as today.
  - The event `overflow` is logged with the size.

## 6. Plan and reminders

- **Plan first becomes optional.** `[limits] plan_first = 1` turns it on; default off (0):
  - The `PLAN_FIRST` refusal in `prepare` happens only when it is true.
  - `SYSTEM` rule 1 becomes: "For a task of several steps, make a plan with update_plan early and keep it
    current; a one-step task needs none."
  - The plan's uses tolerate no plan: drift check, stall reminder and review. Today they already guard
    `ctx.state.get("plan")`; the job checks every use.
- **The plan reminder only when it can have been lost.** The every-8-steps `PLAN_NOW` is dropped. The model
  sent the plan itself and it is still in context. `PLAN_NOW` is now sent:
  - with a stall (as today);
  - on the first step after a compaction of stage 1 or 2, when a plan exists, since the plan may have been
    folded into the summary.
- `finish` and its review stay. That check is where cuse beats DSH on results.

## Not in Phase A

- One shared timeout rule for all tools.
- "Continue with more budget" from the out-of-budget card.
- Programmatic tool calls.
- Forks.
- Reasoning stripping.
- The cache break when a tool set opens mid-run.

## Done when

- Tests:
  - `budget()` with 0 caps; the new-token count; the always-one-guard fallback.
  - The config mapping table, including profiles not mapped.
  - The trim and stub rules in `context.stubs`; no stage 0.
  - The `out/` read not cut.
  - The overflow retry: one compaction and one re-ask, then the error.
  - Plan-first off and on.
  - `PLAN_NOW` after compaction and not every 8 steps.
- The whole suite (`python scripts/test_shards.py`) passes.
- Bench (Flash): `--set files`, `web`, `mixed` show no lower pass rate than the 23 Nov runs. Report steps,
  cost and cache hit next to those runs.
- A long live run past 256k compacts once and finishes.
- `internal notes` and the handoff are updated; Settings labels show "No limit" for 0.

## Jobs (no two touch the same file)

1. **Config and defaults** (Sonnet, medium):
   - Files: `cuse/config.py`, `cuse/app/store.py`, `cuse/llm.py`, `tests/harness/test_config*.py`.
   - Covers the defaults (sections 1 and 3), the mapping table (section 4), `limit_by` and `cost`
     defaults, the `window` provider setting in `Model.context_limit`, and `timeout` 300.
2. **Context** (Sonnet, medium):
   - Files: `cuse/context.py`, `cuse/prompts.py` (`TRIMMED` and rule 1 only), `tests/harness/test_context.py`.
   - Covers: remove `early`, the trim in `stubs`, and the `SYSTEM` rule 1 text.
3. **Loop** (Opus):
   - Files: `cuse/loop.py`, `tests/harness/test_loop*.py`, `tests/harness/test_cost_limit.py`.
   - Covers:
     - `budget()` (0 = off, new tokens, the guard fallback);
     - `compact()` without stage 0;
     - the overflow path in `ask()`;
     - `plan_first` in `prepare`;
     - `PLAN_NOW` after compaction;
     - the `out/` read exemption in `record`.
   - Runs after jobs 1 and 2, since it uses their names.
4. **Settings labels** (Sonnet, low): the UI's limit fields show 0 as "No limit" and rename tokens.
   - Files: the Settings component under `cuse/app/ui/` only; check with the UI session first.

Jobs 1, 2 and 4 run in parallel. Job 3 follows. Then the full tests, the bench and the live run.
