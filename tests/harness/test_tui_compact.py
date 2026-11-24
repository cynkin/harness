"""/compact [what to keep] during a run: the text goes into the live run's control dict, which
Loop.compact_asked takes at the top of the next step."""
from cuse.tui import commands


class FakeConv:
    def __init__(self, running, run=None):
        self.running, self._run, self.said = running, run, []

    def say(self, text, style=None):
        self.said.append(str(text))


def test_compact_during_run_sets_control():
    control = {}
    conv = FakeConv(True, {"control": control})
    commands.dispatch(conv, "/compact keep the file list")
    assert control["compact"] == "keep the file list"
    assert conv.said and "next step" in conv.said[0]


def test_compact_without_text_asks_for_plain_compaction():
    control = {}
    commands.dispatch(FakeConv(True, {"control": control}), "/compact")
    assert control["compact"] == ""


def test_compact_with_no_live_control_says_so():
    conv = FakeConv(True, None)
    commands.dispatch(conv, "/compact x")
    assert conv.said == ["No run is live to compact."]


def test_compact_is_allowed_during_run():
    assert "compact" in commands.DURING_RUN
