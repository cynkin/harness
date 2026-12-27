# Scheduled tasks in the app (6 Dec 2026)

Scheduled runs exist since 16 Nov (`next-features.md`, section 5; `cuse/schedule.py`), but the app
could only list them in a sheet that said "Add one in a terminal". The owner wants them made and
managed in the app. Mockups: `design-system/mockups/app-3/` (Page and Sheet); the owner chose
**Page**, and a **Schedule** option on the New task screen.

## Storage and recovery (Phase 3.5)

All entry points use the schedule store. Add, edit, enable, remove, pause and self-scheduling
take the same per-home process lock before reading. The listing shows the last committed rows.
An edit that changes the system task first saves those rows with a pending_task id. It checks the
OS registration before publishing the new rows and clearing that id in one replacement. A failed
edit repairs the old registration. If repair fails, the marker survives. The next edit or timer
retries repair. An operator can also call cuse.schedule.recover(root). Offline changes refuse an
outstanding registration repair. Disabling leaves the timer installed and inhibits dispatch.

Timer and manual starts take the same per-job guard before the store lock. A timer persists its
local wall-clock slot in last_started before starting the goal. The repeated hour at the end of
daylight saving time counts once. A crash may consume a slot without starting the goal. Inspect
history before choosing Run now. An explicit manual start can repeat a recurring goal once its
previous run has ended. No store lock is held while a goal runs.

## The place

Scheduled is a place of its own (`state.view = 'scheduled'`, `views/scheduled.js`), opened from the
sidebar row right under **New task**, which shows the number of schedules. The sidebar stays. The
place has two columns. Reworked 9 Dec 2026 into the app's system (the agenda, look B of three
mockups): type and hairlines instead of boxes, one primary button, when it runs in words.

- **Left, the agenda.** "Scheduled", a quiet **+ New**, and text tabs (Schedules, History; the
  chosen one underlined in violet). Schedules are grouped by their next run (Today, Tomorrow, This
  week, Later, Off), each row the next start time in its own column, the goal, and how it repeats;
  a last run that refused something or failed adds a few amber or red words. No switch per row:
  Turn off is in the detail. Under the list, one switch for all scheduled runs
  (`cuse schedule pause|resume`).
- **Right, the open schedule:** the goal as the title and how it repeats in a sentence; **Run now**
  (the one primary), then **Edit**, **Turn off/on** and **Delete** (asks first) as quiet buttons;
  **Next**, the next three starts as a short timeline (the first in violet); **Details** (mode,
  workspace, the hours and battery limits when set); then its past runs, newest first, each a link
  to its task.
- **Right, the form** (New or Edit; reworked 25 Dec 2026, the owner: an exact day and time first,
  then the task, no typed words). **Day**, a month calendar always open (`ui/calendar.js`; past days
  cannot be picked, arrows and Page Up/Down move); **Time**; **Repeat** (Never, the default; Every
  day; Weekdays; Every week, on the picked day's weekday; Every hour, at the picked minute); **Next**,
  the next three starts. A new schedule has no day or time until the person picks them; Edit shows
  the next start. Then what should happen; Mode (never goal mode) and In; "Only between ... and ..."
  and "Skip when on battery"; a quiet line that nobody is there to say yes, so what would ask is
  refused and reported; **Schedule** / **Save**. The logic is in `ui/when.js`, tested by
  `tests/test_when_js.py`.
- **Empty:** what a schedule is in two sentences, **New schedule**, and three example goals that
  fill the form.

**From New task:** the Schedule button under the composer was removed on 9 Dec 2026; Scheduled
sits under New task in the sidebar instead.

**Run now** starts an ordinary task with the schedule's goal, mode and folder, with the person
present (their approver), so nothing is refused for lack of an answer.

## The server (app only)

New routes in `cuse/app/server.py`; the phone router's allowlist does not include them, so a
paired phone still only reads `GET /api/schedules`.

| Route | Does |
|---|---|
| `GET /api/schedules` | as before, plus `next` (local ISO time or null) and `last` (id, status, refused) |
| `POST /api/schedules` | `schedule.add` with the form's fields; 400 with the plain sentence on `ScheduleError` |
| `PUT /api/schedules/{id}` | `schedule.update`: validate, replace the system task, keep the id |
| `DELETE /api/schedules/{id}` | `schedule.remove` (the entry and exactly its own system task) |
| `POST /api/schedules/{id}/enabled` | `{on}`: `schedule.set_enabled` |
| `GET` / `PUT /api/schedules/paused` | the global pause file |

## Changes in `cuse/schedule.py`

- `add(..., run_at=None, day=None)`: one-time schedules from the app (`every = "once"`).
- Weekly schedules name their day (`day`, mon..sun, default mon). Windows gets `/d MON`, as Linux
  already ran on Mondays; before, a Windows weekly task ran on the weekday it was made.
- `starts` (25 Dec 2026; local ISO time, only from the app): a repeating schedule never runs before
  it, and an hourly one runs at its minute. Windows gets it as `/sd`; systemd and cron cannot hold a
  start day, so a run fired before it ends at once, without a log line. Schedules without `starts`
  (the terminal's, and older ones) work as before. `cuse schedule run <id>` ignores it.
- The task starts `cuse/start.py` of the checkout that made it, not `-m cuse` (25 Dec 2026, issue 118).
- `update(root, sid, fields)`: the same checks as `add`, the system task replaced, the id kept.
- `next_run(s, now)`: the next start for the list (none when off, paused or past a one-time run).

## Done when

1. A schedule can be made, edited, turned off and on, run now and deleted in the app, and the
   global pause works; each shows its next run and last result.
2. The New task screen's Schedule opens the form with the goal filled in.
3. Tests cover the new schedule functions and routes (no real system task: `system=False` or a
   stub), and the mock server serves the routes.
4. Every state (list, open, form, empty, error) is screenshotted dark and light, Frames and Steps.
