# Scheduled tasks in the app (6 Dec 2026)

Scheduled runs exist since 16 Nov (`next-features.md`, section 5; `cuse/schedule.py`), but the app
could only list them in a sheet that said "Add one in a terminal". The owner wants them made and
managed in the app. Mockups: `design-system/mockups/app-3/` (Page and Sheet); the owner chose
**Page**, and a **Schedule** option on the New task screen.

## The place

Scheduled is a place of its own (`state.view = 'scheduled'`, `views/scheduled.js`), opened from the
sidebar's footer row, which shows the number of schedules. The sidebar stays. The place has two
columns:

- **Left, the list.** "Scheduled" and a **New** button (the primary). One framed row per schedule:
  the goal on one line, then when it repeats ("Every day at 08:00"), the mode, the workspace, how
  the last run ended and the next run. A switch turns the schedule on or off in place. Under the
  list, one switch for all scheduled runs (`cuse schedule pause|resume`).
- **Right, the open schedule:** the goal as the large title; repeat, mode and next run as three
  facts; **Run now** (primary), **Edit**, **Turn off/on** and **Delete** (asks first); then its
  past runs, newest first, each a link to its task (ended well, refused something in amber with the
  reason, failed in red).
- **Right, the form** (New or Edit): what should happen; Repeat as one segmented control (Once,
  Hourly, Daily, Weekdays, Weekly); At (time), the date for Once, the day for Weekly; Mode (Plan
  only, Ask first, Edits; never goal mode); In (the workspace folder); "Only between ... and ..."
  and "Skip when on battery". An amber note says nobody is there to say yes when it runs, so what
  would ask is refused and reported. Under it, "First run <when>" and **Schedule** / **Save**.
- **Empty:** what a schedule is in two sentences, **New schedule**, and three example goals that
  fill the form.

**From New task:** a **Schedule** button beside the send button's chips opens the form with the
typed goal, mode and workspace filled in.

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
- `update(root, sid, fields)`: the same checks as `add`, the system task replaced, the id kept.
- `next_run(s, now)`: the next start for the list (none when off, paused or past a one-time run).

## Done when

1. A schedule can be made, edited, turned off and on, run now and deleted in the app, and the
   global pause works; each shows its next run and last result.
2. The New task screen's Schedule opens the form with the goal filled in.
3. Tests cover the new schedule functions and routes (no real system task: `system=False` or a
   stub), and the mock server serves the routes.
4. Every state (list, open, form, empty, error) is screenshotted dark and light, Frames and Steps.
