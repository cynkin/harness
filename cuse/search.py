"""Full-text search over past runs (docs/designs/session-search.md).

The index is <sessions root>/index.db, SQLite with FTS5. It is a cache: deleting it loses
nothing, the session logs stay the truth. There is no hook in the loop: refresh() runs at the
start of every search and re-indexes each session whose log changed size or time, so a run
that is still going is found as far as it has got.

One row per event in `docs`:
    goal    the goal, and every user message after the first (the first is the goal message,
            which carries the skills index and memory: indexing it would match every run)
    say     what the model said
    call    a tool's name and its arguments, as one line
    result  the first 2000 characters of a tool result
    answer  the finish answer
Reminders, compaction, approvals and hook events are not indexed.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path

from . import limits
from .session import log_lines

INDEX = "index.db"
RESULT_CHARS = 2000
TEXT_CHARS = 8000               # any one row; a model's essay is not worth more
WEIGHT = {"goal": 2.0, "answer": 2.0}   # a hit there counts double
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, goal TEXT, status TEXT, started REAL,
                                    answer TEXT, size INTEGER, mtime REAL);
CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(session UNINDEXED, seq UNINDEXED, kind UNINDEXED,
                                                   text, tokenize='porter unicode61');
"""
_lock = threading.Lock()        # one writer per process; SQLite's own lock covers other processes


def _connect(root: Path) -> sqlite3.Connection:
    """The index, made if missing; a damaged one is thrown away and made again (it is a cache)."""
    path = Path(root) / INDEX
    Path(root).mkdir(parents=True, exist_ok=True)
    for attempt in (1, 2):
        db = sqlite3.connect(path, timeout=30, check_same_thread=False, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")     # a cache: a lost last write is re-indexed
            db.executescript(SCHEMA)
            db.execute("SELECT count(*) FROM sessions").fetchone()
            return db
        except sqlite3.DatabaseError as e:
            db.close()
            if attempt == 2 or "fts5" in str(e).lower():
                raise
            for suffix in ("", "-wal", "-shm"):
                Path(str(path) + suffix).unlink(missing_ok=True)
    raise AssertionError("unreachable")


# ---------------------------------------------------------------- reading a log

def _rows(events: list[dict]) -> tuple[dict, list[tuple[int, str, str]]]:
    """(the sessions row's fields, [(seq, kind, text)]) from one session's events."""
    meta = {"goal": "", "status": "unfinished", "started": None, "answer": ""}
    docs: list[tuple[int, str, str]] = []
    first_user = True

    def add(seq, kind, text):
        text = str(text or "").strip()
        if text:
            docs.append((seq, kind, text[:limits.get(None, "search.text_chars")]))

    for e in events:
        seq, kind = e.get("seq", 0), e.get("type")
        if kind == "start":
            meta["goal"], meta["started"] = str(e.get("goal") or ""), e.get("t")
            add(seq, "goal", e.get("goal"))
        elif kind == "user":
            if first_user:
                first_user = False
            else:
                add(seq, "goal", e.get("content"))
        elif kind == "assistant":
            message = e.get("message") or {}
            content = message.get("content")
            if isinstance(content, str):
                add(seq, "say", content)
            for c in message.get("tool_calls") or []:
                fn = c.get("function") or {}
                args = fn.get("arguments")
                if not isinstance(args, str):
                    args = json.dumps(args or {}, ensure_ascii=False)
                add(seq, "call", f"{fn.get('name') or ''} {args}")
        elif kind == "tool":
            content = e.get("content")
            add(seq, "result", (content if isinstance(content, str) else json.dumps(content))[:limits.get(None, "search.result_chars")])
        elif kind == "end":
            meta["status"] = str(e.get("status") or "")
            meta["answer"] = str(e.get("answer") or "")
            add(seq, "answer", e.get("answer"))
    return meta, docs


def _read_log(path: Path) -> tuple[list[dict], int]:
    """The events of a log and the number of bytes read; a last line cut short is left out."""
    data = path.read_bytes()
    events = []
    for line in log_lines(data.decode("utf-8", "replace")):
        try:
            events.append(json.loads(line))
        except ValueError:
            break
    return events, len(data)


# ---------------------------------------------------------------- keeping it current

def _sync(db: sqlite3.Connection, root: Path) -> int:
    on_disk = {}
    if root.is_dir():
        for folder in root.iterdir():
            log = folder / "events.jsonl"
            try:
                st = log.stat()
            except OSError:
                continue
            on_disk[folder.name] = (log, st.st_size, st.st_mtime)
    known = {sid: (size, mtime) for sid, size, mtime in db.execute("SELECT id, size, mtime FROM sessions")}
    changed = 0
    db.execute("BEGIN IMMEDIATE")
    try:
        for sid in known.keys() - on_disk.keys():
            db.execute("DELETE FROM docs WHERE session = ?", (sid,))
            db.execute("DELETE FROM sessions WHERE id = ?", (sid,))
        for sid, (log, size, mtime) in on_disk.items():
            if known.get(sid) == (size, mtime):
                continue
            try:
                events, read = _read_log(log)
            except OSError:
                continue
            meta, docs = _rows(events)
            if sid in known:            # (a scan: `session` is not indexed; only for changed logs)
                db.execute("DELETE FROM docs WHERE session = ?", (sid,))
            db.executemany("INSERT INTO docs(session, seq, kind, text) VALUES (?, ?, ?, ?)",
                           [(sid, seq, kind, text) for seq, kind, text in docs])
            # The size read, not the size seen: a log that grew in between is read again next time.
            db.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (sid, meta["goal"], meta["status"], meta["started"], meta["answer"],
                        read, mtime if read == size else -1))
            changed += 1
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return changed


def refresh(root: Path) -> int:
    """Bring the index of `root` (the sessions folder) up to date; the number of sessions re-indexed."""
    root = Path(root)
    with _lock:
        db = _connect(root)
        try:
            return _sync(db, root)
        finally:
            db.close()


# ---------------------------------------------------------------- searching

def words(query: str) -> list[str]:
    """The words of a query; quotes, stars, colons and brackets are dropped, never syntax."""
    return re.findall(r"\w+", query or "")


def any_of(ws: list[str]) -> str:
    """An FTS5 expression matching a row with any of the words, each quoted (so a word such as
    NEAR, AND or OR is only a word)."""
    return " OR ".join(f'"{w}"' for w in ws)


def find(root: Path, query: str, limit: int | None = 5, exclude: str | None = None) -> list[dict]:
    """[{id, goal, status, started, answer, snippets: [str, str]}], best first. Every word must
    appear in the run (in any of its events); when no run has them all, any word will do.
    `limit` None: all matches. `exclude`: a session id left out (the run that is searching)."""
    ws = words(query)
    if not ws:
        return []
    root = Path(root)
    with _lock:
        db = _connect(root)
        try:
            _sync(db, root)
            hits = _ranked(db, ws, exclude, every=True)
            if not hits and len(ws) > 1:
                hits = _ranked(db, ws, exclude, every=False)
            hits = hits if limit is None else hits[:max(int(limit), 0)]
            return _results(db, any_of(ws), hits)
        finally:
            db.close()


def _ranked(db, ws: list[str], exclude: str | None, every: bool) -> list[tuple[str, list[int]]]:
    """[(session, [rowids of its two best rows])], best session first. A session scores by its
    best row: bm25, doubled for goal and answer rows; ties go to the session with more hits.
    `every`: only sessions holding every word, though not necessarily in one event."""
    sql = "SELECT rowid, session, kind, bm25(docs) FROM docs WHERE docs MATCH ?"
    rows = list(db.execute(sql, (any_of(ws),)))
    if every and len(ws) > 1:
        having = set.intersection(*({s for (s,) in db.execute(
            "SELECT DISTINCT session FROM docs WHERE docs MATCH ?", (f'"{w}"',))} for w in ws))
        rows = [r for r in rows if r[1] in having]
    best: dict[str, list[tuple[float, int]]] = {}
    for rowid, session, kind, score in rows:
        if session == exclude:
            continue
        best.setdefault(session, []).append((score * WEIGHT.get(kind, 1.0), rowid))
    ranked = sorted(best.items(), key=lambda kv: (min(s for s, _ in kv[1]), -len(kv[1])))
    return [(sid, [rowid for _, rowid in sorted(scored)[:2]]) for sid, scored in ranked]


def _results(db, expr: str, hits: list[tuple[str, list[int]]]) -> list[dict]:
    """The rows of `hits` with their sessions' fields and a snippet of each best row."""
    if not hits:
        return []
    rowids = [r for _, rs in hits for r in rs]
    snippets = {}
    for i in range(0, len(rowids), 500):
        part = rowids[i:i + 500]
        q = (f"SELECT rowid, snippet(docs, 3, '[', ']', '...', 16) FROM docs WHERE docs MATCH ? "
             f"AND rowid IN ({','.join('?' * len(part))})")
        snippets.update(dict(db.execute(q, (expr, *part))))
    meta = {}
    ids = [sid for sid, _ in hits]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for row in db.execute(f"SELECT id, goal, status, started, answer FROM sessions WHERE id IN "
                              f"({','.join('?' * len(part))})", part):
            meta[row[0]] = row
    out = []
    for sid, rs in hits:
        _, goal, status, started, answer = meta.get(sid, (sid, "", "", None, ""))
        out.append({"id": sid, "goal": goal, "status": status, "started": started, "answer": answer,
                    "snippets": [" ".join(snippets.get(r, "").split()) for r in rs]})
    return out
