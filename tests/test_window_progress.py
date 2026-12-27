"""agent/native/window.py: a progress bar's value is read for the settle (internal notes, FF-020)."""
from types import SimpleNamespace

from agent.native import window


def test_a_progress_bar_gives_its_value_or_none():
    bar = SimpleNamespace(GetPattern=lambda pid: SimpleNamespace(Value=41.666))
    assert window._progress_value(bar) == 41.67
    assert window._progress_value(SimpleNamespace(GetPattern=lambda pid: None)) is None

    def broken(pid):
        raise OSError("gone")
    assert window._progress_value(SimpleNamespace(GetPattern=broken)) is None
