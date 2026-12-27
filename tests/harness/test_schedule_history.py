"""The history of scheduled runs (docs/designs/scheduled-history.md): schedule.log read into
entries, sessions the log lost added, and the app's route."""
import json

from cuse import schedule
from cuse.app import server as server_module
from tests.harness.test_app_server import make  # noqa: F401

LOG = """\
2026-12-01T08:00:01 a1b2c3 started session 20261201-080001-x1 (mode ask)
session 20261201-080001-x1
goal: tidy
2026-12-01T08:00:00 this line is run output and has no id
2026-12-01T08:02:00 a1b2c3 done: tidied 4 files.
2026-12-02T08:00:00 a1b2c3 skipped: on battery
2026-12-03T08:00:01 a1b2c3 started session 20261203-080001-x2 (mode edits)
2026-12-03T08:01:00 a1b2c3 needs you: refused shell (delete: removes files); browser_open (sign-in: a login page). done: Moved 2 files.
2026-12-04T09:00:00 d4e5f6 not run: the working folder D:\\gone is not there
2026-12-05T10:00:00 auto-0a0b0c0d set off by 3 changed file(s)
2026-12-05T10:00:01 auto-0a0b0c0d started session 20261205-100001-x3 (mode ask)
2026-12-05T10:00:30 auto-0a0b0c0d error: the run failed (see above)
2026-12-06T10:00:00 auto-0a0b0c0d waits: 6 automation runs in the last hour
2026-12-07T08:00:01 a1b2c3 started session 20261207-080001-x4 (mode ask)
"""


def _session(root, sid, goal, scheduled, t, status=None):
    d = root / "runs" / "sessions" / sid
    d.mkdir(parents=True)
    lines = [{"seq": 0, "t": t, "type": "start", "goal": goal, "scheduled": scheduled}]
    if status:
        lines.append({"seq": 1, "t": t + 60, "type": "end", "status": status})
    (d / "events.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")


def _log(root, text=LOG):
    (root / "runs").mkdir(parents=True, exist_ok=True)
    (root / "runs" / "schedule.log").write_text(text, encoding="utf-8")


def test_the_log_becomes_entries(tmp_path):
    _log(tmp_path)
    h = schedule.history(tmp_path)
    assert [(e["kind"], e["id"]) for e in h] == [
        ("run", "a1b2c3"), ("skipped", "auto-0a0b0c0d"), ("run", "auto-0a0b0c0d"), ("not_run", "d4e5f6"),
        ("run", "a1b2c3"), ("skipped", "a1b2c3"), ("run", "a1b2c3")]
    newest, waits, auto, gone, refused, skip, first = h
    assert newest["status"] == "running" and newest["session"] == "20261207-080001-x4"
    assert waits["reason"] == "6 automation runs in the last hour"
    assert auto["status"] == "error" and auto["trigger"] == "Set off by 3 changed files"
    assert gone["reason"].startswith("the working folder")
    assert refused["status"] == "done" and refused["answer"] == "Moved 2 files." and refused["mode"] == "edits"
    assert refused["refused"] == ["shell (delete: removes files)", "browser_open (sign-in: a login page)"]
    assert skip["reason"] == "on battery"
    assert first["status"] == "done" and first["answer"] == "tidied 4 files." and first["ended"] == "2026-12-01T08:02:00"


def test_sessions_fill_in_what_the_log_lost(tmp_path):
    _log(tmp_path)
    _session(tmp_path, "20261207-080001-x4", "tidy", "a1b2c3", 1_765_000_000, status="gave_up")
    _session(tmp_path, "20261130-080001-x0", "old one", "ffeedd", 1_764_000_000, status="done")
    _session(tmp_path, "20261130-090000-y0", "not scheduled", None, 1_764_000_100, status="done")
    h = schedule.history(tmp_path)
    assert h[0]["status"] == "gave_up"                                  # the open run closed by its session
    lost = [e for e in h if e["id"] == "ffeedd"]
    assert len(lost) == 1 and lost[0]["session"] == "20261130-080001-x0" and lost[0]["status"] == "done"
    assert not any(e.get("session") == "20261130-090000-y0" for e in h)


def test_no_log_no_history(tmp_path):
    assert schedule.history(tmp_path) == []


def test_the_route_names_goals_and_gone_schedules(make, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server_module, "SCHEDULE_SYSTEM", False)
    c = make()
    root = c.app.config().root
    sid = c.call("POST", "/api/schedules", {"goal": "tidy downloads", "every": "day", "at": "08:00"})[1]["id"]
    _log(root, f"2026-12-07T08:00:00 {sid} skipped: on battery\n"
               f"2026-12-06T08:00:00 abcdef started session 20261206-080000-z1 (mode ask)\n"
               f"2026-12-06T08:01:00 abcdef done: ok\n")
    status, body, _ = c.call("GET", "/api/schedule-history")
    assert status == 200
    live, gone = body["entries"]
    assert live["goal"] == "tidy downloads" and live["source"] == "schedule"
    assert gone["source"] == "gone" and body["sources"]["abcdef"]["kind"] == "gone"
    assert body["sources"][sid]["when"] == "every day at 08:00"
