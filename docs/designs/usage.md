# /usage: where the budget went

One overview, in the CLI and the app, of how the budget is used up. `/cost` (by model) and
`/context` (what fills the window) stay as the detailed views. Owner's choices, 9 Dec: one
overview; budgets = context window, the per-run spend limit, today and this week; spend split
by source; CLI and app (app after a mockup).

## What it shows

- **context**: tokens used of the driver's window, and where compaction starts.
- **spend limit**: the current run's (or the last run's) cost against `[limits] cost`, and new
  tokens against `[limits] tokens` when `limit_by` uses them.
- **this session, by source**: main run (driver, checker, advice), sub-agents, forked
  sub-agents, side chats, /compact, conversation forks (/fork, /rewind), each with cost, share and
  tokens. Children's spend sits inside the parent's `end` usage, so it is taken out of the main row.
- **today, this week** (Monday on): every session's runs that ended in the period; sub-agent
  sessions skipped (their parents hold them), a fork's copied events skipped.

A session's cost is every prompt's, wherever one is shown (26 Dec): the app's "Spent in all", the
session lists and `/cost` read `usage.session_total()`, not the last `end`. `/cost` counts the
conversation, the runs before this window opened it included. A side chat or /compact that a later
run's `end` holds is counted once. The line under one answer still shows that run alone.

`cuse/usage.py` `report()` builds it; `GET /api/sessions/{sid}/usage` serves it; `c_usage`
draws it in the terminal.

## Done when

- [x] `/usage` in the CLI prints all four parts (`tests/harness/test_usage.py`).
- [x] The server route returns the same report.
- [x] The app's `/usage` card shows the report above the task's own figures (checked from the mock, dark and light, Frames and Steps; `shoot.py --states usage`).
- [ ] Tried live twice in the CLI after the key repair.
