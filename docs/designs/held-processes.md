# Held processes

Every process a run starts is held in a registry so the person (and the agent) can see and stop it.

- A background `shell_run` (background=true) and an `app_open` register the started pid in
  `ctx.state["started_pids"]` as `{pid, command, kind, started, os_started, state}` and write it
  to `<session>/processes.json`.
- An app window whose process started before the launch (a single-instance app already open) is
  not registered: it is the person's, not ours.
- A stop is by pid only, only for a pid in a registry, and only while that pid is still the same
  process (its OS start time matches within 2 s). A reused pid is never touched. Nothing is ever
  stopped by name. The stop takes the process tree (`taskkill /T /F /PID`).
- Agent tools (core): `process_list`, `process_stop(pid)`.
- API: `GET /api/processes` (all sessions, newest first, with `session`), `POST
  /api/processes/<pid>/stop` (404 for a pid cuse did not start).

## Done when

`tests/test_processes.py`: register, list, stop; an unregistered pid and a reused pid are refused
and left running; an older process behind an app window is not registered; the cross-session
listing and stop work.
