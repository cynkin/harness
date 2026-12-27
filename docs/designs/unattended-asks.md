# Unattended runs ask the owner instead of refusing (7 Dec 2026)

The owner (7 Dec): unattended runs that need a yes
must ask the owner (app or phone approval), not refuse; the same for schedules. Every number is
a `[limits]` entry.

## What there was

A scheduled or automation run (`schedule._run_goal`) ran with `DenyApprover` and an `ask_user`
that returned "": whatever needed a yes was refused at once and logged. An automation's run's own
writes were taken in silently (they never set off another run), and runs past the hourly cap
waited without anyone being asked.

## What this does

1. **An ask channel into the app.** The app writes `<home>/app-ask` (an ask-only token, new each
   start, removed on shutdown) beside `<home>/app-port`. `POST /api/asks` with header
   `X-Cuse-Ask-Token` and `{session, body, seconds}` opens a request exactly as a live run's
   approval does (`Requests.ask`: the app's approval card and the phone's push), waits for the
   answer, and returns it. The token can only open asks. It can never answer one, read
   anything, or start a run, so a run that read it could at most ask the owner something.
2. **`approve.UnattendedApprover`** for `_run_goal`: the gate's "ask" and the agent's
   `ask_user` go to the app through that channel and wait up to `[limits] schedule.ask_seconds`
   (3600). The answer is the owner's. When no app is running, or nobody answers in time, the
   action is refused, as before, and the log says "nobody answered" (`schedule.log`). Asking is
   the default. `schedule.ask` = 0 restores the old refuse-at-once behaviour.
3. **A run's own writes.** After an automation's run, the folders it wrote into are checked as
   before. Where its writes would set off an automation (its own or another), the watcher asks
   the owner: "auto-X's run changed N files that auto-Y watches; run auto-Y?" A yes runs it, and
   a no or no answer drops it (logged). The question is a request in the app, the same as above
   (`[limits] automations.own_writes`: 1 ask, which is the default, and 0 takes the writes in
   silently, as before).
4. **The hourly cap.** A run held by `automations.max_runs_per_hour` asks the owner once:
   "N automation runs this hour; run auto-X now?" A yes runs it past the cap; otherwise it
   waits for the hour as before.
5. Numbers fixed in code become limits: `automations.max_body` (webhook body bytes),
   `automations.mail_take`, `catalog.max_bytes`, `catalog.fetch_seconds`, `push.send_seconds`,
   `push.goal_chars`, `devtools.keep_events`.

## Done when

- Tests (`tests/harness/test_unattended_asks.py`): the token opens an ask and cannot answer
  one; a scheduled run's ask reaches `Requests` and the owner's yes lets the action run; no app
  or a time-out refuses with "nobody answered"; `schedule.ask = 0` refuses at once; a run's own
  writes ask before setting off an automation; the hourly cap asks once.
- Live: an automation whose goal needs an approval, answered in the running app.
