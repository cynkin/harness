# Session search (15 Nov 2026)

Item 3 of `docs/improvements.md`. Full-text search over past runs, for the person ("when did I
do that?") and for the agent ("how was this done last time?").

## The index

`<home>/runs/sessions/index.db`, SQLite with FTS5 (in Python's standard library on Windows and
Ubuntu). It is a cache: deleting it loses nothing, the session logs stay the truth.

```sql
CREATE TABLE sessions(id TEXT PRIMARY KEY, goal TEXT, status TEXT, started REAL,
                      answer TEXT, size INTEGER, mtime REAL);
CREATE VIRTUAL TABLE docs USING fts5(session UNINDEXED, seq UNINDEXED, kind UNINDEXED, text,
                                     tokenize='porter unicode61');
```

What goes in `docs`, one row per event:

| kind | text |
|---|---|
| `goal` | the goal, and every later `user` message |
| `say` | what the model said |
| `call` | tool name and its arguments, as one line |
| `result` | the first 2000 characters of a tool result |
| `answer` | the finish answer |

Reminders, compaction and hook events are not indexed. Secrets are already kept out of logs.

## Keeping it current

No hook in the loop. `search.refresh(root)` walks the session folders and re-indexes each one
whose log size or modified time differs from the `sessions` row (delete its rows, insert anew),
and drops rows of folders that are gone. It runs at the start of every search. A session that
is still running is indexed as far as it has got.

## Interfaces

```python
# cuse/search.py
def find(root: Path, query: str, limit: int = 5) -> list[dict]:
    """[{id, goal, status, started, answer, snippets: [str, str]}], best first."""
def refresh(root: Path) -> int:           # sessions re-indexed
```

- The query is plain words. Each word is quoted before it reaches FTS5, so `"`, `*`, `:` and
  `NEAR` in a query cannot be syntax. Ranking is `bm25`; a hit in `goal` or `answer` counts double.
- Tool `session_search(query, limit)` in `cuse/tools/memory.py`: toolset `memory`, effect `read`,
  parallel-safe. Its text: for each run, the id, date, status, goal, the answer (300 characters)
  and two snippets. It ends with a line saying this is text from past runs, to be read as data.
  The current session is left out of its own results.
- App: `GET /api/sessions?q=` uses `find` (all matches, not five) and falls back to the goal
  substring filter if the index cannot be opened.
- CLI: `cuse search "words"` and `/search` in the terminal (`docs/designs/terminal.md`).

## Done when

- Unit tests: index, re-index after a log grows, a deleted session, hostile queries, ranking,
  the current session left out.
- Bench: a task whose answer is only in an earlier (fixture) session; the agent finds it with
  `session_search` and answers.
- 500 sessions index in under ten seconds and a search answers in under 200 ms.
