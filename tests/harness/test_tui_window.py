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
from rich.text import Text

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
    wide = _render(banner.window_header(info, t, 100, scale=1))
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
    assert not window.wants_menu("/search deepseek") and not window.wants_menu("sum the March")
    assert window.wants_menu("/model deepseek")        # its own arguments (command-highlight.md)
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
            time.sleep(0.3)
            inp.send_text("\r")                    # the picker: Enter takes the first row
            time.sleep(0.2)
            inp.send_text("!echo shell-said-hi\r")
            until(lambda: len(conv.attached) == 1, 20)
            inp.send_text("two\r")
            until(waiting(conv, "approval"))
            inp.send_text("\x1b[B")                 # down: "this run"
            time.sleep(0.1)
            inp.send_text("\r")
            until(lambda: conv.totals["runs"] == 2 and not conv.running)
            inp.send_text("/exit\r")

        t = threading.Thread(target=drive, daemon=True)
        t.start()
        conv.converse(window=True)
        t.join(5)
    assert conv.window
    text = out.getvalue()
    assert "› one" in text                         # the erased caret line, echoed into the log
    assert "Resumed" in text and script.calls[1]["session"] == script.calls[0]["session"]   # /history, Enter
    sent = script.calls[1]["follow_up"]
    assert sent.startswith("two\n\n[Shell output I ran before this message]") and "shell-said-hi" in sent
    assert "attached to your next message" in text and not conv.attached
    assert script.calls[1]["answer"] == "session"  # the approval, picked with the arrow keys
    assert "Give this PC a goal" not in text       # the placeholder never lands in the log


def test_choice_moves_jumps_ticks_and_scrolls():
    from cuse.tui.picker import Choice
    c = Choice(["a", "b", "c"])
    c.move(-1)
    assert c.index == 2 and c.chosen() == [2]
    assert c.jump("1") and c.index == 0 and not c.jump("7")
    m = Choice(["a", "b", "c"], multi=True)
    m.toggle()
    m.move(2)
    m.toggle()
    assert m.chosen() == [0, 2]
    long = Choice([str(i) for i in range(30)], index=29)
    assert long.window() == range(20, 30)
    t = theme_module.make("cuse", "utf-8", "dark")
    text = _text(Choice(["plan", "ask"], ["read only", ""], index=1).fragments(t))
    assert "▸ ask" in text and "  plan" in text and "read only" in text and "Enter takes" in text


def test_rewrapped_rows_after_a_resize():
    assert window.rewrapped_rows(0, 80, 5) == 0 and window.rewrapped_rows(80, 120, 5) == 0
    assert window.rewrapped_rows(120, 84, 10) == 1          # the 119-column rule now takes two rows
    assert window.rewrapped_rows(120, 40, 90) == 2 + 2      # rule 3 rows, the caret line 3 rows (was 1)
    t = theme_module.make("cuse", "utf-8", "dark")
    assert len(_text(window.rule(t, 100))) == 99


def test_ask_user_options_are_picked_with_the_arrow_keys(tmp_path):
    from cuse.loop import Outcome
    cfg = Config(root=tmp_path)
    cfg.limits["approval_seconds"] = 5
    got = {}

    def run(goal, *, config, approver, session, state, cancel, workdir, follow_up=None):
        got["answer"] = state["ask_user"]("Which one?", options=["red", "green", "blue"], multi=False)
        got["multi"] = state["ask_user"]("Which ones?", options=["red", "green", "blue"], multi=True)
        session.append("end", status="done", answer="ok", steps=1, seconds=0.1, usage={})
        return Outcome("done", "", 1, 0.1, {}, session.id)

    out = io.StringIO()
    console = Console(file=out, width=100, force_terminal=False, color_system=None, legacy_windows=False)
    with create_pipe_input() as inp:
        conv = Conversation(cfg, workdir=tmp_path, console=console, pt_input=inp, pt_output=DummyOutput(),
                            run=run, patch=False, show_banner=False)

        def drive():
            time.sleep(0.2)
            inp.send_text("go\r")
            until(waiting(conv, "question"))
            inp.send_text("\x1b[B\x1b[B")           # down twice: blue
            time.sleep(0.1)
            inp.send_text("\r")
            until(lambda: "answer" in got)
            until(waiting(conv, "question"))
            inp.send_text(" ")                       # tick red
            inp.send_text("\x1b[B")
            inp.send_text("\x1b[B")
            inp.send_text(" ")                       # tick blue
            time.sleep(0.1)
            inp.send_text("\r")
            until(lambda: not conv.running)
            inp.send_text("/exit\r")

        t = threading.Thread(target=drive, daemon=True)
        t.start()
        conv.converse()
        t.join(5)
    assert got["answer"] == "3" and got["multi"] == "1,3"   # numbers: tools.core.chosen reads them
    assert "› blue" in out.getvalue() and "› red, blue" in out.getvalue()


def test_choice_other_row_and_its_kind():
    from cuse.tui.picker import OTHER, Choice, result_of
    t = theme_module.make("cuse", "utf-8", "dark")
    one = Choice(["red", "blue", "Type something else"], other=True)
    assert "Choose one" in _text(one.fragments(t)) and "Choose any" not in _text(one.fragments(t))
    one.move(-1)                                     # up from the first row: the other row
    assert one.took_other() and result_of(one) == OTHER
    one.typing = True
    assert "red" not in _text(one.fragments(t)) and "back to the list" in _text(one.fragments(t))
    one.move(-1)                                     # ↑ while typing: the rows again, cursor kept
    assert not one.typing and one.is_other()
    many = Choice(["a", "b", "Type something else"], multi=True, other=True)
    assert "Choose any" in _text(many.fragments(t))
    many.move(2)
    many.toggle()                                    # the other row never ticks
    assert not many.ticked and many.took_other()
    many.move(1)
    many.toggle()
    many.move(1)                                     # back on the other row with "a" ticked
    assert not many.took_other() and result_of(many) == [0]


def test_header_after_the_intro_is_the_intros_size():
    from cuse.tui import intro
    from cuse.tui.app import Settings
    assert Settings(None).get("header_scale") == banner.DEFAULT_SCALE
    t = theme_module.make("cuse", "utf-8", "dark")
    info = banner.Info(version="0.2.0", model="m:x", mode="ask", workdir=r"D:\w")
    header = _render(banner.window_header(info, t, 100)).split("\n")
    still = _render(Text("\n").join(intro.still(t, 100)), 100).split("\n")
    marked = lambda lines: [(i, l.index("█"), l.rstrip().rindex("█")) for i, l in enumerate(lines) if "█" in l]  # noqa: E731
    assert marked(header) == marked(still)          # same rows, same columns: no jump, no shrink


def test_settings_drop_the_old_saved_scale(tmp_path):
    from cuse.tui.app import Settings
    (tmp_path / "settings.json").write_text('{"scale": 1, "theme": "cuse"}', encoding="utf-8")
    s = Settings(tmp_path)
    assert s.get("header_scale") == banner.DEFAULT_SCALE and s.get("scale") is None


def test_other_rows_answer_in_own_words(tmp_path):
    from cuse.loop import Outcome
    from cuse.types import Decision
    from .test_tui_app import WRITE
    cfg = Config(root=tmp_path)
    cfg.limits["approval_seconds"] = 5
    got = {}

    def run(goal, *, config, approver, session, state, cancel, workdir, follow_up=None):
        got["answer"] = state["ask_user"]("Which one?", options=["red", "green"], multi=False)
        got["approval"] = approver.ask(WRITE, {"path": "w/n.txt"}, Decision("ask", "overwrite", "Overwrites n.txt."))
        got["note"] = state["inbox"].get_nowait()
        session.append("end", status="done", answer="ok", steps=1, seconds=0.1, usage={})
        return Outcome("done", "", 1, 0.1, {}, session.id)

    out = io.StringIO()
    console = Console(file=out, width=100, force_terminal=False, color_system=None, legacy_windows=False)
    with create_pipe_input() as inp:
        conv = Conversation(cfg, workdir=tmp_path, console=console, pt_input=inp, pt_output=DummyOutput(),
                            run=run, patch=False, show_banner=False)

        def drive():
            time.sleep(0.2)
            inp.send_text("go\r")
            until(waiting(conv, "question"))
            inp.send_text("\x1b[A")                  # up: the last row, "Type something else"
            time.sleep(0.1)
            inp.send_text("\r")
            until(lambda: conv._choice() is not None and conv._choice().typing)
            inp.send_text("purple\r")
            until(lambda: "answer" in got)
            until(waiting(conv, "approval"))
            inp.send_text("\x1b[A")                  # up: "No, tell it what to do instead"
            time.sleep(0.1)
            inp.send_text("\r")
            until(lambda: conv._choice() is not None and conv._choice().typing)
            inp.send_text("write it to m.txt\r")
            until(lambda: not conv.running)
            inp.send_text("/exit\r")

        t = threading.Thread(target=drive, daemon=True)
        t.start()
        conv.converse()
        t.join(5)
    assert got["answer"] == "purple" and got["approval"] == "no"
    assert got["note"] == {"text": "write it to m.txt", "now": True}
    assert "Type something else" in out.getvalue() or "purple" in out.getvalue()


def test_bang_attach_and_cut():
    from cuse.tui import bang
    r = bang.Result("ls", "bash", 0, "x" * (bang.MODEL_CHARS + 50), 0.1)
    assert r.for_model().startswith("$ ls\n[…cut…]") and r.for_model().endswith("(bash, exit code 0)")
    assert bang.attach("go", []) == "go"
    stopped = bang.Result("sleep 9", "bash", None, "a\nb", 1.0)
    assert "stopped" in bang.attach("go", [stopped])
    assert stopped.tail(1) == (["b"], 1)


def test_intro_frame_is_drawn_on_seven_rows():
    from cuse.tui import intro
    t = theme_module.make("cuse", "utf-8", "dark")
    joined = Text("\n").join(intro.frame(1700, t, 80))
    assert len(_render(joined, 100).rstrip("\n").split("\n")) == intro.ROWS


# ---- editing keys (Ctrl+Backspace, Tab, undo, copy) ----------------------------------------

def _typed(keys: str) -> str:
    """What a prompt holds after `keys` and Enter, with the editing keys on."""
    from prompt_toolkit import PromptSession
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.output import DummyOutput
    kb = KeyBindings()
    window.add_editing_keys(kb)
    with create_pipe_input() as inp:
        inp.send_text(keys + "\r")
        return PromptSession(key_bindings=kb, input=inp, output=DummyOutput()).prompt()


def test_ctrl_backspace_tells_the_two_inputs_apart():
    assert window.ctrl_backspace("\x08", vt_input=True)          # terminal: Ctrl+Backspace is ^H
    assert not window.ctrl_backspace("\x7f", vt_input=True)      # ... Backspace is DEL
    assert window.ctrl_backspace("\x7f", vt_input=False)         # old console: the other way round
    assert not window.ctrl_backspace("\x08", vt_input=False)


def test_ctrl_backspace_deletes_a_word_and_backspace_a_character():
    assert _typed("foo bar.baz\x08") == "foo bar."
    assert _typed("foo bar \x08") == "foo "
    assert _typed("foo bar\x7f") == "foo ba"


def test_tab_indents_when_there_is_nothing_to_complete():
    assert _typed("a\tb") == "a" + window.INDENT + "b"


def test_ctrl_z_undoes_and_ctrl_y_redoes():
    assert _typed("one two\x1a") == "one tw"          # one keystroke at a time
    assert _typed("one\x1a\x19") == "one"
