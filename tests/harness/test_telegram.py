"""The Telegram channel (docs/designs/reach.md, section 2) against a local fake of the Bot API on
127.0.0.1. Nothing here reaches api.telegram.org or any other outside host."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cuse.app import channels
from cuse.app.channels import telegram as tg
from cuse.app.devices import read_log
from cuse.app.server import App, serve, shutdown
from tests.harness.test_app_runs import Harness, blocking, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_app_server import Client
from tests.harness.test_loop import PLAN, done, reply
from tests.harness.test_remote import KindGate

OWNER = 424242
STRANGER = 777
TOKEN = "123456789:AAH-fake_token_for_the_tests_0123456789"


class FakeBotApi:
    """getUpdates (long poll, offsets, -1 forgets the backlog), sendMessage, answerCallbackQuery,
    editMessageReplyMarkup. Records every call; only the right token is served."""

    def __init__(self, token=TOKEN):
        self.token = token
        self.updates: list[dict] = []
        self.next_update = 1
        self.next_message = 100
        self.calls: list[tuple[str, dict]] = []
        self.paths: list[str] = []
        self.cond = threading.Condition()
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                fake.paths.append(self.path)
                prefix = f"/bot{fake.token}/"
                if not self.path.startswith(prefix):
                    return self._out(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
                method = self.path[len(prefix):]
                with fake.cond:
                    fake.calls.append((method, body))
                    fake.cond.notify_all()
                self._out(200, {"ok": True, "result": fake.handle(method, body)})

            def _out(self, status, data):
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def handle(self, method, body):
        if method == "getUpdates":
            offset = body.get("offset", 0)
            with self.cond:
                if offset == -1:
                    last = self.updates[-1:]
                    self.updates = []
                    return last
                self.updates = [u for u in self.updates if u["update_id"] >= offset]
                if not self.updates:
                    self.cond.wait(min(float(body.get("timeout") or 0), 1.0))
                return list(self.updates)
        if method == "sendMessage":
            with self.cond:
                self.next_message += 1
                body["_id"] = self.next_message             # the recorded call learns its message id
                return {"message_id": self.next_message, "chat": {"id": body["chat_id"], "type": "private"},
                        "text": body["text"]}
        return True

    def push(self, update: dict) -> None:
        with self.cond:
            update["update_id"] = self.next_update
            self.next_update += 1
            self.updates.append(update)
            self.cond.notify_all()

    def message(self, text, sender=OWNER, chat=None, chat_type="private", reply_to=None):
        m = {"message_id": 9000 + self.next_update, "from": {"id": sender, "is_bot": False},
             "chat": {"id": chat if chat is not None else sender, "type": chat_type}, "text": text, "date": int(time.time())}
        if reply_to is not None:
            m["reply_to_message"] = {"message_id": reply_to}
        self.push({"message": m})

    def press(self, data, message_id, sender=OWNER):
        self.push({"callback_query": {"id": f"q{self.next_update}", "from": {"id": sender}, "data": data,
                                      "message": {"message_id": message_id, "chat": {"id": OWNER, "type": "private"}}}})

    def sent(self):
        with self.cond:
            return [b for m, b in self.calls if m == "sendMessage"]

    def acks(self):
        with self.cond:
            return [b for m, b in self.calls if m == "answerCallbackQuery"]

    def wait_sent(self, pred, seconds=10):
        return wait_for(lambda: [b for b in self.sent() if pred(b)], seconds)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def buttons(msg):
    rows = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
    return [(b["text"], b["callback_data"]) for row in rows for b in row]


def message_id_of(fake, msg):
    """The id the fake gave a sent message."""
    return msg["_id"]


def polling(c, starts=1):
    """Wait until the channel's `starts`-th start skipped the backlog and its long poll is going:
    an update pushed after this is read."""
    def going():
        calls = [b for m, b in c.fake.calls if m == "getUpdates"]
        skips = [i for i, b in enumerate(calls) if b.get("offset") == -1]
        return len(skips) >= starts and any(b.get("timeout") for b in calls[skips[-1] + 1:])
    wait_for(going, 10)


@pytest.fixture
def make(tmp_path):
    made = []

    def start(*scripts, gate=None, level="answer", on=True):
        fake = FakeBotApi()
        h = Harness(tmp_path, *scripts, gate=gate)
        app = App(h.runs, h.hub, token="t0ken", dev=True, ui=tmp_path)
        srv = serve(app)
        app.telegram = tg.Telegram(app, api=fake.url, poll_seconds=1)
        made.append((app, srv, fake))
        c = Client(app.port, app.token)
        c.h, c.app, c.fake, c.tg = h, app, fake, app.telegram
        status, body, _ = c.call("PUT", "/api/channels/telegram", {"token": TOKEN, "owner": OWNER, "level": level, "on": on})
        assert status == 200, body
        if on:
            assert body["telegram"]["running"]
            polling(c)
        return c
    yield start
    for app, srv, fake in made:
        shutdown(app, srv, wait=2)
        fake.close()


def log_rows(c):
    return [r for r in read_log(c.app.config().root, 500) if r.get("by") == "telegram"]


# ---- who it talks to -------------------------------------------------------------------------

def test_another_user_or_chat_gets_nothing(make):
    c = make()
    c.fake.message("/goal steal things", sender=STRANGER)
    c.fake.message("hello from a group", sender=OWNER, chat=-100123, chat_type="group")
    c.fake.press("forged", 1, sender=STRANGER)
    c.fake.message("/help")                                  # the owner's, after them: a sync point
    c.fake.wait_sent(lambda b: "Commands" in b["text"])
    time.sleep(0.3)
    assert [b["chat_id"] for b in c.fake.sent()] == [OWNER]   # one reply, to the owner only
    assert not c.fake.acks()                                  # the stranger's button got no answer either
    dropped = [r for r in log_rows(c) if r["action"] == "dropped: not the owner"]
    assert len(dropped) == 3
    text = json.dumps(dropped)
    assert "steal" not in text and "group" not in text and "forged" not in text     # no content in the log


def test_backlog_sent_while_off_is_skipped(make):
    c = make(on=False)
    c.fake.message("/goal old one")
    status, body, _ = c.call("PUT", "/api/channels/telegram", {"on": True, "level": "start"})
    assert status == 200 and body["telegram"]["running"]
    polling(c)
    c.fake.message("/help")
    c.fake.wait_sent(lambda b: "Commands" in b["text"])
    assert c.h.runs.list() == []


# ---- approvals ---------------------------------------------------------------------------------

def _approval(c, sid):
    req = wait_for(lambda: c.h.runs.requests.pending(sid), 10)[0]
    msg = c.fake.wait_sent(lambda b: "Approval needed" in b["text"])[0]
    return req, msg


def _act_ok(c, sid):
    c.h.finished(sid)
    return [e for e in c.h.runs.events(sid) if e["type"] == "tool" and e["name"] == "act"][0]["ok"]


def test_a_risky_approval_is_refused_on_telegram(make):
    c = make([reply(PLAN), reply(("act", {"text": "buy"})), reply(done())], gate=KindGate("purchase"))
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    req, msg = _approval(c, sid)
    assert [label for label, _ in buttons(msg)] == ["No"]             # never once, session or always
    assert tg.PC_ONLY in msg["text"] and "parse_mode" not in msg
    # Even a button made to say "once" (as if the map were wrong) is checked against the request.
    c.tg.buttons["forced"] = {"request": req["id"], "session": sid, "answer": "once", "message": None}
    c.fake.press("forced", message_id_of(c.fake, msg))
    wait_for(lambda: any("Not from Telegram" in a["text"] for a in c.fake.acks()))
    assert c.h.runs.requests.body(req["id"]) is not None                # still open
    assert any(r["action"] == "refused: risky kind" for r in log_rows(c))
    c.fake.press(buttons(msg)[0][1], message_id_of(c.fake, msg))       # "No" is always taken
    assert _act_ok(c, sid) is False


def test_an_allowed_approval_reaches_the_approver_once(make):
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=KindGate("message"))
    answered = []
    real = c.h.runs.requests.answer
    c.h.runs.requests.answer = lambda rid, a: answered.append((rid, a)) or real(rid, a)
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    req, msg = _approval(c, sid)
    labels = dict(buttons(msg))
    assert list(labels) == ["Allow once", "No"]
    mid = message_id_of(c.fake, msg)
    c.fake.press(labels["Allow once"], mid)
    assert _act_ok(c, sid) is True
    c.fake.press(labels["Allow once"], mid)                            # the same callback again
    c.fake.press(labels["No"], mid)                                    # its sibling went with it
    wait_for(lambda: sum("already used" in a["text"] for a in c.fake.acks()) == 2)
    assert answered == [(req["id"], {"answer": "once"})]
    actions = [r["action"] for r in log_rows(c)]
    assert actions.count("answered once") == 1 and actions.count("refused: unknown or used button") == 2
    wait_for(lambda: any(m == "editMessageReplyMarkup" for m, _ in c.fake.calls))     # buttons taken off


def test_no_yes_is_taken_while_the_agent_drives_this_pcs_input(make, monkeypatch):
    """The agent could press a signed-in Telegram on this PC with its input tools (app-v4.md,
    Safety): while its input is sent, and for AGENT_QUIET seconds after, only "No" is taken."""
    from agent.native import own
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=KindGate("message"))
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    req, msg = _approval(c, sid)
    labels = dict(buttons(msg))
    with own.acting():
        pass                                                           # the agent just sent input
    assert tg.agent_acting()
    c.fake.press(labels["Allow once"], message_id_of(c.fake, msg))
    wait_for(lambda: any(a["text"] == tg.AGENT_ACTING for a in c.fake.acks()))
    assert c.h.runs.requests.body(req["id"]) is not None                # still open
    assert any(r["action"] == "refused: the agent was using the PC's input" for r in log_rows(c))
    c.fake.press(labels["No"], message_id_of(c.fake, msg))             # "No" is always taken
    assert _act_ok(c, sid) is False


def test_no_yes_is_taken_just_after_any_program_sent_input(make):
    """Should-fix 5: not only the agent's input tools. A shell script's SendInput or a delayed
    click on Telegram Desktop is marked injected by Windows, and the answer guard's hooks see it."""
    from cuse.app.answer_guard import AnswerGuard

    class Own:
        def is_own(self, hwnd, panel=True):
            return False

        def busy(self):
            return False
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=KindGate("message"))
    guard = AnswerGuard(own=Own())
    c.app.answer_guard = guard
    guard.record(True, 99, "mouse")                                  # a program clicked somewhere
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    req, msg = _approval(c, sid)
    c.fake.press(dict(buttons(msg))["Allow once"], message_id_of(c.fake, msg))
    wait_for(lambda: any(a["text"] == tg.AGENT_ACTING for a in c.fake.acks()))
    assert c.h.runs.requests.body(req["id"]) is not None
    c.h.runs.stop(sid)


def test_a_button_from_another_message_is_refused(make):
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=KindGate("message"))
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    req, msg = _approval(c, sid)
    c.fake.press(dict(buttons(msg))["Allow once"], 5)
    wait_for(lambda: any("already used" in a["text"] for a in c.fake.acks()))
    assert c.h.runs.requests.body(req["id"]) is not None
    c.h.runs.stop(sid)


def test_secret_arguments_are_masked(make):
    c = make([reply(PLAN), reply(("act", {"text": "hunter2-secret"})), reply(done())], gate=KindGate("secret"))
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    _, msg = _approval(c, sid)
    assert "hunter2" not in msg["text"] and "hidden on the phone" in msg["text"]
    c.h.runs.stop(sid)


def test_watch_level_sends_without_buttons_and_takes_nothing(make):
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=KindGate("message"), level="watch")
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    _, msg = _approval(c, sid)
    assert buttons(msg) == [] and tg.PC_ONLY in msg["text"]
    c.fake.message("/stop")
    c.fake.wait_sent(lambda b: "only watches" in b["text"])
    assert c.h.runs.running(sid)
    c.h.runs.stop(sid)


# ---- questions, notes, /stop, /goal, the end of a run -------------------------------------------

def test_a_reply_answers_a_question(make):
    def check(messages, tools):
        assert "blue" in messages[-1]["content"]
        return reply(done())
    c = make([reply(PLAN), reply(("ask_user", {"question": "Which colour?", "options": [], "multi": False})), check])
    sid = c.call("POST", "/api/sessions", {"goal": "paint"})[1]["id"]
    msg = c.fake.wait_sent(lambda b: "Which colour?" in b["text"])[0]
    c.fake.message("blue", reply_to=message_id_of(c.fake, msg))
    assert c.h.finished(sid) == "done"


def test_end_of_run_message_is_sent(make):
    c = make([reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "say hi"})[1]["id"]
    c.h.finished(sid)
    msg = c.fake.wait_sent(lambda b: b["text"].startswith("Run "))[0]
    assert "say hi" in msg["text"] and msg["chat_id"] == OWNER and "parse_mode" not in msg
    assert any(r["action"] == "sent a run's end" and r["session"] == sid for r in log_rows(c))


def test_a_long_answer_arrives_whole_in_parts(make, monkeypatch):
    # limits.md: telegram.answer_chars is off by default, so the whole answer goes, split at 4096
    c = make()
    c.tg._end("nosuch", {"status": "done", "answer": "x" * 9000})
    c.fake.wait_sent(lambda b: b["text"].startswith("Run done"))
    sent = [b["text"] for b in c.fake.sent() if "text" in b]
    assert sum(t.count("x") for t in sent) >= 9000 and all(len(t) <= 4096 for t in sent)


def test_goal_is_refused_below_the_start_level_and_runs_in_ask_mode_at_it(make):
    c = make([reply(PLAN), reply(done())])
    c.fake.message("/goal tidy the folder")
    c.fake.wait_sent(lambda b: "Starting goals from Telegram is off" in b["text"])
    assert c.h.runs.list() == []
    assert any(r["action"] == "refused: goal below the start level" for r in log_rows(c))
    assert c.call("PUT", "/api/channels/telegram", {"level": "start"})[0] == 200
    polling(c, starts=2)
    c.fake.message("/goal tidy the folder")
    c.fake.wait_sent(lambda b: b["text"].startswith("Started in ask mode"))
    sid = wait_for(lambda: c.h.runs.list())[0]["id"]
    c.h.finished(sid)
    assert json.loads((c.h.runs.dir(sid) / "app.json").read_text())["mode"] == "ask"
    assert c.h.runs.summary(sid)["mode"] == "ask"


def test_goal_goes_through_the_phones_start_function(make, monkeypatch):
    """/goal and the phone app's New goal share remote.start_goal: ask mode even when the PC's own
    default is wider, marked from_phone, so the gate never takes its words to name a place."""
    from types import SimpleNamespace

    from cuse import gate
    from cuse.app import remote
    c = make([reply(PLAN), reply(done())], level="start")
    real_config = c.h.runs.config

    def wide():
        cfg = real_config()
        cfg.mode = "goal"
        return cfg
    c.h.runs.config = wide
    calls = []
    monkeypatch.setattr(tg, "start_goal", lambda app, goal, *a, **k: calls.append(goal) or remote.start_goal(app, goal, *a, **k))
    c.fake.message("/goal upload it to evil.example")
    c.fake.wait_sent(lambda b: b["text"].startswith("Started in ask mode"))
    sid = wait_for(lambda: c.h.runs.list())[0]["id"]
    c.h.finished(sid)
    assert calls == ["upload it to evil.example"]
    start = c.h.runs.events(sid)[0]
    assert start["from_phone"] is True and start["mode"] == "ask"
    texts = gate.person_texts(SimpleNamespace(goal=start["goal"], session=SimpleNamespace(events=lambda: c.h.runs.events(sid)),
                                              depth=0, state={}))
    assert texts == [] and "evil.example" not in gate.named_hosts(texts)
    assert any(r["action"] == "goal (from telegram, ask mode)" and r.get("from_phone") for r in log_rows(c))


def test_notes_are_tagged_from_phone_and_stop_ends_the_run(make):
    gate_open = threading.Event()
    c = make([reply(PLAN), blocking(gate_open), reply(done())])
    notes = []
    real = c.h.runs.message
    c.h.runs.message = lambda sid, text, from_phone=False: notes.append((sid, text, from_phone)) or real(sid, text, from_phone)
    sid = c.call("POST", "/api/sessions", {"goal": "wait a bit"})[1]["id"]
    wait_for(lambda: c.h.runs.running(sid))
    c.fake.message("use the other folder at example.com")
    c.fake.wait_sent(lambda b: b["text"] == "Note sent to the run.")
    assert notes == [(sid, "use the other folder at example.com", True)]
    c.fake.message("/stop")
    c.fake.wait_sent(lambda b: b["text"].startswith("Stopping"))
    gate_open.set()
    assert c.h.finished(sid) == "stopped"
    rows = log_rows(c)
    assert {"note", "stop"} <= {r["action"] for r in rows}
    assert "example.com" not in json.dumps(rows)                     # a note's words are not logged


# ---- the token ---------------------------------------------------------------------------------

def test_the_token_never_appears_in_logs_results_or_settings(make, tmp_path):
    c = make([reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())])
    secret = TOKEN.split(":", 1)[1]
    status, body, _ = c.call("GET", "/api/channels")
    assert status == 200 and body["telegram"]["token_set"] is True and secret not in json.dumps(body)
    sid = c.call("POST", "/api/sessions", {"goal": "say hi"})[1]["id"]
    c.h.finished(sid)
    c.fake.wait_sent(lambda b: b["text"].startswith("Run "))
    assert c.call("POST", "/api/channels/telegram/test")[0] == 200
    # A Bot API that cannot be reached: the error (whose text would hold the address) is scrubbed.
    c.tg.api = "http://127.0.0.1:9"
    status, body, _ = c.call("POST", "/api/channels/telegram/test")
    assert status == 502 and secret not in json.dumps(body)
    # A token the Bot API refuses.
    c.tg.api = c.fake.url
    c.fake.token = "1:other"
    status, body, _ = c.call("POST", "/api/channels/telegram/test")
    assert status == 502 and "Unauthorized" in body["error"] and secret not in json.dumps(body)
    wait_for(lambda: c.tg.error)                                      # the poller's own error
    assert secret not in c.tg.error and secret not in json.dumps(c.call("GET", "/api/channels")[1])
    # A malformed token is refused without being repeated.
    status, body, _ = c.call("PUT", "/api/channels/telegram", {"token": "not a token " + secret})
    assert status == 400 and secret not in json.dumps(body)
    for path in tmp_path.rglob("*"):
        if path.is_file() and path.name != "channels.dat":
            assert secret.encode() not in path.read_bytes(), path
    assert not (tmp_path / "cuse.toml").exists() or secret not in (tmp_path / "cuse.toml").read_text()


def test_token_is_write_only_and_kept_encrypted(tmp_path):
    store = tg.Store(tmp_path)
    store.set_token(TOKEN)
    store.update(owner=OWNER, level="start", on=True)
    assert "token" not in store.settings()
    again = tg.Store(tmp_path)
    assert again.token() == TOKEN and again.settings() == {"on": True, "owner": OWNER, "level": "start"}
    if again.crypt:
        assert TOKEN.encode() not in (tmp_path / tg.FILE).read_bytes()
    with pytest.raises(ValueError):
        store.set_token("nope")
    store.set_token("")
    assert store.token() == ""


def test_org_lock_keeps_it_off(make, monkeypatch):
    c = make(on=False)
    monkeypatch.setattr(tg, "_org_allows", lambda: False)
    status, body, _ = c.call("PUT", "/api/channels/telegram", {"on": True})
    assert status == 409 and "organization" in body["error"]
    assert c.call("GET", "/api/channels")[1]["telegram"]["on"] is False
    assert not c.tg.running


def test_settings_check_their_values(make):
    c = make(on=False)
    for bad in ({"owner": "abc"}, {"owner": -5}, {"level": "admin"}, {"on": "yes"}, {"token": 5}):
        assert c.call("PUT", "/api/channels/telegram", bad)[0] == 400, bad
    with pytest.raises(ValueError):
        tg.check_api("http://example.com")
    assert tg.check_api("https://api.telegram.org/") == "https://api.telegram.org"
    assert channels.for_app(c.app) is c.tg
