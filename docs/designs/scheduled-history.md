# History of scheduled runs (7 Dec 2026)

Builds on `scheduled-app.md`.

## What was missing

The open schedule listed its past runs from the sessions list only. So:

- A run that never started was invisible: skipped (paused, outside active hours, on battery, the
  previous run still going, an automation over its hourly cap) or not run (folder gone, goal mode).
  These are only lines in `runs/schedule.log`.
- What a run refused was shown for the newest run only, as "Refused something ... open it to see
  what", though the log names each refusal.
- A one-time schedule removes itself after its run, and a deleted schedule is gone from the list,
  so their runs had no place at all. Automation runs (`auto-<id>`) had none either.
- Nothing showed all scheduled runs together, newest first.

## The data: `schedule.history(root, sessions)`

Reads the last 2 MB of `runs/schedule.log` and keeps only cuse's own lines
(`<ISO time> <id> <text>` with an id of 4-16 hex digits, or `auto-` and one; the run output the log
also holds is skipped). Each entry, newest first:

| kind | from the line | fields |
|---|---|---|
| `run` | `started session S (mode M)`, closed by the next result line for the same id | `session`, `mode`, `status`, `refused` (list of phrases), `answer`, `ended` |
| `skipped` | `skipped: R`, `waits: R` | `reason` |
| `not_run` | `not run: R` | `reason` |

A result line is `error: R` (status `error`), `needs you: refused A; B. STATUS: ANSWER`, or
`STATUS: ANSWER`. A run with no result line yet has status `running` (or `stopped` if its session
ended). `set off by N changed file(s)` becomes the next run's `trigger`. A session whose start event
names a schedule but that has no line in the log (the log was cleared) is added as a `run` from the
session alone. At most `limit` (300) entries.

## The route

`GET /api/schedule-history` → `{entries, sources}`. Each entry adds `goal` (the schedule's or
automation's goal; for a run whose schedule is gone, its session's goal) and `source`
(`schedule`, `automation`, `gone`). `sources` maps id → `{goal, kind, when}` for the filter list.
App only: the phone router's allowlist does not include it.

## The place

Scheduled gets two tabs at the top of its left column: **Schedules** and **History**
(`openScheduled('history')`).

- **Left, in History:** the filters as framed rows with counts: All, Needs you (amber), Failed
  (red), Skipped (grey); then "By schedule": each schedule, automation and "Deleted or one-time"
  with its count. One filter at a time; the outcome filter and the schedule filter combine.
- **Right:** the title "History"; one line of totals for the last 30 days; a 30-day strip (one
  square per day, the colour of that day's worst outcome, empty for no runs; a square's title says
  the day and its counts); then the entries grouped by day ("Today", "Yesterday", "Mon 2 Dec").
  An entry: time, dot, the goal, and under it what happened in words: "Done: <answer>",
  "Refused: <each refusal>" in amber, "Failed: <status>" in red, "Skipped: <reason>" in grey,
  "Set off by 3 changed files" for an automation. A run opens its task; a skipped entry has no
  task and is not a button.
- **Empty:** "No scheduled runs yet." and, when there are schedules, when the next one starts.
- **The open schedule's Runs** come from the same entries (its id): skipped ones too, and each
  run's refusals named. "All history" under it opens History filtered to that schedule.

## Done when

1. Tests (`tests/harness/test_schedule_history.py`): the parser pairs start and result lines per id,
   reads refusals, skips, not-runs, errors, triggers, ignores run output; a session with no log
   line is added; the route joins goals and marks gone schedules.
2. The mock server serves the route with seeded entries of every kind.
3. History, a filter, the empty page, and the open schedule's runs are screenshotted dark and light.
