"""task_wait (agents-next.md 1): wait for tasks instead of polling. No network."""
import threading
import time

from cuse.tools import tasks

from .test_tasks import _hold, fake_ctx


def _start(ctx, monkeypatch, n=2):
    started = threading.Event()
    _hold(monkeypatch, started)
    for i in range(n):
        assert tasks.task_start({"task": f"t{i}", "budget": {"tokens": 10, "seconds": 10}}, ctx).ok
    started.wait(2)
    return tasks.board(ctx)


def _ctx(tmp_path):
    return fake_ctx(tmp_path, left={"tokens": 1000, "seconds": 100})


def test_any_returns_when_one_ends(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path)
    b = _start(ctx, monkeypatch)
    threading.Timer(0.3, lambda: b.tasks[1]["_stop"].set()).start()
    t0 = time.monotonic()
    r = tasks.task_wait({"mode": "any", "seconds": 10}, ctx)
    assert r.data["why"] == "ended" and time.monotonic() - t0 < 5
    assert r.data["states"][1] == "cancelled" and r.data["states"][2] != "cancelled"
    tasks.cancel_all(ctx)
    for t in b.tasks.values():
        t["_thread"].join(3)


def test_all_waits_for_every_one(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path)
    b = _start(ctx, monkeypatch)
    threading.Timer(0.2, lambda: b.tasks[1]["_stop"].set()).start()
    threading.Timer(0.8, lambda: b.tasks[2]["_stop"].set()).start()
    r = tasks.task_wait({"ids": [1, 2], "mode": "all", "seconds": 10}, ctx)
    assert r.data["why"] == "ended" and set(r.data["states"].values()) == {"cancelled"}
    assert "Every task" in r.text


def test_time_runs_out_and_nothing_is_consumed(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path)
    b = _start(ctx, monkeypatch, n=1)
    ctx.state["inbox"].put(("task 9", "an old report"))       # already there: not a new message
    r = tasks.task_wait({"seconds": 1}, ctx)
    assert r.data["why"] == "time" and "still running" in r.text
    assert ctx.state["inbox"].qsize() == 1                      # read_inbox still gets it
    tasks.cancel_all(ctx)
    b.tasks[1]["_thread"].join(3)


def test_a_message_returns_at_once(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path)
    b = _start(ctx, monkeypatch, n=1)
    threading.Timer(0.3, lambda: ctx.state["inbox"].put(("task 1", "half done"))).start()
    r = tasks.task_wait({"seconds": 10}, ctx)
    assert r.data["why"] == "message"
    tasks.cancel_all(ctx)
    b.tasks[1]["_thread"].join(3)


def test_a_stop_returns_and_no_task_needs_no_wait(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path)
    assert "nothing to wait for" in tasks.task_wait({}, ctx).text
    b = _start(ctx, monkeypatch, n=1)
    threading.Timer(0.2, ctx.cancel.set).start()
    assert tasks.task_wait({"seconds": 10}, ctx).data["why"] == "stopped"
    assert not tasks.task_wait({"ids": [7]}, ctx).ok
    assert not tasks.task_wait({"mode": "some"}, ctx).ok
    tasks.cancel_all(ctx)
    b.tasks[1]["_thread"].join(3)


def test_seconds_are_capped():
    assert tasks.WAIT_MOST == 600 and tasks.WAIT_DEFAULT == 60
