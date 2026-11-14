"""The screen locked during a run (8 Oct: the owner's account was locked out).

On Windows 11 the lock screen is on the desktop cuse types into, so keys sent
after it locks go into its password box, and an Enter is a wrong password. What
must hold: no real key or click is sent while it is locked, from any path; the
run waits for the person to unlock and carries on, never signs in; and the
display is kept on while a run works."""
import pytest

from agent import primitives
from legacy.agent_engine import engine, engine_graph


def test_no_real_key_or_click_is_sent_while_locked(monkeypatch):
    sent = []
    monkeypatch.setattr(primitives, "screen_locked", lambda: True)
    monkeypatch.setattr(primitives.ctypes.windll.user32, "SendInput",
                        lambda *a: sent.append(a) or 1, raising=False)
    for call in (lambda: primitives.pyautogui.press("enter"),
                 lambda: primitives.pyautogui.write("hunter2"),
                 lambda: primitives.pyautogui.hotkey("ctrl", "v"),
                 lambda: primitives.pyautogui.click(5, 5),
                 lambda: primitives.type_text.__wrapped__("Ana Lopez")):
        with pytest.raises(primitives.ScreenLocked):
            call()
    assert sent == []


def test_every_real_input_of_pyautogui_is_guarded():
    for name in ("press", "write", "typewrite", "hotkey", "keyDown", "keyUp", "click", "doubleClick",
                 "rightClick", "moveTo", "dragTo", "scroll", "mouseDown", "mouseUp"):
        assert getattr(getattr(primitives.pyautogui, name), "lock_guarded", False), name


def test_a_long_text_stops_the_moment_it_locks(monkeypatch):
    sent, checks = [], {"n": 0}

    def locked():
        checks["n"] += 1
        return checks["n"] > 1               # locks after the first 8 characters
    monkeypatch.setattr(primitives, "screen_locked", locked)
    monkeypatch.setattr(primitives.ctypes.windll.user32, "SendInput",
                        lambda *a: sent.append(a) or 1, raising=False)
    with pytest.raises(primitives.ScreenLocked):
        primitives.type_text.__wrapped__("a long reply carried over from a chat", interval=0)
    assert len(sent) == 16                   # 8 characters, down and up: nothing after


def test_the_run_waits_for_the_unlock_and_carries_on(monkeypatch):
    states = iter([True, True, False])
    monkeypatch.setattr(engine_graph.primitives, "screen_locked", lambda: next(states))
    monkeypatch.setattr(engine_graph.panel, "stopped", lambda: False)
    monkeypatch.setattr(engine_graph, "_notify", lambda: None)
    monkeypatch.setattr(engine_graph.time, "sleep", lambda s: None)
    assert engine_graph._handover({"kind": "handover", "why": engine.LOCKED_WHY}) is True


def test_a_screen_that_stays_locked_ends_the_run_and_is_never_replanned(monkeypatch):
    from legacy.agent_engine import planner
    monkeypatch.setattr(engine_graph.primitives, "screen_locked", lambda: True)
    monkeypatch.setattr(engine_graph.panel, "stopped", lambda: False)
    monkeypatch.setattr(engine_graph, "_notify", lambda: None)
    monkeypatch.setattr(engine_graph.settings, "LOCK_WAIT_SECONDS", 0)
    assert engine_graph._handover({"kind": "handover", "why": engine.LOCKED_WHY}) is False
    assert planner.ends_the_plan("the screen stayed locked: cuse never signs in")


def test_unattended_still_waits_for_the_person_to_unlock(monkeypatch):
    monkeypatch.setattr(engine_graph.settings, "UNATTENDED", True)
    states = iter([True, False])
    monkeypatch.setattr(engine_graph.primitives, "screen_locked", lambda: next(states))
    monkeypatch.setattr(engine_graph.panel, "stopped", lambda: False)
    monkeypatch.setattr(engine_graph, "_notify", lambda: None)
    monkeypatch.setattr(engine_graph.time, "sleep", lambda s: None)
    assert engine_graph._handover({"kind": "handover", "why": engine.LOCKED_WHY}) is True


def test_the_display_is_kept_on_while_a_run_works_and_let_go_after(monkeypatch):
    calls = []
    monkeypatch.setattr(primitives.ctypes.windll.kernel32, "SetThreadExecutionState",
                        lambda flags: calls.append(flags) or 1, raising=False)
    with primitives.awake():
        with primitives.awake():             # a plan's step inside a plan: one request
            pass
    on = primitives.ES_CONTINUOUS | primitives.ES_SYSTEM_REQUIRED | primitives.ES_DISPLAY_REQUIRED
    assert calls == [on, primitives.ES_CONTINUOUS]


def test_an_administrator_window_in_front_is_not_a_lock(monkeypatch):
    # Windows refuses the input desktop to cuse behind an elevated window too
    # (live, 1 Oct): that is the person's window, and the guard must not stop.
    import conftest
    user32 = primitives.ctypes.windll.user32
    monkeypatch.setattr(user32, "OpenInputDesktop", lambda *a: 0, raising=False)
    monkeypatch.setattr(primitives, "elevated_in_front", lambda: "Administrator: PowerShell")
    assert conftest.REAL_SCREEN_LOCKED() is False
    monkeypatch.setattr(primitives, "elevated_in_front", lambda: None)
    assert conftest.REAL_SCREEN_LOCKED() is True


def test_working_behind_the_person_their_window_in_front_stops_nothing(monkeypatch):
    class Page:
        background = True
        def _mine(self, hwnd): return hwnd == 42
    run = engine.Run.__new__(engine.Run)
    run.page = Page()
    monkeypatch.setattr(primitives, "user32_foreground", lambda: 7)       # theirs
    assert run.working_behind()
    monkeypatch.setattr(primitives, "user32_foreground", lambda: 42)      # the app's own
    assert not run.working_behind()
    run.page.background = False
    monkeypatch.setattr(primitives, "user32_foreground", lambda: 7)
    assert not run.working_behind()
