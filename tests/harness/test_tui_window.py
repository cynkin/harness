"""The terminal window (docs/designs/cli-site-design.md, "The window"): the small mark and header,
the status line, the menu and suggestion helpers, /history, the launcher's command line, and a
conversation driven through the window's prompt."""
import io
import threading
import time
from pathlib import Path

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from cuse.config import Config
from cuse.tui import banner, window
from cuse.tui import theme as theme_module
from cuse.tui.app import Conversation

from .test_tui_app import Script, until, waiting


def _text(frags):
    return "".join(t for _, t in frags)


def _render(renderable, width=100):
    c = Console(file=io.StringIO(), width=width, force_terminal=False, color_system=None)
    c.print(renderable)
    return c.file.getvalue()


def test_small_mark_is_the_wordmark_in_half_blocks():
    rows = banner.small_mark()
    assert len(rows) == 3 and len({len(r) for r in rows}) == 1 and len(rows[0]) == 19
    assert set("".join(rows)) <= {"█", "▀", "▄", " "}
    # Each text row holds two pixel rows: the top half of a cell is the upper one.
    px = banner.pixels()
    for x, ch in enumerate(rows[0]):
        assert (ch in "█▀") == (px[0][x] == "#") and (ch in "█▄") == (px[1][x] == "#")


def test_window_header_and_its_narrow_form():
    t = theme_module.make("cuse", "utf-8", "dark")
    info = banner.Info(version="0.2.0", model="deepseek:deepseek-chat", mode="ask", workdir=r"D:\work\reports")
    wide = _render(banner.window_header(info, t, 100))
    lines = [l for l in wide.splitlines() if l.strip()]
    assert len(lines) == 3
    assert "cuse  0.2.0" in lines[0] and "deepseek-chat · ask mode" in lines[1] and r"D:\work\reports" in lines[2]
    assert "deepseek:" not in wide
    narrow = _render(banner.window_header(info, t, 60), 60)
    assert len([l for l in narrow.splitlines() if l.strip()]) == 1 and "cuse 0.2.0" in narrow
    ascii_theme = theme_module.make("cuse", "ascii", "dark")
    assert "█" not in _render(banner.window_header(info, ascii_theme, 100))


def test_status_line():
    t = theme_module.make("cuse", "utf-8", "dark")
    frags = window.status(t, 120, mode="ask", model="deepseek:deepseek-chat", effort="medium", agents="no agents")
    s = _text(frags)
    assert s.startswith("  ask   deepseek-chat │ effort medium │ no agents")
    assert s.rstrip().endswith("→ accepts  ↑ history  /help") and len(s) <= 120
    assert any("reverse" in style for style, text in frags if text == " ask ")     # the filled tab
    assert "Esc stops" in _text(window.status(t, 120, mode="ask", model="m", effort="e", agents="a", running=True))
    narrow = _text(window.status(t, 60, mode="goal", model="x:y", effort="high", agents="no agents"))
    assert "goal" in narrow and "y" in narrow and "effort" not in narrow
    ascii_theme = theme_module.make("cuse", "ascii", "dark")
    assert "[ask]" in _text(window.status(ascii_theme, 120, mode="ask", model="m", effort="e", agents="a"))


def test_agents_label():
    assert window.agents_label({}) == "no agents"
    assert window.agents_label({1: "running", 2: "done"}) == "1 agent running"
    assert window.agents_label({1: "running", 2: "waiting", 3: "failed"}) == "2 agents running"


def test_menu_and_suggestion_helpers():
    assert window.wants_menu("/hi") and window.wants_menu("read @docs/a")
    assert not window.wants_menu("/model deepseek") and not window.wants_menu("sum the March")
    assert not window.wants_menu("read @docs ") and not window.wants_menu("")
    assert window.next_word("ch invoices into") == "ch"
    assert window.next_word(" invoices into") == " invoices"
    assert window.next_word("") == ""


def test_launch_command(monkeypatch):
    monkeypatch.setattr(window.sys, "frozen", False, raising=False)
    monkeypatch.setattr(window.sys, "executable", r"C:\py\python.exe")
    cmd = window.launch_command(["-c", "a;b"], Path(r"D:\work"), r"C:\wt.exe")
    assert cmd[:8] == [r"C:\wt.exe", "-w", "new", "--maximized", "--title", "cuse", "-d", str(Path(r"D:\work"))]
    assert cmd[8:] == [r"C:\py\python.exe", "-m", "cuse", "-c", "a\\;b"]
    monkeypatch.setattr(window.sys, "frozen", True, raising=False)
    monkeypatch.setattr(window.sys, "executable", r"C:\cuse\server\cuse-server.exe")
    assert window.own_command(["x"])[1:] == ["cli", "x"]


def test_window_conversation_echoes_and_history_carries_on(tmp_path):
    cfg = Config(root=tmp_path)
    cfg.limits["approval_seconds"] = 5
    out = io.StringIO()
    console = Console(file=out, width=100, force_terminal=False, color_system=None, legacy_windows=False)
    script = Script()
    with create_pipe_input() as inp:
        conv = Conversation(cfg, workdir=tmp_path, console=console, pt_input=inp, pt_output=DummyOutput(),
                            run=script, patch=False, show_banner=False)

        def drive():
            time.sleep(0.2)
            inp.send_text("one\r")
            until(waiting(conv, "approval"))
            inp.send_text("1")
            until(lambda: conv.totals["runs"] == 1 and not conv.running)
            conv._on_task({"id": 1, "state": "running"})
            assert window.agents_label(conv.tasks) == "1 agent running"
            inp.send_text("/new\r")
            time.sleep(0.1)
            inp.send_text("/history\r")
            time.sleep(0.1)
            inp.send_text("/history 1\r")
            time.sleep(0.1)
            inp.send_text("/exit\r")

        t = threading.Thread(target=drive, daemon=True)
        t.start()
        conv.converse(window=True)
        t.join(5)
    assert conv.window
    text = out.getvalue()
    assert "› one" in text                         # the erased caret line, echoed into the log
    assert "/history n carries task n on." in text and "one" in text
    assert conv.session is not None and conv.session.id == script.calls[0]["session"]   # /history 1
    assert "Give this PC a goal" not in text       # the placeholder never lands in the log
