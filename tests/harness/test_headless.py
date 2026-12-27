"""A task is headless or not, as the person chose for it (docs/designs/island.md, section 4)."""
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from cuse import cli, interrupt
from cuse import config as config_module
from cuse.app.runs import Refused, Runs
from cuse.config import Config
from cuse.loop import Outcome

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="real input is sent on Windows")


# ---- the choice

@pytest.mark.parametrize("had, chosen, browser", [
    ("own", True, "headless"), ("everyday", True, "headless"), ("headless", True, "headless"),
    ("headless", False, "own"), ("own", False, "own"), ("everyday", False, "everyday")])
def test_the_choice_decides_the_browser(had, chosen, browser):
    cfg = Config(browser={"use": had})
    cfg.choose_headless(chosen)
    assert cfg.headless is chosen and cfg.browser["use"] == browser


def test_not_headless_is_on_the_persons_own_screen():
    cfg = Config(desktop={"own": "on"})
    cfg.choose_headless(False)
    assert cfg.desktop["own"] == "off"


def test_not_chosen_leaves_everything_as_the_settings_say():
    cfg = Config(browser={"use": "headless"}, desktop={"own": "on"})
    cfg.choose_headless(None)
    assert cfg.headless is None and cfg.browser["use"] == "headless" and cfg.desktop["own"] == "on"


@pytest.fixture
def started(monkeypatch, tmp_path):
    got = {}

    def fake_run(goal, *, config, session, **kw):
        got["config"] = config
        return Outcome("done", "ok", 1, 0.1, {}, session.id, "")
    monkeypatch.setattr(cli.loop, "run", fake_run)
    monkeypatch.setattr("cuse.tui.firstrun.needs_key", lambda cfg: False)
    monkeypatch.setattr(config_module, "load", lambda *a, **k: Config(root=tmp_path))
    return got


@pytest.mark.parametrize("flags, headless", [([], None), (["--headless"], True), (["--no-headless"], False)])
def test_the_command_line_chooses(started, flags, headless):
    cli.main(["--json", *flags, "goal"])
    assert started["config"].headless is headless


@pytest.mark.parametrize("flags", [["--headless", "--browser", "own"], ["--no-headless", "--browser", "headless"]])
def test_two_flags_that_disagree_are_refused(started, flags, capsys):
    with pytest.raises(SystemExit):
        cli.main(["--json", *flags, "goal"])
    assert "headless" in capsys.readouterr().err and not started


def test_the_app_chooses_for_one_task():
    def configure(options):
        return Runs._configure(SimpleNamespace(), Config(), options)
    assert configure({}).headless is None
    assert configure({"headless": True}).browser["use"] == "headless"
    assert configure({"headless": False}).headless is False
    with pytest.raises(Refused):
        configure({"headless": "yes"})


# ---- headless: no real input

@windows_only
def test_no_real_key_or_click_is_sent_from_a_headless_task(monkeypatch):
    from agent import primitives
    from cuse.tools.own_desktop import NoRealInput
    monkeypatch.setattr(primitives, "_check_screen", lambda: None)
    monkeypatch.setattr(primitives.stop, "refuse", lambda: None)
    here, other = interrupt.Interrupt(), interrupt.Interrupt()
    here.headless = True
    with interrupt.calling(here, "app"):
        for ask in (primitives.check_unlocked, primitives.check_turn):
            with pytest.raises(NoRealInput, match="headless"):
                ask()
    with interrupt.calling(other, "app"):       # another task of the same cuse may
        primitives.check_unlocked()


@windows_only
def test_app_windows_take_real_input_as_the_task_was_started(monkeypatch):
    from cuse.tools import app
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(window=lambda h: SimpleNamespace()))
    for headless, refuses, first in ((None, False, False), (True, True, False), (False, False, True)):
        win = app._surface(SimpleNamespace(state={}, config=Config(headless=headless)), 5)
        assert getattr(win, "no_real_input", False) is refuses and getattr(win, "real_first", False) is first


@windows_only
def test_screen_tools_of_a_headless_task_say_what_to_use():
    from cuse.tools import screen
    said = screen._turn(SimpleNamespace(state={}, config=Config(headless=True)))
    assert not said.ok and "headless" in said.text and "app_" in said.text
    assert screen._turn(SimpleNamespace(state={}, config=Config(headless=False))) is None


# ---- not headless: the real pointer and keys come first

@pytest.fixture
def win(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("real input is sent on Windows")
    from agent.native import window as native
    w = native.Window.__new__(native.Window)
    w.pid, w.background, w.patterns_first, w.real_first, w._no_posts, w.sent = 1, True, True, True, set(), []
    w.answer = (True, {})
    monkeypatch.setattr(native.stop, "refuse", lambda: None)
    monkeypatch.setattr(native, "_centre", lambda e: (5, 6))
    monkeypatch.setattr(native, "_on_desktop", lambda e: False)
    monkeypatch.setattr(native, "_pattern", lambda e, p: None)
    monkeypatch.setattr(native.Window, "_front_kept", lambda self, wait=0.0: nullcontext())
    monkeypatch.setattr(native.Window, "_real_click_at", lambda self, x, y: (self.sent.append(("real", x, y)), self.answer)[1])
    monkeypatch.setattr(native.Window, "_pattern_press", lambda self, e: (self.sent.append("pattern"), (True, {}))[1])
    return w


def element():
    return SimpleNamespace(ControlTypeName="ButtonControl", NativeWindowHandle=0, IsOffscreen=False)


def test_a_button_is_clicked_with_the_real_pointer(win):
    assert win._press(element(), "button") == (True, {})
    assert win.sent == [("real", 5, 6)] and win._rung == "real"


def test_a_click_that_could_not_be_made_goes_the_usual_way(win):
    win.answer = (False, {"why": "covered"})
    assert win._press(element(), "button")[0] and win.sent == [("real", 5, 6), "pattern"]


def test_a_stopped_click_is_not_made_another_way(win):
    win.answer = (False, {"why": "stopped", "stopped": True})
    assert win._press(element(), "button") == win.answer and win.sent == [("real", 5, 6)]


def test_without_the_choice_the_pattern_comes_first(win):
    win.real_first = False
    assert win._press(element(), "button")[0] and win.sent == ["pattern"]


@windows_only
def test_what_was_clicked_stays_in_front(monkeypatch):
    """The person watches it work: the window and the pointer are not put back after each click."""
    from agent.native import window as native
    w = native.Window.__new__(native.Window)
    w.background, w.real_first, fronted = True, True, []
    monkeypatch.setattr(native.primitives, "check_unlocked", lambda: None)
    monkeypatch.setattr(native.primitives, "check_turn", lambda: None)
    monkeypatch.setattr(native.primitives, "wait_for_pause", lambda: None)
    monkeypatch.setattr(native.primitives, "put_pointer", lambda at: pytest.fail("the pointer was put back"))
    monkeypatch.setattr(native.stop, "refuse", lambda: None)
    monkeypatch.setattr(native.Window, "_front_kept", lambda self, wait=0.0: pytest.fail("the front was given back"))
    monkeypatch.setattr(native.Window, "_front_for_real_input", lambda self: fronted.append(1))
    with w._borrowed():
        pass
    assert fronted == [1]


@windows_only
@pytest.mark.parametrize("real_first, text, typed", [(True, "Ada", True), (True, "a" * 5000, False), (False, "Ada", False)])
def test_short_text_is_typed_and_long_text_is_put_in(monkeypatch, real_first, text, typed):
    from cuse.tools import app
    field, calls = {"value": ""}, []

    class Win(SimpleNamespace):
        def _element(self, c):
            return object(), {}

        def _stale(self, *a):
            return None

        def control_fill(self, *a):
            return None

        def _set_text(self, el, t):
            calls.append("set")
            field["value"] = t
            return True
    monkeypatch.setattr(app, "_in_browser", lambda el: False)
    monkeypatch.setattr(app, "_read_field", lambda el: field["value"])
    monkeypatch.setattr(app, "VALUE_WAIT", 0)
    monkeypatch.setattr(app, "_type_real", lambda w, el, t: (calls.append("typed"), field.update(value=t)))
    ok, detail = app._fill_field(Win(real_first=real_first), {}, text)
    assert ok and calls == (["typed"] if typed else ["set"]) and detail["rung"] == ("real" if typed else "message")
