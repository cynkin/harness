# Cache: stats per model, a warmer, and the prefix rules (7 Dec 2026)

From `internal notes` §2 (pi's cache warmer, cost per physical model) and the owner's list
(7 Dec).

## What there is

cuse keeps a fixed prefix (system prompt, tool list in a fixed order, the goal), appends
reminders and notes at the end of the history, and makes its tools cache-safe (24 Nov). The run's
end event has its cache hit rate; the bench prints it per set (95%+ on DeepSeek). Prices and the
tally are per model (`llm.usage_report`), but the run's record and `/cost` showed totals only.

## What this adds

1. **Stats per physical model.** The run's end event `usage.models` holds, for each
   `provider:model` the run called (driver, checker, helper, children), its calls, prompt,
   cached and output tokens and cost. `/cost` prints one line per model of the last run, dearest
   first, with its cache hit rate.
2. **A cache warmer, off by default** (`[limits] cache.warm_seconds`, 0). For a driver whose
   provider keeps a prompt cache for a few minutes only (OpenAI, Anthropic), while a run waits
   (an approval, a question, a pause) longer than that, cuse sends the same prefix again with a
   one-token answer just before the cache would lapse, at most `cache.warm_max` (3) times a
   wait, and only when the prefix is long enough that a miss would cost more than the ping
   (`cache.warm_min_tokens`, 4,000). Never for DeepSeek (its disk cache does not lapse in
   minutes) or local models. The pings are counted and priced as any call.
3. **The prefix rules from DSH and Hermes that cuse did not follow.** Read 7 Dec: cuse already
   keeps the system prompt and tool list fixed, appends reminders and notes at the end, keeps
   reasoning, forks reviewers and children on the same prefix, staggers parallel children,
   retries without leaving the cached prefix, and puts Anthropic breakpoints on the last tool
   and message. What it did not have:
   - **`prompt_cache_key`** (DSH, Hermes): OpenAI routes requests with one key to one cache.
     A provider with `prompt_cache_key = true` sends a key made from the stable prefix (first
     message and tools), so every step of a run and its forks share it. Off by default:
     DeepSeek does not take the field.
   - **pi's warmer rules**: one-token replay of the same request, no retries; refresh before
     the TTL; stop when the wait ends. Built as item 2. pi's economics gate (warm only when the
     expected saving passes a threshold) is the `cache.warm_min_tokens` floor here.
   Not taken: Hermes's marker relocation for dropped blank blocks and thinking blocks (cuse
   sends no blank blocks, and its Anthropic path is the OpenAI-compatible one), and the TTL
   upgrade to one hour (an Anthropic-native setting cuse does not use).

## Done when

- Tests: the end event's `usage.models`; `/cost`'s lines; the warmer pings only past the
  threshold, never for DeepSeek or local providers, at most `warm_max` times, and not at all
  when `cache.warm_seconds` is 0; `prompt_cache_key` only when the provider asks, the same for
  every step of a run.
- The bench (`--set web` and `--set files`) keeps DeepSeek's cache hits at 95% or more.
