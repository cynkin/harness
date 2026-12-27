"""The full-screen window (docs/designs/cli-site-design.md, "Full screen"): the log kept as
renderables and drawn again at a new width or theme, the header's /scale, the painted background,
the scrolled status line, and a conversation driven through the screen: a run with its approval,
/scale, /theme, /copy, /history picked, a !command, scrolling and /clear."""
import io
import threading
import time

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console
from rich.padding import Padding
from rich.text import Text

from cuse.config import Config
from cuse.tui import banner, screen as screen_module, window
from cuse.tui import theme as theme_module
from cuse.tui.app import Conversation

from .test_tui_app import Script, until, waiting


def _plain(lines):
    return ["".join(t for _, t in line) for line in lines]


class _Conv:
    """Just what Screen.log rendering reads."""
    def __init__(self, theme):
        self.theme = theme


def test_log_is_drawn_again_at_a_new_width_and_theme(colour_terminal):
    dark = theme_module.make("cuse", "utf-8", "dark")
    log = screen_module.Log()
    holder = _Conv(dark)

    def render(entry, width):
        return screen_module.to_lines(screen_module.render_ansi(entry.objects, entry.kw, width, holder.theme.rich()))

    log.add((Padding(Text("word " * 30, style="muted"), (0, 0, 0, 2)),), {})
    wide = log.lines(120, 0, render)
    narrow = log.lines(40, 0, render)
    assert len(narrow) > len(wide)                       # laid out again at the new width
    assert all(len(l) <= 40 for l in _plain(narrow))
    dark_style = "".join(s for line in log.lines(80, 0, render) for s, _ in line)
    holder.theme = theme_module.make("cuse", "utf-8", "light")
    light_style = "".join(s for line in log.lines(80, 1, render) for s, _ in line)
    assert "#9c919a" in dark_style and "#6b5a67" in light_style   # muted, in each set's colour
    log.add(("second",), {})
    assert _plain(log.lines(80, 1, render))[-1].startswith("second")   # appended, the rest kept
    log.clear()
    assert log.lines(80, 1, render) == []


def test_header_scales():
    assert [len(banner.mark_rows(s)) for s in (1, 2, 3)] == [3, 5, 10]
    assert len(banner.mark_rows(3)[0]) == 2 * len(banner.mark_rows(2)[0])
    assert banner.fit_scale(3, 200) == 3 and banner.fit_scale(3, 100) == 2 and banner.fit_scale(2, 74) == 1
    t = theme_module.make("cuse", "utf-8", "dark")
    info = banner.Info(version="0.2.0", model="deepseek:deepseek-chat", mode="ask", workdir=r"D:\w")
    c = Console(file=io.StringIO(), width=120, color_system=None)
    c.print(banner.window_header(info, t, 120, scale=2))
    rows = [l for l in c.file.getvalue().splitlines() if l.strip()]
    assert len(rows) == 5 and "cuse  0.2.0" in rows[0]


def test_status_says_how_far_the_log_is_scrolled():
    t = theme_module.make("cuse", "utf-8", "dark")
    s = "".join(x for _, x in window.status(t, 120, mode="ask", model="m", effort="e", agents="no agents",
                                             scrolled=12))
    assert s.rstrip().endswith("↑ 12 lines · Ctrl+End")


def test_menu_is_painted_solid():
    """prompt-diffs-screens.md, 3: the list of options is its own painted panel, so the log
    under it never shows through; the chosen row has a colour of its own."""
    t = theme_module.make("cuse", "utf-8", "light")
    rules = dict(window.style(t, bg="bg:#fbf7f2").style_rules)
    panel, on = theme_module.PANELS["light"]
    assert f"bg:{panel}" in rules["completion-menu"] and "default" not in rules["completion-menu"]
    assert f"bg:{panel}" in rules["completion-menu.meta.completion"]
    assert f"bg:{on}" in rules["completion-menu.completion.current"]
    mono = dict(window.style(theme_module.make("mono", "utf-8")).style_rules)
    assert "reverse" in mono["completion-menu.completion.current"]


def _screen_chat(tmp_path, drive, monkeypatch=None):
    cfg = Config(root=tmp_path)
    cfg.limits["approval_seconds"] = 5
    console = Console(file=io.StringIO(), width=100, force_terminal=False, color_system=None, legacy_windows=False)
    script = Script()
    seen = {}
    with create_pipe_input() as inp:
        conv = Conversation(cfg, workdir=tmp_path, console=console, pt_input=inp, pt_output=DummyOutput(),
                            run=script, patch=False, show_banner=False)
        conv.full_screen = True
        errors = []

        def wrapped():
            try:
                until(lambda: conv.screen is not None and conv.screen.app.is_running)
                seen["screen"] = conv.screen
                time.sleep(0.2)
                drive(conv, inp, seen)
            except BaseException as e:
                errors.append(e)
                conv._stop()
                time.sleep(0.2)
                inp.send_text("/exit\r")
        t = threading.Thread(target=wrapped, daemon=True)
        t.start()
        rc = conv.converse(window=True)
        t.join(5)
        if errors:
            raise errors[0]
    return conv, script, seen, rc


def _log_text(scr):
    return "\n".join(_plain(scr.log.lines(80, scr.generation, scr._render)))


def test_full_screen_conversation(tmp_path, monkeypatch):
    copied = []
    from agent import clipboard
    monkeypatch.setattr(clipboard, "write", lambda text: copied.append(text) or True)

    def drive(conv, inp, seen):
        scr = seen["screen"]
        assert "Give this PC a goal" in "".join(t for _, t in scr.app.layout.container.content.children[4].content
                                                .content.input_processors[2]
                                                .apply_transformation(_TI(scr)).fragments)
        menu = scr.app.layout.container.floats[0]   # the completion menu: above the rule, a row clear
        assert not menu.ycursor and menu.bottom == 1 + 4
        inp.send_text("one\r")
        until(waiting(conv, "approval"))
        assert scr._middle()[-1] == ("", "\n")        # a blank row between the approval rows and the rule
        assert conv._run_marker()[0][1].startswith("1-4")
        inp.send_text("1")
        until(lambda: conv.totals["runs"] == 1 and not conv.running)
        text = _log_text(scr)
        assert "› one" in text and "All done." in text
        inp.send_text("/copy\r")
        until(lambda: copied)
        assert copied == ["All **done**."]
        inp.send_text("/scale 3\r")
        until(lambda: conv.settings.get("header_scale") == 3)
        gen = scr.generation
        inp.send_text("/theme cuse light\r")
        until(lambda: scr.generation > gen)
        assert conv.theme.light and scr.base_style() == "bg:#fbf7f2 fg:#1e1320"
        inp.send_text("/history\r")
        until(lambda: scr.picking is not None)
        inp.send_text("\r")                            # Enter takes the first row
        until(lambda: scr.picking is None)
        inp.send_text("!echo screen-shell-hi\r")
        until(lambda: len(conv.attached) == 1, 20)
        assert "screen-shell-hi" in _log_text(scr)
        for _ in range(30):
            conv.say("filler line")
        until(lambda: len(scr.log.lines(80, scr.generation, scr._render)) > scr.log_height + 5)
        scr.scroll(-5)
        assert scr.top is not None
        scr.to_bottom()
        assert scr.top is None
        inp.send_text("/clear\r")
        until(lambda: not scr.log.entries or _log_text(scr).count("filler") == 0)
        inp.send_text("/exit\r")

    conv, script, seen, rc = _screen_chat(tmp_path, drive)
    assert rc == 0 and script.calls[0]["answer"] == "once"
    assert conv.screen is None and conv.console is conv.terminal       # handed back after


class _TI:
    """A TransformationInput for the placeholder: an empty first line."""
    def __init__(self, scr):
        from prompt_toolkit.document import Document
        self.lineno, self.document, self.fragments = 0, Document(""), []
