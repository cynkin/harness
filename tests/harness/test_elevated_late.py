"""Issue 80: an answer that comes after its call stopped waiting is never given to the next call."""
import contextlib
import threading
import time
from multiprocessing import Pipe

import pytest

from cuse import elevated


def _worker(monkeypatch, conn, wait):
    monkeypatch.setattr(elevated, "_lim", lambda key, config=None: wait)
    line = elevated.Worker.__new__(elevated.Worker)
    line.conn, line.proc = conn, None
    return line, lambda n: line.call({"op": "read", "n": n})


def _helper(monkeypatch, conn, wait):
    monkeypatch.setattr(elevated, "LATE", wait)     # its wait is the call's own time and this margin
    line = elevated.Helper(".")
    line.conn = conn
    return line, lambda n: line.device({"op": "read", "n": n}, timeout=0)


def _helper_run(monkeypatch, conn, wait):
    line, _ = _helper(monkeypatch, conn, wait)
    monkeypatch.setattr(line, "_limit", lambda key: 0)
    return line, lambda n: line.run(n, ".")


@pytest.fixture(params=[_worker, _helper, _helper_run])
def side(request, monkeypatch):
    ours, theirs = Pipe()
    line, call = request.param(monkeypatch, ours, 0.4)
    yield line, call, theirs
    ours.close()
    theirs.close()


def _n(msg):
    return msg.get("n", msg.get("command"))


def _answers(theirs, count, got):
    """The other end: one answer for each call, in order."""
    def work():
        for _ in range(count):
            msg = theirs.recv()
            got.append(_n(msg))
            theirs.send({"ok": True, "text": f"answer {_n(msg)}"})
    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t


def test_a_late_answer_is_not_the_next_calls(side):
    _, call, theirs = side
    first = call("1")
    assert not first["ok"] and "look before" in first["text"]
    got = []
    t = _answers(theirs, 2, got)                    # the first answer comes now, too late
    assert call("2")["text"] == "answer 2"
    t.join(5)
    assert got == ["1", "2"]
    _answers(theirs, 1, got)
    assert call("3")["text"] == "answer 3"          # and in step from then on


def test_while_the_old_call_runs_nothing_more_is_sent(side):
    _, call, theirs = side
    call("1")
    t0 = time.monotonic()
    for n in ("2", "3"):
        busy = call(n)
        assert not busy["ok"] and "was not done" in busy["text"]
    assert time.monotonic() - t0 < 2
    assert _n(theirs.recv()) == "1" and not theirs.poll(0.05)
    theirs.send({"ok": True, "text": "answer 1"})
    _answers(theirs, 1, [])
    assert call("4")["text"] == "answer 4"


def test_the_other_end_gone_while_an_answer_is_owed(side):
    line, call, theirs = side
    call("1")
    theirs.close()
    assert "ended" in call("2")["text"]
    assert line.conn is None and not line.owed      # a new connection owes nothing


def _late_then(theirs, old_after, own_after):
    """The old answer after `old_after` seconds, the next call's `own_after` seconds after it came."""
    def work():
        time.sleep(old_after)
        theirs.recv()
        theirs.send({"ok": True, "text": "old"})
        theirs.recv()
        time.sleep(own_after)
        with contextlib.suppress(OSError):          # the test may be over
            theirs.send({"ok": True, "text": "own"})
    threading.Thread(target=work, daemon=True).start()


@pytest.mark.parametrize("call", [lambda h: h.run("x", ".", 1), lambda h: h.device({"op": "read"}, timeout=1)])
def test_waiting_for_the_old_answer_does_not_shorten_the_helpers_own_time(monkeypatch, call):
    ours, theirs = Pipe()
    line, first = _helper(monkeypatch, ours, 0.6)
    monkeypatch.setattr(line, "_limit", lambda key: 1)
    first("1")
    _late_then(theirs, 0.4, 1.3)                    # 1.3 of the 1.6 seconds a call has, counted from when it is sent
    assert call(line)["text"] == "own" and not line.owed


def test_the_worker_never_takes_longer_than_the_helper_allows(monkeypatch):
    ours, theirs = Pipe()
    _, call = _worker(monkeypatch, ours, 1.0)
    call("1")
    _late_then(theirs, 0.4, 5)
    t0 = time.monotonic()
    got = call("2")
    assert got["refusal"] == "timeout" and "look before" in got["text"]
    assert time.monotonic() - t0 < 1.3


def test_the_wait_for_an_old_answer_is_short(monkeypatch):
    ours, theirs = Pipe()
    _, call = _worker(monkeypatch, ours, 0.2)
    call("1")
    monkeypatch.setattr(elevated, "_lim", lambda key, config=None: 60)
    monkeypatch.setattr(elevated, "LATE", 0.3)
    t0 = time.monotonic()
    assert call("2")["refusal"] == "timeout"
    assert time.monotonic() - t0 < 5


def test_an_answer_that_cannot_be_read_ends_the_connection(side):
    line, call, theirs = side
    call("1")
    theirs.send_bytes(b"junk")
    assert "ended" in call("2")["text"]
    assert line.conn is None and not line.owed


def test_a_stopped_helper_owes_nothing(side):
    line, call, _ = side
    call("1")
    line.stop()
    assert line.conn is None and not line.owed


def test_a_call_that_was_never_sent_says_so_to_the_log(side):
    _, call, _ = side
    assert not call("1").get("refused")             # it may be done
    assert call("2")["refused"] is True             # it was not
