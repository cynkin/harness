# Local models as the driver: status (16 Nov 2026)

Design: `docs/designs/local-models.md`.

## Built (the llm side)

- `Model.context_limit()` (the provider's `num_ctx`, else None) and `Chain.context_limit()` (the
  smallest among its models, else None); `Provider.context_limit()` is None. The loop compacts
  at `min(limits.context_tokens, 0.7 x that)` (wired by the loop's builder).
- Ollama requests send `options.temperature` (the provider's `temperature`, default 0.2) and
  `options.top_p` when set; the provider's `think` is sent when the caller passes
  `thinking=None`. Hosted providers get none of these.
- Tests: `tests/harness/test_llm_local.py` (7) and the updated round trip in `test_llm.py`.

## The host

`wdesktop` over Tailscale, Ollama 0.40.16. Models on it: `qwen3:14b` (Q4_K_M, 9.3 GB) and
`MAI-UI-8B` Q8_0 (the vision model, not a driver). `/api/ps` with `qwen3:14b` loaded at
`num_ctx` 32768: 11.9 GB, all of it in VRAM, so the CPU/GPU split is not a cause here.
Only one driver candidate is downloaded, so the two runs below are the same model with
thinking off and on.

## Measured: files set, `--driver ollama:qwen3:14b`, once each

Both runs: temperature 0.2, `num_ctx` 32768, no browser, app or agents tools.

| Run | Passed | Median steps | Median s/step | Bad-argument calls | Empty replies | Hit the time budget |
|---|---|---|---|---|---|---|
| A: `think = false`, context 22,900, results 3,000 (15 Nov 19:42, `runs/bench_harness/20261115-194215`) | 3/8 | 15 | 4.4 | 13 | 6 (ended 2 runs) | 0 |
| B: thinking at the model's default (on), cuse.toml as it is (16 Nov 00:34, `20261116-003416`) | 3/8 | 10.5 | 24.1 | 22 | 1 | 2 |
| C: native calls with W2 profiles, 16 Nov | not run: no Ollama host answered (`wdesktop`) | | | | | |
| D: constrained calls (W2), 16 Nov | not run: no Ollama host answered (`wdesktop`) | | | | | |
| `deepseek-flash` after W2, 16 Nov 05:51 | 8/8 | 7 | about 2.4 (17 s median run) | not counted | not counted | 0 |
| `deepseek-flash`, 14 Nov (`docs/status/harness.md`) | 16/16 (two passes) | 7 | about 2.6 (18 s median run) | not counted | not counted | 0 |

Passed in both local runs: `files-tidy`, `files-bugfix`, `files-impossible`. Failed in both:
`merge-csv`, `photo-dates`, `find-dupes`, `log-summary`, `dedupe-keep`. "Bad-argument calls"
counts results that refused a call for its arguments (missing `status` in `finish`, a plan
with no or several steps `in_progress`, bad JSON). Every prompt stayed under 10k tokens, so
the context window never ran out in these tasks. Hosted cost (checker and helper): $0.0005.

A local driver is worth offering above 80% on files and web (the design's bar): 38% is far
below it. The `helper` role stays the recommended use of `qwen3:14b`.

## Code or model: what the logs show

**Mostly the model.** In both runs the failures are wrong answers or wrong moves, not lost
goals or forgotten rules:

- **Wrong facts read correctly.** `log-summary` (A): it read all 24 lines of `app.log` and
  wrote E303 = 6 (it is 7), counting in its head instead of with a command. `find-dupes` (A):
  it read every file and grouped the reports, but missed `notes.md` = `notes-copy.md`, whose
  text it had in front of it. The checker (Jev, p 0.83 and 0.90) passed both as done.
- **Shell it does not know.** `merge-csv` (A and B): `Join-Object` (not a PowerShell cmdlet);
  `&&` in PowerShell; `pandas` without checking it is installed. In A it then sent the same
  broken `powershell -Command "..."` seven times in a row (the outer PowerShell expanded `$_`
  and `$customer` to nothing), between unchanged `update_plan` calls, and gave up.
- **Tools that do not exist.** No files tool renames or moves. `photo-dates` (B) "renamed"
  with `edit_file` on the .jpg's contents five times. In A the model's reply was 50 tokens
  with no text and no call, three times in a row, which ends the run as `gave_up`
  (`photo-dates`, `dedupe-keep`). Replayed against Ollama with the same history: two of three
  replies were empty again; asked without the `tools` field, the model writes
  `<tool_call>{"name": "rename_file", ...}`. So it calls a tool that is not in the list and
  Ollama drops the call silently, leaving an empty reply.
- **Plan schema slips.** Almost every run starts with a plan with no step `in_progress`; in B
  `bugfix` sent plans with 2 to 5 steps `in_progress` seven times.

Thinking on (B) does not help: same 3/8, five times slower per step (24 s against 4.4 s),
more bad arguments, two runs out of time. In the replay it did make a valid call where
thinking off did not, but at 1,600 to 3,000 tokens a step. The owner's own weather run of 14
Nov (thinking on) took 37 s a step and wrote a rain probability it had assumed.

**Code faults the logs also show** (none in files I own):

1. `loop.py`: a repeated identical call is a stall only when the tool reports a `signature`;
   shell and files tools report none, so seven identical failing `shell_run` calls got no
   stall reminder and no `strong` advice. Fix: count a repeat of the same call and arguments
   that failed, whatever the signature.
2. `loop.py`: an empty reply with completion tokens gets the reminder "Your reply called no
   tool", and three end the run. For a local driver that is a dropped call to an unknown
   tool. Fix: when `usage.completion > 0` and the reply is empty, remind that the call could
   not be read, that only the listed tools exist, and name the files tools.
3. The files toolset has no move or rename, so small models invent one (`rename_file`) or
   misuse `edit_file`. A `move_file(src, dst)` tool, or a line in the `edit_file` description
   that it edits contents and `shell_run` renames, would remove a whole class of failure.
4. The gate (B, `merge-csv`): eleven `shell_run` calls that join the two CSVs and write
   exactly `orders_with_customers.csv`, which the goal asks for, were asked as
   `unasked_change` ("does what the request did not ask for") and refused by the bench. That
   is a false positive that cost the run; DeepSeek runs write the same file through a script.
5. The finish check (Jev) passed two wrong answers on files tasks (`log-summary`,
   `find-dupes`, A). A local driver needs a checker that compares numbers.

Fixed in this round and no longer a factor: sampling (0.8 before), the context window (all
prompts stayed far below it), the 40-tool list (these runs had the core, files, shell and web tools only), GPU fit.

## 16 Nov 2026: model profiles and constrained calls (W2)

Built (`docs/designs/local-harness.md`, "As built"): `llm.profile` with `cuse/models.toml`
(one entry, `qwen3:*`) and `[profiles.*]` in cuse.toml; constrained calls for Ollama with the
two-call argument path; the repair message for small tiers; `think = "plan"`; one call per
reply; and the three code faults 1 and 2 above plus the switch to constrained calls after two
empty native replies. Tests: `tests/harness/test_profiles.py`, `test_constrained_calls.py`,
`test_local_faults.py` (27); whole harness suite 984 passed.

Live: `llm._ollama_host()` found no host (`wdesktop` did not answer), so runs C and D were not
made; the `qwen3:*` entry still says `calls = "native"` until they are. `deepseek-flash` on the
files set after the change: 8/8, median 7 steps, 17 s, $0.0249 (`runs/bench_harness`, 16 Nov
05:51), the same as 14 Nov: hosted behaviour unchanged.

## Models to pull, to measure next

`qwen3:14b` is the only driver on the host. For the 16 GB card, in this order:
`gpt-oss:20b` (at 16k), `qwen3-coder:30b` in a quantisation that fits, `devstral-small`
(`devstral:24b`). Names to be confirmed in Ollama's library on the day.

## Not done

- web and hard sets on a local driver (browser runs belong to another builder).
- The test with a fake Ollama that a run past 32k tokens keeps its system prompt (the loop's
  compaction side).
