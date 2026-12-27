"""cuse rpc: JSON lines over in-memory streams, a scripted driver, no network."""
import json
import queue
import threading
import time

from cuse import rpc
from cuse.config import Config

from .test_loop import (PLAN, Checker, Driver, Gate, Strong, add, done, reply,  # noqa: F401
                        only_core_and_test_tools)


class Inp:
    """A blocking line reader for serve(): put() lines, close() for EOF."""

    def __init__(self):
        self.q = queue.Queue()

    def send(self, **msg):
        self.q.put(json.dumps(msg) + "\n")

    def raw(self, text):
        self.q.put(text + "\n")

    def close(self):
        self.q.put(None)

    def __iter__(self):
        return self

    def __next__(self):
        line = self.q.get()
        if line is None:
            raise StopIteration
        return line


class Out:
    def __init__(self):
        self.lines, self.lock = [], threading.Lock()

    def write(self, s):
        with self.lock:
            self.lines.extend(x for x in s.split("\n") if x)

    def flush(self):
        pass

    def msgs(self):
        with self.lock:
            return [json.loads(x) for x in self.lines]

    def wait(self, pred, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            for m in self.msgs():
                if pred(m):
                    return m
            time.sleep(0.01)
        raise AssertionError(f"timed out; saw {self.msgs()}")


def start(tmp_path, driver, gate=None, seconds=None):
    cfg = Config(root=tmp_path)
    if seconds is not None:
        cfg.limits["approval_seconds"] = seconds
    inp, out = Inp(), Out()
    t = threading.Thread(target=rpc.serve, args=(inp, out), daemon=True, kwargs={
        "config": cfg, "run_kw": {"driver": driver, "gate": gate or Gate(), "checker": Checker(True),
                                  "strong": Strong(), "toolsets": ["test"]}})
    t.start()
    return inp, out, t


def ended(m):
    return m.get("event", {}).get("type") == "end"


def test_run_streams_events_and_ends(tmp_path):
    inp, out, t = start(tmp_path, Driver(reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())))
    inp.send(id=1, method="run", params={"goal": "find the answer", "workdir": str(tmp_path)})
    end = out.wait(ended)
    msgs = out.msgs()
    sid = msgs[0]["result"]["session"]
    assert msgs[0]["id"] == 1
    events = [m["event"] for m in msgs if "event" in m]
    assert all(e["session"] == sid for e in events)
    assert any(e["type"] == "tool" and e["name"] == "echo" for e in events)
    assert end["event"]["status"] == "done"
    inp.send(id=2, method="sessions")
    got = out.wait(lambda m: m.get("id") == 2)
    assert got["result"]["sessions"][0]["session"] == sid
    inp.close()
    t.join(5)
    assert not t.is_alive()


def test_approval_answered_once_runs_the_action(tmp_path):
    ran = []
    add("send", run=lambda a, c: (ran.append(1), rpc_result())[1], effect="external")
    inp, out, t = start(tmp_path, Driver(reply(PLAN), reply(("send", {"text": "hi"})), reply(done())),
                        gate=Gate({"send": "ask"}))
    inp.send(id=1, method="run", params={"goal": "g", "workdir": str(tmp_path)})
    req = out.wait(lambda m: m.get("event", {}).get("type") == "request")["event"]
    assert req["kind"] == "approval" and req["tool"] == "send" and req["session"]
    inp.send(id=2, method="answer", params={"session": req["session"], "id": req["id"], "answer": "once"})
    assert out.wait(lambda m: m.get("id") == 2)["result"] == {"ok": True}
    out.wait(ended)
    assert ran == [1]
    inp.close()
    t.join(5)


def rpc_result():
    from cuse.types import ToolResult
    return ToolResult("sent")


def test_no_answer_is_no(tmp_path):
    ran = []
    add("send", run=lambda a, c: (ran.append(1), rpc_result())[1], effect="external")
    inp, out, t = start(tmp_path, Driver(reply(PLAN), reply(("send", {"text": "hi"})), reply(done())),
                        gate=Gate({"send": "ask"}), seconds=0.3)
    inp.send(id=1, method="run", params={"goal": "g", "workdir": str(tmp_path)})
    out.wait(lambda m: m.get("event", {}).get("type") == "request")
    out.wait(ended)
    assert ran == []
    inp.close()
    t.join(5)


def test_bad_json_and_unknown_method_do_not_stop_the_server(tmp_path):
    inp, out, t = start(tmp_path, Driver())
    inp.raw("{not json")
    inp.send(id=5, method="nope")
    inp.send(id=6, method="sessions")
    assert out.wait(lambda m: m.get("id") is None and "error" in m)
    assert "unknown" in out.wait(lambda m: m.get("id") == 5)["error"]
    assert out.wait(lambda m: m.get("id") == 6)["result"] == {"sessions": []}
    inp.close()
    t.join(5)
    assert not t.is_alive()


def test_stop_cancels_a_run(tmp_path):
    gate_started = threading.Event()
    release = threading.Event()

    def slow(a, c):
        gate_started.set()
        release.wait(5)
        return rpc_result()

    add("slow", run=slow)
    inp, out, t = start(tmp_path, Driver(reply(PLAN), reply(("slow", {"text": "x"})), reply(("echo", {"text": "x"})),
                                         reply(done())))
    inp.send(id=1, method="run", params={"goal": "g", "workdir": str(tmp_path)})
    sid = out.wait(lambda m: m.get("id") == 1)["result"]["session"]
    assert gate_started.wait(5)
    inp.send(id=2, method="stop", params={"session": sid})
    out.wait(lambda m: m.get("id") == 2)
    release.set()
    end = out.wait(ended)
    assert end["event"]["status"] == "stopped"
    inp.close()
    t.join(5)


def test_a_client_may_ask_for_full_auto_only_when_the_owner_allows(tmp_path):
    inp, out, t = start(tmp_path, Driver(reply(PLAN), reply(done())))
    inp.send(id=1, method="run", params={"goal": "x", "workdir": str(tmp_path), "mode": "goal"})
    m = out.wait(lambda m: m.get("id") == 1)
    assert "program_full_auto" in m.get("error", "")
    inp.close()
    t.join(5)


def test_the_sdk_refuses_full_auto_unless_switched_on(tmp_path, monkeypatch):
    import pytest
    from cuse import sdk, loop
    monkeypatch.setattr(loop, "run", lambda goal, **kw: kw["config"].mode)
    cfg = Config(root=tmp_path)
    with pytest.raises(PermissionError, match="program_full_auto"):
        sdk.run("x", workdir=tmp_path, mode="goal", config=cfg, session=type("S", (), {})())
    with pytest.raises(PermissionError):
        sdk.device(mode="goal", config=cfg)
    cfg.limits["run.program_full_auto"] = 1
    assert sdk.run("x", workdir=tmp_path, mode="goal", config=cfg, session=type("S", (), {})()) == "goal"
    assert sdk.run("x", workdir=tmp_path, mode="edits", config=Config(root=tmp_path),
                   session=type("S", (), {})()) == "edits"
