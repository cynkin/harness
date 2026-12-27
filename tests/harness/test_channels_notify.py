"""Discord, Slack and e-mail notices (docs/designs/channels.md, step 2) against local stand-ins on
127.0.0.1: an HTTP server for the two webhooks, a minimal SMTP server for e-mail. Nothing here
reaches Discord, Slack or any outside mail server."""
import json
import socket
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cuse import cli
from cuse.app import channels, phone_router
from cuse.app.channels import mail as ml
from cuse.app.channels import notify as nt
from cuse.app.channels import slack as sl
from cuse.app.devices import read_log
from cuse.app.server import App, serve, shutdown
from cuse.gate import Decision
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_app_server import Client
from tests.harness.test_loop import PLAN, done, reply

SECRET_PATH = "/hooks/T0SECRET/B0SECRET/xyzzy-webhook-secret"
PASSWORD = "smtp-pass-w0rd-secret"


class WebhookServer:
    def __init__(self, status=200):
        self.posts, self.status = [], status
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                outer.posts.append({"path": self.path, "json": json.loads(self.rfile.read(n).decode("utf-8"))})
                self.send_response(outer.status)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}{SECRET_PATH}"

    def texts(self):
        return [p["json"].get("content") or p["json"].get("text") or "" for p in self.posts]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class SmtpServer:
    """Just enough SMTP (no TLS, no auth) for a notice to a server on this PC."""

    def __init__(self):
        self.mails = []
        outer = self

        class H(socketserver.StreamRequestHandler):
            def handle(self):
                w = lambda s: self.wfile.write((s + "\r\n").encode())   # noqa: E731
                w("220 stand-in")
                data, rcpt = None, []
                while True:
                    line = self.rfile.readline().decode("utf-8", "replace")
                    if not line:
                        return
                    if data is not None:
                        if line in (".\r\n", ".\n"):
                            outer.mails.append({"rcpt": rcpt, "data": "".join(data)})
                            data = None
                            w("250 ok")
                        else:
                            data.append(line)
                        continue
                    cmd = line[:4].upper()
                    if cmd == "EHLO":
                        w("250 stand-in")
                    elif cmd == "HELO":
                        w("250 stand-in")
                    elif cmd == "RCPT":
                        rcpt.append(line.strip())
                        w("250 ok")
                    elif cmd == "DATA":
                        data = []
                        w("354 go")
                    elif cmd == "QUIT":
                        w("221 bye")
                        return
                    else:
                        w("250 ok")

        class S(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.srv = S(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class AskAndDeny:
    """Asks for "act" (kind message); denies "echo" outright with a private reason."""

    def check(self, tool, args, ctx):
        if tool.name == "act":
            return Decision("ask", "message", "it does the thing")
        if tool.name == "echo":
            return Decision("deny", "credentials", "it reads the private-reason-file")
        return Decision("allow", "", "fine")


@pytest.fixture
def make(tmp_path):
    made = []

    def start(*scripts, gate=None, goal=False, on=True):
        hook, smtp = WebhookServer(), SmtpServer()
        h = Harness(tmp_path, *scripts, gate=gate)
        app = App(h.runs, h.hub, token="t0ken", dev=True, ui=tmp_path)
        srv = serve(app)
        made.append((app, srv, hook, smtp))
        c = Client(app.port, app.token)
        c.h, c.app, c.hook, c.smtp = h, app, hook, smtp
        for name in ("discord", "slack"):
            channels.get(app, name).store.set_token(hook.url)
        status, body, _ = c.call("PUT", "/api/channels/email", {
            "host": "127.0.0.1", "port": smtp.port, "security": "none", "sender": "cuse@localhost",
            "to": "me@localhost", "goal": goal, "on": on})
        assert status == 200, body
        for name in ("discord", "slack"):
            status, body, _ = c.call("PUT", f"/api/channels/{name}", {"goal": goal, "on": on})
            assert status == 200, body
        return c
    yield start
    for app, srv, hook, smtp in made:
        shutdown(app, srv, wait=2)
        hook.close()
        smtp.close()


def everything(c):
    return json.dumps(c.hook.posts) + json.dumps(c.smtp.mails)


def test_a_request_a_refusal_and_the_end_arrive_on_all_three_without_content(make):
    c = make([reply(PLAN), reply(("act", {"text": "secret argument"})), reply(("echo", {"text": "private echo"})),
              reply(done("the private answer"))], gate=AskAndDeny())
    sid = c.call("POST", "/api/sessions", {"goal": "write to my landlord"})[1]["id"]
    req = wait_for(lambda: c.h.runs.requests.pending(sid), 10)[0]
    c.h.runs.requests.answer(req["id"], {"answer": "once"})
    c.h.finished(sid)
    wait_for(lambda: len(c.hook.posts) >= 6 and len(c.smtp.mails) >= 3, 10)
    discord = [p["json"] for p in c.hook.posts if "content" in p["json"]]
    slack = [p["json"] for p in c.hook.posts if "text" in p["json"]]
    assert len(discord) == 3 and len(slack) == 3 and len(c.smtp.mails) == 3
    assert all(d["allowed_mentions"] == {"parse": []} for d in discord)
    for texts in ([d["content"] for d in discord], [s["text"] for s in slack], [m["data"] for m in c.smtp.mails]):
        joined = "\n".join(texts)
        assert "approval (message)" in joined
        assert "echo was refused (credentials)" in joined
        assert "run done" in joined
    sent = everything(c)
    for private in ("secret argument", "private echo", "landlord", "private answer", "private-reason-file"):
        assert private not in sent
    assert all(p["path"] == SECRET_PATH for p in c.hook.posts)
    log = json.dumps(read_log(c.app.config().root, 500))
    assert "T0SECRET" not in log and "sent a refusal" in log
    status, body, _ = c.call("GET", "/api/channels")
    assert set(body) >= {"telegram", "push", "discord", "slack", "email"}
    assert body["discord"]["secret_set"] is True and "T0SECRET" not in json.dumps(body)


def test_the_goal_only_when_ticked_and_cut(make):
    long_goal = "say hi " + "x" * 300
    c = make([reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())], goal=True)
    sid = c.call("POST", "/api/sessions", {"goal": long_goal})[1]["id"]
    c.h.finished(sid)
    wait_for(lambda: len(c.hook.posts) >= 2 and c.smtp.mails, 10)
    for text in c.hook.texts():
        assert "say hi" in text and len(text) < 260


def test_a_burst_of_refusals_sends_one_notice_a_minute(tmp_path):
    sent = []

    class App_:
        def config(self):
            return type("C", (), {"root": tmp_path})()

    class Fake(nt.Notice):
        name = "fake"
        Store = type("FakeStore", (nt.NoticeStore,), {"SECTION": "fake"})

        def ready(self):
            return ""

        def deliver(self, title, text, urgent=False):
            sent.append(text)

    ch = Fake(App_())
    for _ in range(5):
        ch._refusal("s1", {"tool": "shell_run", "kind": "delete"})
    assert len(sent) == 1
    ch.refusals["s1"][0] = time.monotonic() - nt.REFUSAL_GAP - 1
    ch._refusal("s1", {"tool": "shell_run", "kind": "delete"})
    assert len(sent) == 2 and "4 more since the last notice" in sent[1]
    ch._refusal("s1", {"tool": "shell_run<script>@everyone", "kind": "a b"})
    assert len(sent) == 2                       # still inside the minute
    assert nt._word("shell_run<script>@everyone") == "shell_runscripteveryone"


def test_bad_settings_are_refused_and_secrets_never_go_in_through_the_api(make, monkeypatch):
    c = make(on=False)
    for name in ("discord", "slack", "email"):
        for bad in ({"on": "yes"}, {"goal": 1}, {"secret": "x"}, {"url": "https://x"}, {"password": "p"}):
            status, body, _ = c.call("PUT", f"/api/channels/{name}", bad)
            assert status == 400, (name, bad)
    for bad in ({"to": "a@b.com\r\nBcc: evil@x.com"}, {"to": "a@b.com, c"}, {"sender": "x y@z.com"},
                {"to": [f"a{i}@b.com" for i in range(6)]}, {"port": 0}, {"security": "tls9"},
                {"host": "smtp.example.com", "security": "none"}, {"host": "bad host"}):
        status, body, _ = c.call("PUT", "/api/channels/email", bad)
        assert status == 400, bad
    for bad in ("http://hooks.example.com/x", "https://u:p@hooks.example.com/x", "https://x/a b", "ftp://x/y"):
        with pytest.raises(ValueError):
            nt.check_webhook(bad)
    assert nt.check_webhook("https://hooks.example.com/a") and nt.check_webhook("http://127.0.0.1:9/a")
    monkeypatch.setattr(nt, "_org_allows", lambda: False)
    status, body, _ = c.call("PUT", "/api/channels/slack", {"on": True})
    assert status == 409 and "organization" in body["error"]


def test_errors_name_the_kind_never_the_address(make):
    c = make(on=False)
    c.hook.status = 403
    status, body, _ = c.call("POST", "/api/channels/discord/test")
    assert status == 502 and "403" in body["error"] and "T0SECRET" not in json.dumps(body)
    channels.get(c.app, "slack").store.set_token("http://127.0.0.1:9/hooks/T0SECRET")
    status, body, _ = c.call("POST", "/api/channels/slack/test")
    assert status == 502 and "T0SECRET" not in json.dumps(body)


def test_slack_text_is_escaped():
    assert sl.escape("<!channel> & <http://x|y>") == "&lt;!channel&gt; &amp; &lt;http://x|y&gt;"


def test_mail_over_starttls_signs_in_with_the_kept_password(tmp_path):
    calls = []

    class Conn:
        def __init__(self, host, port, timeout=None, context=None):
            calls.append(("open", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            calls.append(("starttls",))

        def login(self, user, password):
            calls.append(("login", user, password))

        def send_message(self, msg):
            calls.append(("send", msg["Subject"], msg["To"]))

    smtp = type("smtp", (), {"SMTP": Conn, "SMTP_SSL": Conn})

    class App_:
        def config(self):
            return type("C", (), {"root": tmp_path})()

    m = ml.Mail(App_(), smtp=smtp)
    m.store.update(**m.check({"host": "smtp.example.com", "port": 587, "security": "starttls", "user": "me",
                              "sender": "me@example.com", "to": ["me@example.com", "you@example.com"]}))
    assert "password" in m.ready()
    m.store.set_token(PASSWORD)
    m.test()
    assert calls == [("open", "smtp.example.com", 587), ("starttls",), ("login", "me", PASSWORD),
                     ("send", "cuse", "me@example.com, you@example.com")]
    assert m.status()["secret_set"] is True and PASSWORD not in json.dumps(m.status())


def test_a_secret_set_elsewhere_is_read_before_the_next_send(tmp_path):
    class App_:
        def config(self):
            return type("C", (), {"root": tmp_path})()

    d = channels.KINDS["discord"]
    from cuse.app.channels.discord import Discord, DiscordStore
    assert d == ("discord", "Discord")
    app_side = Discord(App_())
    assert app_side.ready()
    if app_side.store.crypt:                    # DPAPI: the terminal's store and the app's share the file
        DiscordStore(tmp_path).set_token("https://hooks.example.com/x")
        assert app_side.ready() == "" and app_side.status()["secret_set"] is True


def test_the_cli_asks_for_the_secret_only_in_a_terminal(tmp_path, monkeypatch, capsys):
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO(""))     # not a terminal, as a run's shell
    assert cli.channel_command(["secret", "discord"]) == 2
    assert "terminal" in capsys.readouterr().out


def test_every_new_route_has_a_phone_class():
    for name in ("discord", "slack", "email"):
        assert phone_router.CLASSES[("PUT", f"/api/channels/{name}")] == "password"
        assert phone_router.CLASSES[("POST", f"/api/channels/{name}/test")] == "password"
