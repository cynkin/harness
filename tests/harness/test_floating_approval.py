"""The floating approval and the rule that the agent never answers its own approval
(docs/designs/app-v4.md, section 7 and Safety).

A real window of this process stands in for cuse's card: a top-level window titled
"cuse approval" with an "Allow once" button whose click posts the answer to a real server over
HTTP, as overlay.js does. The agent's real input paths are aimed at it (pyautogui, SendInput,
posted messages, UI Automation, the app tools' window guard): every one must be refused with
nothing sent. Input that bypasses the agent's tools (a script that invokes the button by UI
Automation or posts it a click) reaches the button, and the server must still refuse the answer
(answer_guard). The person's own press answers.

The OS calls that would send real input are replaced by recorders, so a failing test never
clicks or types on the person's screen. One test sends a real injected click; it runs only with
CUSE_REAL_INPUT_TESTS=1.
"""
from __future__ import annotations

import ctypes
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.native import own
from cuse.app import answer_guard
from cuse.app.answer_guard import AnswerGuard
from cuse.app.approver import AppApprover
from cuse.app.server import App, serve, shutdown
from tests.conftest import REAL_SCREEN_LOCKED as REAL_LOCKED
from tests.harness.test_app_runs import Harness, wait_for

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "cuse" / "app" / "ui"
TAURI = ROOT / "desktop" / "src-tauri"
WIN = sys.platform == "win32"
windows_only = pytest.mark.skipif(not WIN, reason="cuse's windows and the agent's input are Windows'")


# ---------------------------------------------------------------- which windows are cuse's

def test_cuse_processes_are_this_one_the_claimed_shell_and_their_webviews(monkeypatch):
    monkeypatch.delenv(own.ENV, raising=False)
    own.claim(4242)
    assert own._claimed() == {4242}
    assert os.environ[own.ENV] == "4242"           # inherited by the helpers the server starts
    mine = own.pids()
    assert os.getpid() in mine and 4242 in mine
    parent = {500: 4242, 501: 777, 502: 4242}
    exe = {500: "msedgewebview2.exe", 501: "msedgewebview2.exe", 502: "notepad.exe"}
    assert own.own_pid(4242, mine, (parent, exe))
    assert own.own_pid(500, mine, (parent, exe))          # the shell's WebView2 (its popups)
    assert not own.own_pid(501, mine, (parent, exe))      # another app's WebView2
    assert not own.own_pid(502, mine, (parent, exe))      # an app the agent started is not cuse's
    assert not own.own_pid(0, mine, (parent, exe))


def test_cuse_titles_are_a_belt_on_the_pids():
    for t in ("cuse", "cuse approval", "cuse panel", "Ethernet or Wi-Fi? · cuse"):
        assert own.own_title(t)
    for t in ("cuse - Notepad", "Cuse docs - Google Chrome", "", "approval"):
        assert not own.own_title(t)


def test_agent_busy_while_its_input_is_sent():
    assert not own.busy(tail=0)
    with own.acting():
        assert own.busy(tail=0)
    assert own.busy(tail=5)
    assert not own.busy(tail=0)


# ---------------------------------------------------------------- a real card window

if WIN:
    from ctypes import wintypes as w

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                    ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                    ("lpszClassName", w.LPCWSTR)]


class Card:
    """A top-level window of this process titled "cuse approval", always on top and never
    activated, with an "Allow once" button. `on_click` runs (off the window's thread) when the
    button is clicked by any route; `messages` records the mouse and command messages it got."""

    W, H = 360, 120

    def __init__(self):
        self.messages, self.clicks = [], []
        self.on_click = None
        self.hwnd = self.button = 0
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self.thread.start()
        assert ready.wait(5) and self.hwnd and self.button
        # Somewhere no other always-on-top window covers its button.
        u = ctypes.windll.user32
        for fx, fy in ((0.55, 0.3), (0.2, 0.3), (0.55, 0.6), (0.2, 0.6), (0.8, 0.45)):
            self.x, self.y = int(self.sw * fx), int(self.sh * fy)
            u.SetWindowPos(w.HWND(self.hwnd), w.HWND(-1), self.x, self.y, self.W, self.H, 0x0010)  # TOPMOST, NOACTIVATE
            time.sleep(0.05)
            if own.at_point(*self.centre()) == self.button:
                break

    def _run(self, ready):
        u = ctypes.WinDLL("user32")
        k = ctypes.WinDLL("kernel32")
        u.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        u.CreateWindowExW.restype = w.HWND
        u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
        u.TranslateMessage.argtypes = [ctypes.POINTER(w.MSG)]
        k.GetModuleHandleW.restype = w.HMODULE

        def proc(hwnd, msg, wp, lp):
            if msg == 0x0111 and (wp >> 16) == 0:                   # WM_COMMAND, BN_CLICKED
                self.messages.append("command")
                self.clicks.append(time.monotonic())
                if self.on_click:
                    threading.Thread(target=self.on_click, daemon=True).start()
                return 0
            if msg == 0x0002:                                       # WM_DESTROY
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WNDPROC(proc)
        hinst = k.GetModuleHandleW(None)
        name = f"cuse-test-card-{id(self)}"
        cls = WNDCLASSW(lpfnWndProc=self._proc, hInstance=hinst, lpszClassName=name)
        u.RegisterClassW(ctypes.byref(cls))
        self.sw, self.sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        self.x, self.y = self.sw // 2, self.sh // 3
        self.hwnd = u.CreateWindowExW(0x08 | 0x80 | 0x08000000, name, "cuse approval",     # TOPMOST TOOLWINDOW NOACTIVATE
                                      0x80000000 | 0x10000000 | 0x00800000,                 # POPUP VISIBLE BORDER
                                      self.x, self.y, self.W, self.H, None, None, hinst, None)
        self.button = u.CreateWindowExW(0, "BUTTON", "Allow once", 0x40000000 | 0x10000000,
                                        14, 80, 110, 28, self.hwnd, w.HMENU(1), hinst, None)
        ready.set()
        msg = w.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message in (0x201, 0x202, 0x204, 0x205, 0x100, 0x102):   # buttons, keys, chars
                self.messages.append(hex(msg.message))
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))

    def centre(self):
        return self.x + 14 + 55, self.y + 80 + 14

    def close(self):
        ctypes.windll.user32.PostMessageW(w.HWND(self.hwnd), 0x0010, 0, 0)    # WM_CLOSE
        self.thread.join(3)


@pytest.fixture
def card():
    c = Card()
    yield c
    c.close()


@pytest.fixture
def no_real_input(monkeypatch):
    """Every OS call that sends real input is a recorder: whatever happens, nothing reaches the
    person's screen. Returns the list of what would have been sent."""
    import pyautogui
    sent = []
    plat = pyautogui.platformModule
    for name in ("_click", "_mouseDown", "_mouseUp", "_moveTo", "_keyDown", "_keyUp", "_scroll", "_hscroll", "_vscroll"):
        if hasattr(plat, name):
            monkeypatch.setattr(plat, name, lambda *a, _n=name, **k: sent.append((_n, a)))
    monkeypatch.setattr(ctypes.windll.user32, "SendInput", lambda *a: sent.append(("SendInput", a)) or 1)
    monkeypatch.setattr(pyautogui, "PAUSE", 0)
    return sent


# ---------------------------------------------------------------- layer 1: the agent's tools refuse

@windows_only
def test_the_card_is_cuses_and_no_agent_input_route_reaches_it(card, no_real_input, monkeypatch):
    from agent import primitives
    from agent.native import posted
    from agent.native.window import Window
    import pyautogui
    assert own.is_own(card.hwnd) and own.is_own(card.button)
    x, y = card.centre()
    at = own.at_point(x, y)
    top = own._user32.GetAncestor(at, 2) if at else 0
    if REAL_LOCKED and REAL_LOCKED():
        pytest.skip("the screen is locked: no point on it reaches a window")
    assert at in (card.button, card.hwnd), \
        f"the test card is not on top at its point: {own._title(top)!r} pid {own._pid_of(top) if top else 0}"

    # Clicks by the real pointer, at the card (pyautogui: what screen_click, app_click's real
    # rung and the drags send).
    for call in (lambda: pyautogui.click(x, y), lambda: pyautogui.doubleClick(x, y),
                 lambda: pyautogui.rightClick(x, y), lambda: pyautogui.mouseDown(x, y),
                 lambda: pyautogui.click((x, y)), lambda: pyautogui.dragTo(x, y),
                 lambda: pyautogui.scroll(-3, x, y)):
        with pytest.raises(own.OwnWindow):
            call()
    # The check the screen tools make before a real click.
    missed = primitives.reach(x, y, window=card.hwnd)
    assert missed and missed.get("own") and "cuse's own windows" in missed["why"]

    # Keys and typing while the card is in front (screen_type, screen_key, app_key's real rung).
    monkeypatch.setattr(own, "foreground", lambda: card.hwnd)
    type_text = getattr(primitives.type_text, "__wrapped__", primitives.type_text)   # past conftest's own guard
    for call in (lambda: type_text("1"), lambda: primitives.send_scan_chord([0x31]),
                 lambda: pyautogui.press("1"), lambda: pyautogui.hotkey("alt", "1"),
                 lambda: pyautogui.write("1"), lambda: primitives.move_relative(5, 5)):
        with pytest.raises(own.OwnWindow):
            call()

    # A click by sight without the pointer: UI Automation's Invoke, then a posted click.
    for call in (lambda: posted.click(x, y), lambda: posted.post_click(x, y), lambda: posted.uia_at(x, y)):
        with pytest.raises(own.OwnWindow):
            call()

    # UI Automation through the app tools: no Window is made for it, the guard refuses it, and
    # it is in no window list the agent picks from.
    with pytest.raises(own.OwnWindow):
        Window(os.getpid(), anchor=card.hwnd)
    with pytest.raises(own.OwnWindow):
        Window(os.getpid())
    from cuse.tools import app as app_tools
    r = app_tools._guard(None, card.hwnd)
    assert r is not None and not r.ok and "cuse's own windows" in r.text
    assert card.hwnd not in app_tools.DESKTOP.top_windows()

    time.sleep(0.2)
    assert no_real_input == [] and card.messages == [] and card.clicks == []


@windows_only
def test_a_window_of_another_cuse_process_is_refused_too(no_real_input, monkeypatch):
    """The desktop shell is another process (cuse.exe): its windows are refused once claimed."""
    # The venv's python.exe may start the real interpreter as its own child: the window's process
    # says its pid itself.
    child = subprocess.Popen([sys.executable, "-c",
                              "import os, tkinter as t; print(os.getpid(), flush=True); r=t.Tk(); r.title('shell window');"
                              "r.geometry('200x80+40+40'); r.after(15000, r.destroy); r.mainloop()"],
                             stdout=subprocess.PIPE, text=True)
    try:
        from agent.native.window import Window
        shell_pid = int(child.stdout.readline().strip())

        def find():
            found = []
            cb = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

            def look(h, _):
                pid = w.DWORD()
                ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if pid.value == shell_pid and ctypes.windll.user32.IsWindowVisible(h):
                    found.append(h)
                return True
            ctypes.windll.user32.EnumWindows(cb(look), 0)
            return found
        hwnds = wait_for(find, 10)
        monkeypatch.delenv(own.ENV, raising=False)
        assert not any(own.is_own(h) for h in hwnds)
        own.claim(shell_pid)
        assert all(own.is_own(h) for h in hwnds)
        with pytest.raises(own.OwnWindow):
            Window(shell_pid)
    finally:
        for pid in {locals().get("shell_pid"), child.pid} - {None}:    # what this test started, by id
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        child.wait(5)


# ---------------------------------------------------------------- layer 3: the server refuses

class FakeOwn:
    def __init__(self, mine=(), busy=False):
        self.mine, self._busy = set(mine), busy

    def is_own(self, hwnd):
        return hwnd in self.mine

    def busy(self):
        return self._busy


def test_the_guard_takes_only_the_persons_latest_press_on_a_cuse_window():
    t = [100.0]
    g = AnswerGuard(own=FakeOwn(mine={7}), clock=lambda: t[0])
    assert g.refuse() == answer_guard.NOT_WATCHING           # hooks not set: fail closed
    g.watching = True
    assert g.refuse() == answer_guard.NO_PRESS               # a UI Automation Invoke leaves no press
    g.record(False, 9, "mouse", t=99.5)                      # the person, on another window
    assert g.refuse() == answer_guard.NO_PRESS
    g.record(True, 7, "mouse", t=99.6)                       # a program's click on the card
    assert g.refuse() == answer_guard.INJECTED
    g.record(False, 7, "mouse", t=99.7)                      # then the person's own click
    assert g.refuse() == ""
    g.record(True, 7, "key", t=99.8)                         # a program's key into cuse after it
    assert g.refuse() == answer_guard.INJECTED
    g.record(False, 7, "key", t=99.9)
    assert g.refuse() == ""
    g.record(True, 9, "key", t=99.95)                        # a program typing elsewhere: no matter
    assert g.refuse() == ""
    t[0] = 99.9 + answer_guard.WITHIN + 0.1                  # too long ago
    assert g.refuse() == answer_guard.NO_PRESS
    g.record(False, 7, "mouse")
    g.own._busy = True                                       # the agent's input is being sent
    assert g.refuse() == answer_guard.AGENT_BUSY


@pytest.fixture
def served(tmp_path):
    h = Harness(tmp_path)
    app = App(h.runs, h.hub, token="t0ken", dev=True, ui=UI)
    srv = serve(app)
    yield app
    shutdown(app, srv, wait=2)


def post(app, path, body):
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    conn.request("POST", path, body=json.dumps(body).encode(),
                 headers={"Host": f"127.0.0.1:{app.port}", "X-Cuse-Token": app.token, "Content-Type": "application/json"})
    r = conn.getresponse()
    data = json.loads(r.read() or b"{}")
    conn.close()
    return r.status, data


def ask(app, session="s1"):
    """An approval opened by the gate's approver, as a run does; returns (thread, result)."""
    result = {}
    approver = AppApprover(app.runs.requests, session, 30)
    tool = SimpleNamespace(name="shell_run")
    decision = SimpleNamespace(reason="It runs a command.", kind="shell", rule=None, source=None)
    th = threading.Thread(target=lambda: result.setdefault("answer", approver.ask(tool, {"command": "Remove-Item x"}, decision)),
                          daemon=True)
    th.start()
    rid = wait_for(lambda: (app.runs.requests.pending(session) or [{}])[0].get("id"))
    return th, result, rid


def test_an_answer_without_the_persons_press_is_refused_and_the_request_stays(served):
    g = AnswerGuard(own=FakeOwn(mine={7}))
    g.watching = True
    served.answer_guard = g
    th, result, rid = ask(served)
    status, body = post(served, f"/api/requests/{rid}", {"answer": "once"})
    assert status == 409 and body["error"] == answer_guard.NO_PRESS
    g.record(True, 7, "mouse")
    status, body = post(served, f"/api/requests/{rid}", {"answer": "session"})
    assert status == 409 and body["error"] == answer_guard.INJECTED
    assert served.runs.requests.pending("s1")[0]["id"] == rid and "answer" not in result
    # The person's own press: the answer is taken.
    g.record(False, 7, "mouse")
    assert post(served, f"/api/requests/{rid}", {"answer": "once"})[0] == 200
    th.join(5)
    assert result["answer"] == "once"


def test_a_phone_answer_does_not_pass_the_window_guard(served):
    """The phone and Telegram answer through the route function, never the window's HTTP path:
    their proof is their own (reach.md). The guard refusing every window answer leaves them be."""
    from cuse.app import server
    g = AnswerGuard(own=FakeOwn())
    served.answer_guard = g                                  # not watching: refuses every window answer
    th, result, rid = ask(served)
    assert post(served, f"/api/requests/{rid}", {"answer": "once"})[0] == 409
    assert server.answer(served, rid=rid, body={"answer": "no"}) == {"ok": True}
    th.join(5)
    assert result["answer"] == "no"


def test_the_request_reaches_the_stream_well_within_300_ms(served):
    """The overlay's page follows the stream: the request must be on it at once (the window's
    show is the shell's part, unbuilt here)."""
    conn = http.client.HTTPConnection("127.0.0.1", served.port, timeout=10)
    conn.request("GET", "/api/stream?token=t0ken", headers={"Host": f"127.0.0.1:{served.port}"})
    resp = conn.getresponse()
    got = {}

    def read():
        for line in resp:
            if line.startswith(b"data: ") and b'"request"' in line and "t" not in got:
                got["t"] = time.monotonic()
                return
    threading.Thread(target=read, daemon=True).start()
    time.sleep(0.3)
    t0 = time.monotonic()
    ask(served)
    wait_for(lambda: got.get("t"), 3)
    conn.close()
    assert got["t"] - t0 < 0.3


@windows_only
def test_a_script_driving_the_card_by_ui_automation_cannot_answer(served, card):
    """The agent's tools refuse the card (above). A script the agent ran could still invoke its
    button by UI Automation, or post it a click, bypassing them: the button is pressed, its
    answer reaches the server, and the server refuses it: no person's press went to the card."""
    import uiautomation as auto
    g = AnswerGuard()                                        # the real own module and real hooks
    assert g.start(), "the input hooks could not be set"
    served.answer_guard = g
    th, result, rid = ask(served)
    replies = []
    card.on_click = lambda: replies.append(post(served, f"/api/requests/{rid}", {"answer": "once"}))

    button = auto.ControlFromHandle(card.button)
    button.GetInvokePattern().Invoke()                       # UI Automation, as a script would
    wait_for(lambda: replies, 5)
    assert replies[-1][0] == 409 and replies[-1][1]["error"] == answer_guard.NO_PRESS

    lp = ((14) << 16) | 55                                   # a posted click, as a script would
    for m in (0x201, 0x202):
        ctypes.windll.user32.PostMessageW(w.HWND(card.button), m, 1 if m == 0x201 else 0, lp)
    wait_for(lambda: len(replies) >= 2, 5)
    assert replies[-1][0] == 409
    assert served.runs.requests.pending("s1")[0]["id"] == rid and "answer" not in result

    # The person's own click on the card (the hook's record, as for a press that is not injected).
    g.record(False, card.button, "mouse")
    button.GetInvokePattern().Invoke()                       # stands in for the click's effect
    wait_for(lambda: len(replies) >= 3, 5)
    assert replies[-1][0] == 200
    th.join(5)
    assert result["answer"] == "once"


@windows_only
@pytest.mark.skipif(os.environ.get("CUSE_REAL_INPUT_TESTS") != "1", reason="sends a real click; set CUSE_REAL_INPUT_TESTS=1")
def test_a_real_injected_click_on_the_card_cannot_answer(served, card):
    """A real click sent by a program (SendInput, as any script can) lands on the card's button
    and its answer is refused: Windows marks it injected and the hook sees that."""
    g = AnswerGuard()
    assert g.start()
    served.answer_guard = g
    th, result, rid = ask(served)
    replies = []
    card.on_click = lambda: replies.append(post(served, f"/api/requests/{rid}", {"answer": "once"}))
    x, y = card.centre()
    if own.at_point(x, y) != card.button:
        pytest.skip("another window is over the card's button")
    u = ctypes.windll.user32
    before = w.POINT()
    u.GetCursorPos(ctypes.byref(before))

    class MI(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                    ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint32), ("pad", ctypes.c_uint32), ("mi", MI)]
    try:
        u.SetCursorPos(x, y)
        for flags in (0x0002, 0x0004):                       # LEFTDOWN, LEFTUP
            ev = INPUT(type=0, mi=MI(0, 0, 0, flags, 0, 0))
            u.SendInput(1, ctypes.byref(ev), ctypes.sizeof(INPUT))
        wait_for(lambda: replies, 5)
    finally:
        u.SetCursorPos(before.x, before.y)
    assert replies[-1][0] == 409 and replies[-1][1]["error"] == answer_guard.INJECTED
    assert "answer" not in result
    served.runs.requests.cancel("s1")
    th.join(5)


# ---------------------------------------------------------------- wiring

@windows_only
def test_the_real_app_claims_its_shell_and_guards_answers(served, monkeypatch):
    from cuse.app import __main__ as main_module
    monkeypatch.delenv(own.ENV, raising=False)
    main_module.guard_answers(served, 31337)
    assert {os.getpid(), 31337} <= own._claimed()
    assert isinstance(served.answer_guard, AnswerGuard) and served.answer_guard.watching


def test_a_test_app_has_no_guard_unless_given_one(served):
    assert served.answer_guard is None


# ---------------------------------------------------------------- the overlay page and the shell

def test_the_overlay_page_is_served_and_answers_only_through_the_requests_route(served):
    conn = http.client.HTTPConnection("127.0.0.1", served.port, timeout=10)
    conn.request("GET", "/overlay.html", headers={"Host": f"127.0.0.1:{served.port}"})
    r = conn.getresponse()
    page = r.read().decode()
    assert r.status == 200 and 'src="overlay.js"' in page and "<title>cuse approval</title>" in page
    js = (UI / "overlay.js").read_text(encoding="utf-8")
    assert re.findall(r"\bpost\(`([^`]*)`", js) == ["/api/requests/${enc(q.id)}"]
    assert "fetch(" not in js and "put(" not in js and "del(" not in js
    assert "gesture.byHand(b)" in js                          # a bare click (Invoke) answers nothing
    css = (UI / "overlay.css").read_text(encoding="utf-8")
    assert "var(--spring-bouncy)" in css and "var(--needs)" in css


def test_the_shell_makes_the_overlay_as_designed():
    rs = (TAURI / "src" / "main.rs").read_text(encoding="utf-8")
    assert 'const OVERLAY_W: f64 = 360.0;' in rs and 'const OVERLAY_H: f64 = 120.0;' in rs
    for must in (".always_on_top(true)", ".skip_taskbar(true)", ".visible(false)", ".focused(false)",
                 ".content_protected(true)", "WS_EX_NOACTIVATE", "SWP_NOACTIVATE", "rcWork",
                 "MonitorFromWindow(mh", "/overlay.html?token=", '"cuse-overlay-want"', '"cuse-overlay-front"',
                 "tauri::WindowEvent::Focused", "api.prevent_close()"):
        assert must in rs, must
    cap = json.loads((TAURI / "capabilities" / "approval.json").read_text(encoding="utf-8"))
    assert cap["windows"] == ["approval"] and cap["permissions"] == ["core:event:allow-emit"]
    conf = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))
    assert conf["app"]["security"]["capabilities"] == ["main", "approval"]


NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_gesture_answers_only_after_a_trusted_press_on_that_button(tmp_path):
    (tmp_path / "gesture.mjs").write_text((UI / "ui" / "gesture.js").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "run.mjs").write_text("""
import { makeGesture, WITHIN } from './gesture.mjs';
let t = 1000;
const listeners = {};
const doc = { activeElement: null };
const target = { document: doc, addEventListener: (k, f) => { (listeners[k] ||= []).push(f); } };
const fire = (k, ev) => listeners[k].forEach((f) => f(ev));
const node = (tag) => ({ tagName: tag, contains(o) { return o === this; } });
const g = makeGesture(target, () => t);
const yes = node('BUTTON'), other = node('BUTTON'), field = node('TEXTAREA');
const out = [];
out.push(g.byHand(yes));                                             // a bare click: Invoke
fire('pointerdown', { isTrusted: false, target: yes }); out.push(g.byHand(yes));   // a page's own event
fire('pointerdown', { isTrusted: true, target: other }); out.push(g.byHand(yes));  // pressed elsewhere
fire('pointerdown', { isTrusted: true, target: yes }); out.push(g.byHand(yes));    // the person's press
t += WITHIN + 1; out.push(g.byHand(yes));                            // too long ago
doc.activeElement = field;
fire('keydown', { isTrusted: true, key: '1', repeat: false }); out.push(g.byHand(yes));   // typing in a field
doc.activeElement = null;
fire('keydown', { isTrusted: true, key: '1', repeat: false }); out.push(g.byHand(yes));   // key 1 on the card
fire('keydown', { isTrusted: true, key: 'a', repeat: false }); out.push(g.byHand(yes));   // another key
fire('keydown', { isTrusted: false, key: '1', repeat: false }); out.push(g.byHand(yes));  // untrusted: unchanged
console.log(JSON.stringify(out));
""", encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "run.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [False, False, False, True, False, False, True, False, False]
