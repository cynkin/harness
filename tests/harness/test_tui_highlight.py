"""Coloured words and shell-style Tab in the terminal prompt (docs/designs/command-highlight.md)."""
from types import SimpleNamespace

import pytest

from cuse.tui import commands, highlight, window
from cuse.tui.theme import make

pytest.importorskip("prompt_toolkit")
from prompt_toolkit.buffer import Buffer                       # noqa: E402
from prompt_toolkit.document import Document                   # noqa: E402


def _conv(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "report.pdf").write_text("x")
    (tmp_path / "notes.txt").write_text("x")
    cfg = SimpleNamespace(root=tmp_path / "home", models={"driver": ["deepseek:flash"]}, providers={},
                          toolsets=["browser"], mcp=None)
    return SimpleNamespace(cfg=cfg, workdir=tmp_path)


def _spans(conv, text):
    paths = highlight.Paths(conv.workdir)
    return [(text[s:e], k) for s, e, k in highlight.spans(
        text, lambda n: commands.is_command(conv, n), lambda n: commands.choices(conv, n), paths.exists)]


def test_valid_command_and_argument(tmp_path):
    conv = _conv(tmp_path)
    assert _spans(conv, "/mode ask") == [("/mode", "cmd"), ("ask", "arg")]
    assert _spans(conv, "/MODE plan") == [("/MODE", "cmd"), ("plan", "arg")]


def test_typo_and_wrong_argument_stay_plain(tmp_path):
    conv = _conv(tmp_path)
    assert _spans(conv, "/modle ask") == []
    assert _spans(conv, "/mode fast") == [("/mode", "cmd")]
    assert _spans(conv, "/search ask") == [("/search", "cmd")]        # free text: never an argument
    assert _spans(conv, "please /mode ask") == [("/mode", "cmd")]      # later: runs after the turn, no argument
    assert _spans(conv, "please /modle ask") == []


def test_paths(tmp_path):
    conv = _conv(tmp_path)
    assert _spans(conv, "read @docs/report.pdf and @missing.txt") == [("@docs/report.pdf", "file")]
    assert _spans(conv, "@docs\\report.pdf @docs/ @notes.txt/") == [("@docs\\report.pdf", "file"), ("@docs/", "file")]
    assert _spans(conv, "@../secret @C:/x @/etc/passwd") == []
    assert _spans(conv, "mail@docs") == []                              # an @ inside a word is not a path
    assert _spans(conv, "see @notes.txt, then (@docs/report.pdf).") == [("@notes.txt", "file")]
    assert _spans(conv, "see @notes.txt. Then") == [("@notes.txt", "file")]


def test_shell_line(tmp_path):
    conv = _conv(tmp_path)
    assert _spans(conv, "! git status") == [("! git status", "shell")]


def test_lexer_splits_lines(tmp_path):
    conv = _conv(tmp_path)
    lex = highlight.Lexer(lambda n: commands.is_command(conv, n), lambda n: commands.choices(conv, n),
                          highlight.Paths(conv.workdir).exists)
    get = lex.lex_document(Document("see @notes.txt\nand @docs/report.pdf"))
    assert get(0) == [("", "see "), ("class:tok.file", "@notes.txt")]
    assert get(1) == [("", "and "), ("class:tok.file", "@docs/report.pdf")]


def test_theme_colours():
    dark, light, mono = make("cuse", appearance="dark"), make("cuse", appearance="light"), make("mono")
    assert dark.tok("arg") == "fg:#7fa8ff" and light.tok("file") == "fg:#1f7a6c"
    assert mono.tok("cmd") == "bold" and mono.tok("arg") == ""
    assert set(window.token_rules(dark)) == {"tok.cmd", "tok.arg", "tok.file", "tok.shell"}


def _buffer(conv, text):
    b = Buffer(completer=commands.Completer(conv))
    b.set_document(Document(text, len(text)))
    b.menus = 0

    def opened(**_):                                           # needs a running app: counted here
        b.menus += 1
    b.start_completion = opened
    return b


def test_tab_one_match_is_taken_with_argument_menu(tmp_path):
    b = _buffer(_conv(tmp_path), "/effo")
    assert window.tab_complete(b)
    assert b.text == "/effort " and b.menus == 1


def test_tab_fills_common_start_then_selects(tmp_path):
    b = _buffer(_conv(tmp_path), "/mo")
    assert window.tab_complete(b)
    assert b.text == "/mode"                                  # /model, /mode share "/mode"
    assert not window.tab_complete(b)                         # nothing to add: the caller selects a row


def test_argument_completion(tmp_path):
    conv = _conv(tmp_path)
    assert window.wants_menu("/mode ") and not window.wants_menu("/search ")
    b = _buffer(conv, "/mode e")
    assert window.tab_complete(b) and b.text == "/mode edits"
    got = [c.text for c in commands.Completer(conv).get_completions(Document("/model "), None)]
    assert "driver" in got and "deepseek:flash" in got


def test_folder_keeps_slash(tmp_path):
    b = _buffer(_conv(tmp_path), "see @do")
    assert window.tab_complete(b) and b.text == "see @docs/"
