# App catch-up (16 Nov)

The desktop app brought up to the harness and terminal. Design: `docs/designs/app.md`.

## Built

1. `edits` mode end to end: `runs.py` and `store.py` take `config.MODES`; `ui/store.js` holds the
   one list of modes and labels (`MODES`, `modeLabel`) used by inspector, run, sheets, settings.
2. Project file: a run loads `config.load(workdir=<its folder>)`; a run's mode or tool sets cannot
   widen what the project file narrowed; the `project_settings` event is a harness note at the top.
3. Settings, Connections: `GET /api/mcp` (status merged with configured names, "not started yet")
   and `GET /api/hooks`; read-only, text only.
4. Inspector Details: context stacked bar and numbers (`GET .../context`); Compact for a run not
   going (`POST .../compact {keep}`), showing tokens before and after.
5. Search snippets: up to two under a matching session, matched words bold, built from text nodes.
6. `paused_seconds` in the session summary and every `status` stream message; header, inspector
   and status bar clocks subtract it (`dom.liveSeconds`).
7. Settings, About, "Security check": `GET /api/doctor/security`, a table of severity, what, fix.
8. Streaming row: now styled as model text (it was a flex button row), shows the newest lines only
   (tail cut at a word, at most about five lines, clipped at the top), not announced per piece,
   rewritten only when its text changes, cleared when a run stops mid-reply.

## Tested

`tests/harness/test_app_catchup.py` (20). Three existing tests compare status messages without
`paused_seconds` (test_app_runs, test_app_server, test_app_controls).

## Live (one run, deepseek-flash, edits mode, tool sets core+files, scratch folder)

DONE, check agreed, 5 steps, 8.4 s, $0.0018, no approval asked; notes.txt has three lines, the second
changed. Streamed row seen ("Calling write_file"), cleared at the end. Pause was pressed: the clock
read 6.5 s while paused, but the in-flight model reply was `finish`, so the run ended about two
seconds later while paused; the clock holding still over several seconds was not seen by eye (unit
tests cover the server side). Light and dark, 1280 and 800 wide, no console errors: Connections,
Security check, context bar, snippets, streamed row (long text simulated in the page).

## Not done

- Compact not clicked live (it makes a helper model call).
- A run that finishes while paused leaves its last `pause on` open; `paused_seconds` ignores it.
