"""cuse/tui: the banner and a recorded session log, drawn without a terminal and compared with
stored files. Set CUSE_UPDATE_EXPECTED=1 to write the files again after a deliberate change
(then look at them)."""
import json
import os
from pathlib import Path

import pytest
from rich.console import Console

from cuse.tui import banner, theme
from cuse.tui.render import Renderer, duration, money, tokens

HERE = Path(__file__).parent / "fixtures"
EXPECTED = HERE / "terminal"
LOG = HERE / "session_overwrite.jsonl"

INFO = banner.Info(
    version="0.1.0", model="deepseek:deepseek-flash", mode="ask", workdir=r"E:\work\reports",
    session="", skills=["notepad", "csv-cleanup"], mcp=["notes"], hooks=1,
    toolsets={"core": ["ask_user", "finish", "note", "update_plan", "wait"],
              "browser": ["browser_click", "browser_fill", "browser_open", "browser_read", "browser_tabs"],
              "shell": ["shell_output", "shell_run"],
              "files": ["edit_file", "list_dir", "read_file", "write_file"],
              "web": ["download", "web_fetch", "web_search"]})


def console(width: int) -> Console:
    return Console(record=True, width=width, force_terminal=False, color_system=None,
                   legacy_windows=False, highlight=False, file=open(os.devnull, "w", encoding="utf-8"))


def check(name: str, text: str) -> None:
    path = EXPECTED / name
    text = "\n".join(line.rstrip() for line in text.splitlines()) + "\n"
    if os.getenv("CUSE_UPDATE_EXPECTED") or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    assert text == path.read_text(encoding="utf-8")


def events() -> list[dict]:
    return [json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("width", [60, 80, 120, 200])
def test_banner(width):
    th = theme.make("amber")
    c = console(width)
    c.push_theme(th.rich())
    c.print(banner.banner(INFO, th, width))
    out = c.export_text()
    check(f"banner_{width}.txt", out)
    assert all(len(line) <= width for line in out.splitlines())


def test_banner_ascii_fallback():
    th = theme.make("amber", "ascii")
    assert th.marks["done"] == "+" and not th.unicode
    c = console(100)
    c.push_theme(th.rich())
    c.print(banner.banner(INFO, th, 100))
    out = c.export_text()
    assert "█" not in out and "cuse" in out


def test_default_theme_stays_amber():
    assert theme.make().name == "amber"


@pytest.mark.parametrize(("name", "accent", "shade"), [
    ("red", "#FF6B6B", "#B42318"),
    ("purple", "#B66BFF", "#6D28D9"),
    ("neon-red", "#FF1744", "#D50000"),
    ("neon-purple", "#A334E0", "#5A1683"),
    ("neon-green", "#39FF14", "#00A82A"),
])
def test_single_hue_themes(name, accent, shade):
    th = theme.make(name)
    assert (th.name, th.accent, th.shade) == (name, accent, shade)
    styles = th.rich().styles
    assert styles["ok"].color.name != "green"
    assert styles["fail"].color.name != "red"
    assert styles["warn"].color.name != "yellow"


@pytest.mark.parametrize("width", [80, 120])
def test_session_log(width):
    th = theme.make("amber")
    c = console(width)
    c.push_theme(th.rich())
    Renderer(c, th, live=False).replay(events())
    out = c.export_text()
    check(f"session_overwrite_{width}.txt", out)
    assert "Allowed once" in out and "Wrote notes.txt" in out and "Done · checked · 6 steps" in out
    assert "update_plan" not in out                      # the plan is shown as a plan, not a step


def test_verbose_shows_arguments_and_results():
    th = theme.make("mono")
    c = console(100)
    c.push_theme(th.rich())
    Renderer(c, th, live=False, verbose=True).replay(events())
    out = c.export_text()
    assert '"content":' in out and "1| old content" in out


def test_live_status_line():
    th = theme.make("amber")
    c = console(80)
    c.push_theme(th.rich())
    r = Renderer(c, th, live=True)
    ev = events()
    for e in ev[:9]:                                      # up to the write_file call
        r.event(e)
    r.started = 1000.0
    doing, right = r.status(now=1014.0)
    assert doing == "Writing notes.txt"
    assert right.startswith("step 3 · 14s · $")
    r.waiting = True
    assert r.status(now=1014.0)[0] == "Waiting for your answer"


def test_failures_denials_and_follow_ups():
    th = theme.make("amber")
    c = console(90)
    c.push_theme(th.rich())
    r = Renderer(c, th, live=False)
    r.replay([
        {"type": "user", "content": "Goal: x", "t": 1},
        {"type": "assistant", "message": {"content": "", "tool_calls": [
            {"id": "a", "function": {"name": "shell_run", "arguments": "{\"command\": \"del x\"}"}}]},
         "model": "m", "seconds": 1, "usage": {}},
        {"type": "approval", "tool": "shell_run", "verdict": "deny", "reason": "deletes a system folder"},
        {"type": "tool", "call_id": "a", "name": "shell_run", "args": {"command": "del x"},
         "content": "Not run: refused", "ok": False, "seconds": 0},
        {"type": "verify", "ok": False, "reason": "the file is still there"},
        {"type": "end", "status": "gave_up", "answer": "", "steps": 1, "seconds": 70, "usage": {}},
        {"type": "user", "content": "Next request (the same conversation):\ntry again", "from_person": True,
         "follow_up": True, "t": 2},
        {"type": "hook", "on": "before_tool", "blocked": True, "reason": "no deletes here"},
        {"type": "mcp", "server": "notes", "ok": False, "error": "would not start"},
    ])
    out = c.export_text()
    assert "Refused: deletes a system folder" in out
    assert "✗ Ran a command  del x" in out and "Not run: refused" in out
    assert "The check did not agree: the file is still there" in out
    assert "Gave up · 1 step · 1m 10s" in out
    assert "› try again" in out
    assert "Blocked by a hook" in out and "MCP server notes did not start" in out


def test_number_formats():
    assert tokens(950) == "950" and tokens(18032) == "18k" and tokens(18874) == "18.9k"
    assert tokens(2_400_000) == "2.4M"
    assert duration(9.1) == "9s" and duration(75) == "1m 15s" and duration(3700) == "1h 01m"
    assert money(0.0015) == "$0.0015" and money(0.25) == "$0.250" and money(3) == "$3.00"
