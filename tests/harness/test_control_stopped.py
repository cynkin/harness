"""While the person has Control stopped, cuse does nothing in any window (issue 81): no read, no picture, no input,
whatever [desktop] reads and acts say. The event is one under a made-up name; windows, pyautogui and SendInput are stood in."""
import contextlib
import ctypes
import secrets
import sys
import threading
from types import SimpleNamespace

import pytest
from PIL import Image

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

from agent import primitives  # noqa: E402
from agent.native import control_act, control_sight, control_tree, own, sight  # noqa: E402
from agent.native import window as native  # noqa: E402
from cuse import control_worker  # noqa: E402
from cuse.tools import app, screen  # noqa: E402
from cuse.tools.registry import all_tools, get, load  # noqa: E402

from .test_app_tools import Model, call, ctx, desk, new_ctx, sid  # noqa: E402,F401  (fixtures)
from .test_control_acting import HWND, Client, acting, error, node, press  # noqa: E402,F401
from .test_control_sight_input import desk as sight_desk  # noqa: E402,F401
from .test_control_worker import Stop  # noqa: E402

SAYS = "stopped Control"
NAMES = ["press", "write", "hotkey", "keyDown", "click", "doubleClick", "rightClick", "moveTo", "dragTo", "scroll", "hscroll", "mouseDown"]
stopped_control = pytest.raises(Exception, match=SAYS)


@pytest.fixture
def stop(monkeypatch):
    monkeypatch.setattr(control_worker, "STOPPED_EVENT", rf"Local\cuse-test-{secrets.token_hex(8)}")
    s = Stop()
    yield s
    s.close()


class Untouched:
    def __getattr__(self, name):
        pytest.fail(f"it was asked for {name}")


def forbidden(what):
    return lambda *a, **k: pytest.fail(f"a test reached the real {what}")


@pytest.fixture(autouse=True)
def no_way_out(monkeypatch):
    """Nothing in this file can reach the real mouse, keyboard, screen, a window or a new program, also where a check is missing: cuse,
    pyautogui and uiautomation all send through this one user32."""
    for name in ("SendInput", "keybd_event", "mouse_event", "SetCursorPos", "PostMessageW", "SendMessageW", "SendMessageTimeoutW",
                 "SetForegroundWindow", "BringWindowToTop", "ShowWindow", "SetWindowPos", "MoveWindow", "SetFocus"):
        monkeypatch.setattr(ctypes.windll.user32, name, forbidden(name), raising=False)
    monkeypatch.setattr(primitives, "pyautogui", SimpleNamespace(**{n: forbidden(n) for n in (*NAMES, "keyUp", "mouseUp", "tripleClick", "hold")},
                                                                 FailSafeException=primitives.FailSafeException))
    monkeypatch.setattr(primitives.ImageGrab, "grab", forbidden("screen"))
    for name in ("put_pointer", "bring_back", "wait_for_pause"):
        monkeypatch.setattr(primitives, name, lambda *a, **k: None)
    for name in ("ControlFromHandle", "ControlFromPoint", "GetFocusedControl", "GetForegroundControl", "GetRootControl", "SendKeys"):
        monkeypatch.setattr(native.auto, name, forbidden(name))
    monkeypatch.setattr(app, "DESKTOP", Untouched())
    monkeypatch.setattr(app.subprocess, "Popen", forbidden("programs"))
    monkeypatch.setattr(app.os, "startfile", forbidden("programs"))
    monkeypatch.setattr(own, "is_own", lambda hwnd, panel=True: False)


@pytest.fixture
def user32(monkeypatch):
    """What cuse's own code sent by messages and SendInput, never sent. `then`: called after each."""
    sent = SimpleNamespace(all=[], then=lambda: None)

    def fake(name):
        def does(*a):
            sent.all.append((name, *a[:3]))
            sent.then()
            return a[0] if name == "SendInput" else 1       # how many events it took
        return does
    for name in ("PostMessageW", "SendMessageTimeoutW", "SendInput", "SetForegroundWindow", "ShowWindow", "keybd_event"):
        monkeypatch.setattr(native.user32, name, fake(name), raising=False)
    monkeypatch.setattr(native.time, "sleep", lambda s: None)
    return sent


# ------------------------------------------------------------------ the check itself

def test_an_event_that_cannot_be_read_counts_as_stopped(monkeypatch):
    """There, but it does not say: the person may have stopped Control, and going round that cannot be undone."""
    monkeypatch.setattr(control_worker, "STOPPED_EVENT", rf"Local\cuse-test-{secrets.token_hex(8)}")
    k = ctypes.WinDLL("kernel32")
    k.CreateMutexW.restype = ctypes.c_void_p
    other = ctypes.c_void_p(k.CreateMutexW(None, False, control_worker.STOPPED_EVENT))      # the name is something else's
    assert control_worker.stopped() is True
    k.CloseHandle(other)
    assert control_worker.stopped() is False


def test_the_check_loads_no_library_each_time(stop, monkeypatch):
    """It is asked before every input: 2 us, against 21 with the library loaded anew."""
    control_worker.stopped()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: pytest.fail("loaded again"))
    assert control_worker.stopped() is False
    stop.set()
    assert control_worker.stopped() is True


def test_on_linux_and_macs_there_is_no_stop(monkeypatch):
    monkeypatch.setattr(control_worker, "_kernel32", None, raising=False)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: pytest.fail("Windows only"))
    monkeypatch.setattr(sys, "platform", "linux")
    assert control_worker.stopped() is False


# ------------------------------------------------------------------ the tools

load()
TOOLS = sorted(t.name for t in all_tools() if t.name.startswith(("app_", "screen_")))


@pytest.mark.parametrize("desktop", [{}, {"reads": "control", "acts": "control", "looks": "control"}])
@pytest.mark.parametrize("name", TOOLS)
def test_no_tool_looks_or_acts_and_each_says_why(stop, monkeypatch, name, desktop):
    monkeypatch.setattr(app, "DESKTOP", Untouched())
    c = new_ctx()
    c.config.desktop = desktop
    stop.set()
    got = get(name).run({"target": "Paint", "path": "C:\\a.txt", "keys": "a", "text": "a", "id": 1}, c)
    assert not got.ok and got.changed is False
    assert SAYS in got.text and "ask_user" in got.text and "start" in got.text and "another way" in got.text and len(got.text) < 300


def test_once_control_is_started_again_the_tools_work_as_before(ctx, stop):
    stop.set()
    assert not call(ctx, "app_read", window=0).ok
    stop.set(False)
    assert call(ctx, "app_read", window=0).ok


def test_the_checker_of_a_run_gets_the_reason_instead_of_the_window(ctx, desk, stop):
    call(ctx, "app_read", window=0)
    desk.surfaces[10].calls.clear()
    stop.set()
    assert SAYS in ctx.state["surface_read"]() and desk.surfaces[10].calls == []


def test_a_stop_after_the_press_says_that_something_may_have_been_sent(ctx, desk, stop, monkeypatch):
    call(ctx, "app_read", window=0)
    win = desk.surfaces[10]
    act = win.act

    def pressed(*a, **k):
        got = act(*a, **k)
        stop.set()
        return got

    def observe():
        from agent.native import stop as stops
        stops.refuse()
    monkeypatch.setattr(win, "act", pressed)
    monkeypatch.setattr(win, "observe", observe)        # as the real Window looks before each read
    got = call(ctx, "app_click", id=1)
    assert not got.ok and got.changed is None and SAYS in got.text and "may have arrived" in got.text


def test_a_failure_that_hid_the_stop_still_names_it(ctx, desk, stop, monkeypatch):
    call(ctx, "app_read", window=0)

    def act(*a, **k):
        stop.set()
        return False, {"why": "UI Automation refused it"}
    monkeypatch.setattr(desk.surfaces[10], "act", act)
    got = call(ctx, "app_click", id=1)
    assert not got.ok and got.text.count(SAYS) == 1


def test_an_app_is_not_started_by_cuse_when_control_was_stopped_meanwhile(ctx, desk, stop, monkeypatch):
    monkeypatch.setattr(app, "_opens_by_control", lambda c: True)
    monkeypatch.setattr(app, "_launch_by_control", lambda spec, before: (stop.set(), (None, 0, []))[1])
    monkeypatch.setattr(desk, "launch", lambda spec: pytest.fail("started"))
    assert SAYS in call(ctx, "app_open", target="Counter").text


def test_a_window_is_not_placed_or_closed_by_cuse_when_control_was_stopped_meanwhile(ctx, desk, stop, monkeypatch):
    monkeypatch.setattr(app, "_windows_by_control", lambda c: True)
    cannot = lambda *a, **k: (stop.set(), control_act.Sent(by_cuse=True))[1]        # noqa: E731
    monkeypatch.setattr(control_act, "place", cannot)
    monkeypatch.setattr(control_act, "close", cannot)
    monkeypatch.setattr(desk, "place", lambda *a, **k: pytest.fail("placed"), raising=False)
    monkeypatch.setattr(desk, "placement", lambda h: "normal", raising=False)
    monkeypatch.setattr(desk, "post_close", lambda h: pytest.fail("closed"))
    app._claim(ctx, 10)
    assert SAYS in call(ctx, "app_window", window=0, action="maximize").text
    stop.set(False)
    assert SAYS in call(ctx, "app_close", window=0).text


def test_the_end_of_a_run_still_closes_what_it_opened(ctx, desk, stop, monkeypatch):
    closed = []
    monkeypatch.setattr(desk, "post_close", closed.append)
    app._claim(ctx, 10)
    stop.set()
    app.close(ctx)
    assert closed == [10]


# ------------------------------------------------------------------ keys and characters

def test_characters_stop_between_two(stop, user32, monkeypatch):
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(user32=native.user32))
    monkeypatch.setattr(app, "_sleep", lambda s: None)
    user32.then = lambda: len(user32.all) == 2 and stop.set()
    with stopped_control:
        app._post_chars_to(5, "abcdef")
    assert len(user32.all) == 2


def test_a_posted_key_goes_down_and_up_or_not_at_all(stop, user32, monkeypatch):
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(user32=native.user32))
    win = native.Window.__new__(native.Window)
    for send in (lambda: app._post_key(5, 13), lambda: win._post_key(5, "Enter")):
        stop.set(False)
        user32.all.clear()
        user32.then = stop.set
        send()
        assert [m[2] for m in user32.all] == [native.WM_KEYDOWN, native.WM_KEYUP]       # what is held is let go
        with stopped_control:
            send()
        assert len(user32.all) == 2


def test_typed_text_stops_before_the_next_few_characters(stop, user32, monkeypatch):
    monkeypatch.setattr(primitives, "_key_for", lambda c, layout, caps: (ord(c.upper()), 30, ()))
    monkeypatch.setattr(primitives, "_modifier_held", lambda: False)
    user32.then = lambda: len(user32.all) == 2 and stop.set()       # each send holds the down and up of its keys
    with stopped_control:
        primitives.type_text.__wrapped__("abcdefghijkl", interval=0)
    assert [m[:2] for m in user32.all] == [("SendInput", 8)] * 2


def test_scan_codes_and_raw_moves_stop_too(stop, user32):
    stop.set()
    with stopped_control:
        primitives.send_scan_chord([0x11, 0x41], hold=0)
    assert user32.all == []
    stop.set(False)
    user32.then = stop.set
    with stopped_control:
        primitives.move_relative(10, 10, steps=5, pause=0)
    assert len(user32.all) == 1
    stop.set(False)
    primitives.send_scan_chord([0x11, 0x41], hold=0)                # stopped after the first key went down
    assert len(user32.all) == 1 + 4




@pytest.mark.parametrize("name", NAMES)
def test_the_real_mouse_and_keyboard_send_nothing(stop, name):
    sent = []
    send = primitives._guarded(lambda *a: sent.append(a), name)
    send(1, 1)
    stop.set()
    with stopped_control:
        send(1, 1)
    assert len(sent) == 1


@pytest.mark.parametrize("name", ["keyUp", "mouseUp"])
def test_what_is_held_is_let_go_while_stopped(stop, name):
    sent = []
    stop.set()
    primitives._guarded(lambda *a: sent.append(a), name)()
    assert sent == [()]


def test_no_app_is_brought_forward(stop, user32, monkeypatch):
    monkeypatch.setattr(primitives, "active_window", lambda: 1)
    stop.set()
    with stopped_control:
        primitives.bring_forward(5)
    assert user32.all == []


def test_reach_does_not_call_the_stop_a_pointer_that_could_not_move(stop, monkeypatch):
    from agent import panel
    monkeypatch.setattr(panel, "avoid", lambda x, y: False)
    monkeypatch.setattr(primitives, "pyautogui", SimpleNamespace(
        moveTo=primitives._guarded(lambda *a: pytest.fail("moved"), "moveTo"), FailSafeException=primitives.FailSafeException))
    stop.set()
    with stopped_control:
        primitives.reach(5, 5)


# ------------------------------------------------------------------ pictures and reads

def test_no_picture_of_the_screen_or_a_window(stop, monkeypatch):
    monkeypatch.setattr(primitives.ImageGrab, "grab", lambda *a, **k: pytest.fail("the screen was taken"))
    monkeypatch.setattr(primitives, "_shown", lambda h: True)
    monkeypatch.setattr(primitives, "window_rect", lambda h: (0, 0, 400, 300))
    monkeypatch.setattr(primitives, "_printed", lambda h: pytest.fail("the window was drawn"))
    stop.set()
    for look in (primitives.screenshot, lambda: primitives.screen_crop((-9, 0, 5, 5)), lambda: primitives.window_pixels(5),
                 lambda: primitives.window_pixels(5, steady=True), lambda: sight.capture(5)):
        with stopped_control:
            look()


def reading(monkeypatch, client, reads):
    """A Window of two top windows, 5 and 6, whose reading is noted and shows nothing."""
    monkeypatch.setattr(control_tree, "_client", client)
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    win = native.Window(7, bring_to_front=False, quiet_read=True, patterns_first=True)
    win.background, win.reads, win.read = True, reads, []
    monkeypatch.setattr(win, "handles", lambda: [5, 6])
    monkeypatch.setattr(native.auto, "ControlFromHandle", lambda h: SimpleNamespace(
        NativeWindowHandle=h, IsOffscreen=False, IsEnabled=True, Name=f"w{h}", ClassName="", ControlTypeName="WindowControl",
        BoundingRectangle=SimpleNamespace(left=0, top=0, right=9, bottom=9)))
    monkeypatch.setattr(win, "_enabled", lambda w: True)
    monkeypatch.setattr(win, "_popup", lambda w: True)
    monkeypatch.setattr(native.bulk, "cached", lambda w, cap=0: win.read.append(w.NativeWindowHandle))
    monkeypatch.setattr(win, "_walk", lambda *a, **k: None)
    monkeypatch.setattr(win, "_ocr_lines", lambda *a: [])
    return win


@pytest.mark.parametrize("reads", ["python", "control"])
def test_cuses_own_reader_reads_no_window(stop, monkeypatch, reads):
    """Also when control is gone and cuse would read by itself."""
    client = Client(*[error("not_running")] * 4)
    win = reading(monkeypatch, client, reads)
    win.observe()
    assert sorted(win.read) == [5, 6]
    win.read.clear(), client.calls.clear()
    stop.set()
    monkeypatch.setattr(native.auto, "ControlFromHandle", lambda h: pytest.fail("read"))
    with stopped_control:
        win.observe()
    assert win.read == [] and client.calls == []


def test_a_stop_between_two_windows_ends_the_read(stop, monkeypatch):
    win = reading(monkeypatch, Client(), "python")
    monkeypatch.setattr(native.bulk, "cached", lambda w, cap=0: (win.read.append(w.NativeWindowHandle), stop.set())[0])
    with stopped_control:
        win.observe()
    assert len(win.read) == 1


def test_control_saying_killed_is_a_stop_and_no_reason_to_read_by_itself(monkeypatch):
    """Even before the event shows it."""
    win = reading(monkeypatch, Client(*[error("killed")] * 9), "control")
    with stopped_control:
        win.observe()
    assert win.read == []
    with stopped_control:
        control_tree.words(5)
    with stopped_control:
        control_tree.read(5)


def test_a_watch_that_control_stopped_is_not_watched_by_cuse(monkeypatch):
    client = Client(error("killed"))
    client.hang_up = lambda: None
    monkeypatch.setattr(control_tree, "_client", client)
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    monkeypatch.setattr(threading, "excepthook", lambda a: pytest.fail("the thread failed"))
    with stopped_control:
        control_sight.watch(5, (0, 0, 9, 9), "changed", 1.0, 0.1)


# ------------------------------------------------------------------ actions

def test_a_press_control_could_not_make_is_not_made_by_cuse(acting, stop):
    class Gone(Client):
        def call(self, action, **args):
            stop.set()
            raise error("not_running")
    win = acting(Gone())
    with stopped_control:
        press(win, node(invokable=True), "button")
    assert win.own == []


def test_what_control_stopped_says_that_the_person_did_it(acting):
    win = acting(Client(error("killed")))
    ok, detail = press(win, node(invokable=True), "button")
    assert not ok and SAYS in detail["why"] and win.own == []


@pytest.mark.parametrize("does", [
    lambda w: w.act({"id": 1, "kind": "click", "role": "button"}), lambda w: w.escalate({"id": 1}), lambda w: w.gesture({"id": 1}, "double"),
    lambda w: w._press_kept(ELEMENT, "checkbox"), lambda w: w._press_kept(ELEMENT, "button"), lambda w: w._pattern_press(ELEMENT),
    lambda w: w._fill_once(ELEMENT, "x"), lambda w: w._set_text(FIELD, "x"), lambda w: w._choose_by_message(ELEMENT, "x"),
    lambda w: w._select_from_list(ELEMENT, "x"), lambda w: w._post_click_at(5, 5), lambda w: w.post_chars("ab"), lambda w: w.scroll_in("s1"),
    lambda w: w._in_time(lambda: pytest.fail("called")), lambda w: w.show(), lambda w: w.close_window(), lambda w: w._pixels()])
def test_no_way_cuse_has_of_its_own_sends_or_reads(stop, user32, monkeypatch, does):
    monkeypatch.setattr(native.ImageGrab, "grab", lambda *a, **k: pytest.fail("the screen was taken"))
    monkeypatch.setattr(native, "_pattern", lambda e, p: PATTERN)
    monkeypatch.setattr(native.user32, "IsIconic", lambda h: True, raising=False)
    monkeypatch.setattr(native.user32, "IsWindow", lambda h: True, raising=False)
    win = native.Window(7, bring_to_front=False, quiet_read=True, patterns_first=True, anchor=5, only_anchor=True)
    win.background = True
    win.elements, win._read_as = {1: ELEMENT}, {}
    win._scrolls = {"s1": (ELEMENT, "List")}
    monkeypatch.setattr(win, "_hit", lambda x, y, front=True: (5, None))
    monkeypatch.setattr(win, "windows", lambda: [ELEMENT])
    monkeypatch.setattr(win, "_own_window_at", lambda x, y: 5)
    stop.set()
    with stopped_control:
        does(win)
    assert user32.all == []


class Pattern:
    IsReadOnly, Value, ExpandCollapseState, VerticalScrollPercent = False, "", 0, 0.0

    def __getattr__(self, name):
        return lambda *a, **k: pytest.fail(f"the app was asked to {name}")


PATTERN = Pattern()
ELEMENT = SimpleNamespace(NativeWindowHandle=9, ClassName="combobox", ControlTypeName="ButtonControl", Name="OK", IsEnabled=True, Exists=lambda *a: True,
                          BoundingRectangle=SimpleNamespace(left=0, top=0, right=9, bottom=9), GetChildren=lambda: [],
                          SetFocus=lambda: pytest.fail("focused"))
FIELD = SimpleNamespace(**{**vars(ELEMENT), "ControlTypeName": "EditControl"})      # the only kind _set_text sends to


def test_a_stop_while_cuse_waits_for_the_persons_pause_sends_nothing(stop, monkeypatch):
    win = native.Window(7, bring_to_front=False)
    win.background = True
    monkeypatch.setattr(primitives, "wait_for_pause", lambda *a: stop.set())
    monkeypatch.setattr(win, "_front_for_real_input", lambda: pytest.fail("brought forward"))
    with stopped_control:
        with win._borrowed():
            pytest.fail("borrowed")


def test_a_stop_while_borrowed_still_gives_the_pointer_and_the_window_back(stop, monkeypatch):
    win, did = native.Window(7, bring_to_front=False), []
    win.background, win._took_over = True, True
    spots = iter([(1, 1), (5, 5)])

    @contextlib.contextmanager
    def kept(wait=0.0):
        try:
            yield
        finally:
            did.append("front")
    for name, does in {"wait_for_pause": lambda *a: None, "pointer": lambda: next(spots), "put_pointer": lambda at: did.append(at)}.items():
        monkeypatch.setattr(primitives, name, does)
    monkeypatch.setattr(control_act, "release", lambda: did.append("release"))
    monkeypatch.setattr(win, "_front_kept", kept)
    monkeypatch.setattr(win, "_front_for_real_input", lambda: None)
    with stopped_control:
        with win._borrowed():
            stop.set()
            primitives._guarded(lambda *a: pytest.fail("clicked"), "click")(5, 5)
    assert did == ["release", (1, 1), "front"]


# ------------------------------------------------------------------ by sight

@pytest.mark.parametrize("points", [True, False])
def test_a_stroke_stopped_half_way_is_let_go_where_it_is(sight_desk, stop, monkeypatch, points):
    """Let go at its end, what is dragged would still get there."""
    c, client, mine = sight_desk(acts="python")
    from agent.native import stop as stops
    monkeypatch.setattr(primitives, "check_unlocked", stops.refuse)     # sight_desk takes the whole check out: the stop's part is back
    gui = primitives.pyautogui

    def moved(*a):
        mine.append(("moveTo", *a))
        stop.set()
    monkeypatch.setattr(gui, "moveTo", primitives._guarded(moved, "moveTo"))
    regions = [sight.Region(n, box, "text", t) for n, box, t in ((1, (10, 10, 20, 20), "a"), (2, (300, 300, 340, 340), "b"))]
    from .test_screen_tools import _shot
    monkeypatch.setattr(screen, "_resolve", lambda ctx, target, hwnd=None: (_shot(), regions[int(target) - 1], "mark", None))
    with stopped_control:
        screen.screen_drag({"points": ["@10,10", "@200,10", "@200,200"]} if points else {"from": "1", "to": "2"}, c)
    assert [m[0] for m in mine] == ["mouseDown", "moveTo", "mouseUp"] and mine[-1] == ("mouseUp",)


def test_no_click_on_cuses_own_desktop_either(sight_desk, stop, monkeypatch):
    from agent.native import posted
    c, client, mine = sight_desk()
    monkeypatch.setattr(screen, "_own", lambda: True)
    monkeypatch.setattr(screen, "_covered", lambda shot, p: stop.set())
    monkeypatch.setattr(posted, "click", lambda *a: pytest.fail("clicked"))
    with stopped_control:
        screen.screen_click({"target": "@10,20"}, c)


def test_a_look_ends_when_the_stop_comes_before_the_controls_are_read(stop, monkeypatch):
    from .test_screen_tools import _shot
    monkeypatch.setattr(app, "_guard", lambda c, h: None)
    monkeypatch.setattr(screen, "_capture", lambda *a, **k: (stop.set(), _shot(Image.new("RGB", (9, 9))))[1])
    monkeypatch.setattr(sight, "ocr_regions", lambda image: [])
    with stopped_control:
        screen._look(new_ctx(), 5)


@pytest.fixture
def stroke(sight_desk, stop, monkeypatch):
    """stroke(points, ends) -> what the mouse did, by the real guards: `ends`(n) is called after the nth move, and what is in `cuse`
    is where a cuse window has come up."""
    from agent.native import stop as stops
    from .test_screen_tools import _shot
    c, client, mine = sight_desk(acts="python")
    gui, at, cuse = primitives.pyautogui, [(0, 0)], set()
    monkeypatch.setattr(primitives, "check_unlocked", stops.refuse)
    monkeypatch.setattr(primitives, "_check_screen", lambda: None)
    monkeypatch.setattr(own, "cursor", lambda: at[0])
    monkeypatch.setattr(own, "at_point", lambda x, y: 77 if (x, y) in cuse else 5)
    monkeypatch.setattr(own, "is_own", lambda hwnd, panel=True: hwnd == 77)
    monkeypatch.setattr(primitives, "put_pointer", lambda p: at.__setitem__(0, tuple(p)))

    def went(*p):
        if p:
            at[0] = p

    def run(points, ends):
        def moved(*p):
            went(*p)
            mine.append(("moveTo", *p))
            ends(len(mine) - 1)
        monkeypatch.setattr(gui, "mouseDown", primitives._guarded(lambda *p: (went(*p), mine.append(("mouseDown", *at[0]))), "mouseDown"))
        monkeypatch.setattr(gui, "moveTo", primitives._guarded(moved, "moveTo"))
        monkeypatch.setattr(gui, "mouseUp", primitives._guarded(lambda *p: (went(*p), mine.append(("mouseUp", *at[0]))), "mouseUp"))
        regions = [sight.Region(n, box, "text", t) for n, box, t in ((1, (10, 10, 20, 20), "a"), (2, (300, 300, 340, 340), "b"))]
        monkeypatch.setattr(screen, "_resolve", lambda ctx, target, hwnd=None: (_shot(), regions[int(target) - 1], "mark", None))
        screen.screen_drag({"points": ["@10,10", "@200,10", "@200,200"]} if points else {"from": "1", "to": "2"}, c)
    return SimpleNamespace(run=run, did=mine, at=at, cuse=cuse)


@pytest.mark.parametrize("points", [True, False])
def test_a_stroke_stopped_over_a_cuse_window_is_let_go_where_it_began(stroke, stop, points):
    def ends(n):
        if n == 3:                                  # the person's approval came up under the pointer
            stroke.cuse.add(stroke.at[0])
            stop.set()
    with stopped_control:
        stroke.run(points, ends)
    assert [d[0] for d in stroke.did] == ["mouseDown", "moveTo", "moveTo", "moveTo", "mouseUp"]
    assert stroke.did[-1][1:] == stroke.did[0][1:]


@pytest.mark.parametrize("points", [True, False])
def test_a_stroke_whose_end_a_cuse_window_covers_is_let_go_too(stroke, points):
    """No stop: the button stayed held here as well."""
    def ends(n):
        stroke.cuse.add(stroke.at[0])
    with pytest.raises(own.OwnWindow):
        stroke.run(points, ends)
    assert stroke.did[-1] == ("mouseUp", *stroke.did[0][1:]) and [d[0] for d in stroke.did].count("mouseUp") == 1


# ------------------------------------------------------------------ what hid the stop

def menu_app(monkeypatch, stop, asked, stops_at="open"):
    class Opens:
        def Expand(self, waitTime=0):
            asked.append("open")
            stops_at == "open" and stop.set()

        def Collapse(self, waitTime=0):
            asked.append("close")

    class Late:
        """A control whose shortcut is read after the menus."""
        ControlTypeName, Name, AcceleratorKey = "ButtonControl", "Save", "Ctrl+S"

        def GetChildren(self):
            asked.append("walked")
            stops_at == "walk" and stop.set()
            return [Late()] if asked.count("walked") < 4 else []
    item = SimpleNamespace(ControlTypeName="MenuItemControl", Name="Copy", AcceleratorKey="Ctrl+C", GetChildren=lambda: [])
    menu = SimpleNamespace(Name="File", AccessKey="", ControlTypeName="MenuItemControl", AcceleratorKey="", GetChildren=lambda: [] if stops_at == "open" else [item],
                           GetExpandCollapsePattern=lambda: Opens())
    bar = SimpleNamespace(ControlTypeName="MenuBarControl", GetChildren=lambda: [menu], AcceleratorKey="", Name="")
    top = SimpleNamespace(GetChildren=lambda: [bar, Late()], ProcessId=1)
    monkeypatch.setattr(native.auto, "ControlFromHandle", lambda h: top)
    monkeypatch.setattr(native.auto, "GetRootControl", lambda: SimpleNamespace(GetChildren=lambda: []))
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr("agent.native.stop.OFTEN", 0.0, raising=False)


@pytest.mark.parametrize("stops_at", ["open", "walk"])
def test_a_survey_stopped_half_way_is_refused_and_not_kept(ctx, desk, stop, monkeypatch, stops_at):
    asked = []
    menu_app(monkeypatch, stop, asked, stops_at)
    monkeypatch.setattr(desk, "survey", lambda h, reads="python": app.Desktop.survey(None, h), raising=False)
    got = call(ctx, "app_survey", window=0)
    assert not got.ok and SAYS in got.text and "Try" not in got.text
    assert asked == (["open", "close"] if stops_at == "open" else ["walked"])
    assert not app._st(ctx).get("app_surveys")


def test_a_field_is_not_emptied_when_the_stop_came_during_the_wait(stop, monkeypatch):
    win, did = native.Window(7, bring_to_front=False), []
    monkeypatch.setattr(native, "_in_browser", lambda e: True)

    @contextlib.contextmanager
    def waited():
        stop.set()
        yield
    monkeypatch.setattr(win, "_borrowed", waited)
    field = SimpleNamespace(SetFocus=lambda: did.append("focus"), SendKeys=lambda k, waitTime=0: did.append(k))
    with stopped_control:
        win._type_into(field, "hi")
    with stopped_control:
        app._type_real(win, field, "hi")
    assert did == []


def test_a_stop_while_the_app_comes_in_front_borrows_nothing(stop, monkeypatch):
    for background in (True, False):
        stop.set(False)
        win = native.Window(7, bring_to_front=False)
        win.background = background
        monkeypatch.setattr(primitives, "pointer", lambda: (1, 1))
        monkeypatch.setattr(win, "_front_for_real_input", stop.set)
        monkeypatch.setattr(win, "_front_kept", lambda wait=0.0: contextlib.nullcontext())
        with stopped_control:
            with win._borrowed():
                pytest.fail("borrowed")


def element(kind, name, kids=(), n=[0]):
    n[0] += 1
    left, rid = n[0], [n[0]]
    return SimpleNamespace(
        NativeWindowHandle=5, IsOffscreen=False, IsEnabled=True, Name=name, ClassName="", ControlTypeName=kind, ProcessId=7, GetPattern=lambda p: None,
        BoundingRectangle=SimpleNamespace(left=left, top=0, right=left + 9, bottom=9), GetRuntimeId=lambda: rid, GetChildren=lambda: list(kids),
        AcceleratorKey="", AccessKey="", AutomationId="", HelpText="", GetParentControl=lambda: None, IsPassword=False)


@pytest.mark.parametrize("when", ["at once", "during"])
def test_a_long_walk_ends_at_the_stop(stop, monkeypatch, when):
    """And no element that cannot be read hides it: a nameless button's words are asked of a picture."""
    monkeypatch.setattr("agent.native.stop.OFTEN", 0.0, raising=False)
    win, read = native.Window(7, bring_to_front=False, quiet_read=True, patterns_first=True), []
    win.background = True

    def words(box):
        read.append(box)
        stop.set()
        if when == "at once":
            from agent.native import stop as stops
            stops.refuse()
        return ""
    monkeypatch.setattr(win, "_text_on", words)
    top = element("WindowControl", "w", [element("ButtonControl", ""), element("ButtonControl", ""), element("ButtonControl", "")])
    monkeypatch.setattr(win, "handles", lambda: [5])
    monkeypatch.setattr(win, "_enabled", lambda w: True)
    monkeypatch.setattr(native.auto, "ControlFromHandle", lambda h: top)
    monkeypatch.setattr(native.bulk, "cached", lambda w, cap=0: top)
    with stopped_control:
        win.observe()
    assert len(read) == 1


def test_the_controls_for_a_picture_end_at_the_stop(stop, monkeypatch):
    monkeypatch.setattr("agent.native.stop.OFTEN", 0.0, raising=False)
    asked = []

    def kids():
        asked.append(1)
        stop.set()
        return [SimpleNamespace(ControlTypeName="PaneControl", GetChildren=kids)]
    with stopped_control:
        sight.uia_regions(5, (0, 0, 9, 9), root=SimpleNamespace(GetChildren=kids))
    assert len(asked) == 1


def test_a_long_loop_asks_only_now_and_then(monkeypatch):
    from agent.native import stop as stops
    asked, clock = [], [100.0]
    monkeypatch.setattr(stops, "now", lambda: asked.append(1) and False)
    monkeypatch.setattr(stops.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(stops, "_asked", 0.0)
    for _ in range(1000):
        stops.often()
    assert len(asked) == 1
    clock[0] += 2 * stops.OFTEN         # not to the hair: 100.05 - 100.0 is less than 0.05
    stops.often()
    assert len(asked) == 2


def test_pixels_of_an_item_do_not_hide_the_stop(stop, monkeypatch):
    win = native.Window(7, bring_to_front=False)
    win.background = True
    monkeypatch.setattr(win, "_top_own_at", lambda x, y: 5)
    stop.set()
    with stopped_control:
        win._item_pixels((0, 0, 9, 9))


def test_game_input_says_the_stop_and_not_a_cut_of_it(stop, monkeypatch):
    monkeypatch.setattr(screen, "_turn", lambda c: None)
    stop.set()
    with stopped_control:
        screen._real_input_turn(new_ctx())


def test_an_opened_app_gives_the_front_back_when_stopped(ctx, desk, stop, monkeypatch):
    win, did = desk.surfaces[10], []
    monkeypatch.setattr(win, "give_front_back", lambda: did.append("front"))

    def settle(*a, **k):
        did.clear()
        stop.set()
        from agent.native import stop as stops
        stops.refuse()
    monkeypatch.setattr(app, "_settle", settle)
    with stopped_control:
        app._opened(ctx, {"name": "Counter"}, 10, 4, 0.0, [False], lambda: did.append("unlock"))
    assert did == ["unlock", "front"]


@pytest.mark.parametrize("how", ["pattern", "click"])
def test_a_list_opened_for_a_choice_is_closed_when_stopped(stop, user32, monkeypatch, how):
    did = []
    pattern = SimpleNamespace(Expand=lambda waitTime=0: did.append("open"), Collapse=lambda waitTime=0: did.append("close"))
    win = native.Window(7, bring_to_front=False)
    win.background = how == "pattern"
    monkeypatch.setattr(native, "_pattern", lambda e, p: pattern if how == "pattern" else None)
    monkeypatch.setattr(win, "_front", lambda: None)
    monkeypatch.setattr(win, "_post_click", lambda c: (did.append("open"), (True, {}))[1])
    monkeypatch.setattr(win, "_list_items", lambda c: (stop.set(), [])[1])
    combo = SimpleNamespace(NativeWindowHandle=9)
    with stopped_control:
        win._select_from_list(combo, "x")
    keys = [(m[1], m[3]) for m in user32.all]
    assert (did, keys) == ((["open", "close"], []) if how == "pattern" else (["open"], [(9, native.KEYS["Escape"])] * 2))
    if how == "click":
        stop.set(False), did.clear(), user32.all.clear()
        with stopped_control:
            win._read_options(combo)
        assert len(user32.all) == 2


@pytest.mark.parametrize("name", ["screenshot", "look"])
def test_a_picture_tool_gives_no_hint_of_another_way(ctx, stop, name):
    stop.set()
    got = get(name).run({"target": "screen", "question": "what?"}, ctx)
    assert not got.ok and got.changed is False and SAYS in got.text and "Try " not in got.text


@pytest.mark.parametrize("args", [{}, {"region": [0, 0, 5, 5]}, {"window": "x"}])
def test_the_investigator_looks_at_nothing(stop, monkeypatch, args):
    from agent.investigate import collect
    monkeypatch.setattr(collect.ImageGrab, "grab", forbidden("screen"))
    monkeypatch.setattr(collect, "find_window", forbidden("windows"))
    stop.set()
    with stopped_control:
        collect.screenshot(None, None, args)
    with stopped_control:
        collect.window_text(None, None, {"window": "x"})


# ------------------------------------------------------------------ browsers

BROWSER = sorted(t.name for t in all_tools() if t.name.startswith("browser_"))


@pytest.mark.parametrize("name", BROWSER)
def test_no_browser_tool_does_anything_either(stop, name):
    c = new_ctx()
    c.state["browser"] = Untouched()
    stop.set()
    got = get(name).run({"url": "https://example.com", "id": 1, "text": "a", "keys": "a"}, c)
    assert not got.ok and got.changed is False and SAYS in got.text and "ask_user" in got.text and len(got.text) < 300


def test_a_browser_tool_stopped_part_way_says_so_and_the_checker_is_told(stop):
    from cuse.tools import browser

    def read(args, ctx):
        stop.set()
        raise RuntimeError("the page did not answer")
    got = browser._safe("browser_read", read)({}, new_ctx())
    assert not got.ok and SAYS in got.text
    c = new_ctx()
    c.state["browser"] = SimpleNamespace(observe=forbidden("page"))
    assert SAYS in browser._fresh_read(c)


def test_the_end_of_a_run_still_closes_its_browser(stop):
    from cuse.tools import browser
    c, did = new_ctx(), []
    c.state.update(browser=SimpleNamespace(close=lambda: did.append("tab")), browser_stop=lambda: did.append("browser"))
    stop.set()
    browser.close(c)
    assert did == ["tab", "browser"]


def test_a_page_gets_no_input_and_what_is_held_is_let_go(stop):
    from agent.web.page import Page
    page, sent = Page.__new__(Page), []
    page.session, page.dialog = "s", lambda: None
    page.cdp = SimpleNamespace(call=lambda method, session=None, **p: sent.append((method, p.get("type"))))
    page.call("Input.dispatchKeyEvent", type="keyDown", key="a")
    stop.set()
    for method, how in (("Input.dispatchKeyEvent", "keyDown"), ("Input.dispatchMouseEvent", "mousePressed"), ("Input.dispatchMouseEvent", "mouseMoved"),
                        ("Input.insertText", None)):
        with stopped_control:
            page.call(method, type=how)
    page.call("Input.dispatchKeyEvent", type="keyUp", key="a")
    page.call("Input.dispatchMouseEvent", type="mouseReleased")
    assert [how for _, how in sent] == ["keyDown", "keyUp", "mouseReleased"]


@pytest.mark.parametrize("ends", ["click", "emptied"])
def test_a_tab_of_the_person_is_not_emptied_or_pasted_into(stop, monkeypatch, ends):
    from agent.web import tab
    t, keys = tab.Tab.__new__(tab.Tab), []
    monkeypatch.setattr(t, "_front", lambda: 5)
    monkeypatch.setattr(t, "run", lambda *a: {"ok": True, "x": 1, "y": 1})
    monkeypatch.setattr(t, "_screen_point", lambda *a: ((1, 1), None))
    monkeypatch.setattr(primitives, "reach", lambda *a, **k: None)
    monkeypatch.setattr(primitives.pyautogui, "click", lambda *a: ends == "click" and stop.set())
    monkeypatch.setattr(tab.auto, "SendKeys", lambda k, waitTime=0: (keys.append(k), stop.set()))
    monkeypatch.setattr(tab.clipboard, "write", lambda t: pytest.fail("the clipboard was used"))
    with stopped_control:
        t.act({"id": 1, "kind": "fill", "guard": ""}, "x" * 50)
    assert len(keys) == (ends == "emptied")


def test_a_tab_is_not_brought_in_front(stop, monkeypatch):
    from agent.web import tab
    t = tab.Tab.__new__(tab.Tab)
    t.link, t.tab = Untouched(), 1
    stop.set()
    with stopped_control:
        t._front()


def test_allow_is_not_pressed_while_stopped(stop, monkeypatch):
    from agent.web import everyday
    pressed = []
    button = SimpleNamespace(Exists=lambda *a: (stop.set(), True)[1], GetInvokePattern=lambda: SimpleNamespace(Invoke=lambda: pressed.append(1)))
    monkeypatch.setattr(native.auto, "ControlFromHandle", lambda h: SimpleNamespace(ButtonControl=lambda **k: button))
    assert everyday.allow(5) is False and pressed == []


def killed(monkeypatch, delivered=False):
    from agent.web import control_page
    from cuse.control_client import ControlError

    class Gone:
        def call(self, *a, **k):
            raise ControlError("killed", "stopped", delivered)

        def close(self):
            pass
    monkeypatch.setattr(control_page, "_client", Gone)
    monkeypatch.setattr(control_page, "_down_until", 0.0)
    monkeypatch.setattr(control_page.page_scripts, "digest", lambda: "d")
    monkeypatch.setattr(control_page.hidden, "password_facts", lambda: {"os_password_blank": False, "os_password_last_changed": "13"})
    return control_page, Gone


@pytest.mark.parametrize("delivered", [False, True, None])
def test_a_page_control_was_stopped_from_opening_is_not_opened_by_cuse(monkeypatch, delivered):
    """Even before the event shows it."""
    control_page, Gone = killed(monkeypatch, delivered)
    with stopped_control:
        control_page.open_page("https://example.com")
    for seconds in (0.0, 5.0):
        with stopped_control:
            control_page.connect("ws://x", seconds)
    page = control_page.ControlPage.__new__(control_page.ControlPage)
    page._control, page._id = Gone(), 1
    with stopped_control:
        page._ask("page_look")


def test_nor_when_control_was_gone_and_the_stop_shows_only_in_the_event(stop, monkeypatch):
    from cuse.control_client import ControlError
    control_page, Gone = killed(monkeypatch)

    def gone(self, *a, **k):
        stop.set()
        raise ControlError("not_running", "gone", False)
    monkeypatch.setattr(Gone, "call", gone)
    with stopped_control:
        control_page.open_page("https://example.com")
    with stopped_control:                               # and not asked again for a while
        control_page.open_page("https://example.com")


def test_a_stop_is_not_kept_as_the_persons_no(monkeypatch):
    from agent.web import everyday
    control_page, _ = killed(monkeypatch)
    monkeypatch.setattr(everyday, "_connections", {})
    monkeypatch.setattr(everyday, "endpoint", lambda b, u=None: "ws://x")
    monkeypatch.setattr(everyday, "_watch_prompt", lambda b, s: threading.Event())
    monkeypatch.setattr(everyday, "prompt_open", lambda b: None)
    asked = []

    def connect(ws, seconds=0.0):
        asked.append(seconds)
        if seconds:
            from agent.native import stop as stops
            raise stops.ControlStopped()
        return False
    monkeypatch.setattr(control_page, "connect", connect)
    with stopped_control:
        everyday.let_control_in("chrome", timeout=1)
    assert len(asked) == 2 and everyday._connections == {}


def a_page(sent, then=lambda method, p: None):
    from agent.web.page import Page
    page = Page.__new__(Page)
    page.session, page.pointer, page.frames, page.opened, page.target, page.visible = "s", None, {"f": "fs"}, ["t"], "t", False

    def cdp(method, session=None, **p):
        sent.append((method, p.get("type"), p.get("x")))
        then(method, p)
        return {"result": {"value": {"ok": True, "x": 0, "y": 0, "x2": 50, "y2": 0}}}
    page.cdp = SimpleNamespace(call=cdp, dialogs={})
    return page


def test_a_page_is_not_read_or_changed_by_script_either(stop):
    """A choice, a form filled at once, a dialog's answer and the address go by script, not as input."""
    sent = []
    page = a_page(sent)
    at = {"id": 1, "guard": "", "kind": "select"}
    stop.set()
    for does in (lambda: page.act(at, option={"value": "a"}), lambda: page.fill_many([(at, "x")]), lambda: page.scroll_in(1), lambda: page.evaluate("1"),
                 lambda: page.navigate("https://example.com"), lambda: page.observe(), lambda: page.screenshot(), lambda: page.upload(1, ["a"]),
                 lambda: page._frame_run("f", "observe"), lambda: page.answer_dialog({"id": "dialog:ok"})):
        with stopped_control:
            does()
    assert sent == []


def drags(monkeypatch):
    from cuse.tools import browser, browser_sight
    monkeypatch.setattr(browser_sight, "_shot", lambda page: (None, 1.0))
    monkeypatch.setattr(browser_sight, "_where", lambda t, img, dpr, cfg: (0, 0, "a") if t == "a" else (500, 0, "b"))
    monkeypatch.setattr(browser_sight.time, "sleep", lambda s: None)
    monkeypatch.setattr(browser, "_page", lambda c: c.state["browser"])
    return browser_sight


@pytest.mark.parametrize("by", ["control", "sight"])
def test_a_drag_in_a_page_is_let_go_where_it_is(stop, monkeypatch, by):
    """Not left held, and not let go at its end, where what is dragged would still be dropped."""
    sent, held = [], []

    def then(method, p):
        if p.get("type") == "mousePressed":
            held.append(1)
        elif p.get("type") == "mouseMoved" and held:
            held.append(p["x"])
            len(held) == 4 and stop.set()
    page = a_page(sent, then)
    with stopped_control:
        if by == "control":
            page.gesture({"id": 1, "guard": ""}, "drag", {"id": 2, "guard": ""})
        else:
            c = new_ctx()
            c.state["browser"] = page
            drags(monkeypatch).browser_point({"action": "drag", "target": "a", "to": "b"}, c)
    assert len(held) == 4 and sent[-1] == ("Input.dispatchMouseEvent", "mouseReleased", held[-1])


def test_no_tab_is_opened_and_one_opened_just_before_is_closed(stop):
    from agent.web.page import Page
    from agent.web.tab import Tab
    sent = []

    def cdp(method, session=None, **p):
        sent.append(method)
        method == "Target.createTarget" and stop.set()
        return {"targetInfos": [], "targetId": "t", "sessionId": "s"}
    browser = SimpleNamespace(call=cdp, dialogs={})
    with stopped_control:
        Page(browser, "https://example.com", visible=False)
    assert sent[-1] == "Target.closeTarget" and "Page.navigate" not in sent
    sent.clear()
    with stopped_control:
        Page(browser, "https://example.com")
    with stopped_control:
        Tab.open(Untouched(), "https://example.com")
    assert sent == []


def test_a_tab_of_the_person_is_not_read_or_changed_by_script(stop):
    from agent.web import tab
    t = tab.Tab.__new__(tab.Tab)
    t.link, t.tab = Untouched(), 1
    stop.set()
    with stopped_control:
        t.run("viewport")


# ------------------------------------------------------------------ what it costs

def test_a_read_and_a_click_ask_a_handful_of_times(ctx, desk, monkeypatch):
    """2 to 4 us each; the number is asserted so that a check in a hot loop is seen."""
    from agent.native import stop as stops
    asked, pressed = [], []
    monkeypatch.setattr(stops, "now", lambda: asked.append(1) and False)
    monkeypatch.setattr(stops.time, "monotonic", lambda: 100.0)      # often(): no time passes, at most one look
    monkeypatch.setattr(stops, "_asked", 0.0)
    buttons = [element("ButtonControl", f"b{i}") for i in range(200)]
    for b in buttons:
        b.GetPattern = lambda p: SimpleNamespace(Invoke=lambda *a, **k: pressed.append(1)) if p == native.auto.PatternId.InvokePattern else None
        b.Exists, b.NativeWindowHandle = lambda *a: True, 0
    top = element("WindowControl", "w", buttons)
    top.BoundingRectangle = SimpleNamespace(left=0, top=0, right=9999, bottom=99)
    win = native.Window(7, bring_to_front=False, quiet_read=True, patterns_first=True)
    win.background = True
    for name, does in {"handles": lambda: [5], "_enabled": lambda w: True, "_stale": lambda *a: None,
                       "_front_kept": lambda wait=0.0: contextlib.nullcontext()}.items():
        monkeypatch.setattr(win, name, does)
    monkeypatch.setattr(native.auto, "ControlFromHandle", lambda h: top)
    monkeypatch.setattr(native.bulk, "cached", lambda w, cap=0: top)
    monkeypatch.setattr(native, "_in_browser", lambda e: False)
    monkeypatch.setattr(native.ImageGrab, "grab", lambda *a, **k: Image.new("RGB", (400, 40)))
    monkeypatch.setattr(app, "_surface", lambda c, h: win)
    monkeypatch.setattr(app, "_guard", lambda c, h: None)
    asked.clear()
    got = call(ctx, "app_read", window=0)
    read = len(asked)
    assert got.ok and "b199" in got.text
    asked.clear()
    got = call(ctx, "app_click", id=sid(ctx, "b0"))
    click = len(asked)
    print("checks: read", read, "click", click, got.text)
    assert pressed and 1 < read <= 6 and 1 < click <= 25


# ------------------------------------------------------------------ the second review

@pytest.mark.parametrize("ends", ["stop", "error"])
def test_a_blocked_page_that_was_not_left_is_not_said_to_be(stop, monkeypatch, ends):
    from cuse import gate
    from cuse.tools import browser
    monkeypatch.setattr(gate, "blocked_in", lambda url, config: "bad.example")
    went = []

    def navigate(url):
        if ends == "stop":
            from agent.native import stop as stops
            stops.refuse()
        if ends == "error" and not went:
            went.append("failed")
            raise RuntimeError("gone")
        went.append(url)
    page = SimpleNamespace(navigate=navigate, observe=forbidden("blocked page"))
    c = new_ctx()
    c.state.update(browser=page, browser_seen={"url": "https://bad.example"})

    def run(args, ctx):
        ends == "stop" and stop.set()
        return browser._landed_blocked(ctx, page, {"url": "https://bad.example"})
    got = browser._safe("browser_open", run)({}, c)
    assert not got.ok and "was left" not in got.text and "browser_seen" not in c.state
    stop.set(False)
    assert "blocked" in browser._fresh_read(c)          # nor is it shown to the checker
    assert browser._page(c) is page and went[-1] == "about:blank"           # left before anything else is done in it
    n = len(went)
    browser._page(c)
    assert len(went) == n


@pytest.mark.parametrize("how", ["options", "pattern", "click"])
def test_a_list_that_was_not_opened_is_not_closed(stop, user32, monkeypatch, how):
    from agent.native import stop as stops
    did = []
    pattern = SimpleNamespace(Expand=lambda waitTime=0: did.append("open"), Collapse=lambda waitTime=0: did.append("close"))
    win = native.Window(7, bring_to_front=False)
    win.background = how == "pattern"
    monkeypatch.setattr(native, "_pattern", lambda e, p: (stop.set(), pattern)[1] if how == "pattern" else None)
    monkeypatch.setattr(win, "_front", lambda: (stop.set(), stops.refuse()))
    combo = SimpleNamespace(NativeWindowHandle=9)
    with stopped_control:
        win._read_options(combo) if how == "options" else win._select_from_list(combo, "x")
    assert did == [] and user32.all == []


def test_a_tab_is_not_changed_to_while_stopped_and_never_half_way(stop):
    def tabs(page, sent, stops_at):
        page.tabs, page.worked, page.size, page.visible = set(), ["t", "u"], (1, 1), True

        def cdp(method, session=None, **p):
            sent.append(method)
            method == stops_at and stop.set()
            if method == "Target.getTargets":
                return {"targetInfos": [{"targetId": t, "type": "page", "title": "", "url": ""} for t in "tu"]}
            return {"sessionId": "s2"}
        page.cdp = SimpleNamespace(call=cdp, dialogs={})
        return page
    sent = []
    page = tabs(a_page([]), sent, None)
    stop.set()
    for does in (lambda: page.switch_tab("u"), page.show):
        with stopped_control:
            does()
    assert sent == [] and page.target == "t"
    stop.set(False)
    page = tabs(a_page([]), sent, "Target.getTargets")
    with stopped_control:
        page.switch_tab("u")
    assert page.target == "t" and page.session == "s"               # still the one it was in
    stop.set(False), sent.clear()
    page = tabs(a_page([]), sent, "Target.attachToTarget")
    with stopped_control:
        page.switch_tab("u")
    assert page.target == "u" and "Page.enable" in sent             # once attached, its dialogs are heard


@pytest.mark.parametrize("how, at", [("drag", "mouseMoved"), ("double", "mousePressed"), ("right", "mousePressed"), ("ctrl", "mousePressed"), ("drag", "mousePressed")])
def test_a_page_gesture_that_fails_lets_the_button_go(how, at):
    from agent.web.page import PageChanged
    sent = []

    def then(method, p):
        kinds = [s[1] for s in sent if s[1]]
        if p.get("type") == at and (at == "mousePressed" or "mousePressed" in kinds):
            raise TimeoutError("the page stalls")
    page = a_page(sent, then)
    with pytest.raises(PageChanged):
        page.gesture({"id": 1, "guard": ""}, how, {"id": 2, "guard": ""})
    ups = [s for s in sent if s[1] == "mouseReleased"]
    assert ups == [("Input.dispatchMouseEvent", "mouseReleased", 0)]        # where it was, not at the drag's end


def test_the_persons_choice_of_a_tab_outlasts_a_stop(stop):
    from cuse.tools import browser
    took = []
    page = SimpleNamespace(target="t", _page_targets=lambda: (stop.set() if not took else None, {"u"})[1], tabs=set(), settle=lambda: None,
                           _attach=lambda target, own=True: took.append(target))
    c = new_ctx()
    box = c.state["pane_box"] = {"page": page, "switch_to": "u", "view": "u"}
    with stopped_control:
        browser._follow_pane(c, page)
    assert box["switch_to"] == "u" and box["view"] == "u" and took == []
    stop.set(False)
    page._page_targets = lambda: {"u"}
    browser._follow_pane(c, page)
    assert took == ["u"] and "switch_to" not in box and "view" not in box


@pytest.mark.parametrize("points", [True, False])
def test_a_stroke_stopped_after_its_last_move_is_not_dropped_as_done(stroke, stop, monkeypatch, points):
    """The pointer is at the end already: the button comes up there, but the answer is the stop's."""
    last = 24 if points else 12
    with stopped_control:
        stroke.run(points, lambda n: n == last and stop.set())
    assert [d[0] for d in stroke.did] == ["mouseDown", *["moveTo"] * last, "mouseUp"]


@pytest.mark.parametrize("by", ["control", "sight"])
def test_nor_a_drag_in_a_page(stop, monkeypatch, by):
    sent, held = [], []

    def then(method, p):
        if p.get("type") == "mousePressed":
            held.append(1)
        elif p.get("type") == "mouseMoved" and held and p["x"] == (50 if by == "control" else 500):
            held.append(1)
            len(held) == (2 if by == "control" else 3) and stop.set()       # by sight its last move is made twice
    page = a_page(sent, then)
    c = new_ctx()
    c.state["browser"] = page
    with stopped_control:
        if by == "control":
            page.gesture({"id": 1, "guard": ""}, "drag", {"id": 2, "guard": ""})
        else:
            sight_tools = drags(monkeypatch)
            from cuse.tools import browser
            monkeypatch.setattr(browser, "_look", forbidden("page"))
            sight_tools.browser_point({"action": "drag", "target": "a", "to": "b"}, c)
    assert [s[1] for s in sent].count("mouseReleased") == 1


@pytest.mark.parametrize("got, changed, code", [
    ({"ok": False, "refused": True, "text": "no"}, False, "elevated_window"),
    ({"ok": False, "refused": True, "refusal": "timeout", "text": "still busy, so this one was not done"}, False, "timeout"),
    ({"ok": False, "refusal": "timeout", "text": "it may still be done"}, None, "timeout"),
    ({"ok": False, "text": "only 1 of 3 keys were sent"}, None, None),
    ({"ok": False, "text": "the click was sent, and the window was not read after it"}, None, None)])
def test_an_administrator_window_says_when_something_may_have_been_sent(got, changed, code):
    from cuse.tools import app_elevated
    r = app_elevated._refused(got)
    assert not r.ok and r.changed is changed and r.data.get("refusal") == code and ("[refused" in r.text) is bool(code) and got["text"] in r.text


# ------------------------------------------------------------------ before the gate (issue 92)

ASKING = [t.name for t in all_tools() if getattr(t.run, "held_by_stop", False) and t.facts is not None]


@pytest.mark.parametrize("name", ASKING)
def test_nothing_is_read_for_the_gate(stop, name):
    stop.set()
    with stopped_control:
        get(name).facts({"target": "Paint", "keys": "a", "text": "a", "id": 1, "window": 0}, new_ctx())


def test_a_run_refuses_the_call_before_the_gate_and_asks_nobody(tmp_path, stop):
    from .test_loop import PLAN, Approver, Driver, Gate, Strong, Checker, done, reply, results
    from cuse import loop
    from cuse.config import Config
    from cuse.session import Session

    class Judge(Gate):
        judged = []

        def check(self, tool, args, ctx):
            self.judged.append(tool.name)
            return super().check(tool, args, ctx)
    stop.set()
    approver = Approver("once")
    config = Config(root=tmp_path)
    config.limits["bot_checks"] = 0
    out = loop.run("look at Paint", config=config, driver=Driver(reply(PLAN), reply(("app_open", {"target": "Paint"})), reply(done())), checker=Checker(True),
                   gate=Judge({"app_open": "ask"}), approver=approver, strong=Strong(), toolsets=["app"])
    said = [e for e in results(Session.load(out.session_id, root=tmp_path / "runs" / "sessions")) if e["name"] == "app_open"]
    assert SAYS in said[0]["content"] and "app_open" not in Judge.judged and approver.asked == []


def test_no_window_is_read_for_the_notes_of_an_app(stop):
    """internal notes, FF-062: the window in front at the start, and the window a call worked in."""
    from cuse import loop
    stop.set()
    assert loop._front_app({"app_open": get("app_open")}) == "" and loop._app_of(5) == ""


def test_the_tools_given_to_other_programs_say_it_too(stop):
    from cuse import mcp_device
    stop.set()
    device = SimpleNamespace(tools={"app_open": get("app_open")}, lock=contextlib.nullcontext(), ctx=None)
    assert SAYS in mcp_device.Device.call(device, "app_open", {"target": "Paint"}).text
