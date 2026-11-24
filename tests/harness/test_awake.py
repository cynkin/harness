"""Keep the PC awake while a run works, and a run clock that stops in standby (keep-awake.md)."""
import time

from cuse import awake, loop
from cuse.session import Session

from .test_loop import PLAN, done, go, only_core_and_test_tools, reply  # noqa: F401


def test_holds_are_counted_into_one_request(monkeypatch):
    made, cleared = [], []
    monkeypatch.setattr(awake, "_make", lambda: made.append(1) or 1234)
    monkeypatch.setattr(awake, "_clear", lambda h: cleared.append(h))
    with awake.hold():
        with awake.hold():
            assert awake.holding()
        assert awake.holding() and not cleared
    assert made == [1] and cleared == [1234] and not awake.holding()


def test_off_makes_no_request(monkeypatch):
    monkeypatch.setattr(awake, "_make", lambda: (_ for _ in ()).throw(AssertionError("made")))
    with awake.hold(False):
        assert not awake.holding()


def test_a_failing_windows_call_does_not_raise(monkeypatch):
    monkeypatch.setattr(awake, "_kernel32", lambda: object())     # every call on it fails
    with awake.hold():
        pass
    assert isinstance(awake.clock(), float)


def test_the_real_request_is_made_and_cleared():
    with awake.hold():
        inside = awake.holding()
    assert not awake.holding()
    assert inside or awake._kernel32() is None


def test_the_clock_moves_forward():
    a = awake.clock()
    time.sleep(0.05)
    assert awake.clock() > a


def test_a_run_holds_while_it_works_and_reports_sleep(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(awake, "_make", lambda: 1)
    monkeypatch.setattr(awake, "_clear", lambda h: None)
    shift = {"wall": 0.0}
    real_time = time.time
    monkeypatch.setattr(loop.time, "time", lambda: real_time() + shift["wall"])

    def look(a, c):
        seen.append(awake.holding())
        shift["wall"] = 3600.0          # an hour of standby: the wall clock jumps, the awake one does not
        from cuse.types import ToolResult
        return ToolResult("ok")
    from .test_loop import add
    add("look", run=look)
    out, _, s = go(tmp_path, reply(PLAN), reply(("look", {"text": "x"})), reply(done()))
    end = next(e for e in s.events() if e["type"] == "end")
    assert seen == [True] and not awake.holding()
    assert end["seconds"] < 60 and end["slept"] >= 3500


def test_keep_awake_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.setattr(awake, "_make", lambda: (_ for _ in ()).throw(AssertionError("made")))
    out, _, _ = go(tmp_path, reply(PLAN), reply(done()), limits={"keep_awake": 0})
    assert out.status == "done"
