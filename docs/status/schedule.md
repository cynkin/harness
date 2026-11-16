# Scheduled runs (W11), 16 Nov

Design: `docs/designs/next-features.md` section 5 ("As built").

## Built and tested
- `cuse/schedule.py`: the file, validation (goal required, no goal mode, no --yes), the TOML
  writer (round trip with quotes, backslashes, newlines, tabs, control and non-ASCII
  characters), system task command lines (schtasks, systemd units, cron), run-scheduled with
  skips, lock, DenyApprover, the "needs you:" outcome line, last run per schedule.
- `Session.new(..., **extra)`: the start event carries `scheduled`.
- CLI `cuse schedule add|list|remove|run|enable|disable`, `cuse run-scheduled <id>`;
  `/schedule` in the terminal (read-only).
- App: `GET /api/schedules`; session rows carry `scheduled`; a clock icon "Scheduled run".
- Doctor: `schedule_yes` also flags a schedule with `mode = "goal"`.
- Tests: `tests/harness/test_schedule.py` (14).

## Live (16 Nov, this PC)
A daily task two minutes out ("write the current date to today.txt", edits, core+files):
`schtasks` showed InteractiveToken, run as the owner, no run level; it fired at 18:14 with the
app closed, wrote `today.txt` = 2026-11-16, last result 0, session marked scheduled, `cuse
schedule list` showed it done. `cuse schedule remove` deleted the task; no `cuse-` task left.

## Not tested / gaps
- The installed (frozen) app cannot schedule: it has no CLI launcher.
- Linux timers and cron: command lines unit-tested only (no Ubuntu run).
- A live run that the gate refuses ("needs you") was tested with a fake runner, not live.
- The app does not yet add, edit or remove schedules; notifications wait for item 6.
- The sessions list's `.sched` icon has no CSS of its own (inherits the row's).
