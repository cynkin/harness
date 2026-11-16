"""cuse/search.py and the session_search tool (docs/designs/session-search.md)."""
import json
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from cuse import search
from cuse.config import Config
from cuse.session import Session
from cuse.tools import memory  # noqa: F401  (registers session_search)
from cuse.tools import registry
from cuse.types import Context


def make_session(root: Path, goal: str, *, say: str = "", call: tuple = (), result: str = "",
                 answer: str | None = None, status: str = "done", later_user: str = "") -> Session:
    s = Session.new(goal, root=root)
    s.append("system", content="You are an agent.")
    s.append("user", content=f"Goal: {goal}\nSkills: merge-csv, tidy-folders, everything-else")
    if say or call:
        message = {"role": "assistant", "content": say}
        if call:
            message["tool_calls"] = [{"id": "c1", "type": "function", "function": {
                "name": call[0], "arguments": json.dumps(call[1])}}]
        s.append("assistant", message=message, model="m", seconds=0.1, usage={})
    if call:
        s.append("tool", call_id="c1", name=call[0], args=call[1], content=result, ok=True)
    s.append("reminder", kinds=["plan"], content="Reminder: zeppelin plan")
    if later_user:
        s.append("user", content=later_user, from_person=True)
    if answer is not None:
        s.append("end", status=status, answer=answer, steps=2, seconds=1, usage={}, verified="")
    return s


@pytest.fixture
def root(tmp_path):
    return tmp_path / "sessions"


def ids(hits):
    return [h["id"] for h in hits]


def test_index_and_find_each_kind(root):
    a = make_session(root, "join orders with customers", say="I will read the files",
                     call=("read_file", {"path": "orders.csv"}), result="id,total\n1,quokka",
                     answer="Saved orders_full.csv")
    b = make_session(root, "tidy the inbox folder", later_user="also the attic please",
                     answer="Sorted 12 files")
    assert search.refresh(root) == 2
    assert search.refresh(root) == 0                    # nothing changed: nothing re-indexed
    assert ids(search.find(root, "customers")) == [a.id]          # goal
    assert ids(search.find(root, "read the files")) == [a.id]     # say
    assert ids(search.find(root, "orders.csv")) == [a.id]         # call arguments
    assert ids(search.find(root, "quokka")) == [a.id]             # result
    assert ids(search.find(root, "attic")) == [b.id]              # a later user message
    assert ids(search.find(root, "sorted")) == [b.id]             # answer
    hit = search.find(root, "quokka")[0]
    assert hit["goal"] == "join orders with customers" and hit["status"] == "done"
    assert hit["answer"] == "Saved orders_full.csv" and hit["started"] > 1.7e9
    assert any("[quokka]" in s for s in hit["snippets"])


def test_not_indexed_reminders_and_the_goal_message(root):
    make_session(root, "anything", answer="ok")
    assert search.find(root, "zeppelin") == []         # a reminder
    assert search.find(root, "everything-else") == []  # the skills index in the goal message


def test_reindex_after_the_log_grows(root):
    s = make_session(root, "count the errors in app.log")
    assert search.find(root, "walrus") == []
    hit = search.find(root, "errors")[0]
    assert hit["status"] == "unfinished"               # still running: indexed as far as it got
    s.append("tool", call_id="x", name="read_file", args={}, content="E42 walrus overflow", ok=True)
    s.append("end", status="done", answer="E42: 3", steps=1, seconds=1, usage={}, verified="")
    assert search.refresh(root) == 1
    hit = search.find(root, "walrus")[0]
    assert hit["id"] == s.id and hit["status"] == "done" and hit["answer"] == "E42: 3"


def test_a_log_cut_short_is_read_again(root):
    s = make_session(root, "half written", answer="ok")
    with open(s.dir / "events.jsonl", "a", encoding="utf-8") as f:
        f.write('{"seq": 99, "type": "tool", "content": "narwhal')       # a crash mid-line
    assert search.find(root, "narwhal") == []
    with open(s.dir / "events.jsonl", "a", encoding="utf-8") as f:
        f.write('"}\n')
    assert ids(search.find(root, "narwhal")) == [s.id]


def test_a_deleted_session_leaves_the_index(root):
    a = make_session(root, "keep this pelican run", answer="ok")
    b = make_session(root, "drop this pelican run", answer="ok")
    assert set(ids(search.find(root, "pelican"))) == {a.id, b.id}
    shutil.rmtree(b.dir)
    assert ids(search.find(root, "pelican")) == [a.id]
    db = sqlite3.connect(root / search.INDEX)
    assert db.execute("SELECT count(*) FROM docs WHERE session = ?", (b.id,)).fetchone() == (0,)
    db.close()


@pytest.mark.parametrize("query", ['"', '"pelican', "pelican*", "goal:pelican", "pelican NEAR run",
                                   "NEAR(pelican run)", "pelican AND", "OR", "-pelican", "^pelican",
                                   "pelican)", "{goal}: x", "'; DROP TABLE docs; --", "", "   ", "***"])
def test_hostile_queries_are_words(root, query):
    make_session(root, "the pelican run", answer="ok")
    hits = search.find(root, query)                    # never raises
    assert isinstance(hits, list)
    if "pelican" in query:
        assert len(hits) == 1
    assert search.find(root, "pelican")                # the index is intact


def test_all_words_first_then_any(root):
    both = make_session(root, "merge invoices", answer="merged the spreadsheet")
    one = make_session(root, "merge folders", answer="ok")
    assert ids(search.find(root, "merge spreadsheet")) == [both.id]   # every word, across events
    assert set(ids(search.find(root, "merge nothinglikethis"))) == {both.id, one.id}   # no run has both


def test_ranking_goal_and_answer_count_double(root):
    in_result = make_session(root, "read a report", call=("read_file", {"path": "r.txt"}),
                             result="lots of words and then the capybara figure", answer="done")
    in_goal = make_session(root, "find the capybara figure", answer="done")
    in_answer = make_session(root, "read another report", answer="the capybara figure is 7")
    got = ids(search.find(root, "capybara"))
    assert got[-1] == in_result.id and set(got[:2]) == {in_goal.id, in_answer.id}


def test_porter_stemming(root):
    s = make_session(root, "rename the photos", answer="renamed 4 photos")
    assert ids(search.find(root, "renaming photo")) == [s.id]


def test_limit_and_all(root):
    for i in range(7):
        make_session(root, f"heron task {i}", answer="ok")
    assert len(search.find(root, "heron")) == 5
    assert len(search.find(root, "heron", limit=2)) == 2
    assert len(search.find(root, "heron", limit=None)) == 7


def test_a_damaged_index_is_rebuilt(root):
    s = make_session(root, "the ibis run", answer="ok")
    root.mkdir(parents=True, exist_ok=True)
    (root / search.INDEX).write_bytes(b"this is not a database" * 100)
    assert ids(search.find(root, "ibis")) == [s.id]


def test_searches_from_threads_at_once(root):
    for i in range(20):
        make_session(root, f"egret job {i}", answer="ok")
    errors, counts = [], []

    def go():
        try:
            counts.append(len(search.find(root, "egret", limit=None)))
        except Exception as e:      # pragma: no cover - the failure is the assertion
            errors.append(e)
    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and counts == [20] * 6


# ---- the tool --------------------------------------------------------------------------------

def tool_ctx(home: Path, session: Session):
    cfg = Config(root=home)
    return Context(goal="g", session=session, workdir=home, config=cfg, cancel=threading.Event(),
                   state={}, gate=None, approver=None)


def test_session_search_tool_leaves_out_the_current_session(tmp_path):
    root = tmp_path / "runs" / "sessions"
    past = make_session(root, "work out the flamingo budget total", answer="The total is 4,210.50")
    current = make_session(root, "what was the flamingo budget total?")
    tool = registry.get("session_search")
    assert tool.toolset == "memory" and tool.effect == "read" and tool.parallel_safe
    r = tool.run({"query": "flamingo budget", "limit": 5}, tool_ctx(tmp_path, current))
    assert r.ok and past.id in r.text and current.id not in r.text
    assert "4,210.50" in r.text and "goal: work out the flamingo budget total" in r.text
    assert r.text.rstrip().endswith(memory.PAST_RUNS_NOTE)


def test_session_search_tool_nothing_found_and_no_words(tmp_path):
    current = make_session(tmp_path / "runs" / "sessions", "alone")
    tool = registry.get("session_search")
    r = tool.run({"query": "okapi", "limit": 5}, tool_ctx(tmp_path, current))
    assert r.ok and "No past run" in r.text
    r = tool.run({"query": "***", "limit": 5}, tool_ctx(tmp_path, current))
    assert not r.ok


def test_session_search_tool_answer_cut_to_300(tmp_path):
    root = tmp_path / "runs" / "sessions"
    make_session(root, "long answer gnu", answer="gnu " + "x" * 1000)
    current = make_session(root, "now")
    r = registry.get("session_search").run({"query": "gnu", "limit": 1}, tool_ctx(tmp_path, current))
    line = next(l for l in r.text.splitlines() if l.startswith("answer: "))
    assert len(line) <= len("answer: ") + 303


# ---- timing ----------------------------------------------------------------------------------

def _write_fake_sessions(root: Path, n: int) -> None:
    """n sessions of about 25 events each, written straight to disk (fast)."""
    words = ("invoice report folder photo csv merge rename budget total errors log customer order "
             "download table chart summary backup archive music duplicate").split()
    for i in range(n):
        d = root / f"20260101-000000-{i:06d}-abcd"
        d.mkdir(parents=True)
        events = [{"seq": 0, "t": 1.7e9 + i, "type": "start", "goal": f"task {i}: {words[i % 20]} {words[(i * 7) % 20]}"},
                  {"seq": 1, "t": 0, "type": "system", "content": "sys"},
                  {"seq": 2, "t": 0, "type": "user", "content": "goal message"}]
        for k in range(10):
            w = words[(i + k) % 20]
            events.append({"seq": len(events), "t": 0, "type": "assistant", "message": {
                "role": "assistant", "content": f"Now I {w} the {words[k]} files",
                "tool_calls": [{"id": f"c{k}", "type": "function",
                                "function": {"name": "read_file", "arguments": json.dumps({"path": f"{w}_{k}.txt"})}}]}})
            events.append({"seq": len(events), "t": 0, "type": "tool", "call_id": f"c{k}",
                           "content": (f"line {w} {words[(k * 3) % 20]} value {i * k} " * 60)[:2500]})
        events.append({"seq": len(events), "t": 0, "type": "end", "status": "done",
                       "answer": f"Finished {words[i % 20]} with total {i}"})
        (d / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")


def test_500_sessions_index_under_10s_and_search_under_200ms(tmp_path):
    root = tmp_path / "sessions"
    _write_fake_sessions(root, 500)
    started = time.perf_counter()
    assert search.refresh(root) == 500
    index_seconds = time.perf_counter() - started
    times = []
    for q in ("budget total", "rename photo", "customer order csv", "merge", "nothing-like-this zz"):
        started = time.perf_counter()
        search.find(root, q)
        times.append(time.perf_counter() - started)
    started = time.perf_counter()
    everything = search.find(root, "files", limit=None)         # the app's case: all matches
    all_seconds = time.perf_counter() - started
    print(f"\nindex 500: {index_seconds:.2f}s; searches: {', '.join(f'{t * 1000:.0f}ms' for t in times)}; "
          f"all {len(everything)} matches: {all_seconds * 1000:.0f}ms")
    assert index_seconds < 10
    assert max(times) < 0.2
    assert len(everything) == 500


# ---- the app's list ----------------------------------------------------------------------------

class FakeRuns:
    def __init__(self, root):
        self.root, self.listed = root, []

    def list(self, q=""):
        self.listed.append(q)
        return [{"id": "by-goal", "goal": q}]

    def summary(self, sid):
        return {"id": sid, "goal": "from summary", "status": "done"}


def test_api_sessions_q_uses_the_index_then_falls_back(root, monkeypatch):
    from cuse.app import server
    hit = make_session(root, "plain goal", answer="the albatross count is 9")
    make_session(root, "other", answer="nothing")
    app = type("A", (), {"runs": FakeRuns(root)})()
    rows = server.sessions(app, query={"q": ["albatross"]})
    assert [r["id"] for r in rows] == [hit.id] and rows[0]["snippets"] and app.runs.listed == []
    assert server.sessions(app, query={}) == [{"id": "by-goal", "goal": ""}]

    def broken(*a, **k):
        raise sqlite3.OperationalError("no such module: fts5")
    monkeypatch.setattr(search, "find", broken)
    assert server.sessions(app, query={"q": ["plain"]}) == [{"id": "by-goal", "goal": "plain"}]
