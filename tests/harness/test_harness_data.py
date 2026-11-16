"""cuse/app/harness_data.py and the /api/harness routes, on fixture logs and result files."""
import json
import time

import pytest

from cuse.app import harness_data
from tests.harness.test_app_runs import only_core_and_test_tools  # noqa: F401
from tests.harness.test_app_server import make  # noqa: F401

TASKS = '''
[[task]]
id = "f1"
set = "files"
goal = "write a file"
[[task]]
id = "f2"
set = "files"
goal = "read a file"
[[task]]
id = "w1"
set = "web"
goal = "open a page"
fixture = "shop"
'''


def row(task, set_, passed, status="done", seconds=10.0, cost=0.01, steps=4):
    return {"task": task, "set": set_, "repeat": 1, "status": status, "passed": passed, "verified": "yes",
            "steps": steps, "seconds": seconds, "prompt": 100, "cached": 0, "completion": 10,
            "cache_hit": 0.0, "cost": cost, "session": "s", "answer": "", "asked": [], "reason": "", "workdir": ""}


@pytest.fixture
def bench(tmp_path, monkeypatch):
    tasks = tmp_path / "bench" / "harness_tasks.toml"
    tasks.parent.mkdir()
    tasks.write_text(TASKS, encoding="utf-8")
    results = tmp_path / "runs" / "bench_harness"
    for stamp, rows in (("20261110-100000", [row("f1", "files", True), row("f2", "files", True)]),
                        ("20261112-100000", [row("f1", "files", True), row("f2", "files", False, seconds=30),
                                             row("w1", "web", None, status="skipped")])):
        (results / stamp).mkdir(parents=True)
        (results / stamp / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n",
                                                       encoding="utf-8")
    monkeypatch.setattr(harness_data, "_tasks_file", lambda: tasks)
    monkeypatch.setattr(harness_data, "_results_root", lambda: results)
    return tmp_path


def session(root, sid, *events):
    d = root / "runs" / "sessions" / sid
    d.mkdir(parents=True)
    lines = [{"seq": 0, "t": time.time(), "type": "start", "goal": "g"}]
    lines += [{"seq": i + 1, **e} for i, e in enumerate(events)]
    (d / "events.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")


def test_runs_and_one_run_and_compare(make, bench):
    c = make()
    runs = c.call("GET", "/api/harness/runs")[1]
    assert [r["id"] for r in runs["runs"]] == ["20261112-100000", "20261110-100000"]
    latest = runs["runs"][0]
    assert (latest["tasks"], latest["ran"], latest["passed"], latest["pass_rate"]) == (3, 2, 1, 0.5)
    assert latest["false_claim_rate"] == 0.5 and latest["median_seconds"] == 20.0 and latest["date"] == "2026-11-12 10:00:00"
    one = c.call("GET", "/api/harness/runs/20261112-100000")[1]
    assert [r["task"] for r in one["rows"]] == ["f1", "f2", "w1"]
    assert c.call("GET", "/api/harness/runs/..%2f..")[0] == 404
    assert c.call("GET", "/api/harness/runs/20991231-000000")[0] == 404
    diff = c.call("GET", "/api/harness/compare?a=20261110-100000&b=20261112-100000")[1]
    assert [d["task"] for d in diff["changed"]] == ["f2", "w1"]
    assert diff["changed"][0]["a"]["passed"] is True and diff["changed"][0]["b"]["passed"] is False
    assert diff["changed"][1]["a"] is None
    assert c.call("GET", "/api/harness/compare?a=20261110-100000")[0] == 400


def test_suites_show_counts_and_last_result_and_run_asks_nothing_itself(make, bench):
    c = make()
    started = []

    class Proc:
        pid = 4242

        def poll(self):
            return None
    c.app.launch = lambda cmd, cwd: started.append(cmd) or Proc()
    data = c.call("GET", "/api/harness/suites")[1]
    by = {s["name"]: s for s in data["suites"]}
    assert by["files"]["count"] == 2 and by["files"]["last"]["id"] == "20261112-100000"
    assert by["files"]["last"]["passed"] == 1 and by["files"]["estimate"] == 0.02
    assert by["web"]["browser"] is True and by["files"]["browser"] is False
    assert c.call("POST", "/api/harness/suites/nope/run")[0] == 404
    status, body, _ = c.call("POST", "/api/harness/suites/files/run")
    assert status == 202 and body["pid"] == 4242 and started[0][-2:] == ["--set", "files"]
    assert c.call("POST", "/api/harness/suites/files/run")[0] == 409        # one at a time
    assert c.call("GET", "/api/harness/suites")[1]["running"] is True


def test_no_bench_folder_is_said_in_one_line(make, tmp_path, monkeypatch):
    monkeypatch.setattr(harness_data, "_tasks_file", lambda: tmp_path / "none.toml")
    monkeypatch.setattr(harness_data, "_results_root", lambda: tmp_path / "none")
    c = make()
    assert "no bench folder" in c.call("GET", "/api/harness/suites")[1]["note"]
    assert "no bench folder" in c.call("GET", "/api/harness/runs")[1]["note"]
    assert c.call("GET", "/api/harness/overview")[1]["total"] == 0


def test_overview_from_session_ends_and_the_gates(make, bench):
    now = time.time()
    session(bench, "a", {"t": now, "type": "end", "status": "done", "verified": "yes", "seconds": 10, "usage": {"cost": 0.02}})
    session(bench, "b", {"t": now, "type": "verify", "ok": False},
            {"t": now, "type": "end", "status": "gave_up", "verified": "", "seconds": 30, "usage": {"cost": 0.04}})
    session(bench, "c", {"t": now - 90 * 86400, "type": "end", "status": "done", "seconds": 5})   # too old
    session(bench, "d")                                                                              # no end
    (bench / "cuse.toml").write_text("[harness.gates]\npass_rate = 0.8\nmedian_seconds = 60\n", encoding="utf-8")
    c = make()
    o = c.call("GET", "/api/harness/overview?days=30")[1]
    assert (o["total"], o["done"], o["verified"], o["refused"], o["pass_rate"]) == (2, 1, 1, 1, 0.5)
    assert o["median_seconds"] == 20.0 and o["median_cost"] == 0.03
    assert sum(d["runs"] for d in o["trend"]) == 2
    gates = {g["key"]: g for g in o["gates"]["rows"]}
    assert set(gates) == {"pass_rate", "median_seconds"} and o["gates"]["run"] == "20261112-100000"
    assert gates["pass_rate"]["ok"] is False and gates["median_seconds"]["ok"] is True
    assert c.call("GET", "/api/harness/overview?days=x")[0] == 400
