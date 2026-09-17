# Design: a hosted model for the text roles, measured before it is used

**Status: for later.** No Fable review; acceptance is offline first and one
small live comparison. Model: Opus, high effort. **Load the `claude-api`
skill before writing the client**: the API shapes it documents (structured
outputs through `output_config.format`, adaptive thinking, effort) are newer
than any prior, and the design does not repeat them so they cannot drift.

**Teaches:** which role a stronger model actually changes, and how to know;
the privacy line (text roles only, never the screenshot); cost per run as a
number in the timing report.

## Why

`docs/path.md`, "Local versus hosted models". Two roles are rare, text-only
and high-leverage: decomposing the goal (one call, a bad plan wastes the run)
and reflecting when stuck (0–2 calls; the local model's advice is the weak
point: open issue 9, the wizard reflection before `effects.md`). The action
planner stays local: 15 calls a run, and the engine's checks make its
mistakes safe.

## Design

### The client

`agent/hosted.py`: `generate(prompt, schema=None, num_predict=400, temperature=0.2, label=None)`,
the same shape as `ollama.generate` minus `image` and `model`. Official
`anthropic` SDK, key from `ANTHROPIC_API_KEY` in `.env` (`config.py` already
loads it). `config.HOSTED_MODEL = "claude-opus-5"` (the measured default:
one decomposition is under 2K input tokens and 150 output, about a cent);
`claude-sonnet-5` and `claude-haiku-4-5` are the cheaper settings to
measure against. Structured output through the SDK's structured-outputs
support with `schema`, so the reply parses as the Ollama one does; low effort
(`output_config.effort = "low"`) since these are short, well-specified
prompts. Every call adds `usage.input_tokens` and `usage.output_tokens` to
`timing` under `hosted: <label>`, and `timing.report` prints one extra line:
`hosted calls: N, ~$X.XX` from the per-model prices kept in `config.HOSTED_PRICES`.

Errors (no key, network, a refusal stop reason) fall back to the local model
for that call, once, with one printed line: `(hosted <label> failed: <class>; using the local model)`.

### Roles, one setting each

`config.DECOMPOSE_MODEL`, `config.REFLECT_MODEL`, `config.DIFFER_MODEL`: each
`"local"` (default) or `"hosted"`. `loop.decompose`, `loop.reflect_from_prompt`
and `loop.might_differ` pick the client by their setting; the prompts do not
change. Nothing else may call `hosted.generate`: a test asserts the only
callers are those three.

### The privacy line

A hosted call never carries a screenshot: `hosted.generate` has no `image`
parameter. Decomposition sends the goal and the profile block (the person's
own facts, which the goal already implies). Reflection sends the screen
description, a look answer or two and the history: page text, already
through `strip_addressed`. `docs/security.md` gets a paragraph saying so.
The setting is off by default and the README says what leaves the machine
when it is on.

### Measuring, before switching anything

`check_models.py` gets `--decompose-model`, `--reflect-model`, `--differ-model`
(`local`/`hosted`), and `replay.py` gets `--reflect-model`. Then:

1. **Decompose:** `check_models.py --only decompose` local and hosted (Opus 5,
   Sonnet 5, Haiku 4.5). Score per case as the section already does; record a
   table.
2. **Reflection, offline:** `--only reflection` (popup, wizard, modal cases)
   and `--only injection` (issue 9's inject-continue reflection, 0/3 local).
   Then `replay.py --reflect-model hosted` on the recorded reflections in
   `wizard-graph-0-1789578849.jsonl` (#10) and `desktop-form-graph-0-1789583329.jsonl`
   (#5), 5 asks each, with the unedited prompts. Expected: the hosted model
   names "Yes, save order" and does not invent a Next button, without the
   `effects.md` line; if it does not, that is the finding.
3. **Live** (ask the owner; 6 runs): `bench.py --task popup --task cookies --task wizard --reps 2`
   with `REFLECT_MODEL=hosted`, against the same tasks' last local runs:
   pass rate, reflections per run, dead ends per run, seconds, dollars.
4. **Cost and latency** per call, from the timing lines, in the same table.

## Tests (offline)

`tests/test_hosted.py`, the SDK stubbed (no network in tests):

1. `test_generate_returns_the_text_and_records_usage`.
2. `test_a_schema_makes_the_reply_parseable_json`.
3. `test_a_failed_hosted_call_falls_back_to_the_local_model_once`.
4. `test_no_image_can_be_sent` — `generate` has no such parameter; a
   `TypeError` if one is passed.
5. `test_only_the_three_roles_call_hosted` — grep of `agent/` for `hosted.generate(` finds exactly `loop.decompose`, `loop.reflect_from_prompt`, `loop.might_differ`.
6. `test_the_timing_report_prints_hosted_cost`.
7. `test_roles_default_to_local` and `test_a_role_set_to_hosted_uses_it` (the
   stub is called; `ollama.generate` is not).

## Acceptance (self-checked)

- Tests 1–7 green; whole suite green with no key in the environment.
- The measurement tables 1–4 in `docs/models.md` (new), with the exact
  commands. A role's default changes to `"hosted"` **only** when its offline
  numbers are no worse on every case and the live comparison is no worse on
  pass rate and false claims; otherwise the tables are the deliverable and
  the defaults stay local.
- `README.md` and `docs/security.md` say what a hosted call sends.
- One commit for the client and settings, one for the measurements and any
  default change.

## Not in scope

- The action planner hosted. Fifteen calls a run and the screen description
  in each: measure the two rare roles first.
- Vision hosted. The screenshot stays on the machine.
- Fine-tuning. Unchanged: waits for data volume (`docs/handoff-fable.md`, job 2).
