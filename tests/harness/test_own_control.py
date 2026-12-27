"""control on cuse's own desktop (unified-control phase 4, part 4): a private `controld` started there, asked instead of the one on
the person's desktop. A small Python program stands in for controld; no desktop is made and no window opened."""
import json
import sys
import threading
import time
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

SERVES = """
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
key = sys.stdin.readline().strip()
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_POST(self):
        ask = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["params"]
        ok = self.headers["Authorization"] == "Bearer " + key
        data = {"session": "s1"} if ask["name"] == "open_session" else {"asked": ask["name"]}
        body = json.dumps({"result": {"structuredContent": {"ok": ok, "data": data}}}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
import threading
server = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=server.serve_forever, daemon=True).start()
print(json.dumps({"mcp_port": server.server_port, "rest_port": 0}), flush=True)
sys.stdin.read()
"""


KEY = "cuse-key-0123456789abcdef-0123456789abcdef0"


@pytest.fixture
def started(tmp_path, monkeypatch):
    """started(source) -> OwnControl over a program with that source, ended after the test."""
    from cuse.tools import own_control
    made = []
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    (tmp_path / "Control").mkdir()
    (tmp_path / "Control" / "cuse.key").write_text(KEY + "\n", encoding="utf-8")

    def make(source):
        script = tmp_path / f"p{len(made)}.py"
        script.write_text(source, encoding="utf-8")
        made.append(own_control.OwnControl(None, [sys.executable, "-I", str(script)]))
        return made[-1]
    yield make
    for c in made:
        c.end()


def test_it_is_asked_with_cuses_key_and_ends_with_cuse(started):
    c = started(SERVES)
    assert c._token == KEY                      # with any other, control gives no session without limits (control's C-246)
    assert c.call("list_windows")["data"] == {"asked": "list_windows"}      # the first call waits until it is up
    line = c.another()
    assert line.call("status")["data"] == {"asked": "status"}
    line.close()
    assert c.running()
    c.end()
    assert not c.running()


@pytest.mark.parametrize("source", ["import sys; sys.exit(1)", "print('controld is already running', flush=True); input(); input()"])
def test_one_that_does_not_come_up_leaves_the_work_to_cuse(started, source):
    """An older controld does not know --private: it says something else, and must not stay."""
    from agent.native import control_act
    c = started(source)
    for _ in range(2):
        with pytest.raises(Exception) as e:
            c.call("list_windows")
        assert e.value.code == "not_running" and control_act._failed(e.value).by_cuse
    end = time.monotonic() + 5
    while c.running() and time.monotonic() < end:
        time.sleep(0.02)
    assert not c.running()


def test_a_call_that_hangs_does_not_hold_up_the_end_of_the_run(started):
    c = started(SERVES.replace("ok = self", "ask['name'] == 'snapshot' and threading.Event().wait(); ok = self"))
    c.call("status")
    failed = []

    def hangs():
        try:
            c.call("snapshot")
        except Exception as e:
            failed.append(e.code)
    t = threading.Thread(target=hangs, daemon=True)
    t.start()
    time.sleep(0.2)
    began = time.monotonic()
    c.end()
    t.join(10)
    assert failed and time.monotonic() - began < 10


def test_the_key_is_in_no_command_line_or_environment(started):
    c = started("import sys, os, json; k = sys.stdin.readline().strip()\n"
                "print(json.dumps({'mcp_port': int(k in str(sys.argv) + str(dict(os.environ)))}), flush=True); sys.stdin.read()")
    c._wait()
    assert c.port == 0 and len(c._token) >= 32


@pytest.mark.parametrize("body", [None, "", "ke\ny"])
def test_without_cuses_key_nothing_is_started(started, tmp_path, monkeypatch, body):
    from cuse.tools import own_control
    key = tmp_path / "Control" / "cuse.key"
    key.unlink() if body is None else key.write_text(body, encoding="utf-8")
    monkeypatch.setattr(own_control, "_start", lambda *a: pytest.fail("started"))
    with pytest.raises(OSError):
        own_control.OwnControl(None, ["controld.exe"])


def test_without_the_program_there_is_no_control(monkeypatch, tmp_path):
    from cuse.tools import own_control
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert own_control.command() is None
    exe = tmp_path / "Control" / "bin" / "controld.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert own_control.command() == [str(exe), "--private"]


# ---------------------------------------------------------------- who is asked

def test_while_it_is_used_every_question_goes_to_it_and_then_back(monkeypatch):
    from agent.native import control_tree
    persons, own = object(), object()
    monkeypatch.setattr(control_tree, "_client", persons)
    monkeypatch.setattr(control_tree, "_down_until", time.monotonic() + 30)     # the person's was not there: says nothing of this one
    back = control_tree.use(own)
    assert control_tree.client() is own and control_tree._down_until == 0.0
    control_tree.use(back)
    assert control_tree.client() is persons


def test_an_element_is_looked_up_on_the_thread_of_that_desktop(monkeypatch):
    from agent.native import control_tree

    from .test_control_acting import node
    seen = []
    monkeypatch.setattr(control_tree, "_client", None)
    monkeypatch.setattr(control_tree.Node, "_look_up", lambda self: seen.append(threading.current_thread().name) or "live")

    def on(fn, *args):
        t = threading.Thread(target=lambda: fn(*args), name="that desktop")
        t.start()
        t.join()
    back = control_tree.use(object(), on)
    try:
        with pytest.raises(AttributeError):
            node().live.nothing         # the stand-in gives nothing back; where it ran is what counts
    finally:
        control_tree.use(back)
    assert seen == ["that desktop"]
    node().live
    assert seen[-1] == threading.current_thread().name


# ---------------------------------------------------------------- what the app tools do with it

@pytest.fixture
def there(monkeypatch):
    """there(control): cuse's own desktop is in use, with or without a control on it."""
    from cuse.tools import own_desktop

    def make(control):
        worker = SimpleNamespace(call=lambda fn, *a, **k: fn(*a, **k))
        monkeypatch.setattr(own_desktop, "_active", (SimpleNamespace(), worker))
        monkeypatch.setattr(own_desktop, "_control", object() if control else None)
    return make


def ctx():
    return SimpleNamespace(state={}, config=SimpleNamespace(desktop={"reads": "control", "acts": "control"}, manifest=None))


@pytest.mark.parametrize("control, by", [(True, "control"), (False, "python")])
def test_windows_there_are_read_and_pressed_by_the_control_there(there, monkeypatch, control, by):
    from cuse.tools import app
    there(control)
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(window=lambda h: SimpleNamespace(own_desktop=True)))
    win = app._surface(ctx(), 5)
    assert (win.reads, win.acts) == (by, by) and app._windows_by_control(ctx()) is control


def test_programs_there_are_still_started_by_cuse(there):
    """cuse holds what it started there by its handle, and ends it with the desktop."""
    from cuse.tools import app
    there(True)
    assert not app._opens_by_control(ctx())


def test_keys_there_never_wait_for_the_person_or_touch_the_front(monkeypatch):
    from cuse.tools import app
    win = SimpleNamespace(acts="control", own_desktop=True, _front_kept=lambda *a: pytest.fail("the person's front"))
    c = ctx()
    app._st(c)["just_filled"] = (5, {"id": 1})
    monkeypatch.setattr(app, "_own_window", lambda w, f: 0)
    monkeypatch.setattr(app, "_focus_filled", lambda c, h, w: "")
    monkeypatch.setattr(app.primitives, "wait_for_pause", lambda: pytest.fail("waited"))
    with app._keyboard_in_field(c, 5, win, False) as got:
        assert got == ("", 0)
