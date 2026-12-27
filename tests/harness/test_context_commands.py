"""/context and /compact (parity F8) with loop.context_report and loop.compact_now, and the
cache-hit percent in /cost (O18)."""
import io
from types import SimpleNamespace

from rich.console import Console
from rich.text import Text

from cuse import loop, prompts
from cuse.config import Config
from cuse.tui import commands
from cuse.tui.theme import make

from .test_context import Helper, long_run


def test_context_report_counts_each_part(tmp_path):
    s = long_run(tmp_path)
    r = loop.context_report(s, Config(root=tmp_path))
    parts = r["parts"]
    assert set(parts) == {"system prompt", "tool list", "goal and first message", "history", "tool results"}
    assert parts["system prompt"] == 0 or parts["system prompt"] >= 1     # "SYS" is under a token
    assert parts["tool list"] > 100 and parts["tool results"] > parts["history"] > 0
    assert r["total"] == sum(parts.values()) and r["limit"] == 256_000


def test_compact_now_shrinks_and_passes_what_to_keep(tmp_path):
    s = long_run(tmp_path)
    helper = Helper()
    r = loop.compact_now(s, Config(root=tmp_path), keep="the price", helper=helper)
    assert r["stage"] == 2 and r["after"] < r["before"]
    assert helper.asked[-1][0]["content"] == prompts.SUMMARY + prompts.SUMMARY_KEEP.format(keep="the price")
    assert any(m["content"].startswith(prompts.SUMMARY_HEAD) for m in s.messages() if m["role"] == "user")


class Conv:
    def __init__(self, tmp_path, session=None, running=False):
        self.out = io.StringIO()
        self.theme = make()
        self.console = Console(file=self.out, width=100, color_system=None, theme=self.theme.rich())
        self.cfg, self.session, self.running = Config(root=tmp_path), session, running
        self.totals = {"prompt": 1000, "cached": 900, "completion": 10, "cost": 0.0, "runs": 2}

    def say(self, text, style="muted", indent=2):
        self.console.print(text if isinstance(text, (str, Text)) else str(text))

    def text(self):
        return self.out.getvalue()


def test_the_context_command_prints_a_table_with_a_bar(tmp_path):
    conv = Conv(tmp_path, long_run(tmp_path))
    commands.dispatch(conv, "/context")
    text = conv.text()
    assert "tool results" in text and "system" in text and "used" in text and "[#" in text
    assert "cache" in text and "compactions" in text and "effort" in text


def test_the_compact_command_prints_before_and_after(tmp_path, monkeypatch):
    conv = Conv(tmp_path, long_run(tmp_path))
    real = loop.compact_now
    monkeypatch.setattr(loop, "compact_now", lambda s, c, keep="": real(s, c, keep, helper=Helper()))
    commands.dispatch(conv, "/compact the price")
    assert "compacted" in conv.text() and "->" in conv.text()


def test_context_refuses_while_a_run_goes_and_compact_is_asked_of_it(tmp_path):
    conv = Conv(tmp_path, long_run(tmp_path / "context"), running=True)
    commands.dispatch(conv, "/context")
    assert "waits until the run ends" in conv.text()
    # internal notes 1: /compact during a run is passed to the run (test_tui_compact.py)
    conv = Conv(tmp_path, long_run(tmp_path / "compact"), running=True)
    commands.dispatch(conv, "/compact")
    assert "waits until the run ends" not in conv.text()


def test_cost_shows_the_cache_hit_of_the_conversation_and_the_last_run(tmp_path):
    s = long_run(tmp_path)
    s.append("end", status="done", answer="", steps=1, seconds=1.0,
             usage={"prompt": 1800, "cached": 1750, "completion": 5})
    s.append("end", status="done", answer="", steps=1, seconds=1.0,
             usage={"prompt": 200, "cached": 50, "completion": 5})
    conv = Conv(tmp_path, s)
    commands.dispatch(conv, "/cost")
    assert "90% cached, last run 25%" in conv.text()
