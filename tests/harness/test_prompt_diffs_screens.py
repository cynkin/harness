"""docs/designs/prompt-diffs-screens.md: the prompt line in its lead's colour, diffs of file
changes, the tabbed screen for /usage and the rest, the question panel, the window title."""
import io

from rich.console import Console

from cuse import diffview
from cuse.tui import highlight, screen as screen_module, window
from cuse.tui import theme as theme_module
from cuse.tui.render import diff_view

from .test_tui_app import until, waiting
from .test_tui_screen import _log_text, _plain, _screen_chat


def _lead(text, files=("a.md",)):
    return highlight.lead(text, lambda n: n in ("compact", "usage"), lambda n: [], lambda rel: rel in files)


def test_lead_is_the_kind_at_column_zero():
    assert _lead("/compact keep @a.md") == "cmd"
    assert _lead("@a.md why") == "file"
    assert _lead("!git status") == "shell"
    assert _lead("/compcat the history") is None          # a typo stays grey
    assert _lead("look at @a.md") is None                 # a token later in the line keeps its own colour
    assert _lead("") is None


def test_rule_and_caret_take_the_lead_colour():
    t = theme_module.make("cuse", "utf-8", "dark")
    assert window.rule(t, 20, "cmd")[0][0] == "fg:#b77dff"
    assert window.rule(t, 20, "shell")[0][0] == "fg:#ff5fb0"
    assert window.rule(t, 20)[0][0] == t.ptk("muted")
    msg = window.message(t, 20, "file")
    assert msg[0][0] == "fg:#2ee6c5" and msg[-1][0].startswith("fg:#2ee6c5")
    assert window.message(t, 20, True)[0][0] == "fg:#ff5fb0"    # the older shell flag


def test_diff_rows():
    d = diffview.compute("a\nb\nc\nd\ne\nf\ng\nh\ni\nj\n", "a\nb\nc\nd\nE\nf\ng\nh\ni\nj\nk\n")
    assert (d["added"], d["removed"], d["new"]) == (2, 1, False)
    kinds = [r[0] for r in d["rows"]]
    assert ["-", None, None] != d["rows"][0][:3] and "-" in kinds and "+" in kinds
    minus = next(r for r in d["rows"] if r[0] == "-")
    assert minus[1] == 5 and minus[3] == "e"
    far = diffview.compute("\n".join(map(str, range(40))), "\n".join(["x"] + list(map(str, range(1, 39))) + ["y"]))
    assert any(r[0] == "…" for r in far["rows"])             # a gap between the two hunks
    new = diffview.compute(None, "one\ntwo\n")
    assert new["new"] and [r[0] for r in new["rows"]] == ["+", "+"] and new["rows"][1][2] == 2
    capped = diffview.compute(None, "x\n" * 300, cap=50)
    assert len(capped["rows"]) == 50 and capped["more"] == 250
    assert diffview.compute("a", "b\0c") is None


def test_diff_view_folds_after_forty_rows(colour_terminal):
    t = theme_module.make("cuse", "utf-8", "dark")
    d = diffview.compute(None, "".join(f"line {i}\n" for i in range(60)))
    c = Console(file=io.StringIO(), width=80, color_system="truecolor", force_terminal=True)
    c.print(diff_view(d, "notes.txt", t))
    out = c.file.getvalue()
    assert "Created" in out and "notes.txt" in out and "+60" in out
    assert "line 39" in out and "line 40" not in out and "20 more lines" in out
    assert "48;2;18;50;34" in out                              # the added rows' green background


def test_file_tools_carry_the_diff(tmp_path):
    from cuse.config import load
    from cuse.tools import files
    from cuse.types import Context
    ctx = Context(goal="test", session=None, workdir=tmp_path, config=load())
    p = tmp_path / "f.txt"
    made = files.write_file({"path": str(p), "content": "one\ntwo\n"}, ctx)
    assert made.ok and made.data["diff"]["new"] and made.data["diff"]["added"] == 2
    files.read_file({"path": str(p)}, ctx)
    edited = files.edit_file({"path": str(p), "old": "two", "new": "TWO"}, ctx)
    assert edited.ok and (edited.data["diff"]["added"], edited.data["diff"]["removed"]) == (1, 1)


def test_title():
    class C:
        running, session = False, None
    assert screen_module.title_for(C()) == "cuse"
    C.running = True
    C.session = type("S", (), {"goal": "Fix the Tab menu overlap " * 4})()
    title = screen_module.title_for(C(), 0)
    assert title.startswith("◐ Fix the Tab menu") and len(title) <= 42 and title.endswith("…")


def test_tabbed_screen_and_question_panel(tmp_path):
    def drive(conv, inp, seen):
        scr = seen["screen"]
        before = len(scr.log.entries)
        inp.send_text("/usage\r")
        until(lambda: scr.pane is not None and scr.pane["entries"] is not None)
        text = "\n".join(_plain(scr._pane_lines(100)))
        assert "Usage" in text.splitlines()[0] and "Commands" in text.splitlines()[0]
        inp.send_text("\x1b[C")                              # → : the Cost tab
        until(lambda: scr.pane["at"] == 1 and scr.pane["entries"] is not None)
        inp.send_text("x")
        assert scr.buffer.text == ""                         # typing does not reach the caret line
        assert "switch" in "".join(t for _, t in scr._status())
        inp.send_text("q")
        until(lambda: scr.pane is None)
        assert len(scr.log.entries) == before + 1            # only the typed line, not the output
        assert _log_text(scr).strip().endswith("› /usage")
        scr.buffer.text = "/usage"
        assert scr._lead() == "cmd"
        from prompt_toolkit.document import Document
        caret = scr.app.layout.container.content.children[4].content.content
        frags = caret.lexer.lex_document(Document("/usage now"))(0)
        assert ("class:tok.cmd", "/usage") in frags            # the typed words are coloured too
        scr.buffer.text = "!dir"
        assert scr._lead() == "shell"
        scr.buffer.text = ""
        inp.send_text("one\r")
        until(waiting(conv, "approval"))
        assert scr._question() is not None
        assert "Allow this?" not in _log_text(scr)           # drawn in its own panel, not the log
        middle = "".join(t for _, t in scr._middle())
        assert "Allow this?" in middle and middle.startswith("─")
        assert screen_module.title_for(conv) != "cuse"
        inp.send_text("1")
        until(lambda: not conv.running)
        assert _log_text(scr).count("Allow this?") == 1     # the history keeps it once
        inp.send_text("/exit\r")

    conv, script, seen, rc = _screen_chat(tmp_path, drive)
    assert rc == 0 and script.calls[0]["answer"] == "once"


def test_sent_prompts_are_highlighted(colour_terminal):
    from cuse.tui.render import prompt_bar
    t = theme_module.make("cuse", "utf-8", "dark")
    c = Console(file=io.StringIO(), width=60, color_system="truecolor", force_terminal=True)
    c.print(prompt_bar("/compact keep @a.md", t, [(0, 8, "cmd"), (14, 19, "file")]))
    out = c.file.getvalue()
    assert "48;2;44;35;66" in out                               # the dark purple band
    assert "38;2;183;125;255" in out and "38;2;46;230;197" in out   # /compact violet, @a.md teal
    assert len(out.splitlines()[0].replace("\x1b", "")) > 60    # padded to the full width
    mono = Console(file=io.StringIO(), width=60, color_system=None)
    mono.print(prompt_bar("hello", theme_module.make("mono", "utf-8")))
    assert mono.file.getvalue().strip() == "› hello"


def test_commands_later_in_a_prompt_run_after_and_are_coloured():
    from cuse.tui import highlight
    is_cmd = lambda n: n in {"compact", "model", "clear"}
    text = "read @agent/ and /compact after this, /model too"
    assert highlight.split_later(text, is_cmd) == ("read @agent/ and after this, too", ["compact", "model"])
    kinds = [(text[s:e], k) for s, e, k in highlight.spans(text, is_cmd, lambda n: [], lambda r: True)]
    assert ("/compact", "cmd") in kinds and ("/model", "cmd") in kinds
    assert highlight.later("/compact /clear", is_cmd) == []      # a line that is a command stays as it is
    assert highlight.lead("read /compact", is_cmd, lambda n: [], lambda r: True) is None


def test_slash_later_in_a_prompt_offers_the_run_after_commands(tmp_path):
    from prompt_toolkit.document import Document
    from cuse.tui import commands
    conv = type("C", (), {"workdir": tmp_path, "cfg": None})()
    got = [c.text for c in commands.Completer(conv).get_completions(Document("read this /us"), None)]
    assert got == ["/usage"]
    from cuse.tui import window
    assert window.wants_menu("read this /us") and not window.wants_menu("read a/us")
    assert not list(commands.Completer(conv).get_completions(Document("read a/us"), None))
