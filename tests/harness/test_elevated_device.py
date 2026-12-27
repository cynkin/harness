"""computer-use-next.md section 4: elevated windows through the admin helper's device worker.

The live start needs the owner's click on Windows' prompt and is not run here. These tests cover
the routing rule, the pipe authentication, and the never-allowed re-checks in helper and worker.
"""
import os
import secrets
import sys
import threading

import pytest

from cuse import elevated

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="named pipes, Windows")

OK_FACTS = {"secure_desktop": False, "prompts_up": False, "exists": True, "exe": "regedit.exe", "elevated": True}


# ------------------------------------------------------------------ the pure re-checks

@pytest.mark.parametrize("msg, says", [
    ({"op": "run", "hwnd": 5}, "not done in a window run as administrator"),
    ({"op": "read", "hwnd": 0}, "no window"),
    ({"op": "read", "hwnd": True}, "no window"),
    ({"op": "click", "hwnd": 5, "control": {}}, "no control"),
    ({"op": "fill", "hwnd": 5, "control": {"id": "1", "secret": "a password"}, "text": "x"}, "password"),
    ({"op": "fill", "hwnd": 5, "control": {"id": "1", "role": "terminal"}, "text": "dir"}, "shell_run"),
    ({"op": "fill", "hwnd": 5, "control": {"id": "1"}, "text": "format c: /q"}, "never allowed"),
    ({"op": "fill", "hwnd": 5, "control": {"id": "1"}, "text": "x" * 5000}, "characters at once"),
    ({"op": "select", "hwnd": 5, "control": {"id": "1"}, "option": ""}, "no option"),
    ({"op": "key", "hwnd": 5, "keys": "win+r"}, "Windows key"),
    ({"op": "key", "hwnd": 5, "keys": "ctrl+alt+delete"}, "the person's"),
    ({"op": "key", "hwnd": 5, "keys": ""}, "no keys"),
])
def test_device_refusal(msg, says):
    assert says in elevated.device_refusal(msg)


@pytest.mark.parametrize("msg", [
    {"op": "read", "hwnd": 5},
    {"op": "click", "hwnd": 5, "control": {"id": "3", "label": "OK"}},
    {"op": "fill", "hwnd": 5, "control": {"id": "3"}, "text": "HKEY_CURRENT_USER notes"},
    {"op": "select", "hwnd": 5, "control": {"id": "3"}, "option": "Automatic"},
    {"op": "key", "hwnd": 5, "keys": "Tab Enter"},
])
def test_ordinary_calls_pass(msg):
    assert elevated.device_refusal(msg) == ""


@pytest.mark.parametrize("change, says", [
    ({"secure_desktop": True}, "secure desktop"),
    ({"prompts_up": True}, "security prompt is open"),
    ({"exists": False}, "closed"),
    ({"exe": "consent.exe"}, "never read, clicked or accepted"),
    ({"exe": "CredentialUIBroker.exe"}, "never read, clicked or accepted"),
    ({"elevated": False}, "does not run as administrator"),
    ({"elevated": None}, "does not run as administrator"),
])
def test_target_refusal(change, says):
    assert says in elevated.target_refusal(5, {**OK_FACTS, **change})
    assert elevated.target_refusal(5, OK_FACTS) == ""


def test_a_command_cannot_be_spelled_one_key_at_a_time():
    typed = {}
    for ch in "format":
        assert elevated.typed_refusal(typed, {"op": "key", "hwnd": 9, "keys": ch}) == ""
    assert elevated.typed_refusal(typed, {"op": "key", "hwnd": 9, "keys": "space"}) == ""
    assert "never allowed" in elevated.typed_refusal(typed, {"op": "key", "hwnd": 9, "keys": "c : / q"})
    # A fill starts the window's text again; another window has its own.
    assert elevated.typed_refusal(typed, {"op": "fill", "hwnd": 9, "text": "hello"}) == ""
    assert elevated.typed_refusal(typed, {"op": "key", "hwnd": 10, "keys": "x"}) == ""


def test_the_log_entry_says_what_was_done():
    e = elevated.device_entry({"op": "fill", "hwnd": 5, "control": {"label": "Name"}, "text": "abc"})
    assert e == {"event": "device", "op": "fill", "hwnd": 5, "control": "Name", "text": "abc"}


# ------------------------------------------------------------------ pipe authentication

def _pipe():
    return rf"\\.\pipe\cuse-test-{secrets.token_hex(8)}"


def _serve_one(pipe, key, expected, out):
    from multiprocessing.connection import Listener
    try:
        with Listener(address=pipe, family="AF_PIPE", authkey=key) as listener:
            conn = elevated.accept_from(listener, expected)
            out["conn"] = conn
            if conn is not None:
                out["got"] = conn.recv()
                conn.close()
    except Exception as e:
        out["error"] = type(e).__name__


def _client(pipe, key):
    from multiprocessing.connection import Client
    for _ in range(50):
        try:
            return Client(address=pipe, family="AF_PIPE", authkey=key)
        except (OSError, FileNotFoundError):
            import time
            time.sleep(0.05)
    raise AssertionError("no pipe")


def test_the_worker_takes_its_parent_with_the_key():
    pipe, key, out = _pipe(), secrets.token_bytes(48), {}
    t = threading.Thread(target=_serve_one, args=(pipe, key, os.getpid(), out))
    t.start()
    c = _client(pipe, key)
    c.send({"op": "read"})
    t.join(5)
    assert out.get("got") == {"op": "read"}


def test_the_worker_refuses_another_process():
    pipe, key, out = _pipe(), secrets.token_bytes(48), {}
    t = threading.Thread(target=_serve_one, args=(pipe, key, os.getpid() + 1, out))
    t.start()
    c = _client(pipe, key)
    t.join(5)
    assert "conn" in out and out["conn"] is None
    with pytest.raises((EOFError, OSError)):
        c.send({"op": "read"})
        c.recv()


def test_the_worker_refuses_a_wrong_key():
    from multiprocessing import AuthenticationError
    pipe, out = _pipe(), {}
    t = threading.Thread(target=_serve_one, args=(pipe, secrets.token_bytes(48), os.getpid(), out))
    t.start()
    with pytest.raises((AuthenticationError, EOFError, OSError)):
        _client(pipe, secrets.token_bytes(48))
    t.join(5)
    assert out.get("error") == "AuthenticationError"


def test_the_worker_will_not_start_unelevated():
    if elevated._is_admin():
        pytest.skip("this test run is elevated")
    assert elevated.device_worker(_pipe(), os.getpid(), "00" * 48) == 2


# ------------------------------------------------------------------ the helper's log

def test_a_line_separator_in_a_logged_command_does_not_read_as_tampering(monkeypatch, tmp_path):
    """Issue 128: splitlines() cut the line there, when the helper starts and when the log is checked."""
    log = tmp_path / "admin-log.jsonl"
    log.write_text(elevated.chain("", {"command": "echo a\u2028b"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(elevated, "_is_admin", lambda: True)
    monkeypatch.setattr(elevated, "log_path", lambda: log)
    marker, write = tmp_path / "admin-session.marker", elevated.write_admin_marker
    monkeypatch.setattr(elevated, "write_admin_marker", lambda: write(marker))
    pipe, key = _pipe(), secrets.token_bytes(48)
    key_file = tmp_path / "k.key"
    key_file.write_bytes(key)
    t = threading.Thread(target=elevated.serve, args=(pipe, str(key_file), os.getpid()))
    t.start()
    _client(pipe, key).send({"do": "stop"})
    t.join(5)
    text = log.read_text(encoding="utf-8")
    assert "\u2028" in text and elevated.verify_log(text) == text.count("\n") >= 2
    assert elevated.verify_log(text.replace("echo a", "echo c")) == -1


# ------------------------------------------------------------------ the helper's re-check (serve)

class FakeWorker:
    calls = []

    def __init__(self):
        pass

    def call(self, msg):
        FakeWorker.calls.append(msg)
        return {"ok": True, "state": {"controls": [], "fingerprint": "f"}}

    def stop(self):
        FakeWorker.calls.append("stopped")


def test_the_helper_rechecks_and_logs_before_the_worker(monkeypatch, tmp_path):
    FakeWorker.calls = []
    monkeypatch.setattr(elevated, "_is_admin", lambda: True)
    monkeypatch.setattr(elevated, "log_path", lambda: tmp_path / "admin-log.jsonl")
    monkeypatch.setattr(elevated, "Worker", FakeWorker)
    marker = tmp_path / "admin-session.marker"      # the real one's folder is closed without administrator rights
    write = elevated.write_admin_marker
    monkeypatch.setattr(elevated, "write_admin_marker", lambda: write(marker))
    facts = {"n": 0}

    def target(hwnd, f=None):
        return "" if hwnd == 5 else "the window does not run as administrator, so it is worked without the helper"
    monkeypatch.setattr(elevated, "target_refusal", target)
    pipe, key = _pipe(), secrets.token_bytes(48)
    key_file = tmp_path / "k.key"
    key_file.write_bytes(key)
    t = threading.Thread(target=elevated.serve, args=(pipe, str(key_file), os.getpid()))
    t.start()
    c = _client(pipe, key)
    c.send({"do": "device", "op": "fill", "hwnd": 5, "control": {"id": "1"}, "text": "format c: /q"})
    bad = c.recv()
    c.send({"do": "device", "op": "read", "hwnd": 6})
    other = c.recv()
    c.send({"do": "device", "op": "read", "hwnd": 5})
    good = c.recv()
    c.send({"do": "stop"})
    t.join(5)
    assert bad["refused"] and "never allowed" in bad["text"]
    assert other["refused"] and "does not run as administrator" in other["text"]
    assert good["ok"] and FakeWorker.calls == [{"do": "device", "op": "read", "hwnd": 5}, "stopped"]
    log = (tmp_path / "admin-log.jsonl").read_text(encoding="utf-8")
    assert elevated.verify_log(log) >= 5 and '"event": "device"' in log and log.count('"event": "refused"') == 2
    assert not key_file.exists() and not marker.exists()


# ------------------------------------------------------------------ routing in the app tools

def test_no_tick_no_route_and_the_old_refusal(monkeypatch):
    from types import SimpleNamespace
    from cuse.tools import app, app_elevated
    ctx = SimpleNamespace(state={}, depth=0)
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(elevated=lambda pid: True, pid=lambda h: 1))
    monkeypatch.setattr(app_elevated, "_locks", lambda: {})
    assert not app_elevated.routes(ctx, 5)
    ctx.state.update(admin_auto=True, visible=True)
    assert app_elevated.routes(ctx, 5)
    ctx.state["scheduled"] = True                # owner, 8 Dec 2026: a scheduled run may too
    assert app_elevated.routes(ctx, 5)
    ctx.state.pop("scheduled")
    monkeypatch.setattr(app_elevated, "_locks", lambda: {"admin_helper": False})
    assert not app_elevated.routes(ctx, 5)
    monkeypatch.setattr(app_elevated, "_locks", lambda: {})
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(elevated=lambda pid: False, pid=lambda h: 1))
    assert not app_elevated.routes(ctx, 5)              # a normal window never goes to the helper


def test_a_routed_click_goes_through_the_helper_and_others_are_refused(monkeypatch):
    from types import SimpleNamespace
    from cuse.tools import app, app_elevated
    ctx = SimpleNamespace(state={"app_current": 5, "app_seen": {"hwnd": 5, "state": {"fingerprint": "a"},
                                 "controls": {3: {"sid": 3, "id": "3", "kind": "click", "role": "button", "label": "OK"}}}},
                          depth=0)
    monkeypatch.setattr(app, "_current", lambda c: 5)
    monkeypatch.setattr(app, "_guard", lambda c, h: None)
    monkeypatch.setattr(app_elevated, "routes", lambda c, h: True)
    sent = []
    monkeypatch.setattr(app_elevated, "_call", lambda c, m: sent.append(m) or {
        "ok": True, "state": {"title": "Admin", "controls": [], "fingerprint": "b"}})
    monkeypatch.setattr(app_elevated, "_show", lambda c, h, s, head="", mode="both": app.ToolResult(head))
    r = app.app_click({"id": 3}, ctx)
    assert r.ok and "through the administrator helper" in r.text and r.changed
    assert sent == [{"op": "click", "hwnd": 5, "control": {"id": "3", "kind": "click", "role": "button", "label": "OK"}}]
    r = app.app_scroll({"direction": "down", "id": "0"}, ctx)
    assert not r.ok and r.data.get("refusal") == "elevated_window"


# ------------------------------------------------------------------ the pipe after the live check

def test_the_helper_pipe_opens_for_this_user_with_the_key():
    """Live check, 24 Nov: an elevated helper's default pipe refused the normal cuse process.
    user_pipe_security gives the pipe this user's SID and a medium label."""
    from multiprocessing.connection import Client, Listener
    assert elevated._user_sid().startswith("S-1-5-")
    pipe, key, out = _pipe(), secrets.token_bytes(48), {}

    def serve():
        with elevated.user_pipe_security(), Listener(address=pipe, family="AF_PIPE", authkey=key) as lst:
            conn = elevated.accept_within(lst, 5)
            out["got"] = conn.recv() if conn else None
    t = threading.Thread(target=serve)
    t.start()
    c = _client(pipe, key)
    c.send("hi")
    t.join(5)
    assert out["got"] == "hi"


def test_a_helper_no_parent_reaches_ends_its_wait():
    import time
    from multiprocessing.connection import Listener
    pipe, out = _pipe(), {}

    def serve():
        with elevated.user_pipe_security(), Listener(address=pipe, family="AF_PIPE",
                                                     authkey=secrets.token_bytes(48)) as lst:
            t0 = time.monotonic()
            out["conn"] = elevated.accept_within(lst, 1.0)
            out["s"] = time.monotonic() - t0
    t = threading.Thread(target=serve)
    t.start()
    t.join(10)
    assert not t.is_alive() and out["conn"] is None and out["s"] < 5
