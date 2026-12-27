"""cuse/app/server.py over real HTTP on a free port: the checks, the routes, the stream."""
import http.client
import json
import threading
import time
from pathlib import Path

import pytest

from cuse import undo
from cuse.app import server as server_module
from cuse.app import store
from cuse.app.server import App, serve, shutdown
from tests.harness.test_app_runs import Harness, blocking, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_loop import PLAN, Gate, done, reply


class Client:
    def __init__(self, port, token):
        self.port, self.token = port, token

    def call(self, method, path, body=None, headers=None, token=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if token:
            h["X-Cuse-Token"] = self.token
        h.update(headers or {})
        data = None if body is None else json.dumps(body).encode()
        if data is not None:
            h["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        raw = r.read()
        conn.close()
        kind = r.getheader("Content-Type") or ""
        return r.status, (json.loads(raw) if kind.startswith("application/json") else raw), r


class Stream:
    """The event stream read on a thread; `messages` fills as events come."""

    def __init__(self, port, path):
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
        self.sock = self.conn.sock
        self.response = self.conn.getresponse()
        self.messages, self.comments = [], []
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            for line in self.response:
                line = line.decode().rstrip("\n")
                if line.startswith("data: "):
                    self.messages.append(json.loads(line[6:]))
                elif line.startswith(":"):
                    self.comments.append(line)
        except Exception:
            pass

    def close(self):
        """Hang up for real, as a closed window does."""
        import socket
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        self.conn.close()


@pytest.fixture
def make(tmp_path):
    made = []

    def start(*scripts, gate=None, limits=None, ui=None, keepalive=15.0):
        ui = ui or tmp_path / "ui"
        ui.mkdir(exist_ok=True)
        (ui / "index.html").write_text("<!doctype html><title>cuse</title>", encoding="utf-8")
        (ui / "app.js").write_text("export {}", encoding="utf-8")
        h = Harness(tmp_path, *scripts, gate=gate, limits=limits)
        revealed = []
        app = App(h.runs, h.hub, token="t0ken", dev=True, keepalive=keepalive, ui=ui, reveal=revealed.append)
        srv = serve(app)
        made.append((app, srv))
        c = Client(app.port, app.token)
        c.h, c.app, c.revealed = h, app, revealed
        return c
    yield start
    for app, srv in made:
        shutdown(app, srv, wait=2)


# ---- the checks --------------------------------------------------------------------------------

def test_the_token_is_required_on_every_api_route(make):
    c = make()
    for method, path in [("GET", "/api/state"), ("GET", "/api/sessions"), ("POST", "/api/sessions"),
                         ("PUT", "/api/keys/deepseek"), ("GET", "/api/stream")]:
        status, body, _ = c.call(method, path, body={} if method != "GET" else None, token=False)
        assert status == 401 and body == {"error": "Missing or wrong token."}
    status, _, _ = c.call("GET", "/api/state", headers={"X-Cuse-Token": "wrong"}, token=False)
    assert status == 401
    status, _, _ = c.call("GET", "/api/state?token=t0ken", token=False)       # only the stream takes it
    assert status == 401
    assert c.call("GET", "/api/state")[0] == 200


@pytest.mark.parametrize("headers", [
    {"Host": "evil.example:80"}, {"Host": "127.0.0.1"}, {"Origin": "http://evil.example"},
    {"Origin": "null"}, {"Origin": "http://127.0.0.1:1"},
])
def test_another_host_or_origin_is_refused(make, headers):
    c = make()
    status, body, _ = c.call("GET", "/api/state", headers=headers)
    assert status == 403
    assert c.call("GET", "/", headers=headers, token=False)[0] == 403


def test_the_apps_own_origin_is_answered(make):
    c = make()
    assert c.call("GET", "/api/state", headers={"Origin": f"http://127.0.0.1:{c.port}"})[0] == 200
    assert c.call("GET", "/api/state", headers={"Host": f"localhost:{c.port}"})[0] == 200


def test_static_files_are_served_without_escape(make, tmp_path):
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    c = make()
    status, body, r = c.call("GET", "/", token=False)
    assert status == 200 and b"<title>cuse" in body and r.getheader("Content-Type").startswith("text/html")
    assert r.getheader("Cache-Control") == "no-store"
    status, _, r = c.call("GET", "/app.js", token=False)
    assert status == 200 and r.getheader("Content-Type").startswith("text/javascript")
    for bad in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/..\\secret.txt",
                "/%5c..%5csecret.txt", "/C:/Windows/win.ini", "/.", "/nothing.js"):
        assert c.call("GET", bad, token=False)[0] == 404, bad
    (tmp_path / "ui" / "sub").mkdir()
    assert c.call("GET", "/sub", token=False)[0] == 404       # no listing


def test_the_old_look_is_served_beside_the_new_one(make, tmp_path):
    """app-looks.md: /classic/ is the frozen UI; a file it does not hold is the shared one."""
    c = make()
    ui, old = tmp_path / "ui", tmp_path / "ui" / "classic"
    (old / "views").mkdir(parents=True)
    (old / "index.html").write_text("old page", encoding="utf-8")
    (old / "views" / "a.js").write_text("old a", encoding="utf-8")
    (ui / "shared.js").write_text("shared", encoding="utf-8")
    get = lambda path: c.call("GET", path, token=False)[:2]
    assert get("/classic/") == (200, b"old page") and b"<title>cuse" in get("/")[1]
    assert get("/classic/views/a.js") == (200, b"old a") and get("/classic/shared.js") == (200, b"shared")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    for bad in ("/classic", "/classic/nothing.js", "/classic/../../secret.txt", "/classic/%2e%2e/%2e%2e/secret.txt",
                "/classic//C:/Windows/win.ini", "/classic/views", "/classic/classic/../../secret.txt"):
        assert get(bad)[0] == 404, bad


def test_unknown_routes_and_bad_bodies(make):
    c = make()
    assert c.call("GET", "/api/nothing")[0] == 404
    conn = http.client.HTTPConnection("127.0.0.1", c.port, timeout=5)
    conn.request("POST", "/api/sessions", body=b"{nope",
                 headers={"Host": f"127.0.0.1:{c.port}", "X-Cuse-Token": c.token})
    r = conn.getresponse()
    assert r.status == 400 and "not JSON" in json.loads(r.read())["error"]
    assert c.call("POST", "/api/sessions", {"goal": ""})[0] == 400


# ---- runs over HTTP ----------------------------------------------------------------------------

def test_the_new_task_ticks_reach_the_run(make):
    """The form's ticks (plan, sign_ins, admin, bot_checks) reach the run's start event; before
    29 Nov the route kept only six fields and every tick was dropped. from_phone never comes
    from the desktop body."""
    c = make([reply(PLAN), reply(done())])
    status, body, _ = c.call("POST", "/api/sessions", {"goal": "plan it", "plan": True, "sign_ins": True,
                                                       "admin": True, "bot_checks": True, "from_phone": True})
    assert status == 201
    sid = body["id"]
    start = c.call("GET", f"/api/sessions/{sid}/events")[1]["events"][0]
    assert start["plan"] is True and start["sign_ins"] is True and start["admin"] is True
    from cuse import bot_checks             # the public edition never solves, so it never says "Bot checks on"
    assert start["bot_checks"] is bot_checks.AVAILABLE and "from_phone" not in start
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] != "running")


def test_create_stream_events_and_finish(make):
    c = make([reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())])
    stream = Stream(c.port, "/api/stream?token=t0ken")
    wait_for(lambda: stream.comments)
    status, body, _ = c.call("POST", "/api/sessions", {"goal": "find the answer"})
    assert status == 201
    sid = body["id"]
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")
    events = c.call("GET", f"/api/sessions/{sid}/events")[1]
    assert events["events"][0]["type"] == "start" and events["events"][-1]["type"] == "end"
    after = c.call("GET", f"/api/sessions/{sid}/events?after=3")[1]["events"]
    assert after[0]["seq"] == 4
    wait_for(lambda: {"type": "status", "session": sid, "status": "done"}
             in [{k: v for k, v in m.items() if k != "paused_seconds"} for m in stream.messages])
    assert any(m["type"] == "event" and m["event"]["type"] == "end" for m in stream.messages)
    rows = c.call("GET", "/api/sessions?q=answer")[1]
    assert rows[0]["id"] == sid and rows[0]["status"] == "done"
    assert rows[0]["mode"] == "ask" and rows[0]["model"] == "fake:m" and rows[0]["toolsets"]
    assert rows[0]["folder"] == str(c.h.runs.dir(sid)) and rows[0]["workdir"] == events["workdir"]
    assert isinstance(rows[0]["started"], float) and rows[0]["started"] > 1.7e9
    state = c.call("GET", "/api/state")[1]
    assert state["first_run"] is True                  # the fake provider needs no key; no Ollama
    assert c.call("DELETE", f"/api/sessions/{sid}")[0] == 200
    assert c.call("GET", f"/api/sessions/{sid}/events")[0] == 404
    stream.close()


def test_the_stream_carries_a_request_and_its_settlement(make):
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())],
             [reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=Gate({"act": "ask"}))
    stream = Stream(c.port, "/api/stream?token=t0ken")
    wait_for(lambda: stream.comments)
    for answer in ("always", "no"):
        sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
        req = wait_for(lambda: next((m["request"] for m in stream.messages
                                     if m["type"] == "request" and m["session"] == sid), None))
        assert req["kind"] == "approval" and req["what"] == "act: go" and "why" in req
        pending = c.call("GET", f"/api/sessions/{sid}/events")[1]
        assert pending["status"] == "waiting" and pending["pending"][0]["id"] == req["id"]
        assert c.call("POST", f"/api/requests/{req['id']}", {"answer": answer})[0] == 200
        assert c.call("POST", f"/api/requests/{req['id']}", {"answer": answer})[0] == 404     # once only
        wait_for(lambda: {"type": "settled", "session": sid, "id": req["id"]} in stream.messages)
        wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")
        act = [e for e in c.call("GET", f"/api/sessions/{sid}/events")[1]["events"]
               if e["type"] == "tool" and e["name"] == "act"][0]
        assert act["ok"] is (answer == "always")
    assert c.call("POST", "/api/requests/abc", {"answer": "maybe"})[0] == 400
    stream.close()


def test_a_question_answered_over_http(make):
    def check(messages, tools):
        assert "Tuesday" in messages[-1]["content"]
        return reply(done())
    c = make([reply(PLAN), reply(("ask_user", {"question": "Which day?", "options": [], "multi": False})), check])
    sid = c.call("POST", "/api/sessions", {"goal": "book"})[1]["id"]
    req = wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["pending"])[0]
    assert req["kind"] == "question" and req["question"] == "Which day?"
    c.call("POST", f"/api/requests/{req['id']}", {"text": "Tuesday"})
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")


def test_stop_message_and_resume_over_http(make):
    hold = threading.Event()
    seen = []

    def check(messages, tools):
        seen.append(messages[-1]["content"])
        return reply(done())
    c = make([reply(PLAN), blocking(hold)], [check])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    wait_for(lambda: len(c.h.drivers[0].seen) == 2)
    assert c.call("POST", f"/api/sessions/{sid}/stop")[0] == 200
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "stopped")
    hold.set()
    assert c.call("POST", f"/api/sessions/{sid}/stop")[0] == 409
    assert c.call("POST", f"/api/sessions/{sid}/message", {"text": "x"})[0] == 409
    assert c.call("POST", f"/api/sessions/{sid}/resume")[0] == 200
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")


def test_a_message_reaches_the_model_over_http(make):
    hold = threading.Event()
    seen = []

    def held(messages, tools):
        hold.wait(5)
        return reply(("echo", {"text": "x"}))

    def check(messages, tools):
        seen.append(messages[-1]["content"])
        return reply(done())
    c = make([reply(PLAN), held, check])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    wait_for(lambda: len(c.h.drivers[0].seen) == 2)
    assert c.call("POST", f"/api/sessions/{sid}/message", {"text": "use the blue one", "now": True})[0] == 200      # steering.md 2: "send now"
    hold.set()
    wait_for(lambda: seen)
    assert "A note from the person" in seen[0] and "use the blue one" in seen[0]


def test_the_cap_on_running_tasks(make):
    hold = threading.Event()
    c = make(*[[blocking(hold)] for _ in range(3)])
    for i in range(3):
        assert c.call("POST", "/api/sessions", {"goal": f"job {i}"})[0] == 201
    status, body, _ = c.call("POST", "/api/sessions", {"goal": "job 4"})
    assert status == 429 and "3 tasks are already running" in body["error"]
    c.app.runs.stop_all(5)
    hold.set()


def test_undo_through_the_api(make, tmp_path):
    c = make([reply(PLAN), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "edit"})[1]["id"]
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")
    target = tmp_path / "notes.txt"
    target.write_text("before", encoding="utf-8")
    undo.back_up(c.h.runs.dir(sid), [str(target)], tool="write_file", args={"path": str(target)})
    target.write_text("after", encoding="utf-8")
    changes = c.call("GET", f"/api/sessions/{sid}/changes")[1]
    assert changes[0]["n"] == 1 and changes[0]["tool"] == "write_file" and str(target.resolve()) in changes[0]["paths"]
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/undo", {"n": 1})
    assert status == 200 and body["restored"] == [str(target.resolve())]
    assert target.read_text(encoding="utf-8") == "before"
    assert c.call("POST", f"/api/sessions/{sid}/undo", {"n": 9})[0] == 404


def test_aside_and_family_routes(make, monkeypatch):
    from cuse import aside
    c = make([reply(PLAN), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "edit"})[1]["id"]
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")
    assert c.call("GET", f"/api/sessions/{sid}/aside")[1] == []
    assert c.call("POST", f"/api/sessions/{sid}/aside", {"question": " "})[0] == 400
    monkeypatch.setattr(aside, "ask", lambda session, config, q, run=None: {"question": q, "text": "blue", "cost": 0.5, "time": 7.0})
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/aside", {"question": "which colour?"})
    assert status == 200 and body == {"text": "blue", "cost": 0.5, "time": 7.0}
    fork = c.h.runs._load(sid).fork_last()
    family = c.call("GET", f"/api/sessions/{fork.id}/family")[1]
    assert family["current"] == fork.id
    assert [n["id"] for n in family["nodes"]] == [sid, fork.id]
    assert family["nodes"][1]["parent"] == sid and family["nodes"][1]["at"] is not None
    assert c.call("GET", "/api/sessions/nope/family")[0] == 404


def test_file_reads_stay_in_the_session_and_working_folders(make, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "out.txt").write_text("result", encoding="utf-8")
    (work / ".env").write_text("KEY=1", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("no", encoding="utf-8")
    c = make([reply(PLAN), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "x", "workdir": str(work)})[1]["id"]
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")
    q = lambda p: f"/api/sessions/{sid}/file?path={__import__('urllib.parse').parse.quote(str(p))}"
    status, body, _ = c.call("GET", q(work / "out.txt"))
    assert status == 200 and body["content"] == "result" and not body["truncated"]
    assert c.call("GET", q("events.jsonl"))[0] == 200                              # relative: the session folder
    for bad in (tmp_path / "outside.txt", "../../outside.txt", work / ".." / "outside.txt"):
        assert c.call("GET", q(bad))[0] == 403, bad
    assert c.call("GET", q(work / ".env"))[0] == 403
    assert c.call("GET", f"/api/sessions/..%2f..%2f/file?path=x")[0] == 404


def test_keys_never_appear_in_answers(make, tmp_path, monkeypatch):
    monkeypatch.delenv("FAKE_ENV_KEY", raising=False)
    c = make()
    secret = "sk-very-secret-123456"
    status, body, _ = c.call("PUT", "/api/keys/fake", {"key": secret})
    assert status == 200 and body == {"provider": "fake", "has_key": True}
    assert store.get_key("fake", tmp_path) == secret
    for path in ("/api/state", "/api/settings", "/api/sessions"):
        status, body, r = c.call("GET", path)
        assert secret not in json.dumps(body)
    state = c.call("GET", "/api/state")[1]
    assert state["providers"] == [{"name": "fake", "kind": "openai", "url": "http://x", "has_key": True,
                                   "needs_key": False}]
    assert c.call("PUT", "/api/keys/fake", {"key": "two words"})[0] == 400
    assert c.call("DELETE", "/api/keys/fake")[1] == {"provider": "fake", "has_key": False}


def test_the_provider_test_scrubs_the_key(make, tmp_path, monkeypatch):
    c = make()
    store.set_key("fake", "sk-secret-abcdef", tmp_path)
    from cuse import llm

    def failing(self, messages, tools=None, **kw):
        raise llm.ProviderError("HTTP 401: invalid key sk-secret-abcdef")
    monkeypatch.setattr(llm.Chain, "chat", failing)
    body = c.call("POST", "/api/providers/fake/test")[1]
    assert body["ok"] is False and "sk-secret-abcdef" not in body["detail"] and "[key]" in body["detail"]
    monkeypatch.setattr(llm.Chain, "chat", lambda self, m, t=None, **kw: type("R", (), {"content": "ok"})())
    body = c.call("POST", "/api/providers/fake/test")[1]
    assert body["ok"] is True and body["detail"] == "fake:m answered: ok" and body["seconds"] >= 0
    assert c.call("POST", "/api/providers/nobody/test")[0] == 404


def test_settings_round_trip_over_http(make, tmp_path, monkeypatch):
    c = make()
    (tmp_path / "cuse.toml").write_text('# mine\nmode = "ask"\n[limits]\nsteps = 60\n', encoding="utf-8")
    c.app.runs.config = lambda: _load(tmp_path)
    status, body, _ = c.call("PUT", "/api/settings", {"mode": "plan", "limits": {"steps": 12}})
    assert status == 200 and body["mode"] == "plan" and body["limits"]["steps"] == 12
    assert "# mine" in (tmp_path / "cuse.toml").read_text(encoding="utf-8")
    assert c.call("GET", "/api/settings")[1]["mode"] == "plan"
    assert c.call("PUT", "/api/settings", {"mode": "nope"})[0] == 400


def test_the_shell_sandbox_setting_round_trips(make, tmp_path):
    """Settings › Permissions gained the switch the sandbox needed once it was on by default
    (internal notes, 9 Dec): it is written to cuse.toml, read back, and validated."""
    c = make()
    (tmp_path / "cuse.toml").write_text('mode = "ask"\n', encoding="utf-8")
    c.app.runs.config = lambda: _load(tmp_path)
    status, body, _ = c.call("PUT", "/api/settings", {"sandbox": {"shell": "off"}})
    assert status == 200 and body["sandbox"] == {"shell": "off"}
    assert 'shell = "off"' in (tmp_path / "cuse.toml").read_text(encoding="utf-8")
    assert c.call("GET", "/api/settings")[1]["sandbox"]["shell"] == "off"
    assert c.call("PUT", "/api/settings", {"sandbox": {"shell": "docker"}})[1]["sandbox"]["shell"] == "docker"
    assert c.call("PUT", "/api/settings", {"sandbox": {"shell": "nope"}})[0] == 400
    assert c.call("PUT", "/api/settings", {"sandbox": {"threads": 2}})[0] == 400
    assert c.call("PUT", "/api/settings", {"sandbox": {"shell": None}})[0] == 200
    assert "shell = " not in (tmp_path / "cuse.toml").read_text(encoding="utf-8")     # back to the default


def _load(root):
    from cuse import config as config_module
    cfg = config_module.load(root / "cuse.toml")
    cfg.root, cfg.policy_path = root, root / "policy.toml"
    return cfg


def test_memory_and_skills(make):
    c = make()
    assert c.call("GET", "/api/memory")[1] == {"content": ""}
    assert c.call("PUT", "/api/memory", {"content": "- likes tea"})[1] == {"content": "- likes tea\n"}
    assert c.call("PUT", "/api/memory", {"content": "x" * 3000})[0] == 400
    assert c.call("GET", "/api/skills")[1] == []
    body = "## When to use\na\n## Procedure\nb\n## Pitfalls\nc\n## Verification\nd"
    status, skill, _ = c.call("PUT", "/api/skills/save-pdf", {"description": "Saving as PDF", "body": body})
    assert status == 200 and skill["content"].startswith("---\nname: save-pdf")
    edited = skill["content"].replace("description: Saving as PDF", "description: Saving a page as PDF")
    assert c.call("PUT", "/api/skills/save-pdf", {"content": edited})[0] == 200
    assert c.call("GET", "/api/skills")[1] == [{"name": "save-pdf", "description": "Saving a page as PDF"}]
    assert c.call("PUT", "/api/skills/Bad..Name", {"description": "x", "body": body})[0] == 400
    assert c.call("PUT", "/api/skills/other", {"description": "x", "body": "no headings"})[0] == 400
    assert c.call("DELETE", "/api/skills/save-pdf")[0] == 200
    assert c.call("GET", "/api/skills/save-pdf")[0] == 404


def test_reveal_shows_only_session_and_working_folders(make, tmp_path):
    c = make([reply(PLAN), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "x"})[1]["id"]
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")
    folder = c.h.runs.dir(sid)
    assert c.call("POST", "/api/reveal", {"path": str(folder)})[0] == 200
    assert c.call("POST", "/api/reveal", {"path": str(tmp_path / "work")})[0] == 200
    for bad in (str(tmp_path), "C:\\Windows", str(folder / "events.jsonl")):
        assert c.call("POST", "/api/reveal", {"path": bad})[0] == 403
    assert c.revealed == [folder, (tmp_path / "work").resolve()]


def test_the_stream_sends_keep_alives_and_survives_a_closed_client(make):
    c = make(keepalive=0.1)
    s1 = Stream(c.port, "/api/stream?token=t0ken")
    wait_for(lambda: len(s1.comments) >= 3)
    assert ": keep-alive" in s1.comments
    s1.close()
    wait_for(lambda: len(c.h.hub.queues) == 1, 3)      # the harness's own subscriber is left
    s2 = Stream(c.port, "/api/stream?token=t0ken")
    wait_for(lambda: s2.comments)
    s2.close()


def test_policy_over_http(make, tmp_path):
    pytest.importorskip("cuse.gate")
    c = make()
    (tmp_path / "policy.toml").write_text(store.DEFAULT_POLICY, encoding="utf-8")
    body = c.call("GET", "/api/policy")[1]
    assert (body["deny"], body["ask"], body["allow"]) == ([], [], []) and "[sites]" in body["note"]
    status, body, _ = c.call("PUT", "/api/policy", {"deny": ["purchase"], "ask": [], "allow": ["echo"]})     # a tool these tests have
    assert status == 200 and (body["deny"], body["allow"]) == (["purchase"], ["echo"])
    status, body, _ = c.call("PUT", "/api/policy", {"deny": ["site: *.bank.*"], "ask": [], "allow": []})
    assert status == 400 and "would never match" in body["error"]


def test_free_mode_over_http(make, tmp_path, monkeypatch):
    """free-mode.md, Surfaces: the switch and the defences write policy.toml; the org lock wins."""
    pytest.importorskip("cuse.gate")
    from cuse import policy
    from cuse.app import phone_router
    monkeypatch.delenv("CUSE_FREE", raising=False)
    monkeypatch.delenv("CUSE_GUARD", raising=False)
    c = make()
    path = tmp_path / "policy.toml"
    path.write_text(store.DEFAULT_POLICY, encoding="utf-8")
    policy._cache.clear()
    free = c.call("GET", "/api/policy")[1]["free"]
    assert free["on"] is False and free["defences"] == {"strip_addressed": True, "injection_guard": True}
    status, body, _ = c.call("PUT", "/api/policy/free", {"on": True, "defences": {"injection_guard": False}})
    assert status == 200 and body["free"]["on"] and body["free"]["defences"]["injection_guard"] is False
    assert 'mode = "free"' in path.read_text(encoding="utf-8") and body["free"]["lines"]
    status, body, _ = c.call("PUT", "/api/policy/free", {"on": False, "defences": {"injection_guard": True}})
    assert status == 200 and not body["free"]["on"] and body["free"]["defences"]["injection_guard"]
    assert c.call("PUT", "/api/policy/free", {"on": "yes"})[0] == 400
    assert c.call("PUT", "/api/policy/free", {"defences": {"other": False}})[0] == 400
    before = path.read_text(encoding="utf-8")            # review N2: checked before anything is written
    assert c.call("PUT", "/api/policy/free", {"on": True, "defences": {"injection_guard": "off"}})[0] == 400
    assert c.call("PUT", "/api/policy/free", {"on": True, "defences": ["injection_guard"]})[0] == 400
    assert path.read_text(encoding="utf-8") == before
    monkeypatch.setattr(policy, "read_org_safe", lambda *a, **k: {"free_mode": False})
    assert c.call("PUT", "/api/policy/free", {"on": True})[0] == 403
    assert 'mode = "free"' not in path.read_text(encoding="utf-8")
    assert phone_router.route_class("PUT", "/api/policy/free") == phone_router.LAPTOP_ONLY    # never from a phone


def test_the_server_prints_one_ready_line_and_exits_with_its_parent(tmp_path):
    """What the Tauri shell relies on: {"port", "token"} on stdout, and no server left behind."""
    import os
    import subprocess
    import sys
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    env = {**os.environ, "CUSE_HOME": str(tmp_path / "home")}
    server = subprocess.Popen([sys.executable, "-m", "cuse.app", "--no-window", "--parent-pid", str(parent.pid)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=Path(__file__).parents[2])
    try:
        ready = json.loads(server.stdout.readline())
        assert set(ready) == {"port", "token"}
        c = Client(ready["port"], ready["token"])
        state = c.call("GET", "/api/state")[1]
        assert Path(state["home"]) == (tmp_path / "home").resolve()
        assert (tmp_path / "home" / "cuse.toml").is_file() and (tmp_path / "home" / "policy.toml").is_file()
        parent.kill()
        assert server.wait(10) == 0
        assert server.stdout.read() == b""                  # nothing else on stdout
    finally:
        parent.kill()
        if server.poll() is None:
            server.kill()


def test_saved_sign_ins_never_return_their_secrets(make, tmp_path, monkeypatch):
    from cuse import policy
    monkeypatch.setattr(policy, "org_path", lambda: tmp_path / "no-org.toml")
    c = make()
    password, secret = "pw-very-secret-9876", "JBSWY3DPEHPK3PXP"
    status, body, _ = c.call("POST", "/api/sign_ins", {"site": "https://example.com/login", "user": "me@x.org",
                                                         "password": password, "code": secret})
    assert status == 200 and body["origin"] == "https://example.com" and body["has_code"] is True
    listed = c.call("GET", "/api/sign_ins")[1]
    assert listed["locked"] is False and [e["id"] for e in listed["items"]] == [body["id"]]
    for path in ("/api/sign_ins", "/api/state", "/api/settings"):
        text = json.dumps(c.call("GET", path)[1])
        assert password not in text and secret not in text
    status, err, _ = c.call("POST", "/api/sign_ins", {"site": "http://example.com", "user": "u", "password": password})
    assert status == 400 and password not in json.dumps(err) and "https" in json.dumps(err)
    status, err, _ = c.call("POST", "/api/sign_ins", {"site": "https://a.org", "user": "u", "password": password,
                                                       "code": "not!a!secret"})
    assert status == 400 and password not in json.dumps(err) and "not!a!secret" not in json.dumps(err)
    assert c.call("DELETE", f"/api/sign_ins/{body['id']}")[1] == {"ok": True}
    assert c.call("DELETE", f"/api/sign_ins/{body['id']}")[0] == 404
    assert c.call("GET", "/api/sign_ins")[1]["items"] == []


def test_saved_sign_ins_are_read_only_when_the_organization_locks_them(make, tmp_path, monkeypatch):
    from cuse import policy
    org = tmp_path / "org.toml"
    org.write_text("[locks]\nsecurity_auto = false\n", encoding="utf-8")
    monkeypatch.setattr(policy, "org_path", lambda: org)
    c = make()
    assert c.call("GET", "/api/sign_ins")[1]["locked"] is True
    status, err, _ = c.call("POST", "/api/sign_ins", {"site": "https://a.org", "user": "u", "password": "p"})
    assert status == 403 and "organization" in json.dumps(err)
    assert c.call("DELETE", "/api/sign_ins/abcd")[0] == 403


def test_project_content_is_trusted_only_as_shown_and_listed_and_removed(make, tmp_path, monkeypatch):
    from cuse import config as config_module, policy
    monkeypatch.setattr(policy, "org_path", lambda: tmp_path / "no-org.toml")
    proj = tmp_path / "proj"
    (proj / ".cuse").mkdir(parents=True)
    hooks = '[[hooks]]\non = "after_tool"\nmatch = "file_write"\nrun = "python check.py"\n'
    (proj / ".cuse" / "cuse.toml").write_text(hooks, encoding="utf-8")
    c = make()

    def cfg_for(workdir=None):
        cfg = config_module.load(tmp_path / "cuse.toml", workdir=workdir)
        cfg.root = tmp_path
        return cfg
    c.app.runs.config = cfg_for
    from cuse.app.runs import untrusted_for_prompt
    shown = untrusted_for_prompt(cfg_for(proj.resolve()), proj.resolve())
    assert [(u["kind"], u["status"]) for u in shown] == [("project-hooks", "new")]
    assert "python check.py" in shown[0]["commands"][0]
    body = {"folder": str(proj), "kind": "project-hooks", "digest": shown[0]["digest"]}
    assert c.call("POST", "/api/trust", {**body, "digest": "0" * 64})[0] == 409
    (proj / ".cuse" / "cuse.toml").write_text(hooks.replace("check.py", "other.py"), encoding="utf-8")
    assert c.call("POST", "/api/trust", body)[0] == 409          # changed after it was shown
    (proj / ".cuse" / "cuse.toml").write_text(hooks, encoding="utf-8")
    status, got, _ = c.call("POST", "/api/trust", body)
    assert status == 200 and got["kind"] == "project-hooks"
    items = c.call("GET", "/api/trust")[1]["items"]
    assert [i["kind"] for i in items] == ["project-hooks"]
    assert c.call("POST", "/api/trust/remove", {"folder": items[0]["folder"], "kind": "project-hooks"})[1] == {"removed": 1}
    assert c.call("GET", "/api/trust")[1]["items"] == []


def test_locks_reach_the_state_and_trust_is_refused_when_locked(make, tmp_path, monkeypatch):
    from cuse import policy
    org = tmp_path / "org.toml"
    org.write_text('[locks]\nmode_max = "ask"\nproject_trust = false\n', encoding="utf-8")
    monkeypatch.setattr(policy, "org_path", lambda: org)
    c = make()
    assert c.call("GET", "/api/state")[1]["locks"] == {"mode_max": "ask", "project_trust": False}
    assert c.call("GET", "/api/trust")[1]["locked"] is True


def test_approval_requests_carry_the_rule_and_whether_always_is_offered():
    from types import SimpleNamespace as NS
    from cuse.app.approver import always_allowed, rule_line
    org = NS(kind="shell", source="organization", rule="shell: Remove-Item *", where="C:/org.toml:3", reason="", verdict="ask")
    mine = NS(kind="shell", source="user", rule="shell: git push*", where="policy.toml:2", reason="")
    assert always_allowed(org) is False and always_allowed(mine) is True
    assert always_allowed(NS(kind="from_content", source="", rule="", where="", reason="")) is False
    assert "organization" in rule_line(org) and "Remove-Item" in rule_line(org)
    assert rule_line(NS(kind="shell", source="", rule="", where="", reason="")) == ""


def test_profiles_are_listed_for_the_new_task_form(make):
    c = make()
    status, body, _ = c.call("GET", "/api/profiles")
    assert status == 200 and isinstance(body, list)
    assert all(set(p) == {"name", "level", "description", "browser", "editable", "file"} for p in body)
    assert body[0]["name"] == "default"                     # always listed, first (profiles-app.md)


def test_workspaces_add_and_an_existing_folder_is_selected(make, tmp_path):
    c = make()
    site = tmp_path / "site"
    site.mkdir()
    status, w, _ = c.call("POST", "/api/workspaces", {"name": "Website", "folder": str(site)})
    assert status == 200 and w["new"] is True and w["name"] == "Website"
    status, again, _ = c.call("POST", "/api/workspaces", {"name": "Other", "folder": str(site) + "\\"})
    assert status == 200 and again["new"] is False and again["name"] == "Website"
    assert [x["name"] for x in c.call("GET", "/api/workspaces")[1]] == ["Website"]
    assert c.call("POST", "/api/workspaces", {"name": "x", "folder": str(tmp_path / "missing")})[0] == 400
    assert c.call("POST", "/api/workspaces/remove", {"folder": str(site)})[1] == {"removed": True}


def test_branch_retry_and_edit_at_a_prompt(make):
    c = make([reply(PLAN), reply(done("1"))], [reply(PLAN), reply(done("2"))],
             [reply(PLAN), reply(done("3"))], [reply(PLAN), reply(done("4"))], [reply(PLAN), reply(done("5"))])
    status = lambda sid: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"]  # noqa: E731
    sid = c.call("POST", "/api/sessions", {"goal": "first thing"})[1]["id"]
    wait_for(lambda: status(sid) == "done")
    assert c.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "second thing"})[0] == 200
    wait_for(lambda: status(sid) == "done" and sum(e["type"] == "end" for e in c.call("GET", f"/api/sessions/{sid}/events")[1]["events"]) == 2)
    events = c.call("GET", f"/api/sessions/{sid}/events")[1]["events"]
    start = next(e["seq"] for e in events if e["type"] == "start")
    second = next(e["seq"] for e in events if e["type"] == "user" and e.get("follow_up"))

    # Retry: a fork up to before the prompt, the same prompt sent again; the original is kept.
    st, body, _ = c.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": second, "action": "retry"})
    assert st == 201 and body["id"] != sid and body["text"] == "second thing"
    wait_for(lambda: status(body["id"]) == "done")
    fork = c.call("GET", f"/api/sessions/{body['id']}/events")[1]["events"]
    asks = [e["request"] for e in fork if e["type"] == "user" and e.get("follow_up")]
    assert asks == ["second thing"] and sum(e["type"] == "end" for e in fork) == 2

    # Edit: the new text instead.
    st, body, _ = c.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": second, "action": "edit", "text": "other thing"})
    wait_for(lambda: status(body["id"]) == "done")
    fork = c.call("GET", f"/api/sessions/{body['id']}/events")[1]["events"]
    assert [e["request"] for e in fork if e["type"] == "user" and e.get("follow_up")] == ["other thing"]

    # Branch: the fork only; nothing runs.
    st, body, _ = c.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": second, "action": "branch"})
    fork = c.call("GET", f"/api/sessions/{body['id']}/events")[1]["events"]
    assert st == 201 and sum(e["type"] == "end" for e in fork) == 1 and body["text"] == "second thing"

    # At the goal: retry starts a new run; branch hands the text back.
    st, body, _ = c.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": start, "action": "retry"})
    wait_for(lambda: status(body["id"]) == "done")
    assert c.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": start, "action": "branch"})[1] == {"id": None, "text": "first thing"}
    assert c.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": start + 1, "action": "retry"})[0] == 404
    assert c.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": start, "action": "nope"})[0] == 400


def test_complete_path_lists_names_inside_the_working_folder(make, tmp_path):
    """The composer's @ menu (docs/designs/command-highlight.md): names only, never outside."""
    work = tmp_path / "w"
    (work / "docs").mkdir(parents=True)
    (work / "docs" / "report.pdf").write_text("x", encoding="utf-8")
    (work / ".hidden").write_text("x", encoding="utf-8")
    (work / "b.txt").write_text("x", encoding="utf-8")
    c = make()
    from urllib.parse import quote
    ask = lambda q: c.call("GET", f"/api/complete/path?q={quote(q)}&workdir={quote(str(work))}")[1]
    assert ask("") == {"folder": "", "entries": [{"name": "docs", "dir": True}, {"name": "b.txt", "dir": False}]}
    assert ask("docs/re")["entries"] == [{"name": "report.pdf", "dir": False}]
    assert ask("docs\\re")["folder"] == "docs"
    for q in ("../", "../w/docs/", "/etc/", "C:/Windows/"):
        assert ask(q)["entries"] == []


def test_a_key_saved_to_the_key_service_drops_the_old_local_one(make, tmp_path, monkeypatch):
    """A key in keys.dat from before the key service was used before the service's (llm takes a
    local key first), so a new key saved to the service never took effect: the old local one goes."""
    from cuse import keybroker, keylock, keys_install
    c = make()
    store.set_key("fake", "sk-old-key-00001234", tmp_path)
    monkeypatch.setattr(keybroker, "installed", lambda: True)
    monkeypatch.setattr(keylock, "builtin_origins", lambda: {"fake": "https://x.test"}, raising=False)
    sent = []
    monkeypatch.setattr(keys_install, "change", lambda frame: (sent.append(frame), {"ok": True})[1])
    status, body, _ = c.call("PUT", "/api/keys/fake", {"key": "sk-new-key-0000abcd"})
    assert status == 200 and sent and sent[0]["provider"] == "fake"
    assert store.get_key("fake", tmp_path) in (None, "")
    store.set_key("fake", "sk-old-key-00001234", tmp_path)                 # a refused change keeps it
    monkeypatch.setattr(keys_install, "change", lambda frame: {"error": "the Windows prompt was cancelled"})
    assert c.call("PUT", "/api/keys/fake", {"key": "sk-new-key-0000abcd"})[0] == 400
    assert store.get_key("fake", tmp_path) == "sk-old-key-00001234"
