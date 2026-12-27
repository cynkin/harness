# Compaction next: a threshold you set, side costs that count, pins (9 Dec 2026)

The owner's three follow-ups from the 9 Dec interview. A run should compact at a share of the
context the person chooses, for every chat (runs, sub-agents and side chats). What side chats and
/compact cost must count toward the spend limit like any other model call. And `/compact <msg>`
should keep the messages the person names word for word, in this compaction and every later one.

## The rule that shapes everything

The log stays the truth and is only appended. The threshold is one limit read by every caller;
side costs are `usage` events (or a live run's own counter); pins are `pin`/`unpin` events that
`Session.entries()` and both compaction stages read. None of these is a message, so
`Session.messages()` and the cached prefix do not change when one is written.

## Where things stand

- `cuse/loop.py` `Run.compact` compacts when the prompt is over `Run.context_limit()`
  (`limits.context_tokens`, 256k, or 0.8 of a smaller driver window), with a no-progress guard
  (after a compaction the next waits until the history grows by a third of the limit).
- `cuse/context.py` `compact(...)`: stage 1 stubs and trims, stage 2 a summary (driver first, the
  helper as fallback); `keep` goes in through `prompts.SUMMARY_KEEP`.
- `loop.compact_now` (/compact when no run is going) and `cuse/aside.py` `ask` (/btw) count no
  cost anywhere. Inside a run, `context.compact` calls `Run.count(usage)` without the model name,
  so a compaction's tokens count but its price is 0.
- CLI: `c_compact` and `c_context` in `cuse/tui/commands.py`. App: the Cost and context module in
  `cuse/app/ui/views/modules.js` (`drawCost`, `openCompact`); routes in `cuse/app/server.py`.

## 1. The threshold: `context.compact_at_pct`

- New limit in `cuse/limits.py`: `context.compact_at_pct`, default 80, unit percent, floor 50,
  ceiling 95. "Compact when the context passes this share of its size."
- `context.window(config)` (moved from `loop.context_figures`) is the context size;
  `context.threshold(config, size)` is `size x pct / 100`.
- `Run.compact` compacts when the prompt is over the threshold and compacts down to it. The
  no-progress guard stays, measured against the threshold. `context_full()` stays a share of the
  size. Sub-agents use the same `Run`, so they follow it. The "provider says too long" path
  (`force`) is unchanged.
- Side chats: when the messages are over the threshold, `context.fit(entries, limit, pinned)`
  trims a copy the way stage 1 would (older long results cut to a head and a tail), then leaves
  out the oldest messages after the goal (a call and its results together, never a pin), with one
  `[harness]` line saying how many. No model call, no file written, the log untouched.
- Shown: `context_figures` returns `compact_at` (percent) and `threshold` (tokens). The Context
  module draws a mark on the bar at the threshold with its value; clicking the value edits it in
  place and saves with `PUT /api/limits` (the route Settings uses). Settings lists it already from
  the catalogue. CLI: `/context` prints it; `/context compact-at N` saves it.
- The default compacts sooner than before (80% instead of 100% of the size). The owner chose 80.

## 2. Side chat and /compact costs count

- `cuse/spend.py` (new): `charge(session, source, usage, cost, run=None)`, `pending(session)`,
  `refusal(session, config, run=None)`.
- Every side chat and every /compact (its pin choice and its summary) is charged:
  - a run is live (`control["run"]`, set by a depth-0 `Run` and cleared at its end): added to that
    run's counters (`Run.charge`, the same tally `Run.count` feeds), and a `usage` event with
    `run: true` is written through the run's own session object, so the Context module can show it;
  - no run is live: a `usage` event `{source: aside|compact, usage, cost}`.
- A depth-0 run starts by adding `pending(session)`: every `usage` event without `run: true`
  after the last `end` event. Its token and cost budgets include them, and its `end` usage adds
  their cost to the tally's report.
- Refusal: with a spend limit on (`[limits] cost` under limit_by cost or both; `[limits] tokens`
  otherwise) and the live run's spend, or the pending spend, already at it, an aside or /compact
  is refused with one line: "This session has used its spend limit ($x of $y); raise it in
  Settings > Limits or start a new chat."
- `context.compact` now passes the reply's model to `count`, so a compaction inside a run is
  priced too.
- Shown: `context_figures` returns `side_costs` `{aside, compact, pending}` (USD) from the `usage`
  events; the Context module adds a line "Side chats $x · /compact $y" under the cost line;
  `/usage` and `/context` print the same.
- `cuse/aside.py` no longer promises to leave `events.jsonl` alone: it appends that one `usage`
  event. `side-chats-forks-tasks.md` "As built" says so.

## 3. Pins: `/compact <msg>`

- `context.choose_pins(session, helper, ask)`: the helper gets the person's words and the message
  list (index, role, a 160-character preview, never the system prompt) and answers with the
  indexes that match, as a JSON list. Indexes are mapped to seqs and grown to whole groups: an
  assistant message with tool calls and all its results go together. A bad answer pins nothing.
- A `pin` event `{groups: [[seq, ...], ...], ask}` records them; `unpin {seq}` drops the group
  holding `seq`. `Session.pins()` gives the current groups.
- Honoured now and in every later compaction:
  - stage 1 never stubs or trims a pinned seq, and `old_reasoning` leaves pinned replies alone;
  - a `pin` cancels the stubs written before it (`Session.stubbed()`), so a pin reads word for
    word; an unpin does not bring them back, and a later stage 1 may stub it again;
  - stage 2 leaves pinned messages out of what it summarises; the compaction event records them
    in `kept`, and `entries()` shows those messages in place inside the summarised range. `kept`
    is fixed at compaction time, so an unpin never brings back or hides anything by itself: the
    unpinned message is folded at the next compaction;
  - `context.drop` refuses a pinned result ("unpin it first").
- Summary rows and "not run" rows are made up by the history: `Session.rows()` marks them, they
  cannot be pinned, and an earlier summary is always folded into the next one, even when it shares
  its seq with a pin on the first message it covered.
- All pins together may take at most half the threshold (`context.cap_pins`): picks past that are
  left out in order and the CLI and app say "N more not pinned: pins may take at most half the X
  threshold." So a helper misled into picking everything cannot stop compaction from making room.
- The summary instruction still includes the message (`SUMMARY_KEEP`).
- Pins count toward size. When the pins alone are over the threshold, compaction still runs on
  the rest and says so: the compaction event carries `pins_over` (tokens) and the CLI and app say
  "Pinned messages alone are N tokens, over the X threshold; the rest was compacted."
- Where: `/compact <msg>` in the CLI and the app's Compact now (no run, or queued for a live run:
  `compact_asked` pins then compacts). The run's own milestone compaction does not pin.
- Shown: `context_figures` returns `pins` `[{seq, preview, tokens}]`. The Context module lists
  them under "Pinned" with Unpin (new route `POST /api/sessions/{sid}/unpin {seq}`). CLI: `/pins`
  lists, `/unpin n` drops the nth.

## Safety

- No gate change. The new route `POST /api/sessions/{sid}/unpin` only changes what a later
  compaction folds; it needs a `phone_router.py` class (like `/drop`), which is tier 1 and is left
  to the lead with an Opus review.
- No model call is added to a run's own steps; the pin choice is one helper call per /compact with
  a message, charged like the rest.

## Not doing

- No per-chat threshold (one limit for all chats).
- No pin by hand from a message's menu (only through /compact's words) in this pass.
- No change to the driver-side summary path beyond telling it to leave pinned messages out.

## Build order

One builder, in order: limits + `context.py` (threshold, fit, pins) + `session.py`; `spend.py` +
`loop.py` + `aside.py`; server routes + `modules.js` + mock server; CLI commands; tests; docs.

## Done when

- Tests in `tests/harness/test_compaction_next.py`: the threshold triggers at pct and not below;
  an aside over the threshold is trimmed without writing the log; usage events are counted into
  the next run's spend and an aside/compact is refused at the limit; a live-run aside adds to
  `Run` usage; pins survive stage 1, stage 2 and a later auto-compaction; unpin; pins over the
  threshold are reported. `test_aside.py` updated (only the one `usage` event appended).
- The touched test files and the full `tests/harness` pass, apart from known unrelated failures.
- Context module screenshots, dark and light, with the threshold mark, the side costs and pins.
- A live run of /btw and /compact <msg>: waits on the driver key repair (the key is a fake, HTTP 401).

## As built (9 Dec)

- **Threshold:** `limits.context.compact_at_pct` (80, 50 to 95); `context.window`, `context.threshold`;
  `Run.compact` compacts at the threshold and the no-progress guard is measured against it.
  `loop.context_figures` uses `context.window` and returns `compact_at`, `threshold`, `pins`,
  `side_costs`. Side chats use `context.fit` on a copy (stage-1 style head-and-tail cut, then the
  oldest blocks go, never a pin, one `[harness]` line); nothing is written.
- **Spend:** `cuse/spend.py` (`charge`, `pending`, `totals`, `refusal`, `live_run`). A depth-0 `Run`
  puts itself in `control["run"]` and pops it in `end()`; `Run.charge(usage, cost)` adds to its
  counters. Every side call writes a `usage` event (`run: true` when a live run counted it, written
  through the run's own session). A depth-0 run adds `pending()` to its usage and cost at start,
  and its `end` cost adds `prior_cost` to the tally's report. Refusal: HTTP 409 with the one line
  (app), a warn line (CLI); `aside.SpendLimit` is a `ValueError`.
- **Pricing fix:** `context.compact` now calls `count(usage, model)`, so a compaction inside a run is
  priced in `Run.cost` (it was 0 before; its tokens already counted).
- **Pins:** `context.choose_pins`, `context.groups`, `context.pin`, `context.unpin`,
  `context.pinned_tokens`, `context.preview`; `Session.pins()` / `Session.pinned()`. Stage 2 writes
  `kept` on the compaction event; `entries()` never applies a stub to a current pin and shows
  `kept` seqs inside a summarised range. The driver-side summary is told to leave the pins out.
  `pins_over` is not a compaction-event field: `compact_now` returns it (CLI and app say it), and
  `Run.compact` notes it in its `compaction_short` event. No pin call is made on a history no
  longer than `context.keep` + 2 messages (nothing to fold yet). The milestone compaction sets
  `control["compact_nopin"]` so it does not pin.
- **App:** the Cost and context module (and `/context` in the thread) fills the bar against the
  context size, draws a tick at the threshold, and "Compacts at 80% · 102k" edits in place
  (number field, Enter saves with `PUT /api/limits`, Escape cancels); "Side chats $x · /compact $y";
  a Pinned list with Unpin (`POST /api/sessions/{sid}/unpin`). Compact now pins and says so.
  Mock server: `/api/limits`, pins, side costs, unpin. Screenshots: `work/ui-check/2026-12-09-compaction/`.
- **CLI:** `/context` shows "compacts at", pins and side calls; `/context compact-at N`; `/pins`;
  `/unpin n`; `/compact <words>` reports pins and pins over the threshold; `/btw` and `/compact`
  refuse at the spend limit.
- **Open:** the `/unpin` route needs its `phone_router.py` class (tier 1, for the lead). Live run:
  waits on the driver key repair (the vault key is the fake one; HTTP 401).
- **Tests:** `tests/harness/test_compaction_next.py` (15); `test_aside.py`, `test_context.py`,
  `test_context_commands.py`, `test_app_server.py` updated.
- **Opus review of 0dff3a3, fixed:** (1) a pin on the first message a summary covers made the old
  summary drop out of the next summary, and `kept` held duplicates: `Session.rows()` tells summary
  and "not run" rows from log messages; stage 1, stage 2, `choose_pins`, `pinned_tokens`, `drop`
  and `context_figures` read only real rows; `kept` is deduped. (2) Nothing capped pins: `cap_pins`
  holds all pins to half the threshold (`compact_now` returns `pins_left`; a queued in-run compaction
  logs it in `compaction_short`). Nits: a `true` index is refused; an unpin no longer brings an old
  stub back at once (`Session.stubbed()`). Tests: 4 more in `test_compaction_next.py` (19).
- **Follow-ups (spend races, from the same review):** a side call that lands while a run is ending
  may be charged to the run after `end()` already wrote its usage, or written as pending after the
  next run already read `pending()`; `refusal` and the call are not atomic, so two side calls at
  once can both pass at the edge of the limit. Each is at most one side call's cost; not fixed now.
