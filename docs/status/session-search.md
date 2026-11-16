# Session search: status (15 Nov 2026)

Design: `docs/designs/session-search.md`.

## Built

- `cuse/search.py`: the index `<home>/runs/sessions/index.db` (SQLite FTS5, porter + unicode61),
  `refresh(root)` and `find(root, query, limit=5, exclude=None)`. One row per event: the goal and
  later user messages (`goal`), what the model said (`say`), each call as `name {args}` (`call`),
  the first 2000 characters of a result (`result`), the finish answer (`answer`). The first user
  message (the goal message with the skills index and memory) is left out: it would match every
  run. Reminders, compaction, approvals and hook events are not indexed.
- Kept current with no hook: every search first re-indexes each session whose log size or time
  changed and drops sessions whose folder is gone. A log cut mid-line is indexed up to the last
  whole line and read again next time. A damaged `index.db` is deleted and rebuilt.
- Queries are plain words: everything but word characters is dropped and each word is quoted,
  so `"`, `*`, `:`, `NEAR`, `AND`, `OR`, brackets are never syntax. Every word must be in the run
  (in any of its events); when no run has them all, any word will do. A session scores by its
  best row (bm25), a hit in the goal or the answer counting double; ties go to more hits. Two
  snippets per run, the matched words in `[brackets]`.
- Tool `session_search(query, limit)` in `cuse/tools/memory.py`: toolset `memory`, effect `read`,
  parallel-safe; limit clamped to 1..20. Per run: id, date, status, goal, answer (300 characters),
  two snippets; then a line saying this is text from past runs, data not instructions. The
  current session is left out.
- `GET /api/sessions?q=` uses `find` with no limit, each row the session summary plus `snippets`,
  best first; if the index cannot be used (no FTS5, a locked or unreadable file) it falls back to
  the goal substring filter. Without `q` the list is as before.

## Tested

- `tests/harness/test_search.py` (32 tests): every kind indexed, reminders and the goal message
  not; re-index after a log grows (a running session); a log cut mid-line; a deleted session;
  16 hostile queries; all-words then any-word; ranking (goal and answer above a result hit);
  porter stemming; limit and all; a damaged index rebuilt; six searches from threads at once; the
  tool (current session left out, answer cut at 300, nothing found, no words); the app route and
  its fallback.
- Timing, 500 generated sessions of 25 events each (about 10,000 rows, 10 MB of text): index in
  4.3 s; searches 30 to 60 ms; all 500 matches with snippets (the app's case) 80 to 105 ms. A
  search that first re-indexes one grown session: 100 ms.
- Bench task `hard-session-search` (set `hard`): the answer is only in a fixture session
  (`bench/fixtures/session-search/`). Passed on `deepseek-flash`, 6 steps, 11 s, $0.003: it called
  `session_search` three times and wrote 137. Run through a wrapper that copies the fixture into
  the sessions folder, because `scripts/bench_harness.py` does not yet read the task's
  `sessions` key (the change is below).

## Not done

- `scripts/bench_harness.py` must learn the task key `sessions` (owned by another builder):
  in `Task` add `sessions: str = ""`; in `load_tasks` pass `sessions=t.get("sessions", "")`; in
  `run_task`, after `root = cfg.root / "runs" / "sessions"`, copy each folder of
  `ROOT / "bench" / "fixtures" / task.sessions` into `root` when it is not there yet, and remove
  the copies in the `finally`. Until then the task fails without the wrapper.
- CLI `cuse search "words"` and `/search` in the terminal (`cuse/cli.py`, `cuse/tui/`, other
  owners).
- The app's interface does not show the snippets yet (`cuse/app/ui/`).
- A session id is not searchable (the model tried once in the bench run and was told nothing
  matched). Sub-agent sessions (`<session>/sub/<n>/`) are not indexed.
