"""Background input for desktop apps (docs/designs/background-input.md).

Windows, the pointer and UI Automation are stood in. What must hold: an input
done the quiet way leaves the person's window in front and their pointer where
it was; one that brings the app forward gives the front back, but not while a
menu it opened is still open; real input is borrowed and handed back; a
shortcut is pressed as the control the app names for it; nothing is chosen by
an app's name."""
import threading
import time
from types import SimpleNamespace

import pytest

from agent.native import window as native

PERSON, APP = 7, 42


class Front:
    """The window in front, and who asked for it."""
    def __init__(self):
        self.now, self.put_back = PERSON, []

    def bring_back(self, hwnd):
        self.put_back.append(hwnd)
        self.now = hwnd
        return True


@pytest.fixture
def win(monkeypatch):
    front = Front()
    monkeypatch.setattr(native.user32, "GetForegroundWindow", lambda: front.now, raising=False)
    monkeypatch.setattr(native.user32, "IsWindow", lambda hwnd: hwnd in (PERSON, APP), raising=False)
    monkeypatch.setattr(native.primitives, "bring_back", front.bring_back)
    monkeypatch.setattr(native.primitives, "person_input_at", lambda: None)
    w = native.Window.__new__(native.Window)
    w.background, w.bring_to_front, w.pid = True, True, 1
    w._owed, w.front_returned, w.elements, w._known = None, 0, {}, set()
    monkeypatch.setattr(w, "_mine", lambda hwnd: hwnd == APP, raising=False)
    monkeypatch.setattr(w, "_menu_open", lambda: False, raising=False)

    def to_front():
        front.now = APP
    monkeypatch.setattr(w, "_front", to_front, raising=False)
    w.front = front
    return w


def test_the_person_gets_their_window_back_when_the_app_came_forward(win):
    with win._front_kept():
        win.front.now = APP                     # a modern app's Invoke brought it forward
    assert win.front.put_back == [PERSON] and win.front.now == PERSON and win.front_returned == 1


def test_nothing_is_put_back_when_nothing_moved(win):
    with win._front_kept():
        pass                                    # a posted message: the front never moved
    assert win.front.put_back == []


def test_an_app_that_comes_forward_late_is_sent_back_at_the_next_input(win):
    with win._front_kept():
        pass
    win.front.now = APP                         # it came forward after the call had returned
    with win._front_kept():
        pass
    assert win.front.put_back == [PERSON]


def test_the_person_choosing_the_app_themselves_is_left_alone(win, monkeypatch):
    with win._front_kept():
        pass                                    # owed, the app not forward
    monkeypatch.setattr(native.primitives, "person_input_at", lambda: time.time() + 1)
    win.front.now = APP                         # they clicked into the app
    with win._front_kept():
        pass
    assert win.front.put_back == [] and win.front.now == APP


def test_an_open_menu_keeps_the_app_in_front_until_it_closes(win, monkeypatch):
    # Paint's File menu closed the moment Paint lost the front (8 Oct).
    monkeypatch.setattr(win, "_menu_open", lambda: True)
    with win._front_kept():
        win.front.now = APP
    assert win.front.put_back == [] and win._owed == PERSON
    monkeypatch.setattr(win, "_menu_open", lambda: False)
    with win._front_kept():                     # the menu's item chosen: it closed
        pass
    assert win.front.put_back == [PERSON]


def test_the_end_of_a_run_gives_an_owed_front_back(win):
    win._owed, win.front.now = PERSON, APP
    win.give_front_back()
    assert win.front.put_back == [PERSON]


def test_off_means_the_app_is_brought_forward_and_left_there(win):
    win.background = False
    with win._borrowed():
        pass
    assert win.front.now == APP and win.front.put_back == []


def test_borrowed_input_waits_for_a_pause_and_puts_the_pointer_back(win, monkeypatch):
    calls = []
    at = {"p": (500, 300)}
    monkeypatch.setattr(native.primitives, "wait_for_pause", lambda: calls.append("pause") or True)
    monkeypatch.setattr(native.primitives, "pointer", lambda: at["p"])
    monkeypatch.setattr(native.primitives, "put_pointer", lambda p: calls.append(("pointer", p)))
    with win._borrowed():
        assert win.front.now == APP
        at["p"] = (20, 30)                      # the real click moved it
    assert calls == ["pause", ("pointer", (500, 300))]
    assert win.front.now == PERSON


def test_a_person_still_typing_holds_borrowed_input_up(monkeypatch):
    # A clock of the test's own: the PC's is late when busy, and time.monotonic steps by 16 ms.
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(native.primitives, "time", SimpleNamespace(
        time=lambda: clock.now, sleep=lambda s: setattr(clock, "now", clock.now + s)))
    monkeypatch.setattr(native.primitives, "person_input_at", lambda: 1000.0)
    assert native.primitives.wait_for_pause(quiet=0.3, cap=0.2) is False
    assert clock.now >= 1000.2
    monkeypatch.setattr(native.primitives, "person_input_at", lambda: clock.now - 5)
    assert native.primitives.wait_for_pause(quiet=0.3, cap=0.2) is True


@pytest.mark.parametrize("a, b", [("Ctrl+S", "ctrl+s"), ("Ctrl + Shift + N", "shift+ctrl+n"),
                                  ("Control+Z", "ctrl+z"), ("Esc", "escape")])
def test_a_shortcut_is_one_however_it_is_written(a, b):
    assert native._keys(a) == native._keys(b)


class Element:
    def __init__(self, name, accelerator="", enabled=True, framework="XAML", patterns=(), hwnd=0,
                 kind="ButtonControl"):
        self.Name, self.AcceleratorKey, self.IsEnabled = name, accelerator, enabled
        self.FrameworkId, self.NativeWindowHandle, self.ControlTypeName = framework, hwnd, kind
        self.patterns, self.pressed = dict(patterns), []

    def GetPattern(self, pattern_id):
        return self.patterns.get(pattern_id)


def test_a_shortcut_presses_the_control_the_app_names_for_it(win, monkeypatch):
    save = Element("Save", "Ctrl+S")
    win.elements = {"1": Element("Undo", "Ctrl+Z"), "2": save, "3": {"label": "seen by OCR"}}
    pressed, keys = [], []
    monkeypatch.setattr(win, "_click", lambda e, role: pressed.append((e.Name, role)) or (True, {}))
    monkeypatch.setattr(native.primitives.pyautogui, "hotkey", lambda *k: keys.append(k))
    win.shortcut("ctrl+s")
    assert pressed == [("Save", "button")] and keys == []


def test_a_shortcut_no_control_names_is_borrowed_real_input(win, monkeypatch):
    win.elements = {"1": Element("Save", "Ctrl+S", enabled=False)}
    keys = []
    monkeypatch.setattr(native.primitives, "wait_for_pause", lambda: True)
    monkeypatch.setattr(native.primitives, "pointer", lambda: (1, 1))
    monkeypatch.setattr(native.primitives.pyautogui, "hotkey", lambda *k: keys.append((k, win.front.now)))
    win.shortcut("ctrl+s")
    assert keys == [(("ctrl", "s"), APP)] and win.front.now == PERSON


class Pattern:
    def __init__(self, log, name, until=None, fail=False):
        self.log, self.name, self.until, self.fail = log, name, until, fail

    def _do(self, waitTime=0.5):            # uiautomation's own default
        if self.fail:
            raise RuntimeError("refused")
        if self.until:
            self.until.wait(30)
        self.log.append(self.name)
    Invoke = Toggle = Select = Expand = _do


def test_a_control_is_pressed_by_its_first_pattern(win, monkeypatch):
    log = []
    P = native.auto.PatternId
    monkeypatch.setattr(native, "_pattern", lambda e, pid: e.GetPattern(pid))
    monkeypatch.setattr(native.auto, "InitializeUIAutomationInCurrentThread", lambda: None)
    monkeypatch.setattr(native.auto, "UninitializeUIAutomationInCurrentThread", lambda: None)
    tool = Element("Text", patterns={P.TogglePattern: Pattern(log, "toggle")})
    assert win._pattern_press(tool) == (True, {}) and log == ["toggle"]
    menu = Element("File", patterns={P.ExpandCollapsePattern: Pattern(log, "expand"),
                                     P.InvokePattern: Pattern(log, "invoke")})
    assert win._pattern_press(menu) == (True, {}) and log[-1] == "invoke"
    assert win._pattern_press(Element("Picture")) is None            # nothing to press it with
    broken = Element("Gone", patterns={P.InvokePattern: Pattern(log, "x", fail=True)})
    assert win._pattern_press(broken)[0] is False


def test_a_press_still_waiting_on_what_it_opened_is_left_to_finish(win, monkeypatch):
    # A WinForms Invoke on "Settings..." waited past 5 s for its dialog (8 Oct).
    log, answered = [], threading.Event()
    P = native.auto.PatternId
    monkeypatch.setattr(native, "_pattern", lambda e, pid: e.GetPattern(pid))
    monkeypatch.setattr(native.auto, "InitializeUIAutomationInCurrentThread", lambda: None)
    monkeypatch.setattr(native.auto, "UninitializeUIAutomationInCurrentThread", lambda: None)
    monkeypatch.setattr(native, "PATTERN_WAIT", 0.1)
    monkeypatch.setattr(win, "_in_time", lambda call: native.Window._in_time(call, 0.1))
    stuck = Element("Settings...", patterns={P.InvokePattern: Pattern(log, "invoke", until=answered)})
    try:
        ok, detail = win._pattern_press(stuck)
    finally:
        answered.set()
    assert ok and "still answering" in detail["waiting"]


def test_text_by_message_only_to_a_field_that_is_its_own_window(win, monkeypatch):
    sent = []
    monkeypatch.setattr(native.user32, "SendMessageTimeoutW",
                        lambda hwnd, msg, *a: sent.append((hwnd, msg)) or 1, raising=False)
    page = Element("Text editor", framework="Win32", hwnd=99, kind="DocumentControl")   # a RichEdit page
    assert win._set_text(page, "hello") and sent == [(99, native.WM_SETTEXT)]
    assert not win._set_text(Element("Search", framework="XAML", kind="EditControl"), "x")
    assert not win._set_text(Element("OK", framework="Win32", hwnd=5, kind="ButtonControl"), "x")
    win.background = False
    assert not win._set_text(page, "x") and len(sent) == 1


def test_a_key_is_posted_unless_the_window_dropped_a_posted_click_this_run(win, monkeypatch):
    posted, pressed = [], []

    class Top:
        NativeWindowHandle = APP
    monkeypatch.setattr(win, "windows", lambda: [Top()], raising=False)
    monkeypatch.setattr(win, "_focus", lambda hwnd: 55, raising=False)
    monkeypatch.setattr(native.user32, "GetAncestor", lambda hwnd, how: APP, raising=False)
    monkeypatch.setattr(win, "_post_key", lambda hwnd, name: posted.append((hwnd, name)), raising=False)
    monkeypatch.setattr(native.primitives, "wait_for_pause", lambda: True)
    monkeypatch.setattr(native.primitives, "pointer", lambda: (1, 1))
    monkeypatch.setattr(native.primitives.pyautogui, "press", lambda k: pressed.append((k, win.front.now)))
    win._no_posts = set()
    win.key("Escape")                           # nothing known: posted, quietly
    win._no_posts = {APP}                       # a posted click to it was dropped this run
    win.key("Escape")
    assert posted == [(55, "Escape")] and pressed == [("escape", APP)] and win.front.now == PERSON


def test_a_dropped_posted_click_climbs_to_the_pattern_and_is_remembered_for_the_run(win, monkeypatch):
    P = native.auto.PatternId
    log = []
    button = Element("Seven", patterns={P.InvokePattern: Pattern(log, "invoke")})
    win.elements, win._rung, win._no_posts = {"1": button}, "posted", set()
    monkeypatch.setattr(native, "_pattern", lambda e, pid: e.GetPattern(pid))
    monkeypatch.setattr(native, "_centre", lambda e: (10, 10))
    monkeypatch.setattr(win, "_own_window_at", lambda x, y: 77, raising=False)
    monkeypatch.setattr(native.user32, "GetAncestor", lambda hwnd, how: 70, raising=False)
    monkeypatch.setattr(win, "_in_time", lambda call: call() or True)
    assert win.escalate({"id": "1"}) == (True, {"rung": "pattern"}) and log == ["invoke"]
    assert win._no_posts == {70} and win._drops_posts(button)
    # A new Window is a new run: nothing carried over.
    assert native.Window(1)._no_posts == set()


def test_nothing_names_an_app_or_a_ui_framework():
    """The rung comes from what the control is and what it did this run; the
    design forbids lists of apps or frameworks (the owner, 8 Oct)."""
    source = open(native.__file__, encoding="utf-8").read().lower()
    for name in ("calculator", "mspaint", "notepad.exe", "paint.exe", "calc.exe"):
        assert f'"{name}"' not in source
    for framework in ('"xaml"', '"winui"', '"directui"', '"winform"', "frameworkid in"):
        assert framework not in source


def test_real_input_is_refused_when_the_app_cannot_come_forward(win, monkeypatch):
    """10 Dec: once the person's window really came back, an app the foreground lock kept
    behind it would have had real keys typed into the person's terminal."""
    from cuse.tools.own_desktop import NoRealInput
    for name in ("check_unlocked", "check_turn", "wait_for_pause"):
        monkeypatch.setattr(native.primitives, name, lambda: True)
    monkeypatch.setattr(native.primitives, "pointer", lambda: (0, 0))
    monkeypatch.setattr(win, "_front", lambda: None, raising=False)     # refused: the person's window stays
    sent = []
    with pytest.raises(NoRealInput, match="nothing was sent"):
        with win._borrowed():
            sent.append("key")
    assert sent == [] and win.front.now == PERSON


class Terminal:
    """Windows Terminal's text area at a prompt; everything sent to it is kept."""
    ControlTypeName, ClassName, Name, IsEnabled = "TextControl", "TermControl", "PowerShell", True

    def __init__(self):
        self.got = []

    def Exists(self, *a):
        return True

    def SetFocus(self):
        self.got.append("focus")

    def SendKeys(self, keys, waitTime=0):
        self.got.append(keys)


def test_text_is_never_run_as_a_command_in_a_terminal(win, monkeypatch):
    """internal notes, D1. A click still gives it the keyboard focus."""
    el = Terminal()
    monkeypatch.setattr(native, "terminal_tail", lambda element: "PS C:\\>")
    monkeypatch.setattr(native.primitives, "type_text", lambda text: el.got.append(text))
    monkeypatch.setattr(native.time, "sleep", lambda s: None)
    monkeypatch.setattr(win, "_borrowed", win._front_kept, raising=False)
    monkeypatch.setattr(win, "_element", lambda control: (el, {}), raising=False)
    monkeypatch.setattr(win, "_by_control", lambda element: False, raising=False)
    control = {"id": "1", "kind": "fill", "role": "terminal", "label": "PowerShell"}
    ok, detail = win.act(control, text="dir")
    assert not ok and "shell_run" in detail["why"] and el.got == []
    assert win.act(control) == (True, {}) and el.got == ["focus"]
