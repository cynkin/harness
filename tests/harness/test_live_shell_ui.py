"""The display half of the live shell (docs/designs/live-view.md, A): the terminal text helpers of the
app (run under node when it is installed), the terminal interface's tail under the spinner, and the
rule that message text never reaches the page as HTML."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from rich.console import Console

from cuse.tui.render import Renderer, plain
from cuse.tui.theme import make as make_theme

UI = Path(__file__).resolve().parents[2] / "cuse" / "app" / "ui"
NODE = shutil.which("node")


# ---- term.js under node

HARNESS = """
import { stripUnsafe, parseSgr, applyChunk, promptFor, storedOutput } from %r;
const out = {};
out.osc52 = stripUnsafe('a\\x1b]52;c;aGk=\\x07b');
out.osc52st = stripUnsafe('a\\x1b]52;c;aGk=\\x1b\\\\b');
out.osc8 = stripUnsafe('\\x1b]8;;http://x.test\\x07link\\x1b]8;;\\x07 and \\x1b]8;;http://y.test\\x1b\\\\two\\x1b]8;;\\x1b\\\\');
out.cursor = stripUnsafe('\\x1b[2J\\x1b[10;5Hx\\x1b[?25l\\x1b[3A');
out.title = stripUnsafe('\\x1b]0;x\\x07y');
out.c1 = stripUnsafe('\\x9b2Jz\\x9d0;t\\x07w');
out.controls = stripUnsafe('\\x07\\x08a\\x00b\\x7fc\\td\\ne\\rf');
out.keepsSgr = stripUnsafe('\\x1b[1;31mred\\x1b[0m');
out.openOsc = stripUnsafe('ok\\x1b]52;c;aGk');
out.loneEsc = stripUnsafe('ok\\x1b');
out.sgr1 = parseSgr('\\x1b[1;31mhi\\x1b[0m there');
out.sgr2 = parseSgr('\\x1b[38;5;196mx\\x1b[0my\\x1b[38;2;1;2;3;1mz');
out.sgr3 = parseSgr('\\x1b[44;92mq\\x1b[39mr\\x1b[49ms');
out.sgr4 = parseSgr('plain');
out.sgrText = parseSgr('<img src=x onerror=alert(1)>').map((s) => s.text + '|' + s.cls);
out.cr1 = applyChunk([], 'abc\\rde');
out.cr2 = (() => { const l = []; applyChunk(l, 'x\\r'); applyChunk(l, 'y'); return l; })();
out.crlf = applyChunk([], 'p\\r\\nq');
out.lines = applyChunk([], 'a\\nb\\n');
out.progress = (() => { const l = []; for (const p of [10, 50, 100]) applyChunk(l, p + '%%\\r'); applyChunk(l, '\\ndone\\n'); return l; })();
out.cap = (() => { const l = []; applyChunk(l, Array.from({ length: 2500 }, (_, i) => 'l' + i).join('\\n')); return [l.length, l[0], l[l.length - 1]]; })();
out.cap5 = applyChunk([], '1\\n2\\n3\\n4\\n5\\n', 3);
out.prompt = [promptFor('Win32'), promptFor('Linux x86_64')];
out.stored = storedOutput('<data>\\nexit 3\\nboom\\n</data>');
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def js(tmp_path_factory):
    if not NODE:
        pytest.skip("node is not installed")
    d = tmp_path_factory.mktemp("term")
    (d / "run.mjs").write_text(HARNESS % (UI / "term.js").as_uri(), encoding="utf-8")
    r = subprocess.run([NODE, str(d / "run.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_term_removes_every_escape_but_colour(js):
    assert js["osc52"] == "ab" and js["osc52st"] == "ab"            # clipboard
    assert js["osc8"] == "link and two"                              # hyperlinks, BEL and ST ended
    assert js["cursor"] == "x"                                       # clear screen, move, hide cursor
    assert js["title"] == "y"
    assert js["c1"] == "zw"                                          # 8-bit CSI and OSC
    assert js["controls"] == "abc\td\ne\rf"
    assert js["keepsSgr"] == "\x1b[1;31mred\x1b[0m"
    assert js["openOsc"] == "ok" and js["loneEsc"] == "ok"           # an unfinished sequence is dropped


def test_term_sgr_becomes_classes(js):
    assert js["sgr1"] == [{"text": "hi", "cls": "t-b t-fg1"}, {"text": " there", "cls": ""}]
    assert js["sgr2"] == [{"text": "x", "cls": ""}, {"text": "y", "cls": ""}, {"text": "z", "cls": "t-b"}]
    assert js["sgr3"] == [{"text": "q", "cls": "t-fg10 t-bg4"}, {"text": "r", "cls": "t-bg4"}, {"text": "s", "cls": ""}]
    assert js["sgr4"] == [{"text": "plain", "cls": ""}]
    assert js["sgrText"] == ["<img src=x onerror=alert(1)>|"]        # text stays text; classes are never from it


def test_term_apply_chunk(js):
    assert js["cr1"] == ["de"]
    assert js["cr2"] == ["y"]                                        # a lone CR split from the next text
    assert js["crlf"] == ["p", "q"]
    assert js["lines"] == ["a", "b", ""]
    assert js["progress"] == ["100%", "done", ""]
    assert js["cap"] == [2000, "l500", "l2499"]
    assert js["cap5"] == ["4", "5", ""]
    assert js["prompt"] == ["PS> ", "$ "]
    assert js["stored"] == {"text": "boom", "code": 3}


# ---- no HTML from message text

def test_no_inner_html_in_the_terminal_code():
    for name in ("term.js", "app.js", "store.js", "views/run.js", "views/technical.js", "views/task.js",
                 "views/activity.js", "views/files.js", "views/nav.js", "views/palette.js", "views/home.js"):
        src = (UI / name).read_text(encoding="utf-8")
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", src), name


def test_terminal_text_goes_in_as_text_nodes():
    src = (UI / "views" / "run.js").read_text(encoding="utf-8")
    block = src[src.index("export function termBlock"):src.index("function updateBlocks")]
    assert "textContent" in block and "createTextNode" in block
    assert "className = seg.cls" in block                            # the class comes from parseSgr's fixed set
    term = (UI / "term.js").read_text(encoding="utf-8")
    assert "innerHTML" not in term


def test_the_app_handles_shell_messages_and_the_tab_exists():
    app = (UI / "app.js").read_text(encoding="utf-8")
    assert "m.type === 'shell'" in app and "touch('shell')" in app
    assert "['terminal', 'Commands']" in (UI / "views" / "technical.js").read_text(encoding="utf-8")   # the inspector's tab, now in Technical
    run = (UI / "views" / "run.js").read_text(encoding="utf-8")
    assert "/calls/${enc(call)}/stop" in run


def test_mock_server_streams_a_shell_step_and_answers_stop():
    src = (UI / "dev" / "mock_server.py").read_text(encoding="utf-8")
    assert '"type": "shell"' in src and "\\x1b]52;c;aGk=\\x07" in src and '"calls"' in src


# ---- the terminal interface

def renderer(verbose=False, width=60):
    th = make_theme("amber")
    c = Console(record=True, width=width, force_terminal=False, color_system=None, legacy_windows=False,
                highlight=False, file=open(os.devnull, "w", encoding="utf-8"))
    c.push_theme(th.rich())
    return Renderer(c, th, live=True, verbose=verbose), c


START = {"call": "c1", "command": "make all", "background": False, "text": "", "done": False}


def test_tail_is_the_last_six_lines_plain_and_cut():
    r, c = renderer()
    r.shell(START)
    r.shell({"call": "c1", "text": "".join(f"line {i}\n" for i in range(1, 11)), "done": False})
    assert r.shell_tail(60) == [f"line {i}" for i in range(5, 11)]
    r.shell({"call": "c1", "text": "\x1b[31mred\x1b[0m \x1b]52;c;aGk=\x07ok\n" + "x" * 200 + "\n", "done": False})
    tail = r.shell_tail(40)
    assert tail[-2] == "red ok" and len(tail) == 6
    assert len(tail[-1]) <= 34 and tail[-1].endswith(r.theme.marks["ellipsis"])
    assert all("\x1b" not in ln for ln in tail)
    assert c.export_text(clear=False).strip() == ""                              # nothing permanent in normal mode


def test_tail_follows_progress_redraws_and_holds_the_open_line():
    r, _ = renderer()
    r.shell(START)
    r.shell({"call": "c1", "text": "10%\r50%\r", "done": False})
    r.shell({"call": "c1", "text": "99%", "done": False})
    assert r.shell_tail(60) == ["99%"]
    r.shell({"call": "c1", "text": "\rdone\n", "done": False})
    assert r.shell_tail(60) == ["done"]


def test_tail_is_gone_at_the_end_and_the_result_line_prints_as_usual():
    r, c = renderer()
    r.shell(START)
    r.shell({"call": "c1", "text": "a\nb\n", "done": False})
    assert r.shell_tail(60) == ["a", "b"]
    r.shell({"call": "c1", "text": "", "done": True, "code": 0, "seconds": 1.0, "stopped": False})
    assert r.shell_tail(60) == []
    assert c.export_text(clear=False).strip() == ""
    r.event({"type": "tool", "call_id": "c1", "name": "shell_run", "args": {"command": "make all"},
             "content": "exit 0\na\nb\n", "ok": True, "seconds": 1.0, "data": {"exit": 0}})
    assert "Ran a command" in c.export_text(clear=False)


def test_verbose_prints_every_line_permanently():
    r, c = renderer(verbose=True)
    r.shell(START)
    r.shell({"call": "c1", "text": "".join(f"out {i}\n" for i in range(1, 9)) + "tail", "done": False})
    assert r.shell_tail(60) == []                                     # no tail: the lines are printed
    text = c.export_text(clear=False)
    assert all(f"out {i}" in text for i in range(1, 9)) and "tail" not in text   # the open line waits
    r.shell({"call": "c1", "text": "", "done": True, "code": 0, "seconds": 0.1, "stopped": False})
    assert "tail" in c.export_text(clear=False)
    r.event({"type": "tool", "call_id": "c1", "name": "shell_run", "args": {"command": "make all"},
             "content": "exit 0\nout 1\n", "ok": True, "seconds": 1.0, "data": {}})
    assert c.export_text(clear=False).count("out 1") == 1                        # the result is not printed a second time


def test_a_new_run_starts_with_no_tail():
    r, _ = renderer()
    r.shell(START)
    r.shell({"call": "c1", "text": "a\n", "done": False})
    r.begin_run()
    assert r.shell_tail(60) == []


def test_plain_removes_colour_and_controls():
    assert plain("\x1b[1;32mok\x1b[0m\x1b[2J\x07\x1b]8;;http://x\x07go\x1b]8;;\x07\x9b5A") == "okgo"


def test_the_terminal_interface_gives_the_loop_an_output_stream():
    src = (Path(__file__).resolve().parents[2] / "cuse" / "tui" / "app.py").read_text(encoding="utf-8")
    assert '"on_output": output' in src and "ShellStream(self._shell" in src
