"""cuse's connection to control (internal notes, phase 2): a fake control over real HTTP."""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from cuse import control_client as cc

READS = {"resolve", "status"}


class FakeControl:
    """Answers tools/call as control's MCP host does; `replies[action]` is a list of envelopes, used in order."""

    def __init__(self, port=0):
        fake = self
        self.key = "key"
        self.unknown = ()                           # tools an older control does not have
        self.late, self.hangs_up = 0.0, False       # seconds before each answer; the connection closed after each
        self.calls, self.replies, self.sockets, self.sessions, self.drop = [], {}, set(), 0, 0

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers["Authorization"] != f"Bearer {fake.key}":
                    self.send_response(401); self.send_header("Content-Length", "0"); self.end_headers()
                    return
                fake.sockets.add(self.client_address)
                name, args = body["params"]["name"], body["params"]["arguments"]
                fake.calls.append((name, args))
                if fake.drop:                       # the call arrived, its answer never does
                    fake.drop -= 1
                    self.close_connection = True
                    return
                time.sleep(fake.late)
                env = fake.answer(name)
                result = {"structuredContent": env, "content": [], "isError": not env["ok"]}
                if name in fake.unknown:
                    result = {"content": [{"type": "text", "text": f"unknown tool '{name}'"}], "isError": True}
                data = "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}) + "\n\n"
                raw = data.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(raw)))
                if fake.hangs_up:
                    self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, name):
        if name == "open_session" and not self.replies.get(name):
            self.sessions += 1
            return {"ok": True, "action": name, "data": {"session": f"s-{self.sessions}"}}
        waiting = self.replies.get(name) or []
        return waiting.pop(0) if waiting else {"ok": True, "action": name, "data": {}}

    def names(self):
        return [n for n, _ in self.calls]


def error(action, code, **more):
    return {"ok": False, "action": action, "error": {"code": code, "message": f"{code} it is", "safe_to_retry": True, **more}}


@pytest.fixture
def control():
    fake = FakeControl()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def client(control):
    c = cc.Control(port=control.port, token="key")
    yield c
    c.close()


def test_a_call_goes_in_a_session_of_cuses_own_that_takes_over_without_the_warning(control, client):
    control.replies["snapshot"] = [{"ok": True, "action": "snapshot", "data": {"elements": [1]}}]
    assert client.call("snapshot", window="handle:0x1")["data"] == {"elements": [1]}
    name, args = control.calls[0]
    assert name == "open_session"
    assert args["scope"] == {"groups": ["unrestricted"]} and args["takeover_warning"] is False and args["caller"] == "cuse"
    assert control.calls[1] == ("snapshot", {"window": "handle:0x1", "session": "s-1"})


def test_calls_share_one_connection_and_one_session(control, client):
    for _ in range(5):
        client.call("status")
    assert control.names().count("open_session") == 1 and len(control.sockets) == 1


def test_a_refusal_carries_what_control_said(control, client):
    control.replies["click"] = [error("click", "needs_takeover", delivered=False)]
    with pytest.raises(cc.ControlError) as e:
        client.call("click", target="e1")
    assert (e.value.code, e.value.delivered) == ("needs_takeover", False) and "needs_takeover it is" in str(e.value)


def test_a_restarted_control_gets_a_new_session_and_the_call_again(control, client):
    client.call("status")
    control.replies["click"] = [error("click", "session_not_found", delivered=False)]
    assert client.call("click", target="e1")["ok"]
    assert control.calls[-1] == ("click", {"target": "e1", "session": "s-2"})


def test_a_session_that_is_refused_again_is_an_error_not_a_loop(control, client):
    control.replies["click"] = [error("click", "session_not_found", delivered=False) for _ in range(5)]
    with pytest.raises(cc.ControlError):
        client.call("click", target="e1")
    assert control.names().count("click") == 2


def test_an_action_whose_answer_is_lost_is_never_sent_twice(control, client):
    client.call("status")
    control.drop = 1
    with pytest.raises(cc.ControlError) as e:
        client.call("click", target="e1")
    assert e.value.code == "connection_lost" and e.value.delivered is None
    assert control.names().count("click") == 1
    assert client.call("status")["ok"]              # the next call connects again


def test_a_read_whose_answer_is_lost_is_asked_once_more(control, client):
    client.call("status")
    control.drop = 1
    assert client.call("resolve", target="e1")["ok"]
    assert control.names().count("resolve") == 2


def test_no_control_is_a_clear_error(control):
    control.server.shutdown()
    control.server.server_close()
    with pytest.raises(cc.ControlError) as e:
        cc.Control(port=control.port, token="key").call("status")
    assert e.value.code == "not_running" and e.value.delivered is False


def test_a_wrong_key_is_a_clear_error(control):
    with pytest.raises(cc.ControlError) as e:
        cc.Control(port=control.port, token="other").call("status")
    assert e.value.code == "refused" and e.value.delivered is False
    assert "other" not in str(e.value)


# ---- control that is not there (issue 105, internal notes) ----

@pytest.fixture
def clock(monkeypatch):
    """The time as the client and the reader see it: `clock.now += 5`."""
    from agent.native import control_tree
    is_ = SimpleNamespace(now=1000.0)
    for module in (cc, control_tree):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: is_.now))
    return is_


@pytest.fixture
def port():
    """A port nothing listens on."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def comes_up(port):
    """Starts a control on that port."""
    started = []

    def start():
        started.append(FakeControl(port))
        return started[-1]
    yield start
    for fake in started:
        fake.server.shutdown()
        fake.server.server_close()


def refused(call, *args, **more):
    with pytest.raises(cc.ControlError) as e:
        call(*args, **more)
    assert (e.value.code, e.value.delivered) == ("not_running", False)      # nothing was sent: cuse does it


def test_a_closed_port_does_not_hold_up_an_action(port):
    c = cc.Control(port, "key")
    start = time.perf_counter()
    refused(c.call, "click", target="e1")
    assert time.perf_counter() - start < 1.0        # 0.25 s; Windows alone tries for 2 s


def test_a_control_that_was_not_there_is_left_alone_for_30_seconds(port, comes_up, clock):
    c = cc.Control(port, "key")
    refused(c.call, "click", target="e1")
    fake = comes_up()
    clock.now += 29.9
    refused(c.call, "release")
    refused(c.another().call, "launch_app", app="x")        # a connection of its own knows it too
    assert not fake.sockets
    clock.now += 0.2
    assert c.call("click", target="e1")["ok"] and c.another().call("launch_app", app="x")["ok"]


def test_a_read_after_a_failed_action_asks_again_at_the_same_30_seconds(port, comes_up, clock, monkeypatch):
    from agent.native import control_tree
    from cuse import awake
    monkeypatch.setattr(awake, "keep_display", lambda: None)
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    c = cc.Control(port, "key")
    before = control_tree.use(c)
    try:
        refused(c.call, "click", target="e1")
        fake = comes_up()
        fake.replies["read_screen_text"] = [{"ok": True, "action": "read_screen_text", "data": {"items": []}}]
        clock.now += 29
        assert control_tree.words(0x10) is None and not fake.sockets
        clock.now += 1.1
        assert control_tree.words(0x10) == []
    finally:
        control_tree.use(before)


def test_a_missing_key_is_not_a_control_that_is_not_there(control, home, clock):
    c = cc.Control(control.port)
    refused(c.call, "status")
    (home / "cuse.key").write_text("key", encoding="utf-8")
    assert c.call("status")["ok"]


def test_a_control_that_ended_and_came_back_is_found_at_once(control, client, clock):
    client.call("status")
    control.drop = 1
    with pytest.raises(cc.ControlError):
        client.call("click", target="e1")
    assert client.call("click", target="e1")["ok"]


@pytest.mark.parametrize("hangs_up", [False, True])
def test_an_answer_is_waited_for_longer_than_a_connection(control, client, monkeypatch, hangs_up):
    monkeypatch.setattr(cc, "CONNECTS", 0.1)
    control.late, control.hangs_up = 0.3, hangs_up          # hung up: http.client connects again by itself
    for _ in range(2):
        assert client.call("click", target="e1")["ok"]
    assert control.names() == ["open_session", "click", "click"]


# ---- cuse's own key (control's C-217) ----

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    (tmp_path / "Control").mkdir()
    return tmp_path / "Control"


def test_cuse_comes_with_its_own_key_not_with_the_shared_token(control, home):
    (home / "token").write_text("shared", encoding="utf-8")
    (home / "cuse.key").write_text("key\n", encoding="utf-8")
    assert cc.Control(port=control.port).call("status")["ok"]


@pytest.mark.parametrize("body", [None, ""])
def test_without_a_key_file_control_counts_as_not_running(control, home, body):
    (home / "token").write_text("key", encoding="utf-8")        # an older control: cuse never falls back to it
    if body is not None:
        (home / "cuse.key").write_text(body, encoding="utf-8")
    with pytest.raises(cc.ControlError) as e:
        cc.Control(port=control.port).call("status")
    assert e.value.code == "not_running" and e.value.delivered is False and "key" in str(e.value)
    assert not control.calls


def test_a_key_made_anew_is_read_again_once_and_the_call_done_once(control, home):
    (home / "cuse.key").write_text("key", encoding="utf-8")
    c = cc.Control(port=control.port)
    c.call("status")
    control.key = "second"
    (home / "cuse.key").write_text("second", encoding="utf-8")
    assert c.call("click", target="e1")["ok"] and control.names().count("click") == 1
    control.key = "third"                                       # the file still holds the old one
    with pytest.raises(cc.ControlError) as e:
        c.call("status")
    assert e.value.code == "refused" and "second" not in str(e.value)


def test_another_connection_reads_a_key_made_anew_too(control, home):
    (home / "cuse.key").write_text("key", encoding="utf-8")
    c = cc.Control(port=control.port)
    c.call("status")
    line = c.another()
    control.key = "second"
    (home / "cuse.key").write_text("second", encoding="utf-8")
    assert line.call("status")["ok"]


def test_a_session_control_will_not_open_is_not_a_refusal_of_the_call(control, client):
    control.replies["open_session"] = [error("open_session", "policy_denied", delivered=False)]
    with pytest.raises(cc.ControlError) as e:
        client.call("snapshot")
    assert e.value.code == "refused" and e.value.delivered is False and "policy_denied it is" in str(e.value)
    control.replies["snapshot"] = [error("snapshot", "policy_denied", delivered=False)]
    with pytest.raises(cc.ControlError) as e:
        client.call("snapshot")
    assert e.value.code == "policy_denied"


@pytest.mark.parametrize("raw", [b"\xef\xbb\xbfkey", b"ke\ny", b"\0" * 43, "kéy".encode()])
def test_a_damaged_key_is_no_key(control, tmp_path, monkeypatch, raw):
    (tmp_path / "Control").mkdir()
    (tmp_path / "Control" / "cuse.key").write_bytes(raw)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with pytest.raises(cc.ControlError) as e:
        cc.Control(port=control.port).call("status")
    assert e.value.code == "not_running"


# ---- judge, then act on what was judged ----

SEEN = {"element": {"ref": "e7", "role": "Button", "name": "Save"}, "expect": {"window": "0x1", "role": "Button", "name": "Save", "is_password": False}}


def test_an_action_after_resolve_goes_to_the_judged_element_with_what_was_judged(control, client):
    control.replies["resolve"] = [{"ok": True, "action": "resolve", "data": SEEN}]
    seen = client.resolve('window:"x" >> name:"Save"')
    client.act("click", seen, mode="background")
    assert control.calls[-1] == ("click", {"target": "e7", "expect": SEEN["expect"], "mode": "background", "session": "s-1"})


def test_a_resolved_point_is_acted_on_at_the_point(control, client):
    control.replies["resolve"] = [{"ok": True, "action": "resolve", "data": {"element": None, "expect": {"window": "0x1"}}}]
    client.act("click", client.resolve({"x": 3, "y": 4}))
    assert control.calls[-1][1]["target"] == {"x": 3, "y": 4} and control.calls[-1][1]["expect"] == {"window": "0x1"}


def test_a_changed_target_is_its_own_error_and_is_not_tried_again(control, client):
    control.replies["resolve"] = [{"ok": True, "action": "resolve", "data": SEEN}]
    control.replies["click"] = [error("click", "target_changed", delivered=False)]
    with pytest.raises(cc.TargetChanged):
        client.act("click", client.resolve("e7"))
    assert control.names().count("click") == 1


def test_a_tool_an_older_control_lacks_does_not_stop_the_ones_it_has(control, client, monkeypatch):
    """The control installed on 23 Dec has no `look`: after one, nothing was read through it for 30 s (issue 146)."""
    from agent.native import control_tree
    monkeypatch.setattr(control_tree, "_client", client)
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    control.unknown = ("look",)
    with pytest.raises(cc.ControlError) as e:
        client.call("look")
    assert (e.value.code, e.value.delivered) == ("unknown_action", False) and "look" in str(e.value)     # nothing was sent
    assert control_tree._ask("look") == (None, "unknown_action")
    assert control_tree._ask("read_tree") == ({}, "")
