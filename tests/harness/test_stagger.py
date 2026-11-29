"""Prefix stagger (docs/designs/next-batch.md, section 4): fresh siblings with the same model wait
for the first one's first reply (or the cap). Fakes only: loop.run and prepare are patched."""
import threading
import time
import types

import pytest

from cuse import loop
from cuse.config import Config
from cuse.tools import agents
from cuse.types import Context


def make_ctx(tmp_path, seconds=5):
    cfg = Config(root=tmp_path)
    cfg.limits["agents.stagger_seconds"] = seconds
    cfg.limits["agents.at_once"] = 3
    return Context(goal="g", session=None, workdir=tmp_path, config=cfg)


def fake_prepare(counter=[0]):
    def prep(args, ctx, limits=None, kind="delegate"):
        n = int(args["n"])
        session = types.SimpleNamespace(listener=None)
        kwargs = {"config": ctx.config, "session": session, "state": {}}
        return {"n": n, "path": "p", "session_id": f"s{n}", "agent": None, "role": args.get("role", "driver"),
                "task": f"t{n}", "kwargs": kwargs, "branch": ""}
    return prep


def outcome():
    return types.SimpleNamespace(answer="ok", status="done", steps=1, usage=None, verified=None)


def run_three(ctx, monkeypatch, fake_run, args=None):
    monkeypatch.setattr(agents, "prepare", fake_prepare())
    monkeypatch.setattr(agents, "budget", lambda ctx, *a, **k: {})
    monkeypatch.setattr(loop, "run", fake_run)
    threads = []
    for n in (1, 2, 3):
        t = threading.Thread(target=agents.delegate, args=({"n": n, **(args or {})}, ctx))
        threads.append(t)
        t.start()
        time.sleep(0.15 if n == 1 else 0.02)     # child 1 is the first to ask
    return threads


def test_children_two_and_three_begin_after_first_token(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    log, lock = [], threading.Lock()

    def fake_run(task, cancel=None, **kw):
        with lock:
            log.append(("start", task))
        if task == "t1":
            time.sleep(0.5)
            with lock:
                log.append(("token", task))
            kw["state"]["on_delta"]("x")        # the first piece of the first reply
            time.sleep(0.3)
        return outcome()

    for t in run_three(ctx, monkeypatch, fake_run):
        t.join(10)
    order = [e for e in log]
    assert order[0] == ("start", "t1") and order[1] == ("token", "t1")
    assert {order[2], order[3]} == {("start", "t2"), ("start", "t3")}


def test_a_log_event_also_counts_as_first_reply(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    started = {}

    def fake_run(task, cancel=None, **kw):
        started[task] = time.monotonic()
        if task == "t1":
            time.sleep(0.4)
            kw["session"].listener({"type": "assistant"})   # a driver that does not stream
            time.sleep(0.4)
        return outcome()

    for t in run_three(ctx, monkeypatch, fake_run):
        t.join(10)
    assert started["t2"] - started["t1"] >= 0.35 and started["t3"] - started["t1"] >= 0.35
    assert started["t2"] - started["t1"] < 0.8


def test_a_child_that_fails_before_its_reply_frees_the_others(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path, seconds=30)
    started = {}

    def fake_run(task, cancel=None, **kw):
        started[task] = time.monotonic()
        if task == "t1":
            time.sleep(0.3)
            raise RuntimeError("no model")
        return outcome()

    threads = run_three(ctx, monkeypatch, fake_run)
    t0 = time.monotonic()
    for t in threads:
        t.join(10) if t.is_alive() else None
    assert time.monotonic() - t0 < 5
    assert "t2" in started and "t3" in started


def test_the_wait_never_exceeds_the_cap(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path, seconds=1)
    started, gate = {}, threading.Event()

    def fake_run(task, cancel=None, **kw):
        started[task] = time.monotonic()
        if task == "t1":
            gate.wait(5)                        # never replies within the cap
        return outcome()

    threads = run_three(ctx, monkeypatch, fake_run)
    time.sleep(2.0)
    assert "t2" in started and "t3" in started
    assert 0.9 <= started["t2"] - started["t1"] < 1.6
    gate.set()
    for t in threads:
        t.join(5)


def test_off_when_zero_and_forks_and_other_models_do_not_wait(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path, seconds=0)
    first = {"kwargs": {"config": ctx.config, "session": None, "state": {}}, "role": "driver", "agent": None}
    assert agents.stagger_start(ctx, first)() is None and "stagger_lead" not in ctx.state
    ctx = make_ctx(tmp_path, seconds=5)
    fork = {"kwargs": {"config": ctx.config, "session": None, "state": {}, "fork_of": object()}, "role": "driver"}
    agents.stagger_start(ctx, fork)
    assert "stagger_lead" not in ctx.state
    a = {"kwargs": {"config": ctx.config, "session": None, "state": {}}, "role": "driver", "agent": None}
    b = {"kwargs": {"config": ctx.config, "session": None, "state": {}}, "role": "helper", "agent": None}
    agents.stagger_start(ctx, a)
    t0 = time.monotonic()
    agents.stagger_start(ctx, b)                # another model: starts at once
    assert time.monotonic() - t0 < 0.5


def test_waiting_respects_cancel(tmp_path):
    ctx = make_ctx(tmp_path, seconds=30)
    a = {"kwargs": {"config": ctx.config, "session": None, "state": {}}, "role": "driver", "agent": None}
    agents.stagger_start(ctx, a)
    b = {"kwargs": {"config": ctx.config, "session": None, "state": {}}, "role": "driver", "agent": None}
    threading.Timer(0.3, ctx.cancel.set).start()
    t0 = time.monotonic()
    agents.stagger_start(ctx, b)
    assert time.monotonic() - t0 < 3
