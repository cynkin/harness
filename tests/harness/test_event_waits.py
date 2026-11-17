"""Waits that end on the real signal, and take the old fixed pause when it never comes."""
import time

import pytest

from agent import primitives
from agent.web.page import Dom, PageChanged


class FakeDom(Dom):
    """run() answers from a script: {fn: [values or exceptions]}, the last one repeating."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []
        self.settled = 0

    def run(self, fn, arg=None):
        self.calls.append(fn)
        queue = self.script.get(fn, [None])
        value = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(value, Exception):
            raise value
        return value

    def settle(self, *a, **k):
        self.settled += 1


def _took(fn):
    t0 = time.monotonic()
    fn()
    return time.monotonic() - t0


def test_navigate_returns_early_when_old_document_goes():
    dom = FakeDom({"watch": [1], "navigate": [True],
                   "pulse": [("complete", 3), ("loading", -1)]})
    took = _took(lambda: dom.navigate("http://x"))
    assert took < 0.15
    assert dom.settled == 1


def test_navigate_returns_early_when_page_stops_answering():
    dom = FakeDom({"watch": [1], "navigate": [True], "pulse": [PageChanged("gone")]})
    assert _took(lambda: dom.navigate("http://x")) < 0.15


def test_navigate_new_document_without_counter_counts_as_gone():
    dom = FakeDom({"watch": [1], "navigate": [True], "pulse": [("complete", -1)]})
    assert _took(lambda: dom.navigate("http://x")) < 0.15


def test_navigate_takes_full_cap_when_document_never_goes():
    dom = FakeDom({"watch": [1], "navigate": [True], "pulse": [("complete", 3)]})
    took = _took(lambda: dom.navigate("http://x"))
    assert 0.19 <= took < 0.45
    assert dom.settled == 1


def test_navigate_takes_full_cap_when_it_cannot_mark_the_document():
    dom = FakeDom({"watch": [PageChanged("no")], "navigate": [True], "pulse": [("loading", -1)]})
    assert _took(lambda: dom.navigate("http://x")) >= 0.19
    assert "pulse" not in dom.calls


def test_back_returns_early_and_does_nothing_when_there_is_no_page_before():
    dom = FakeDom({"watch": [1], "back": [True], "pulse": [("loading", -1)]})
    assert dom.back() is True
    assert dom.settled == 1
    none = FakeDom({"watch": [1], "back": [False]})
    assert none.back() is False
    assert none.settled == 0


def test_back_takes_full_cap_when_document_never_goes():
    dom = FakeDom({"watch": [1], "back": [True], "pulse": [("complete", 5)]})
    assert _took(lambda: dom.back()) >= 0.19


def test_wait_for_returns_at_once_on_the_signal():
    answers = iter([False, False, True])
    t0 = time.monotonic()
    assert primitives.wait_for(lambda: next(answers), 1.0) is True
    assert time.monotonic() - t0 < 0.3


def test_wait_for_takes_the_whole_cap_without_the_signal():
    t0 = time.monotonic()
    assert primitives.wait_for(lambda: False, 0.2) is False
    assert time.monotonic() - t0 >= 0.19


def test_wait_for_treats_a_raising_signal_as_not_yet():
    calls = []

    def signal():
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("window busy")
        return True

    assert primitives.wait_for(signal, 1.0) is True


def test_wait_for_is_counted_under_its_kind():
    from agent import timing
    timing.reset()
    primitives.wait_for(lambda: False, 0.05, "pause after a click")
    assert timing.totals()["pause after a click"][0] >= 0.04


def test_await_value_ends_when_the_dropdown_reads_the_label(monkeypatch):
    from agent.native import window

    class Value:
        def __init__(self, v): self.Value = v

    reads = iter(["old", "old", "Blue"])
    monkeypatch.setattr(window, "_pattern", lambda el, pid: Value(next(reads, "Blue")))
    t0 = time.monotonic()
    assert window._await_value(object(), "Blue") is True
    assert time.monotonic() - t0 < 0.15


def test_await_value_takes_the_cap_when_it_never_reads(monkeypatch):
    from agent.native import window

    class Value:
        Value = "old"

    monkeypatch.setattr(window, "_pattern", lambda el, pid: Value())
    t0 = time.monotonic()
    assert window._await_value(object(), "Blue") is False
    assert time.monotonic() - t0 >= 0.19
