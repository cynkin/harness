"""Unified control, phase 7: windows that run as administrator, read and pressed by control's `control-worker` under cuse's device
worker (cuse/control_worker.py, cuse/elevated.py). A small Python program stands in for it. Nothing is elevated, no window is opened."""
import json
import os
import secrets
import sys
import threading
import time
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

from cuse import elevated, limits  # noqa: E402

SERVES = r"""
import json, os, sys, time
print(json.dumps({"worker": 1}), flush=True)
for line in sys.stdin:
    ask = json.loads(line)
    data = {"asked": ask["action"], "args": ask["args"], "env": sorted(os.environ), "cwd": os.getcwd(), "text": "Gr\u00fc\u00dfe"}
    print(json.dumps({"id": ask["id"], "result": {"ok": True, "data": data}}), flush=True)
"""
BOTH = {"reads": "control", "acts": "control"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    from agent.native import control_tree
    from cuse import control_worker
    monkeypatch.setattr(control_worker, "STOPPED_EVENT", rf"Local\cuse-test-{secrets.token_hex(8)}", raising=False)
    before = control_tree.use(None)
    elevated._fixed = None
    yield
    elevated._fixed = None
    limits.set_current(None)
    control_tree.use(before)


@pytest.fixture
def started(tmp_path):
    from cuse import control_worker
    made = []

    def make(source=SERVES):
        script = tmp_path / f"w{len(made)}.py"
        script.write_text(source, encoding="utf-8")
        made.append(control_worker.WorkerControl([sys.executable, "-I", str(script)]))
        return made[-1]
    yield make
    for c in made:
        c.end()


def ended(c, seconds=5.0):
    end = time.monotonic() + seconds
    while c.running() and time.monotonic() < end:
        time.sleep(0.02)
    return not c.running()


# ------------------------------------------------------------------ the connection

def test_a_call_goes_over_its_pipes_without_a_session(started):
    c = started()
    got = c.call("read_tree", window="handle:0x5", note="é")["data"]
    assert got["asked"] == "read_tree" and got["args"] == {"window": "handle:0x5", "note": "é"} and got["text"] == "Grüße"
    assert c.call("click")["data"]["asked"] == "click"
    c.end()
    assert not c.running()


def test_it_gets_no_settings_that_load_code_into_dotnet(started, monkeypatch):
    for name in ("DOTNET_STARTUP_HOOKS", "CORECLR_PROFILER", "COMPlus_x", "corehost_trace"):
        monkeypatch.setenv(name, "x")
    names = [n.upper() for n in started().call("read_tree")["data"]["env"]]
    assert "SYSTEMROOT" in names and not [n for n in names if n.startswith(("DOTNET", "CORECLR", "COMPLUS", "COREHOST"))]


@pytest.mark.parametrize("source", ["import sys; sys.exit(1)", "print('controld is already running', flush=True); input()",
                                    "print('{\"worker\": 2}', flush=True); input()", "print('[1]', flush=True); input()"])
def test_another_program_is_ended_and_counts_as_not_there(started, source):
    from agent.native import control_act
    c = started(source)
    for _ in range(2):
        with pytest.raises(Exception) as e:
            c.call("click")
        assert e.value.code == "not_running" and control_act._failed(e.value).by_cuse
    assert ended(c)


def test_a_program_that_cannot_be_started_counts_as_not_there(tmp_path):
    from cuse import control_worker
    c = control_worker.WorkerControl([str(tmp_path / "gone.exe")])
    with pytest.raises(Exception) as e:
        c.call("click")
    assert e.value.code == "not_running" and e.value.delivered is False


DIES = SERVES.replace("    data =", "    if ask['action'] != 'read_tree': sys.exit(3)\n    data =")
HANGS = SERVES.replace("    data =", "    if ask['action'] != 'read_tree': time.sleep(60)\n    data =")


@pytest.mark.parametrize("source", [DIES, HANGS])
def test_no_answer_to_a_press_is_never_a_reason_to_press_again(started, monkeypatch, source):
    from agent.native import control_act
    from cuse import control_worker
    monkeypatch.setattr(control_worker, "TIMEOUT", 1.0)
    c = started(source)
    c.call("read_tree")
    with pytest.raises(Exception) as e:
        c.call("click")
    sent = control_act._failed(e.value)
    assert e.value.code == "connection_lost" and sent.unsure and not sent.by_cuse
    assert ended(c)                                     # no late answer can be taken for the next one's
    with pytest.raises(Exception) as e:
        c.call("click")
    assert e.value.code == "not_running"


def test_an_answer_that_is_not_the_calls_own_ends_it(started):
    c = started(SERVES.replace('"id": ask["id"]', '"id": 77'))
    with pytest.raises(Exception) as e:
        c.call("click")
    assert e.value.code == "connection_lost" and ended(c)


def test_a_refusal_comes_through_as_controls(started):
    c = started(SERVES.replace('{"ok": True, "data": data}', '{"ok": False, "error": {"code": "target_changed", "message": "m", "delivered": False}}'))
    from cuse.control_client import TargetChanged
    with pytest.raises(TargetChanged):
        c.call("click")
    assert c.running()


def test_it_never_leads_to_the_persons_control(started):
    """The other `Control` methods open an HTTP connection with the person's token: not from a process with administrator rights."""
    from cuse.control_client import ControlError
    c = started()
    with pytest.raises(ControlError):
        c.another()
    with pytest.raises(ControlError):
        c._connect()
    c.close()


def test_which_program_it_is(monkeypatch, tmp_path):
    from cuse import control_worker
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    folder = tmp_path / "Control" / "bin"
    folder.mkdir(parents=True)
    (folder / "controld.exe").write_bytes(b"")          # an install from before phase 7: never started with these rights
    assert control_worker.command() is None
    (folder / "control-worker.exe").write_bytes(b"")
    assert control_worker.command() == [str(folder / "control-worker.exe")]


# ------------------------------------------------------------------ the switch, fixed when the helper starts

def cfg(**desktop):
    return SimpleNamespace(limits={}, desktop=desktop)


@pytest.mark.parametrize("desktop, passed", [
    ({}, None), ({"reads": "python", "acts": "control"}, None), ({"looks": "control"}, None),
    ({"reads": "control"}, {"reads": "control", "acts": "python"}), (BOTH, BOTH), ({**BOTH, "looks": "control", "own": "on"}, BOTH)])
def test_the_parent_passes_the_switch_only_when_it_is_on(desktop, passed):
    assert elevated.passed_limits(cfg(**desktop)).get("desktop") == passed
    limits.set_current(cfg(**desktop))                  # app_* starts the helper without a config of its own
    assert elevated.passed_limits(None).get("desktop") == passed
    assert json.loads(elevated.key_file_bytes(b"", elevated.passed_limits(cfg(**desktop)))).get("desktop") == passed


def test_the_helper_hands_the_worker_what_it_was_started_with():
    elevated.fix_limits(elevated.passed_limits(cfg(**BOTH)))
    assert elevated.passed_limits(elevated._fixed)["desktop"] == BOTH
    elevated.fix_limits(elevated.passed_limits(cfg()))
    limits.set_current(cfg(**BOTH))                     # settings changed since: not seen
    assert "desktop" not in elevated.passed_limits(elevated._fixed)


@pytest.mark.parametrize("bad", ["control", 1, None, [], {"reads": ["control"]}, {"reads": "Control"}, {"acts": "control"}, {"reads": "x.exe", "acts": "control"}])
def test_anything_else_leaves_the_switch_off(bad):
    fixed = elevated.fix_limits({"desktop": bad})
    assert "desktop" not in elevated.passed_limits(fixed)


# ------------------------------------------------------------------ the device worker

class FakeWindow:
    made = []

    def __init__(self, pid, **k):
        self.reads = self.acts = "python"
        FakeWindow.made.append(self)

    def observe(self):
        from agent.native import control_tree
        asked = control_tree._client.call("read_tree")["data"]["asked"] if self.reads == "control" else "cuse's own"
        return {"read by": asked, "fingerprint": "f", "controls": []}


@pytest.fixture
def worker(monkeypatch):
    """worker(desktop) -> ask(msg): the real device worker's loop in a thread, over its real pipe."""
    from agent.native import window
    FakeWindow.made = []
    monkeypatch.setattr(window, "Window", FakeWindow)
    monkeypatch.setattr(window, "_pid", lambda hwnd: 1)
    monkeypatch.setattr(elevated, "_is_admin", lambda: True)
    monkeypatch.setattr(elevated, "target_refusal", lambda hwnd, facts=None: "")
    ends = []

    def start(desktop):
        from multiprocessing.connection import Client
        pipe, key = rf"\\.\pipe\cuse-test-{secrets.token_hex(8)}", secrets.token_bytes(48)
        t = threading.Thread(target=elevated.device_worker, args=(pipe, os.getpid(), key.hex(), {"desktop": desktop} if desktop else {}))
        t.start()
        for _ in range(100):
            try:
                conn = Client(address=pipe, family="AF_PIPE", authkey=key)
                break
            except OSError:
                time.sleep(0.05)

        def end():
            try:
                conn.send({"do": "stop"})
            except OSError:
                pass
            t.join(10)
            assert not t.is_alive()
        ends.append(end)

        def ask(msg):
            conn.send(msg)
            assert conn.poll(20)
            return conn.recv()
        ask.end = end
        return ask
    yield start
    for end in ends:
        end()


def test_with_the_switch_on_the_worker_reads_through_its_own_control(worker, monkeypatch, started):
    from cuse import control_worker
    c = started()
    monkeypatch.setattr(control_worker, "start", lambda: c)
    ask = worker(BOTH)
    for hwnd in (5, 6, 5):
        assert ask({"op": "read", "hwnd": hwnd})["state"]["read by"] == "read_tree"
    assert [(w.reads, w.acts) for w in FakeWindow.made] == [("control", "control")] * 2
    ask.end()
    assert not c.running()                              # it ends with the device worker


def test_reads_alone_leaves_the_pressing_to_cuse(worker, monkeypatch, started):
    from cuse import control_worker
    c = started()
    monkeypatch.setattr(control_worker, "start", lambda: c)
    worker({"reads": "control", "acts": "python"})({"op": "read", "hwnd": 5})
    assert [(w.reads, w.acts) for w in FakeWindow.made] == [("control", "python")]


def test_with_the_switch_off_nothing_is_started(worker, monkeypatch):
    from cuse import control_worker
    monkeypatch.setattr(control_worker, "start", lambda: pytest.fail("started"))
    got = worker({})({"op": "read", "hwnd": 5})
    assert got["state"]["read by"] == "cuse's own" and FakeWindow.made[0].reads == "python"


def test_without_the_program_cuse_does_it_and_the_persons_control_is_not_asked(worker, monkeypatch):
    from agent.native import control_tree
    from cuse import control_worker
    tried = []
    monkeypatch.setattr(control_worker, "command", lambda: tried.append(1))
    ask = worker(BOTH)
    for hwnd in (5, 6):
        assert ask({"op": "read", "hwnd": hwnd})["state"]["read by"] == "cuse's own"
    assert len(tried) == 1 and control_tree._client is None
    assert (FakeWindow.made[0].reads, FakeWindow.made[0].acts) == ("python", "python")


def test_a_refused_call_starts_nothing(worker, monkeypatch):
    from cuse import control_worker
    monkeypatch.setattr(control_worker, "start", lambda: pytest.fail("started"))
    ask = worker(BOTH)
    assert ask({"op": "fill", "hwnd": 5, "control": {"id": "1"}, "text": "format c: /q"})["refused"]
    assert ask({"op": "run", "hwnd": 5})["refused"] and not FakeWindow.made


# ------------------------------------------------------------------ the person's stop, and what goes through control

class Stop:
    """Control's event, as its main daemon makes it, under this test's name."""

    def __init__(self):
        import ctypes
        from cuse import control_worker
        self.k = ctypes.WinDLL("kernel32")
        self.k.CreateEventW.restype = ctypes.c_void_p
        self.h = ctypes.c_void_p(self.k.CreateEventW(None, True, False, control_worker.STOPPED_EVENT))

    def set(self, on=True):
        (self.k.SetEvent if on else self.k.ResetEvent)(self.h)

    def close(self):
        self.k.CloseHandle(self.h)


@pytest.fixture
def stop():
    s = Stop()
    yield s
    s.close()


@pytest.fixture
def real(monkeypatch):
    """real(desktop) -> (do, sent): device_do with cuse's real Window code on a stand-in button and field; `sent`: whatever went out,
    by whom."""
    from agent.native import control_act, control_tree, window
    from cuse import control_worker
    from cuse.control_client import ControlError
    from cuse.tools import app
    sent = []

    class Client:
        dead = False
        fails = None                # (code, delivered), and what happens meanwhile
        meanwhile = None

        def running(self): return not Client.dead

        def call(self, action, **args):
            if Client.meanwhile:
                Client.meanwhile()
            if Client.fails:
                raise ControlError(Client.fails[0], "m", Client.fails[1])
            if Client.dead:
                raise ControlError("not_running", "gone", False)
            sent.append(("control", action, args.get("text") or args.get("keys") or args.get("item") or ""))
            return {"ok": True, "data": {}}

        def end(self):
            pass
    monkeypatch.setattr(control_worker, "start", Client)
    monkeypatch.setattr(control_act.own, "is_own", lambda hwnd: False)
    monkeypatch.setattr(control_act.ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(GetAncestor=lambda h, how: 5)))
    monkeypatch.setattr(app.DESKTOP, "root_owner", lambda h: h, raising=False)

    class Win(window.Window):
        def __init__(self, pid, **k):
            self.reads = self.acts = "python"
            self.background, self.control_why, self._rung, self._no_posts = True, "", None, set()
            tree = control_tree._Tree(5)
            self.nodes = {"1": control_tree.Node(tree, {"id": "42.1", "role": "Button", "name": "OK", "invokable": True, "box": [0, 0, 1, 1]}, None),
                          "2": control_tree.Node(tree, {"id": "42.2", "role": "Edit", "name": "Name", "box": [0, 0, 1, 1]}, None)}

        def _element(self, c): return self.nodes[c["id"]], {}
        def _front_kept(self, wait=0.0):
            import contextlib
            return contextlib.nullcontext()
        def _focus(self, hwnd): return 7
        def post_chars(self, text): sent.append(("cuse", "char", text)); return True
        def _press(self, element, role): sent.append(("cuse", "press", "")); return True, {}
        def _fill(self, element, text): sent.append(("cuse", "fill", text)); return True, {}
        def _stale(self, *a): return None
        def observe(self): return {"fingerprint": "f", "controls": []}
    monkeypatch.setattr(window, "Window", Win)
    monkeypatch.setattr(window, "_pid", lambda hwnd: 1)
    monkeypatch.setattr(control_tree.Node, "Exists", lambda self, *a: True)
    Client.now = SimpleNamespace(IsEnabled=True)            # what the app says of the element now
    monkeypatch.setattr(control_tree.Node, "live", property(lambda self: Client.now))

    def make(desktop):
        elevated.fix_limits({"desktop": desktop})
        windows = {}
        return (lambda **msg: elevated.device_do(windows, {"hwnd": 5, **msg})), sent, Client
    return make


OK_BUTTON = {"id": "1", "kind": "click", "role": "button", "label": "OK"}
NAME = {"id": "2", "kind": "fill", "role": "field", "label": "Name"}


def test_a_press_and_a_fill_go_through_control(real):
    do, sent, _ = real(BOTH)
    assert do(op="click", control=OK_BUTTON)["ok"] and do(op="fill", control=NAME, text="Rent")["ok"]
    assert sent == [("control", "click", ""), ("control", "type", "Rent")]


def test_with_the_switch_off_they_are_cuses_as_before(real):
    do, sent, _ = real({})
    assert do(op="click", control=OK_BUTTON)["ok"] and do(op="fill", control=NAME, text="Rent")["ok"]
    assert sent == [("cuse", "press", ""), ("cuse", "fill", "Rent")]


def test_with_the_switch_off_controls_stop_holds_too(real, stop):
    """The person's stop is for cuse as well (issue 81), and the answer is a refusal that says so."""
    from cuse import control_worker
    do, sent, _ = real({})
    stop.set()
    for msg in ({"op": "read"}, {"op": "click", "control": OK_BUTTON}, {"op": "fill", "control": NAME, "text": "Rent"}):
        got = do(**msg)
        assert not got["ok"] and got["refused"] and got["text"] == control_worker.IS_STOPPED
    assert sent == []


@pytest.mark.parametrize("dead", [False, True])
def test_while_the_person_has_control_stopped_nothing_is_read_or_sent(real, stop, dead):
    do, sent, client = real(BOTH)
    client.dead = dead                          # also when control-worker is gone and cuse would do it all itself
    assert do(op="read")["ok"]
    stop.set()
    for msg in ({"op": "read"}, {"op": "click", "control": OK_BUTTON}, {"op": "fill", "control": NAME, "text": "x"}, {"op": "key", "keys": "a"},
                {"op": "key", "keys": "enter"}, {"op": "key", "keys": "ctrl+s"}, {"op": "select", "control": {**OK_BUTTON, "kind": "select"}, "option": "a"}):
        got = do(**msg)
        assert not got["ok"] and got["refused"] and "stopped" in got["text"], msg
    assert sent == []
    stop.set(False)
    assert do(op="read")["ok"]


def test_a_stop_between_two_keys_says_what_was_sent(real, stop, monkeypatch):
    do, sent, _ = real(BOTH)
    do(op="read")
    from cuse.tools import app
    press = app._press_combo

    def then_stop(*a):
        got = press(*a)
        stop.set()
        return got
    monkeypatch.setattr(app, "_press_combo", then_stop)
    got = do(op="key", keys="a b enter")
    assert sent == [("cuse", "char", "a")]
    assert not got["ok"] and "1 of 3 keys" in got["text"] and "look" in got["text"] and "may have been" not in got["text"]


def test_a_stop_that_control_reports_during_the_keys_says_so_too(real, monkeypatch):
    from agent.native import control_act
    from cuse.tools import app
    do, sent, _ = real(BOTH)
    done = []

    def second_is_stopped(win, hwnd, combo, field=0):
        if done:
            raise control_act.Stopped("control stopped it (killed)")
        done.append(combo)
        return "posted"
    monkeypatch.setattr(app, "_press_combo", second_is_stopped)
    got = do(op="key", keys="a enter")
    assert not got["ok"] and "1 of 2 keys" in got["text"] and "may have been" in got["text"] and "killed" in got["text"]


def test_the_stop_is_read_and_never_made(stop):
    from cuse import control_worker
    assert control_worker.stopped() is False
    stop.set()
    assert control_worker.stopped() is True
    stop.close()
    assert control_worker.stopped() is False    # no handle was kept, and none made
    stop.h = None


@pytest.mark.parametrize("control, more", [(NAME, {"op": "fill", "text": "x"}), (OK_BUTTON, {"op": "click"})])
def test_what_is_disabled_by_now_is_left_alone_when_control_is_gone(real, control, more):
    """What control read says "enabled" for good; the app has to be asked again."""
    do, sent, client = real(BOTH)
    do(op="read")
    client.dead = True
    assert do(control=control, **more)["ok"] and sent[-1][0] == "cuse"
    sent.clear()
    client.now.IsEnabled = False
    got = do(control=control, **more)
    assert not got["ok"] and "not enabled" in got["detail"]["why"] and sent == []


def test_a_fill_that_control_cannot_do_gets_every_check_it_had(real, monkeypatch):
    from agent.native import window
    do, sent, client = real(BOTH)
    client.fails = ("layer_unavailable", False)
    got = do(op="fill", control={**NAME, "covered_by": "a dialog"}, text="x")
    assert not got["ok"] and got["detail"]["why"] == "covered"
    monkeypatch.setattr(window.Window, "_stale", lambda self, *a: {"why": "stale", "now": "b"})
    got = do(op="fill", control=NAME, text="x")
    assert not got["ok"] and got["detail"]["why"] == "stale" and sent == []

    def raises(self, element, text):
        raise OSError("broke")
    monkeypatch.setattr(window.Window, "_stale", lambda self, *a: None)
    monkeypatch.setattr(window.Window, "_fill", raises)
    got = do(op="fill", control=NAME, text="x")
    assert not got["ok"] and "broke" in got["detail"]["why"] and got["state"]       # with the window as it is now


def test_a_stop_during_the_typed_text_check_keeps_what_was_typed(real, stop):
    do, _, _ = real(BOTH)
    windows = {"_typed": {5: "forma"}}
    stop.set()
    assert elevated.device_do(windows, {"op": "fill", "hwnd": 5, "control": NAME, "text": ""})["refused"]
    assert windows["_typed"] == {5: "forma"}


def test_a_stop_during_an_action_leaves_the_window_unread(real, stop):
    do, sent, client = real(BOTH)
    do(op="read")
    client.meanwhile = stop.set
    got = do(op="click", control=OK_BUTTON)
    assert sent == [("control", "click", "")] and "state" not in got and "stopped" in got["text"] and "was sent" in got["text"]


@pytest.mark.parametrize("source", [DIES, HANGS])
@pytest.mark.parametrize("action", ["type", "select", "click"])
def test_a_stop_while_control_hangs_is_a_stop_and_no_reason_to_do_it_oneself(started, monkeypatch, stop, source, action):
    from agent.native import control_act
    from cuse import control_worker
    monkeypatch.setattr(control_worker, "TIMEOUT", 0.5)
    c = started(source.replace("time.sleep(60)", "time.sleep(3)"))
    c.call("read_tree")
    stop.set()
    for _ in range(2):                          # the second time it is gone
        with pytest.raises(Exception) as e:
            c.call(action)
        sent = control_act._failed(e.value)
        assert sent.code == "killed" and not sent.unsure and not sent.by_cuse and sent.detail["why"]


@pytest.mark.parametrize("control, more", [(NAME, {"op": "fill", "text": "x"}), (OK_BUTTON, {"op": "click"})])
def test_what_is_disabled_by_now_is_left_alone_when_control_only_reads(real, control, more):
    do, sent, client = real({"reads": "control", "acts": "python"})
    assert do(control=control, **more)["ok"] and sent[-1][0] == "cuse"
    sent.clear()
    client.now.IsEnabled = False
    assert not do(control=control, **more)["ok"] and sent == []


def test_a_field_on_a_web_page_is_not_set_through_control(real, monkeypatch):
    """Set from outside, the page's own events do not run and it may not know that it holds text (Window._fill_once)."""
    from agent.native import window
    do, sent, _ = real(BOTH)
    monkeypatch.setattr(window, "_in_browser", lambda element: True)
    assert do(op="fill", control=NAME, text="x")["ok"]
    assert sent == [("cuse", "fill", "x")]


def test_a_stop_inside_a_step_says_that_it_may_have_been_sent(real, stop, monkeypatch):
    """The checks in the window code raise (agent/native/stop.py): what was done before still has to be told."""
    from agent.native import stop as stops, window
    from cuse.tools import app
    do, sent, _ = real({})
    do(op="read")

    def stopped(*a, **k):
        stop.set()
        stops.refuse()
    monkeypatch.setattr(window.Window, "act", stopped)
    got = do(op="click", control=OK_BUTTON)
    assert not got["ok"] and "may have been sent" in got["text"] and "stopped Control" in got["text"]
    stop.set(False)
    done = []
    monkeypatch.setattr(app, "_press_combo", lambda *a, **k: stopped() if done else done.append(1) or "posted")
    got = do(op="key", keys="a b")
    assert not got["ok"] and "1 of 2 keys were sent" in got["text"] and "may have been" in got["text"]


def test_a_stop_during_the_read_after_it_says_that_it_was_sent(real, stop, monkeypatch):
    from agent.native import stop as stops, window
    do, sent, _ = real({})

    def observe(self):
        stop.set()
        stops.refuse()
    monkeypatch.setattr(window.Window, "observe", observe)
    got = do(op="click", control=OK_BUTTON)
    assert sent == [("cuse", "press", "")] and not got["ok"] and "the click was sent" in got["text"] and "not read after it" in got["text"]
