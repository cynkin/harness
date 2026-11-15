"""cuse/summary.py: the plain-words summaries, ported from cuse/app/ui/summary.js."""
import re
from pathlib import Path

from cuse import summary

ROOT = Path(__file__).resolve().parents[2]


def test_every_tool_of_the_js_table_is_ported():
    js = (ROOT / "cuse" / "app" / "ui" / "summary.js").read_text(encoding="utf-8")
    names = set(re.findall(r"^\s+(\w+): \['", js, flags=re.M))
    assert names and names <= set(summary.TABLE), names - set(summary.TABLE)


def test_sentences():
    s = summary.summarize
    assert s("write_file", {"path": r"C:\a\b\books.csv"}).text == "Wrote books.csv"
    assert s("browser_open", {"url": "https://www.example.org/x?y"}).text == "Opened example.org"
    assert s("web_search", {"query": "  cheap   books "}).text == "Searched the web for “cheap books”"
    assert s("browser_click", {"id": 76}, 'clicked [76] link "A Year in Provence": ok').text == "Clicked “A Year in Provence”"
    assert s("browser_click", {"id": 76}, "nothing").text == "Clicked on the page"
    assert s("browser_fill", {"text": "laptop"}, 'filled [3] fill "Search" = "laptop"').text == "Typed “laptop” into “Search”"
    assert s("browser_tabs", {"action": "close"}).text == "Closed a tab"
    assert s("delegate", {"task": "Find the price"}).text == "Asked a sub-agent to find the price"
    assert s("app_open", {"app": "Notepad"}).text == "Opened Notepad"
    r = s("shell_run", {"command": "dir\nsecond"})
    assert (r.icon, r.text, r.detail) == ("terminal", "Ran a command", "dir")


def test_unknown_tools_and_bad_args():
    assert summary.summarize("browser_new", {}).icon == "globe"
    assert summary.summarize("mcp_notes_search", None).text == "mcp_notes_search"
    assert summary.summarize(None, None).text == "A tool"
    assert summary.summarize("write_file", "not a dict").text == "Wrote "


def test_clip_and_forms():
    assert summary.clip("abcdef", 4) == "abc…"
    assert summary.ongoing("Wrote books.csv") == "Writing books.csv"
    assert summary.imperative("Ran a command") == "Run a command"
    assert summary.ongoing("Something else") == "Something else"


def test_notes_and_answers():
    assert summary.note_text({"type": "reminder", "kinds": ["plan"]}) == "Reminded the agent of its plan"
    assert summary.note_text({"type": "retry", "attempt": 2}) == "Retried the model (attempt 2)"
    assert summary.note_text({"type": "verify", "ok": False}).startswith("The check did not agree")
    assert summary.ANSWER["session"] == "Allowed for this run"
