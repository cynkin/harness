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
import itertools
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


def test_a_stale_panel_pid_is_not_cuses(tmp_path, monkeypatch):
    """panel.json outlives the panel: its pid may now be another program's. It counts only for a
    process of a cuse executable that started before the file was written."""
    from agent import config
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path)
    f = tmp_path / "panel.json"
    f.write_text(json.dumps({"pid": 4321}), encoding="utf-8")
    monkeypatch.setattr(own, "_win", True)
    exe = {4321: "python.exe"}
    started = [time.time() - 60]
    monkeypatch.setattr(own, "_processes", lambda: ({}, exe))
    monkeypatch.setattr(own, "_started", lambda pid: started[0])
    assert own._panel_pid() == 4321
    exe[4321] = "notepad.exe"                                # the pid went to another program
    assert own._panel_pid() == 0
    exe[4321] = "python.exe"
    started[0] = time.time() + 60                            # a python started after the file
    assert own._panel_pid() == 0
    started[0] = None                                        # gone
    assert own._panel_pid() == 0


@windows_only
def test_a_title_does_not_make_a_window_cuses(card, monkeypatch):
    """By the process only: a window titled "cuse approval" in a process that is not cuse's (an
    Explorer window on a folder named cuse, a page titled so) is not cuse's."""
    assert own.is_own(card.hwnd) and own.is_own(card.button)
    monkeypatch.setattr(own, "pids", lambda panel=True: {1})            # this process is no longer cuse's
    assert not own.is_own(card.hwnd) and not own.is_own(card.button)
    assert not hasattr(own, "own_title")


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


_CARD_NAMES = itertools.count()
_CARD_PROCS: list = []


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
        _CARD_PROCS.append(self._proc)          # a window class outlives its Card: never free its proc
        hinst = k.GetModuleHandleW(None)
        # A fresh class name per Card (an id() is reused once a Card is freed, and the old class,
        # still registered, would call the freed proc: an access violation in a long run).
        name = f"cuse-test-card-{os.getpid()}-{next(_CARD_NAMES)}"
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

    def is_own(self, hwnd, panel=True):
        assert panel is False, "a press counts only on a window panel.json cannot name"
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
    assert g.refuse() == answer_guard.NO_PRESS               # one press carries one request
    g.record(True, 7, "key", t=99.8)                         # a program's key into cuse after it
    assert g.refuse() == answer_guard.INJECTED
    g.record(False, 7, "key", t=99.9)
    g.record(True, 9, "key", t=99.95)                        # a program typing elsewhere: no matter
    assert g.refuse() == ""
    g.record(True, 9, "key", t=99.96)
    assert g.refuse() == answer_guard.NO_PRESS               # still that one used press
    g.record(False, 7, "mouse", t=99.97)
    t[0] = 99.97 + answer_guard.WITHIN + 0.1                 # too long ago
    assert g.refuse() == answer_guard.NO_PRESS
    g.record(False, 7, "mouse")
    g.own._busy = True                                       # the agent's input is being sent
    assert g.refuse() == answer_guard.AGENT_BUSY
    g.own._busy = False
    assert g.refuse() == ""


def test_the_guard_knows_when_windows_dropped_its_hooks(monkeypatch):
    """Windows removes a slow low-level hook without a word. Input Windows saw after the hooks'
    last event means they are gone: they are set again and this request is refused."""
    last, t = [10_000], [50.0]
    g = AnswerGuard(own=FakeOwn(mine={7}), clock=lambda: t[0], last_input=lambda: last[0])
    g.watching = True
    g.record(False, 7, "mouse", t=49.9, tick=10_000)
    assert not g.hooks_lost()
    last[0] = 10_000 + answer_guard.MISSED_MS + 500          # Windows saw input the hooks did not
    assert g.hooks_lost()
    restarts = []
    monkeypatch.setattr(g, "start", lambda: restarts.append(1) or setattr(g, "watching", True) or True)
    assert g.refuse() == answer_guard.REWATCH and restarts == [1]
    assert g.refuse() == answer_guard.REWATCH and restarts == [1]   # at most one re-hook in REHOOK_EVERY
    g.saw(last[0])                                           # the hooks see input again
    g.record(False, 7, "mouse", t=49.95)
    assert g.refuse() == ""
    last[0] += answer_guard.MISSED_MS + 500
    t[0] += answer_guard.REHOOK_EVERY
    monkeypatch.setattr(g, "start", lambda: setattr(g, "watching", False) or False)
    assert g.refuse() == answer_guard.NOT_WATCHING           # they could not be set again
    g2 = AnswerGuard(own=FakeOwn(), last_input=lambda: 0xFFFFFF00)
    g2.saw(0x100)                                            # the tick wrapped: the hooks' event is newer
    assert not g2.hooks_lost()
    # The hooks stamp what they saw with their own GetTickCount, never the event's time field
    # (a program sending input sets that), and a re-hook removes the old hooks first.
    import inspect
    src = inspect.getsource(AnswerGuard._start)
    assert "self.saw(tick())" in src and "e.time" not in src and "UnhookWindowsHookEx(h)" in src
    assert "self._stop_pump()" in inspect.getsource(AnswerGuard.start)
    assert "_start_lock" in inspect.getsource(AnswerGuard.start)


@windows_only
def test_setting_the_hooks_again_removes_the_old_ones():
    """Re-hooking quits the old pump (WM_QUIT), which unhooks both; two starts at once do not
    leave two sets."""
    before = {th.native_id for th in threading.enumerate() if th.name == "answer-guard"}
    g = AnswerGuard()
    assert g.start()
    first = g._pump
    threads = [threading.Thread(target=g.start) for _ in range(3)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(10)
    assert g.watching and g._pump != first

    def mine():
        return {th.native_id for th in threading.enumerate() if th.name == "answer-guard"} - before
    deadline = time.time() + 3
    while mine() != {g._pump[0]} and time.time() < deadline:
        time.sleep(0.05)
    assert mine() == {g._pump[0]}                            # only the last set of hooks is running
    g._stop_pump()


def test_which_requests_need_the_persons_press():
    need = answer_guard.needs_press
    assert need("POST", "/api/requests/r1", {"answer": "once"})
    assert need("PUT", "/api/settings", {"autonomy": "free"})
    assert need("PUT", "/api/settings", {"ui": {}, "autonomy": "free"})
    assert not need("PUT", "/api/settings", {"ui": {"split": 0.4}})   # the page saving its layout
    for method, path in (("PUT", "/api/policy"), ("PUT", "/api/limits"), ("POST", "/api/presets"),
                         ("PUT", "/api/keys/openai"), ("DELETE", "/api/keys/openai"),
                         ("POST", "/api/trust"), ("POST", "/api/trust/remove"),
                         ("PUT", "/api/devices/remote"), ("PUT", "/api/devices/app"), ("POST", "/api/devices/pair"),
                         ("POST", "/api/devices/app/pair"), ("POST", "/api/devices/pairing/p1/confirm"),
                         ("PUT", "/api/devices/d1"), ("DELETE", "/api/devices/d1/password"),
                         ("POST", "/api/devices/d1/password/unlock"), ("PUT", "/api/channels/telegram"),
                         ("POST", "/api/sign_ins"), ("DELETE", "/api/sign_ins/x"), ("POST", "/api/plugins")):
        assert need(method, path, {}), (method, path)
    # A route nobody classified yet (the free-mode switch, on another branch) is the laptop's: guarded.
    assert answer_guard.guarded("POST", "/api/policy/free") and answer_guard.guarded("PUT", "/api/new/thing")
    for method, path in (("GET", "/api/policy"), ("GET", "/api/settings"), ("POST", "/api/sessions"),
                         ("POST", "/api/sessions/s1/message"), ("GET", "/api/requests/r1"),
                         ("POST", "/api/reveal"), ("POST", "/api/pick-folder")):
        assert not need(method, path, {}), (method, path)


def test_a_start_the_phone_would_ask_the_password_for_needs_the_persons_press(tmp_path):
    """S6 of the third review: starting, resuming or following up a run, adding a workspace and
    branching from a prompt are judged by the phone's own class function on this very body. A
    plain start stays free; the admin or sign-ins tick, goal mode, a folder outside the workspaces
    or a run that kept such options needs the press."""
    h = Harness(tmp_path)
    app = App(h.runs, h.hub, token="t", dev=True, ui=UI)
    need = lambda m, p, b: answer_guard.needs_press(m, p, b, app)   # noqa: E731
    assert not need("POST", "/api/sessions", {"goal": "tidy the notes"})
    assert not need("POST", "/api/sessions/s1/follow_up", {"text": "and the rest"})
    assert not need("POST", "/api/sessions/s1/from-prompt", {"index": 0})
    for body in ({"goal": "x", "admin": True}, {"goal": "x", "sign_ins": True}, {"goal": "x", "mode": "goal"},
                 {"goal": "x", "workdir": str(tmp_path / "elsewhere")}):
        assert need("POST", "/api/sessions", body), body
        assert need("POST", "/api/sessions/s1/resume", body), body
    assert need("POST", "/api/workspaces", {"folder": str(tmp_path / "elsewhere")})
    app.runs._options = lambda sid: {"admin": True}                  # the run kept the admin tick
    assert need("POST", "/api/sessions/s1/follow_up", {"text": "go on"})
    assert need("POST", "/api/sessions/s1/from-prompt", {"index": 0})
    app.runs._options = lambda sid: 1 / 0                            # cannot tell: the phone's own answer
    assert not need("POST", "/api/sessions/s1/follow_up", {"text": "go on"})
    # The phone drops the bot-checks tick and checks a profile later; at the window both need the press.
    assert need("POST", "/api/sessions", {"goal": "x", "bot_checks": True})
    assert need("POST", "/api/sessions", {"goal": "x", "profile": "loose"})
    assert not need("POST", "/api/sessions", {"goal": "x", "profile": "", "bot_checks": False})


def test_a_dialogs_answer_carries_no_gate_change(served):
    """The nit of the third review: an "any:" press (a confirm or folder dialog's answer) is taken
    only for removing a device and adding the workspace the dialog gave."""
    g = AnswerGuard(own=FakeOwn(mine={7}))
    g.watching = True
    g.record(False, 7, "mouse")
    assert g.refuse_request("PUT", "/api/limits", {}, "any:0") == answer_guard.NOT_BOUND
    assert g.refuse_request("PUT", "/api/settings", {"autonomy": "free"}, "any:0") == answer_guard.NOT_BOUND
    assert g.refuse_request("POST", "/api/requests/r1", {"answer": "always"}, "any:0") == answer_guard.NOT_BOUND
    assert g.refuse_request("DELETE", "/api/devices/d1", {}, "any:0") == ""
    g.record(False, 7, "mouse")                              # one press, one request
    assert g.refuse_request("POST", "/api/workspaces", {"folder": "C:/nowhere/x"}, "any:0", served) == ""
    g.record(False, 7, "mouse")
    assert g.refuse_request("PUT", "/api/limits", {}, "mouse:0") == ""


def test_the_guarded_start_is_refused_over_http_without_a_press(served):
    g = AnswerGuard(own=FakeOwn(mine={7}))
    g.watching = True
    served.answer_guard = g
    status, data = call(served, "POST", "/api/sessions", {"goal": "x", "admin": True})
    assert status == 409 and json.loads(data)["error"] == answer_guard.NO_PRESS
    status, data = call(served, "POST", "/api/workspaces", {"folder": "C:/nowhere/at/all"})
    assert status == 409


def test_every_write_the_phone_may_not_make_freely_is_guarded_at_the_window():
    """The window's guarded list is the phone's: every write whose phone class is "password" or
    "laptop" (every /api/devices* route included) needs the person's press, except the few in
    EXEMPT, each with why. A new route lands here as "laptop", so it is guarded until decided."""
    from cuse.app import server
    from cuse.app.phone_router import route_class, OPEN
    open_writes, missed = [], []
    for (method, _, _), pattern in zip(server.ROUTES.table, server.ROUTES.patterns):
        if method == "GET":
            continue
        cls = route_class(method, pattern)
        if callable(cls):
            continue                                # judged per request on the phone: see Not covered
        if cls == OPEN:
            open_writes.append((method, pattern))
            assert not answer_guard.guarded(method, pattern) or pattern == "/api/requests/{rid}"
        elif not answer_guard.guarded(method, pattern) and (method, pattern) not in answer_guard.EXEMPT:
            missed.append((method, pattern))
    assert missed == [], f"writes the phone may not make freely, unguarded at the window: {missed}"
    assert all(why for why in answer_guard.EXEMPT.values())
    assert ("PUT", "/api/devices/remote") not in answer_guard.EXEMPT and open_writes


@pytest.fixture
def served(tmp_path):
    h = Harness(tmp_path)
    app = App(h.runs, h.hub, token="t0ken", dev=True, ui=UI)
    srv = serve(app)
    yield app
    shutdown(app, srv, wait=2)


def post(app, path, body, press=None):
    """`press`: the page's X-Cuse-Press header (gesture.js), as a page sends it after a bound press."""
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    headers = {"Host": f"127.0.0.1:{app.port}", "X-Cuse-Token": app.token, "Content-Type": "application/json"}
    if press:
        headers["X-Cuse-Press"] = press
    conn.request("POST", path, body=json.dumps(body).encode(), headers=headers)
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
    # The person's own press, but the page saw no press bound to what sent this (an Invoke on the
    # page's button while the person clicked elsewhere on cuse): refused, the press kept.
    g.record(False, 7, "mouse")
    status, body = post(served, f"/api/requests/{rid}", {"answer": "once"})
    assert status == 409 and body["error"] == answer_guard.NOT_BOUND
    status, body = post(served, f"/api/requests/{rid}", {"answer": "once"}, press="key:0")
    assert status == 409 and body["error"] == answer_guard.NOT_BOUND        # a key, but the hook saw a click
    status, body = post(served, f"/api/requests/{rid}", {"answer": "once"}, press="tampered:0")
    assert status == 409 and body["error"] == answer_guard.TAMPERED
    # The page's press and the hook's press agree: the answer is taken, once.
    assert post(served, f"/api/requests/{rid}", {"answer": "once"}, press="mouse:40")[0] == 200
    th.join(5)
    assert result["answer"] == "once"


def test_the_pages_press_must_be_the_hooks_latest_press():
    t = [100.0]
    g = AnswerGuard(own=FakeOwn(mine={7}), clock=lambda: t[0])
    g.watching = True
    g.record(False, 7, "mouse", t=97.5)                      # the person clicked 2.5 s ago
    assert g.refuse("mouse:100") == answer_guard.NOT_BOUND   # the page says 0.1 s: not that press
    assert g.refuse("mouse:2400") == ""                      # the page's press is that press
    g.record(False, 7, "key", t=99.9)
    assert g.refuse("mouse:50") == answer_guard.NOT_BOUND
    assert g.refuse("any:0") == ""                           # a confirm dialog's answer, either kind
    g.record(False, 7, "mouse", t=99.95)
    for bad in ("", "mouse", "mouse:x", "mouse:-5", "pen:3", "mouse:99999"):
        assert g.refuse(bad) == answer_guard.NOT_BOUND, bad
    assert g.refuse("mouse:10") == ""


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


def call(app, method, path, body=None, token=True, press=None):
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    headers = {"Host": f"127.0.0.1:{app.port}", "Content-Type": "application/json"}
    if token:
        headers["X-Cuse-Token"] = app.token
    if press:
        headers["X-Cuse-Press"] = press
    conn.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=headers)
    r = conn.getresponse()
    status = r.status
    data = b"" if path.startswith("/api/stream") and status == 200 else r.read()   # a stream never ends
    conn.close()
    return status, data


def test_a_write_that_widens_the_gate_needs_the_persons_press_too(served):
    """A script that cannot answer the card could instead turn the gate off from the window:
    Settings, the policy (free mode included), limits, presets and keys take the same press."""
    g = AnswerGuard(own=FakeOwn(mine={7}))
    g.watching = True
    served.answer_guard = g
    before = call(served, "GET", "/api/policy")
    remote_before = call(served, "GET", "/api/devices")
    for method, path, body in (("PUT", "/api/policy", {"rules": []}), ("PUT", "/api/settings", {"autonomy": "free"}),
                               ("PUT", "/api/limits", {}), ("PUT", "/api/devices/remote", {"on": True}),
                               ("POST", "/api/devices/pair", {}), ("POST", "/api/trust", {"folder": "x", "kind": "hooks"}),
                               ("PUT", "/api/channels/telegram", {"on": True})):
        status, data = call(served, method, path, body, press="mouse:0")
        assert status == 409 and json.loads(data)["error"] == answer_guard.NO_PRESS, path
    assert call(served, "GET", "/api/policy") == before                 # nothing changed
    assert call(served, "GET", "/api/devices") == remote_before
    assert call(served, "PUT", "/api/settings", {"ui": {"split": 0.5}})[0] != 409  # the page's own layout
    g.record(False, 7, "mouse")                                          # the person's press...
    status, data = call(served, "PUT", "/api/limits", {})                # ...but no press bound on the page
    assert status == 409 and json.loads(data)["error"] == answer_guard.NOT_BOUND
    status, _ = call(served, "PUT", "/api/limits", {}, press="mouse:0")
    assert status != 409


def test_under_the_shell_the_token_is_taken_only_from_a_header(served):
    """WebView2 writes every address it opens to its History and Cache: under the desktop shell
    (--header-token-only) a token in the URL is refused, and the page sends it as a header."""
    assert call(served, "GET", "/api/stream?token=t0ken", token=False)[0] == 200    # the dev window
    served.url_token = False
    assert call(served, "GET", "/api/stream?token=t0ken", token=False)[0] == 401
    assert call(served, "GET", "/api/policy?token=t0ken", token=False)[0] == 401
    assert call(served, "GET", "/api/stream")[0] == 200                             # the header


def test_the_app_entry_turns_url_tokens_off_for_the_shell(monkeypatch, tmp_path):
    from cuse.app import __main__ as main_module
    seen = {}
    monkeypatch.setattr(main_module.store, "ensure_home", lambda: tmp_path)
    monkeypatch.setattr(main_module, "Hub", lambda: None)
    monkeypatch.setattr(main_module, "Runs", lambda hub: None)
    monkeypatch.setattr(main_module, "App", lambda *a, **k: SimpleNamespace(url_token=True))
    monkeypatch.setattr(sys, "stdout", sys.stdout)          # main() points stdout at stderr
    monkeypatch.setattr(main_module, "guard_answers", lambda app, pid: seen.setdefault("url_token", app.url_token))
    monkeypatch.setattr(main_module, "serve_sticky", lambda *a, **k: (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit):
        main_module.main(["--no-window", "--header-token-only"])
    assert seen == {"url_token": False}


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
    card.on_click = lambda: replies.append(post(served, f"/api/requests/{rid}", {"answer": "once"}, press="mouse:0"))   # as if the page saw a press: the server alone decides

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
    card.on_click = lambda: replies.append(post(served, f"/api/requests/{rid}", {"answer": "once"}, press="mouse:0"))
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
    assert "gesture.byHand(b, { keys: false })" in js         # pointer only: no key, no bare click (Invoke)
    assert "armKey" not in js and "keydown" not in js
    css = (UI / "overlay.css").read_text(encoding="utf-8")
    assert "var(--spring-bouncy)" in css and "var(--needs)" in css


def test_the_shell_makes_the_overlay_as_designed():
    rs = (TAURI / "src" / "main.rs").read_text(encoding="utf-8")
    assert 'const OVERLAY_W: f64 = 360.0;' in rs and 'const OVERLAY_H: f64 = 120.0;' in rs
    for must in (".always_on_top(true)", ".skip_taskbar(true)", ".visible(false)", ".focused(false)",
                 ".content_protected(true)", "WS_EX_NOACTIVATE", "SWP_NOACTIVATE", "rcWork",
                 "MonitorFromWindow(mh", '"{origin}/overlay.html"', '"cuse-overlay-want"', '"cuse-overlay-front"',
                 "tauri::WindowEvent::Focused", "api.prevent_close()"):
        assert must in rs, must
    # B2: a program that moves the overlay (under the person's pointer) sees it put back at once.
    assert "fn repin_overlay(" in rs and "WindowEvent::Moved(_)" in rs and "s.pinned = show_overlay(" in rs
    # The token is in no URL: an initialization script hands it over, the server refuses it in a
    # query, and WebView2's history and cache are cleared at start.
    code = "\n".join(line.split("//")[0] for line in rs.splitlines())
    assert "token=" not in code and "?token" not in code
    assert code.count(".initialization_script(&token_script(") == 2
    assert '"--header-token-only"' in code and "clear_traces(&dir.join(\"EBWebView\").join(\"Default\"), shell_log.as_deref())" in code
    for trace in ('"History"', '"Visited Links"', '"Cache"', '"Code Cache"', '"Sessions"'):
        assert trace in code, trace
    assert "location.origin === {o}" in code
    cap = json.loads((TAURI / "capabilities" / "approval.json").read_text(encoding="utf-8"))
    assert cap["windows"] == ["approval"] and cap["permissions"] == ["core:event:allow-emit"]
    conf = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))
    assert conf["app"]["security"]["capabilities"] == ["main", "approval"]


NODE = shutil.which("node")


def run_node(tmp_path, script):
    (tmp_path / "run.mjs").write_text(script, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "run.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_gesture_answers_only_after_a_trusted_press_on_that_button(tmp_path):
    (tmp_path / "gesture.mjs").write_text((UI / "ui" / "gesture.js").read_text(encoding="utf-8"), encoding="utf-8")
    out = run_node(tmp_path, """
import { makeGesture, WITHIN, DWELL, SETTLE } from './gesture.mjs';
let t = 1000, where = [0, 0, 800, 600];
const listeners = {};
const target = { addEventListener: (k, f) => { (listeners[k] ||= []).push(f); } };
const fire = (k, ev) => (listeners[k] || []).forEach((f) => f({ isTrusted: true, ...ev, type: k }));
const node = (tag, kids = []) => ({ tagName: tag, contains(o) { return o === this || kids.includes(o); } });
const g = makeGesture(target, () => t, () => where);
t += SETTLE;
const label = node('SPAN');
const yes = node('BUTTON', [label]), other = node('BUTTON'), box = node('TEXTAREA');
const key = (extra = {}) => ({ isTrusted: true, type: 'keydown', repeat: false, ...extra });
let px = 0;                                                          // the person's pointer moves
const rest = (el, ms = DWELL) => { fire('pointerover', { target: el, screenX: ++px, screenY: 5 }); t += ms; };
const down = (el, extra = {}) => fire('pointerdown', { target: el, ...extra });
const out = [];
out.push(g.byHand(yes));                                             // 0 a bare click: Invoke
rest(yes); down(yes, { isTrusted: false }); out.push(g.byHand(yes)); // 1 a page's own event
rest(other); down(other); out.push(g.byHand(yes));                   // 2 pressed elsewhere
rest(label); down(label); out.push(g.byHand(yes));                   // 3 the person's press
out.push(g.byHand(yes));                                             // 4 the same press again: used
rest(yes); down(yes); t += WITHIN + 1; out.push(g.byHand(yes));      // 5 too long ago
g.armKey(key(), yes); out.push(g.byHand(other));                     // 6 a key armed one button: not another
out.push(g.byHand(yes));                                             // 7 ...but that one, once
out.push(g.byHand(yes));                                             // 8 not twice
g.armKey(key(), yes); out.push(g.byHand(yes, { keys: false }));      // 9 the overlay takes no keys
g.armKey(key({ isTrusted: false }), yes); out.push(g.byHand(yes));   // 10 a page's own key
g.armKey(key({ repeat: true }), yes); out.push(g.byHand(yes));       // 11 a held key
g.armKey(key(), box); out.push(g.byHand(box));                       // 12 Ctrl+Enter in a question's box
rest(yes); down(yes);
g.armKey(key({ isTrusted: false }), other); out.push(g.byHand(yes)); // 13 an untrusted key clears the press
// B2: the control must not come to the pointer.
rest(other, 0); rest(yes, DWELL - 50); down(yes); out.push(g.byHand(yes));           // 14 the pointer came onto it just now
rest(yes); where = [40, 0, 800, 600]; down(yes); out.push(g.byHand(yes));   // 15 window slid under a still pointer
t += SETTLE; down(yes); out.push(g.byHand(yes));                     // 16 still: the rest began elsewhere
rest(yes); down(yes); out.push(g.byHand(yes));                       // 17 a fresh rest where it is now
const slid = { tagName: 'BUTTON', r: { left: 0, top: 0, width: 80, height: 30 },
  contains(o) { return o === this; }, getBoundingClientRect() { return this.r; } };
rest(slid); slid.r = { left: 0, top: 200, width: 80, height: 30 }; down(slid); out.push(g.byHand(slid));  // 18 moved card
rest(slid); down(slid); out.push(g.byHand(slid));                    // 19 rested on it where it is
// B1: SetFocus onto Allow, then the person's Enter (or any key) counts for nothing.
t += 1000; fire('focusin', { target: yes }); out.push(g.keysOk());   // 20 a focus move no press or page code made
g.armKey(key({ key: 'Enter' }), yes); out.push(g.byHand(yes));       // 21 ...so the key arms nothing
fire('keydown', { key: 'Enter', target: yes }); fire('click', { target: yes }); out.push(g.byHand(yes)); // 22 Enter on a button
rest(box); down(box); t += 1000;
g.pageFocusing(() => fire('focusin', { target: box })); g.armKey(key(), box); out.push(g.byHand(box));   // 23 the page's own focus()
fire('blur', { target }); g.armKey(key(), box); out.push(g.byHand(box));   // 24 the window lost the focus
// A card that appears under a still pointer must stay there SETTLE ms, not just DWELL.
const card = node('BUTTON');
t += SETTLE; fire('pointerover', { target: card, screenX: px, screenY: 5 }); t += DWELL; down(card); out.push(g.byHand(card)); // 25 came to the pointer
t += SETTLE - DWELL; down(card); out.push(g.byHand(card));            // 26 ...and stayed SETTLE ms
console.log(JSON.stringify(out));
""")
    assert out == [False, False, False, True, False, False, False, True, False, False, False, False, True, False,
                   False, False, False, True, False, True,
                   False, False, False, True, False,
                   False, True]


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_a_write_carries_a_press_only_from_the_control_the_person_pressed(tmp_path):
    """B2 of the second review: the person types in the chat box or clicks elsewhere, and within
    the moment a script Invokes Save: Save's write carries no press. And a field a program set
    spoils every write while it is on screen; an answer box a program filled is emptied."""
    (tmp_path / "gesture.mjs").write_text((UI / "ui" / "gesture.js").read_text(encoding="utf-8"), encoding="utf-8")
    out = run_node(tmp_path, """
import { makeGesture, WITHIN, DWELL } from './gesture.mjs';
let t = 1000;
const listeners = {};
const fields = [];
const target = { addEventListener: (k, f) => { (listeners[k] ||= []).push(f); },
  document: { querySelectorAll: () => fields.filter((f) => f.isConnected) } };
const fire = (k, ev) => (listeners[k] || []).forEach((f) => f({ isTrusted: true, ...ev, type: k }));
const el = (tagName, kids = [], extra = {}) => {
  const n = { tagName, kids, isConnected: true, value: '', type: extra.type, own: {},
    contains(o) { return o === this || kids.some((k) => k.contains(o)); },
    closest() { return null; }, getAttribute(a) { return extra[a] ?? null; },
    addEventListener(k, f) { (this.own[k] ||= []).push(f); },
    emit(k, ev) { fire(k, { target: this, ...ev }); (this.own[k] || []).forEach((f) => f({ isTrusted: true, ...ev, type: k, target: this })); } };
  return n;
};
const g = makeGesture(target, () => t, () => [0, 0, 800, 600]);
const span = el('SPAN');
const save = el('BUTTON', [span]), x = el('BUTTON'), chat = el('TEXTAREA'), card = el('SECTION', [save]);
const body = el('BODY', [card, x, chat]);
const out = {};
let px = 0;                                     // the person's pointer moves
const press = (b, inner = b) => {
  fire('pointerover', { target: inner, screenX: ++px, screenY: 5 }); t += DWELL;
  fire('pointerdown', { target: inner }); fire('click', { target: b });
};

press(save, span); out.bound = g.pressHeader();                         // the person clicked Save
t += 10; fire('click', { target: save }); out.invokeAfterOwn = g.pressHeader();   // a 2nd click, no press: Invoke
press(x); t += 5; fire('click', { target: save }); out.raceOther = g.pressHeader();  // person on X, script on Save
chat.emit('keydown', { key: 'h' }); chat.emit('input', {}); fire('click', { target: save }); out.raceTyping = g.pressHeader();
fire('pointerdown', { target: card }); fire('click', { target: save }); out.pressOnCard = g.pressHeader();
fire('keydown', { key: 'ArrowDown', target: body }); fire('click', { target: save }); out.scrollKey = g.pressHeader();
fire('keydown', { key: 'Enter', target: save }); out.enterOnSave = g.pressHeader();
press(save, span); fire('change', { target: save, isTrusted: false }); out.pagesOwnEvent = g.pressHeader();
t += WITHIN + 1; out.stale = g.pressHeader();
press(save); out.confirmYes = (g.confirmByHand('sure?', () => true), g.pressHeader());
out.confirmNoPress = (t += WITHIN + 1, g.confirmByHand('sure?', () => true), g.pressHeader());

const field = el('INPUT', [], { type: 'text' }); fields.push(field);
field.emit('keydown', { key: 'a' }); field.value = 'a'; field.emit('input', {}); press(save); out.typed = g.pressHeader();
t += 5000; field.value = 'b'; field.emit('input', {}); press(save); out.tampered = g.pressHeader();   // a program set it
g.forgive(field); press(save); out.forgiven = g.pressHeader();
// S5: UI Automation's ValuePattern.SetValue with no event at all: caught at Save by the value.
field.value = 'silent'; press(save); out.silentSet = g.pressHeader();
g.forgive(field);
const shown = el('INPUT', [], { type: 'number' }); shown.defaultValue = '5'; shown.value = '5'; fields.push(shown);
press(save); out.pageValue = g.pressHeader();                          // as the page drew it
shown.value = '900'; press(save); out.silentOnDrawn = g.pressHeader();  // never typed: compared with what was drawn
shown.isConnected = false;
field.isConnected = false; press(save); out.goneAgain = g.pressHeader();
// A field a program changed (with a trusted change event) is not the person's edit: a handler that
// stages and repaints asks editedByHand first.
const n = el('INPUT', [], { type: 'number' }); fields.push(n);
n.emit('keydown', { key: '7' }); n.value = '7'; n.emit('input', {}); n.emit('change', {}); out.handEdit = g.editedByHand(n);
t += 5000; n.value = '0'; n.emit('change', {}); out.programEdit = g.editedByHand(n);
n.isConnected = false;
// B3: the person's click opens a list, a program picks in it: nothing is sent.
const native = el('SELECT'); native.options = []; press(native);
native.value = 'free'; fire('change', { target: native }); out.nativePick = g.pressHeader();
const trigger = el('BUTTON'), opt = el('DIV', [], { role: 'option' });     // ui/select.js: the list is not in the button
press(trigger); fire('click', { target: opt }); out.customPick = [g.byHand(opt), g.pressHeader()];

const box = el('TEXTAREA'); let cleared = 0;
g.guardField(box, () => cleared++);
box.emit('keydown', { key: 'o' }); box.value = 'ok'; box.emit('input', {}); out.boxTyped = [box.value, box.typedByHand()];
t += 5000; box.value = 'rm -rf'; box.emit('input', {}); out.boxSet = [box.value, cleared];
box.value = 'silent'; out.boxSilent = [box.typedByHand(), box.value, cleared];
press(save); out.afterClear = g.pressHeader();
console.log(JSON.stringify(out));
""")
    assert out["bound"] == "mouse:0"
    assert out["invokeAfterOwn"] == "mouse:10"     # the same press, still within its moment: that is the person's Save
    assert out["raceOther"] == "" and out["raceTyping"] == "" and out["pressOnCard"] == "" and out["scrollKey"] == ""
    assert out["enterOnSave"] == "" and out["pagesOwnEvent"] == "mouse:0" and out["stale"] == ""   # B1: Enter never
    assert out["confirmYes"] == "any:0" and out["confirmNoPress"] == ""
    assert out["typed"] == "mouse:0" and out["tampered"] == "tampered:0" and out["forgiven"] == "mouse:0"
    assert out["silentSet"] == "tampered:0" and out["pageValue"] == "mouse:0" and out["silentOnDrawn"] == "tampered:0"
    assert out["goneAgain"] == "mouse:0" and out["handEdit"] is True and out["programEdit"] is False
    assert out["nativePick"] == "" and out["customPick"] == [False, ""]
    assert out["boxTyped"] == ["ok", True] and out["boxSet"] == ["", 1] and out["boxSilent"] == [False, "", 2]
    assert out["afterClear"] == "mouse:0"


def test_every_answer_button_in_the_app_asks_for_the_persons_press():
    """The run's approval, question and choice cards (S1), and the app's keys arm one button."""
    run = (UI / "views" / "run.js").read_text(encoding="utf-8")
    for card in ("function approvalCard", "function questionCard", "function choiceCard"):
        assert card in run, card
        body = run.split(card, 1)[1].split("\nfunction ", 1)[0]
        assert "byHand(" in body, card
    app = (UI / "app.js").read_text(encoding="utf-8")
    assert "armKey(ev, b); b.click();" in app
    # Every write from the page carries the press its handler was run by (one place: api.js).
    api = (UI / "api.js").read_text(encoding="utf-8")
    body = api.split("export async function api(", 1)[1].split("\n}\n", 1)[0]
    assert body.index("pressHeader()") < body.index("await fetch(") and "'X-Cuse-Press'" in body
    # Answer boxes a program filled are emptied; ticks it set are undone.
    assert run.count("guardField(h(") == 2 and "typedByHand()" in run and "undoUnpressed" in run
    settings = (UI / "views" / "settings.js").read_text(encoding="utf-8")
    assert "confirmByHand(`Remove ${d.name}" in settings     # a dialog's yes carries the press (device removal)
    # Buttons that stage a change a later Save sends take the person's press too.
    assert "`Remove rule ${v}`, (ev) => { if (byHand(ev.currentTarget))" in settings
    assert "button('Reset', (ev) => { if (!byHand(ev.currentTarget)) return;" in settings
    assert settings.split("button('Reset all', (ev) => {", 1)[1].lstrip().startswith("if (!byHand(ev.currentTarget)) return;")
    # B3: no native list in the limits; the custom list picks only by the person's press or keys,
    # and a limit a program changed is put back, not staged.
    limits = settings.split("const control = (l) =>", 1)[1].split("function change(", 1)[0]
    assert "h('select'" not in limits and "createSelect(" in limits and limits.count("editedByHand(ev.target)") == 2
    sel = (UI / "ui" / "select.js").read_text(encoding="utf-8")
    assert "if (byHand(li)) pick(i)" in sel and "if (keysOk()) pick(active)" in sel
    # B1: keys arm only through armKey; no generic Enter or Space binding.
    gesture = (UI / "ui" / "gesture.js").read_text(encoding="utf-8")
    assert "SELECT_WITHIN" not in gesture and "'Enter'" not in gesture


def test_a_forged_panel_file_never_makes_a_press_count(monkeypatch):
    """Should-fix 3: panel.json is under RUNS_DIR, which a program the agent runs can write. It may
    make the agent refuse more (the device layer), never make a press count (the answer guard)."""
    monkeypatch.setattr(own, "_panel_pid", lambda: 4321)
    assert 4321 in own.pids() and 4321 not in own.pids(panel=False)
    import inspect
    assert "is_own(p.hwnd, panel=False)" in inspect.getsource(AnswerGuard.refuse)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_the_header_stream_reads_server_sent_events(tmp_path):
    (tmp_path / "api.mjs").write_text((UI / "api.js").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "gesture.js").write_text((UI / "ui" / "gesture.js").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "ui" / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    out = run_node(tmp_path, """
globalThis.location = { search: '', hash: '' };
globalThis.__CUSE_TOKEN__ = 'abc';
const api = await import('./api.mjs');
const got = [];
let rest = api.parseEvents('data: {"a":1}\\n\\n: ping\\n\\ndata: {"b"', (m) => got.push(m));
rest = api.parseEvents(rest + ':2}\\n\\n', (m) => got.push(m));
console.log(JSON.stringify({ got, rest, token: api.hasToken(), left: '__CUSE_TOKEN__' in globalThis }));
""")
    assert out == {"got": [{"a": 1}, {"b": 2}], "rest": "", "token": True, "left": False}


def _cleared():
    """The files and folders main.rs clear_traces removes from WebView2's profile at start."""
    rs = (TAURI / "src" / "main.rs").read_text(encoding="utf-8")
    body = rs.split("fn clear_traces(", 1)[1].split("\n}\n", 1)[0]
    files, dirs = (set(re.findall(r'"([^"]+)"', part.split("]", 1)[0])) for part in body.split("for ")[1:3])
    return files, dirs


URL_TOKEN = re.compile(rb"token=[A-Za-z0-9_-]{16,}|t\x00o\x00k\x00e\x00n\x00=\x00")


def _holds_token(path: Path) -> bool:
    try:
        if path.stat().st_size > 64 << 20:
            return False
        return bool(URL_TOKEN.search(path.read_bytes()))
    except OSError:
        return False


def test_no_file_in_webview2s_profile_keeps_a_token_past_the_shells_start(tmp_path):
    """Before this fix the shell opened ?token=... and WebView2 kept it in History and its Cache.
    Now no URL holds it; and every file in this PC's profile that still holds one (from an older
    build) is one the shell removes at start. A stand-in profile checks the removal itself."""
    files, dirs = _cleared()
    assert {"History", "Visited Links", "Top Sites", "Favicons"} <= files
    assert {"Cache", "Code Cache", "Sessions", "Sessions_Encrypted"} <= dirs

    def removed(rel: Path) -> bool:
        return rel.parts[0] in dirs or (len(rel.parts) == 1 and rel.name in files)

    fake = tmp_path / "Default"
    for rel in ("History", "Cache/Cache_Data/data_1", "Sessions/Session_1", "Favicons", "Preferences"):
        (fake / rel).parent.mkdir(parents=True, exist_ok=True)
        (fake / rel).write_bytes(b"{}" if rel == "Preferences" else b"x http://127.0.0.1:5/?token=" + b"A" * 43)
    left = [p for p in fake.rglob("*") if p.is_file() and not removed(p.relative_to(fake)) and _holds_token(p)]
    assert left == []

    profile = Path(os.environ.get("LOCALAPPDATA", "")) / "dev.cuse.app" / "EBWebView" / "Default"
    if not profile.is_dir():
        pytest.skip("the desktop app has not run on this PC")
    kept = [str(p.relative_to(profile)) for p in profile.rglob("*")
            if p.is_file() and not removed(p.relative_to(profile)) and _holds_token(p)]
    assert kept == [], f"a token would outlive the shell's start in {kept}"


@windows_only
def test_reach_moves_the_panel_out_of_the_way_before_the_own_window_check(monkeypatch):
    """S3: the cuse panel is always on top and moves aside when the pointer comes near; reach must
    move it first, or the panel itself is the window under the point and every click is refused."""
    from agent import primitives, panel
    calls = []
    monkeypatch.setattr(panel, "avoid", lambda x, y: calls.append("avoid"))
    monkeypatch.setattr(own, "at_point", lambda x, y: calls.append("at_point") or 99)
    monkeypatch.setattr(own, "is_own", lambda h: calls.append("is_own") or True)
    monkeypatch.setattr(primitives.pyautogui, "moveTo", lambda *a, **k: calls.append("moveTo"))
    got = primitives.reach(10, 10)
    assert got["own"] is True and calls[:3] == ["avoid", "at_point", "is_own"] and "moveTo" not in calls
