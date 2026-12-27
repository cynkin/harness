"""The push channel (docs/designs/channels.md) against a local ntfy-compatible server on 127.0.0.1.
Nothing here reaches ntfy.sh or any other outside host."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cuse.app import channels
from cuse.app.channels import push as pu
from cuse.app.channels import telegram as tg
from cuse.app.devices import read_log
from cuse.app.server import App, serve, shutdown
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_app_server import Client
from tests.harness.test_loop import PLAN, done, reply
from tests.harness.test_remote import KindGate

TOPIC = "cuse-test-topic-9f3k2LmQ"


class FakeNtfy:
    def __init__(self, status=200):
        self.posts, self.status = [], status
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                outer.posts.append({"path": self.path, "title": self.headers.get("Title"),
                                    "priority": self.headers.get("Priority"),
                                    "body": self.rfile.read(n).decode("utf-8")})
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def make(tmp_path):
    made = []

    def start(*scripts, gate=None, goal=False, on=True):
        fake = FakeNtfy()
        h = Harness(tmp_path, *scripts, gate=gate)
        app = App(h.runs, h.hub, token="t0ken", dev=True, ui=tmp_path)
        srv = serve(app)
        made.append((app, srv, fake))
        c = Client(app.port, app.token)
        c.h, c.app, c.fake = h, app, fake
        status, body, _ = c.call("PUT", "/api/channels/push", {"server": fake.url, "topic": TOPIC, "goal": goal, "on": on})
        assert status == 200, body
        c.push = app.push
        return c
    yield start
    for app, srv, fake in made:
        shutdown(app, srv, wait=2)
        fake.close()


def rows(c):
    return [r for r in read_log(c.app.config().root, 500) if r.get("by") == "push"]


def test_a_request_and_the_end_arrive_without_content(make):
    c = make([reply(PLAN), reply(("act", {"text": "secret argument"})), reply(done("the private answer"))],
             gate=KindGate("message"))
    sid = c.call("POST", "/api/sessions", {"goal": "write to my landlord"})[1]["id"]
    req = wait_for(lambda: c.h.runs.requests.pending(sid), 10)[0]
    wait_for(lambda: c.fake.posts, 10)
    first = c.fake.posts[0]
    assert first["path"] == f"/{TOPIC}" and first["title"] == "cuse: a run needs you" and first["priority"] == "high"
    assert "approval (message)" in first["body"]
    c.h.runs.requests.answer(req["id"], {"answer": "once"})
    c.h.finished(sid)
    end = wait_for(lambda: [p for p in c.fake.posts if p["title"].startswith("cuse: run ")], 10)[0]
    sent = json.dumps(c.fake.posts)
    for private in ("secret argument", "landlord", "private answer"):
        assert private not in sent
    assert "done" in end["title"]
    assert [r["action"] for r in rows(c)][-2:] == ["sent a request", "sent a run's end"]
    assert TOPIC not in json.dumps(read_log(c.app.config().root, 500))


def test_include_the_goal_adds_it_cut(make):
    long_goal = "say hi " + "x" * 300
    c = make([reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())], goal=True)
    sid = c.call("POST", "/api/sessions", {"goal": long_goal})[1]["id"]
    c.h.finished(sid)
    end = wait_for(lambda: c.fake.posts, 10)[0]
    assert "say hi" in end["body"] and len(end["body"]) < 200


def test_topic_is_write_only_and_checked(make, monkeypatch):
    c = make(on=False)
    status, body, _ = c.call("GET", "/api/channels")
    assert set(body) == {"telegram", "push", "discord", "slack", "email"}
    assert body["push"]["topic_set"] is True and TOPIC not in json.dumps(body)
    for bad in ({"topic": "short"}, {"topic": 5}, {"server": "http://example.com"},
                {"server": "https://u:p@ntfy.sh"}, {"on": "yes"}, {"goal": 1}):
        status, body, _ = c.call("PUT", "/api/channels/push", bad)
        assert status == 400 and TOPIC not in json.dumps(body), bad
    assert c.call("POST", "/api/channels/push/test")[0] == 200
    assert c.fake.posts[-1]["title"] == "cuse"
    c.fake.status = 403
    status, body, _ = c.call("POST", "/api/channels/push/test")
    assert status == 502 and "403" in body["error"] and TOPIC not in json.dumps(body)
    c.push.store.update(server="http://127.0.0.1:9")
    status, body, _ = c.call("POST", "/api/channels/push/test")
    assert status == 502 and TOPIC not in json.dumps(body)
    monkeypatch.setattr(pu, "_org_allows", lambda: False)
    status, body, _ = c.call("PUT", "/api/channels/push", {"on": True})
    assert status == 409 and "organization" in body["error"] and not c.push.running


def test_channels_keep_their_own_sections(tmp_path):
    t = tg.Store(tmp_path)
    p = pu.PushStore(tmp_path)
    t.set_token("123456789:AAH-fake_token_for_the_tests_0123456789")
    p.set_token(TOPIC)              # p loaded before t saved: its save must keep t's section
    t.update(owner=42, on=True)     # and t's must keep p's
    if t.crypt:
        assert tg.Store(tmp_path).token().startswith("123456789:") and tg.Store(tmp_path).settings()["owner"] == 42
        assert pu.PushStore(tmp_path).token() == TOPIC
        assert TOPIC.encode() not in (tmp_path / tg.FILE).read_bytes()


def test_one_interface(make):
    c = make(on=False)
    assert channels.get(c.app, "push") is c.push and channels.for_app(c.app) is channels.get(c.app, "telegram")
    for name in channels.KINDS:
        ch = channels.get(c.app, name)
        assert all(callable(getattr(ch, m)) for m in ("status", "start", "stop", "test"))
    with pytest.raises(KeyError):
        channels.get(c.app, "carrier-pigeon")
