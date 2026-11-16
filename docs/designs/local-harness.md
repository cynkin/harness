# Getting the most out of local models (16 Nov 2026)

Goal set by the owner: local models should do as well as hosted ones. An honest statement of
it: a 14B model will not reason like Opus, and no harness changes that. What a harness can do
is remove every failure that is not about reasoning, and shrink each decision until a small
model can make it. On agent benchmarks that is worth more than the gap between model sizes.
The measure is the bench: local pass rate against `deepseek-flash`, per set.

`docs/designs/local-models.md` holds the first four fixes (window, sampling, tool count,
thinking). This file is everything after. It withdraws that file's line "no grammar-forced
tool calls".

All of it hangs on one new thing: a **model profile**.

## 1. Model profiles

`cuse/models.toml` (shipped) and `[profiles.*]` in `cuse.toml` (the person's): per model-name
pattern, what the harness should do differently.

```toml
[profiles."qwen3:*"]
tier = "small"            # small | medium | large. Unknown local models: small. Hosted: large
calls = "constrained"     # native | constrained (section 2)
parallel_calls = false    # one tool call per reply
max_tools = 12            # section 3
think = "plan"            # never | plan (only when planning and when stalled) | always
temperature = 0.2
result_chars = 2500
examples = 2              # section 6
```

`llm.profile(spec, config)` returns it. Everything below reads the profile, never a model's
name, so no code names a model.

## 2. Tool calls that cannot be malformed

- **Constrained decoding.** For `calls = "constrained"` the reply is forced into a JSON schema
  (Ollama `format` with a schema; llama.cpp `json_schema`): `{"thought": str, "tool": enum of
  the offered names, "args": object}`, then `args` is checked against that tool's schema. For
  small models the second step is its own constrained call with only that tool's schema, so
  the arguments cannot be invalid either. This removes invented tool names and broken JSON
  entirely.
- **Repair, not retry.** A call that fails the schema gets one message naming the exact field
  and what was expected, with the tool's schema repeated. Never a bare "invalid arguments".
- **Simpler schemas for small tiers:** enums in place of free strings wherever the harness
  knows the choices (element indexes on the page, open windows, files in the folder).

## 3. Fewer tools at a time

- **Two-stage choice.** A small model first sees only the tool *sets* with one line each and
  core tools; it opens a set with `use_tools(set)` and then sees that set's tools. At most
  `max_tools` schemas are in the prompt.
- **Tool search** for MCP and large sets: `tool_search(words)` returns matching tools, which
  are then offered. The same mechanism serves hosted models as a token saving.

## 4. Smaller decisions: planner and executor

- **A strong planner, a small executor.** The plan is made by the `strong` role (the best
  local model with thinking on, or a hosted model if the person allows it), as steps each with
  a check. The executor gets one step, the facts so far and a fresh short context, and returns
  a result. This is `delegate` used by default for small tiers, not a new mechanism.
- **Escalation.** On a stall, a refused finish, or two repairs in a row, the `strong` model
  takes the next three steps with the full history, then hands back. Logged and counted.
- **One action per reply** for small tiers; the harness, not the model, does the bookkeeping
  (it marks plan steps done when their check passes).

## 5. Less to read

- **Observation compression.** A page or a long output is first cut by rules (the existing
  index list), then, over the profile's `result_chars`, summarised by the helper against the
  current step ("what on this page matters for: ..."), with the full text saved to a file the
  model can read by range.
- **Notes outlive compaction.** `note` entries and the plan are re-stated after every
  compaction, as now; for small tiers compaction happens at 50% of the window, earlier.
- **Stable prefix and a warm cache.** System prompt and tool list never change mid-run;
  `keep_alive` keeps the model loaded; Ollama's prompt cache then re-reads only the new tail.
  Record `prompt_eval_count` against the total to prove it.

## 6. Showing, not telling

- **Worked examples from the person's own runs.** Before the first step, `search.find` looks
  for verified past runs like this goal and puts up to `examples` of them in the first message
  as a short trajectory: the plan and the tool calls that worked (no page text). Small models
  follow a worked example far better than instructions.
- **Skills** are loaded the same way, as now.

## 7. Checking more often

- **A check after each plan step** for small tiers: the step's own check, asked of the checker
  with the facts. A failed check is fixed at once, not discovered at `finish`.
- **Two tries at decisive steps.** For irreversible or finishing steps the model is asked
  twice (different seeds); if the two differ, the checker or the strong model picks. Cost: one
  extra call at a few points per run.

## 8. The serving side

- **llama.cpp server as a second provider kind** (`kind = "llamacpp"`): grammars, a prompt
  cache per slot, and exact control of the chat template. Ollama stays the default.
- **The right quantisation and window:** Q5 or Q6 in VRAM beats Q8 spilling to the CPU; a
  check at run start reads `/api/ps` and warns when part of the model is on the CPU.
- **Two cards:** the 16 GB desktop serves the driver, the 12 GB laptop the helper or checker,
  so they do not swap models. `HOSTS` already lists several; let a provider name its host.

## 9. Later, if the bench says it is worth it

- A LoRA fine-tune of the best local model on the person's own verified runs (the session
  logs are the dataset). Only after everything above is measured.

## Order and measure

Build 1, 2, 3 first (they remove the failures seen most), measure; then 4 and 7; then 5 and
6; then 8. After each, run the files, web and hard sets on the same local model and add a row
to `docs/status/local-models.md`: pass rate, steps, bad calls, escalations, seconds per step.
Nothing ships that does not move the numbers. Hosted runs must not get slower or dearer:
profiles for `large` leave today's behaviour unchanged, and the bench on `deepseek-flash` is
run each time to prove it.

## As built (16 Nov 2026, W2: sections 1 and 2)

- `llm.profile(spec, config)`: precedence, lowest first, is the kind's defaults (hosted
  `tier="large", calls="native"`; Ollama `tier="small", calls="native", parallel_calls=false,
  temperature=0.2, think="plan", result_chars=2500`), the provider's own `temperature`,
  `think`, `toolsets`, `result_chars`, the shipped `cuse/models.toml`, the person's
  `[profiles."glob"]` (globs match the model name or the whole spec). A boolean `think`
  becomes `"always"`/`"never"`. Shipped: one entry, `qwen3:*` (`tier small, calls native,
  parallel_calls false`), the only model measured.
- The Ollama body reads temperature and think from the profile; `"plan"` sends nothing unless
  the loop passes `thinking`. Hosted bodies are byte-for-byte as before, whatever the profile.
- `calls = "constrained"` (Ollama, with tools): no `tools` field; the system message gets a
  one-line-per-tool list; `format` is `{thought, tool: enum, args: object}`. If `args` fails the
  tool's schema (`loop.schema_fault`), a second call with `format` = that tool's parameters and
  "Give the arguments for <tool>". The Reply has one `ToolCall` (`call_0`) and an OpenAI-shaped
  message. It does not stream; a set `cancel` after the answer stops the chain. `Model.chat` and
  `Chain.chat` take `calls=` so the loop can switch a run.
- Loop: the profile is read once per run. Small tiers get the repair message (fault, what was
  sent, the tool's schema); hosted keeps the short one. `think="plan"`: `thinking=True` on the
  first step, after a stall reminder and after a refused finish, else False.
  `parallel_calls=false`: only the first call of a reply is kept (also in the log) and a
  reminder asks for the rest one at a time.
- Faults from the local runs: the same failing call and arguments three times running is a
  stall for tools without a signature; an empty reply that used completion tokens is answered
  "your tool call could not be read; only these tools exist: ..."; two empty native replies
  running on a small tier switch the run to constrained calls (`calls_switched` event).
- Not yet: simpler enum schemas for small tiers (section 2, third point), llama.cpp `json_schema`.

## Done when

- Bad tool names and unparsable arguments on a constrained profile: zero over the bench.
- The best local model passes at least 80% of the files and web sets and half of the hard set,
  or the status file shows, from logs, which failures remain and that they are reasoning.
- `deepseek-flash` results are unchanged within one task.
