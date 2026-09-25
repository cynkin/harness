"""Tests of the retired engine, moved out of tests/test_bench.py on 25 Sept 2026 (legacy/README.md). Not run."""
"""The local eval: task definitions, fixture pages and verdicts. Offline, no browser."""
import importlib.util
import pathlib
import re

import pytest

from agent import loop


def test_the_summary_leaves_setup_failures_out():
    R = bench.Result
    rows = bench.summarize([
        R("form", "loop", "pass", 30.0, None),
        R("form", "loop", "false claim", 50.0, None),
        R("form", "loop", "setup failed", 0.0, None),
        R("tabs", "graph", "fail", 10.0, None),
    ])
    assert rows == [("form", "loop", 2, 1, 1, 40.0), ("tabs", "graph", 1, 0, 0, 10.0)]


def test_the_bench_answers_an_ask_with_nobody():
    """Under the bench nobody can answer; waiting on stdin was an EOFError (issue 22)."""
    task = next(t for t in bench.TASKS if t.name == "desktop-two")
    real = bench.graph._answer
    with bench.standing_in(task):
        assert bench.graph._answer("What is the code?") == bench.graph.NOBODY
        assert bench.config.STAND_IN is False, "no handover declared: nobody takes one"
    assert bench.graph._answer is real


def test_the_bench_toggles_the_named_control_on_handover(monkeypatch):
    toggled = []
    window = _Node(bench.MARK + "Join", [
        _Node("Name"), _Node("", [_Node("I'm not a robot", toggled=toggled)])])
    monkeypatch.setattr(bench, "fixture_window", lambda: window)
    monkeypatch.setattr(bench.time, "sleep", lambda s: None)
    task = next(t for t in bench.TASKS if t.name == "captcha")
    with bench.standing_in(task):
        assert bench.config.STAND_IN is True
        assert bench.graph._handover({"why": bench.graph.CAPTCHA_WHY}) == ""
    assert toggled == ["I'm not a robot"]
    assert bench.config.STAND_IN is False
