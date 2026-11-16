# Conversations, context and effort (16 Nov 2026)

The owner wants: several prompts under one main task, with the earlier work kept as context;
the cache kept warm across them; a view of how full the context is; compaction on demand; and
a place to set the model's effort.

## What exists already (do not rebuild)

- `Run.follow_up`, `prompts.follow_up_message`, `POST /api/sessions/<id>/follow_up`, and the
  composer in `ui/views/run.js` (it sends a follow-up when the run has ended).
- `loop.context_report(session, config)` and `loop.compact_now(session, config, keep)`; the
  terminal has `/context` and `/compact`.
- Usage per call with `cached` tokens; `cache_hit` in the end event.

What is missing is that none of this is visible or obvious in the app, a conversation is not
shown as turns, and effort does not exist.

## 1. A session is a conversation of turns

- A **turn** is one request from the person and everything up to the `end` event that answers
  it. The first turn is the goal. A follow-up starts turn 2, 3, ... in the same session, same
  message list, same working folder, same `/allow` answers.
- The message prefix (system prompt, tools, earlier turns) is never rewritten by a follow-up:
  the new request is appended as a user message. This is what keeps the provider's prefix cache
  valid. A test must assert that the first N messages of turn 2's first call are byte-identical
  to the last call of turn 1 (N = all of them).
- The session row and the header show the first goal as the title; the run view shows a
  **turn divider** before each request: "Turn 2", the request text, the time. Each turn has its
  own outcome line, steps, cost and cache-hit figure; the header shows the totals.
- The composer is always present. While a run is going it sends a note (`message`, existing).
  When it has ended it sends a follow-up. The hint under it says which: "Adds to this task"
  / "Sends a note to the running task". A "New task" button starts a separate session.
- Limits (`steps`, `seconds`, `tokens`) are per turn, not per session. Verification (the
  checker) judges the turn's own request, given the earlier turns as background.
- Terminal: already a conversation. Add the same turn divider line.

## 2. Context meter and panel

- `GET /api/sessions/<id>/context` returns `context_report` plus:
  `limit` (the model's `context_limit()`), `used`, `by_kind` (system, tools, person, assistant,
  tool results, summaries: tokens each), `cached_last_call`, `cache_hit_turn`,
  `cache_hit_session`, `compactions` (count, tokens saved), `largest` (the five largest tool
  results: step number, tool, tokens).
- **Meter:** a thin bar in the composer bar, "38% of 128k". Amber from 70%, red from 90%.
  Click opens the panel. It updates from the usage in each `assistant` event, with no polling.
- **Panel** (a tab in the inspector): a stacked bar by kind, the cache figures in words
  ("92% of the last request was read from cache"), the five largest results each with
  "Drop from context" (replaces that result with its stub; the session log keeps the full
  text), and "Compact now" with an optional "keep" line.
- `POST /api/sessions/<id>/compact {keep}` calls `compact_now`. Refused with a plain sentence
  while a model call is in flight; allowed between steps (the run takes it at its next
  `hold()` point) and when the run has ended.
- **Compaction and the cache:** compaction rewrites the middle of the message list, so the
  next call misses the cache from that point. The panel says so before the button is pressed:
  "The next request will cost about X more because the cache restarts." X = tokens after the
  cut × (uncached price − cached price). Automatic compaction keeps its present threshold.
- Terminal: `/context` prints the same figures as a bar and a table.

## 3. Effort

- Effort is how hard the model thinks: `off`, `low`, `medium`, `high`. It is a setting of a
  **role**, with a per-conversation override.
- `cuse.toml`: `[models.driver] effort = "medium"`; the same key for `strong`, `checker`,
  `helper`. Default: none written, which means the provider's own default (today's behaviour).
- Per conversation: a small picker in the composer options beside the mode ("Effort: medium")
  and `/effort [off|low|medium|high]` in the terminal. It sets the driver's effort for the
  turns that follow. It is recorded in the turn's `user` event as `effort`.
- Each provider says how effort is sent, in `models.toml` / the provider table:
  `effort_style = "reasoning_effort" | "thinking" | "think" | "none"`.
  - `reasoning_effort`: body field `reasoning_effort` = low/medium/high; `off` leaves it out
    and disables thinking where the provider has a switch.
  - `thinking`: DeepSeek's `thinking: {type: enabled|disabled}`; low/medium/high all mean
    enabled, and the level also goes as `reasoning_effort` if the provider's documentation
    lists it. **The builder reads the provider's current API page before choosing**; nothing
    is assumed from memory.
  - `think`: Ollama's `think` (false for off; true, or the level word where the model accepts
    levels: fall back to true on a 400).
  - `none`: the picker is shown disabled with "This model has no effort setting".
- The existing `thinking=` argument of `Chain.chat` is the single point where effort is turned
  into body fields. No other code writes those fields.
- Effort is not part of the message prefix. Changing the level keeps the cache; switching
  thinking on or off (to or from `off`) cost about a third of it on DeepSeek in one live run
  (65% on the next call, 96% the call after). The picker's hint says so.
- The usage panel shows `reasoning` tokens per turn so the cost of a higher effort is visible.

## As built (16 Nov 2026)

- **Turns.** The goal's `user` event has `turn: 1`; a follow-up's has `turn: n`, `request` (the
  raw words), `follow_up`, `from_person`; both carry `effort` when one was set. Every budget,
  tokens included, is the turn's own (`Run.budget` no longer adds earlier turns' tokens; the old
  test that said otherwise now says this). Each turn ends with its own `end` event, whose usage
  is that turn's. Test: turn 2's first call begins byte for byte with turn 1's last call.
- **Context.** `loop.context_report` keeps `parts`/`total` and adds `context_figures`: `limit`
  (as `Run.context_limit`: 0.7 of the smallest `num_ctx` when smaller), `used`, `by_kind`
  (system, tools, person, **reminders**, assistant, tool_results, summaries; reminders are a
  seventh kind so the figures still add up), `prompt_last_call`, `cached_last_call`,
  `cache_hit_turn`, `cache_hit_session`, `compactions {count, saved}`, `largest` (`seq`, step,
  tool, tokens; only results still read whole), `compact_cost {tokens, usd}` (tokens after the
  goal message × (miss − hit price)), `effort`, `effort_style`. The route adds `running`, `in_call`.
- **Drop.** `context.drop(session, seq)` appends a `compaction` event with `stage: "drop"` and one
  stub; `POST /api/sessions/<id>/drop {seq}`. Refused (400) for a result already out, not a tool
  result, or shorter than its stub (dropping it would grow the context).
- **Compact while running.** `Run.control` (the app's `Live.control`, passed in `state["control"]`)
  holds `in_call` (set around each driver call) and `compact` (the keep words). The route answers
  409 during a call, 202 `{queued}` between steps; `Run.compact_asked()` runs it at the top of the
  next step (not at the second `hold()`, which sits between a reply and its tools).
- **Effort.** `[models.<role>] effort`; `Config.effort` / `effort_of(role)` ("default" or nothing:
  None). `llm.effort_style(provider)`: the provider's `effort_style`, else by kind: ollama
  `think`, jev `none`, openai **`thinking`** (departure: the design implied `reasoning_effort`;
  `thinking` is what the harness always sent, so an older cuse.toml behaves as before; cuse.toml
  and the app's template now say `effort_style = "thinking"` for DeepSeek). `Model._body_openai`
  / `_body_ollama` are the only writers of `thinking`, `reasoning_effort` and `think`; Ollama
  retries once with `think: true` when a level word gets a 400. `Chain(effort=)` carries the
  role's effort for calls that leave it open; the loop passes the turn's effort (it wins over the
  profile's think-on-plan). The app: `effort` in `POST /api/sessions` and in follow-ups (kept in
  app.json for later turns), the composer picker, the new-task sheet, Settings per role. The
  terminal: `/effort [off|low|medium|high|default]`, shown in `/context` and the turn divider.
- **Finding (live):** on DeepSeek, switching thinking off→on between turns cost part of the cache:
  turn 2's first call (effort high after turn 1 at off) read 65% from cache; turn 3's (same
  thinking mode as turn 2) read 96.5%. Effort is not in our prefix, but the provider treats the
  thinking mode as part of it. The picker's hint should say so if this holds up.

## Done when

- Three requests in one session in the app: three dividers, per-turn outcome and cost, and the
  prefix test passes (cache hit on turn 2's first call above 80% on DeepSeek, measured live).
- The meter moves during a run; the panel's figures add up to `used`; "Drop from context"
  and "Compact now" change `used` and the session log still holds the full text.
- Effort set in settings, in the composer and by `/effort` reaches the request body (unit
  test per `effort_style`), and a live run at `off` and at `high` shows different `reasoning`
  token counts.
- `docs/status/conversation.md` says what was run and what was not.
