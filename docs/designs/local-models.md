# Local models as the driver (15 Nov 2026)

The owner's question: Ollama models do much worse than DeepSeek. Is it the code or the model?

**Both.** A 14B model quantised to fit 12 to 16 GB is far weaker than `deepseek-flash` at long
tool-calling runs, and no setting closes that. But the harness also treats the local model
badly in four ways, found by reading `cuse/llm.py` and `cuse/loop.py`. These are code faults.

## Faults in the code

| # | Fault | Effect | Fix |
|---|---|---|---|
| 1 | **The history is allowed to grow past the model's window.** `limits.context_tokens` is 60,000; `providers.ollama.num_ctx` is 32,768. Ollama does not refuse a prompt that is too long: it silently drops the oldest part, which is the system prompt and the goal. | After about 30k tokens the model no longer knows its rules or its task. This alone explains "works for a few steps, then goes strange". | `Chain.context_limit()` in `llm.py`: the smallest `num_ctx` of its models, or None. `Run.compact` uses `min(limits.context_tokens, 0.7 × that)`. The 0.3 left is for the tool list and the reply. |
| 2 | **No sampling settings are sent.** Ollama's default temperature is 0.8. | Tool calls with invented names and arguments, different on every try. | Per provider in `cuse.toml`: `temperature` (default 0.2 for `ollama`), `top_p`. Sent in `options`. Hosted providers are left at their defaults. |
| 3 | **All the tools are sent** (40 and more, several thousand tokens of schema). | Small models choose badly among many tools, and the list eats a fifth of the window. | `providers.ollama.toolsets` may name a smaller default set for runs driven by that provider; and `[limits] result_chars` may be set per provider (3000 for local). The person can still pass `--toolsets`. |
| 4 | **Thinking is left at the model's default** and the thinking text is thrown away between turns. | qwen3 thinks at length on every step: slow, and the window fills with nothing. | `providers.ollama.think` (default `false` for the driver; the `strong` role may set `true`). |

Also check, on the Ollama host, that the model fits in VRAM at the chosen `num_ctx`
(`ollama ps` shows the CPU/GPU split). A model half on the CPU is ten times slower, and the
run then dies on the time budget, which looks like the model failing.

## Which model

To measure, not to assume. Candidates that call tools and fit:

| Card | Try, in this order |
|---|---|
| 16 GB (5060 Ti) | `qwen3:14b` at 24k context; `gpt-oss:20b` at 16k; `qwen3-coder` in the largest quantisation that fits; `devstral-small` |
| 12 GB (5070 Ti laptop) | `qwen3:8b` at 24k; `qwen3:14b` at 12k |

The names are to be confirmed against what Ollama offers on the day; the owner downloads
whatever the measurement asks for. The vision model (`MAI-UI-8B`) is not a driver.

## Measuring

`scripts/bench_harness.py --driver ollama:<model> --set files` then `web`, then `hard`, each
once, after the four fixes. Record per model: tasks passed, median steps, median seconds per
step, tool calls with bad arguments, runs that hit the time budget. Put the table in
`docs/status/local-models.md`.

A local driver is worth offering in the app when it passes the files and web sets at 80% or
more. Below that the app says, where a local driver is chosen, that it is for simple tasks.

## What will not be done

- No prompt written for one model. One system prompt; a provider may only switch settings.
- No grammar-forced tool calls: Ollama's own tool calling is what is used.
- A hybrid (local for reading and summarising, hosted for deciding) already exists as the
  `helper` role and stays the recommended use of a local model.

## Done when

- Unit tests: `context_limit`, the options sent, the per-provider toolsets and result cap.
- A run that passes 32k tokens on a local driver still has its system prompt (a test with a
  fake Ollama that records the prompt length).
- The table exists for at least two models, or the status says which host was unreachable.
