"""Settings › Automations (docs/designs/automations.md, "In the app"): the routes, what they never
show, and what an edit does to a watcher that is already going. No window, no mailbox, no network."""
import ctypes
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cuse import automations as auto
from cuse.app import answer_guard, event_runs, phone_router
from tests.harness.test_app_server import make  # noqa: F401
from tests.harness.test_automations import home, step, touch, watcher  # noqa: F401

ROUTES = (("GET", "/api/automations"), ("POST", "/api/automations"), ("PUT", "/api/automations/{aid}"),
          ("DELETE", "/api/automations/{aid}"), ("POST", "/api/automations/{aid}/enabled"),
          ("PUT", "/api/automations/{aid}/password"))


windows = pytest.mark.skipif(os.name != "nt", reason="mail passwords are kept with Windows' encryption")
HERE = {"imap_host": "imap.example.com", "imap_port": 993, "imap_user": "me"}


@pytest.fixture
def app(make, tmp_path):  # noqa: F811
    c = make()
    c.kept = lambda: {k: v["password"] for k, v in auto._secrets_read(c.app.config().root).items()}
    c.box = tmp_path / "box"
    c.box.mkdir()
    return c


def rows(c):
    status, body, _ = c.call("GET", "/api/automations")
    assert status == 200
    return body["automations"]


def test_a_files_automation_from_adding_to_removing(app):
    assert rows(app) == []
    status, body, _ = app.call("POST", "/api/automations", {"trigger": "files", "goal": "sort the scans", "watch": str(app.box),
                                                            "pattern": "*.pdf", "mode": "edits"})
    assert status == 201 and set(body) == {"id"}
    [row] = rows(app)
    assert row["id"] == body["id"] and row["trigger"] == "files" and row["enabled"] is True and row["mode"] == "edits"
    assert row["when"] == f"when *.pdf changes in {app.box}"
    aid = row["id"]
    status, row, _ = app.call("PUT", f"/api/automations/{aid}", {"goal": "sort them", "pattern": ""})
    assert status == 200 and row["goal"] == "sort them" and row["pattern"] == "*" and row["watch"] == str(app.box)
    assert app.call("POST", f"/api/automations/{aid}/enabled", {"on": False})[0] == 200
    assert rows(app)[0]["enabled"] is False
    app.call("PUT", f"/api/automations/{aid}", {"goal": "sort"})
    assert rows(app)[0]["enabled"] is False                         # an edit does not turn it on
    assert app.call("DELETE", f"/api/automations/{aid}")[0] == 200
    assert rows(app) == []


def test_what_is_wrong_is_said_and_nothing_is_written(app):
    for body, word in (({"trigger": "files", "goal": "", "watch": str(app.box)}, "goal"),
                       ({"trigger": "files", "goal": "x", "watch": str(app.box / "no")}, "folder"),
                       ({"trigger": "files", "goal": "x", "watch": str(app.box), "mode": "goal"}, "mode"),
                       ({"trigger": "webhook", "goal": "x", "port": 80}, "port"),
                       ({"trigger": "mail", "goal": "x", "imap_host": "imap.example.com"}, "user"),
                       ({"trigger": "sms", "goal": "x"}, "trigger")):
        status, err, _ = app.call("POST", "/api/automations", body)
        assert status == 400 and word in err["error"], (body, err)
    assert rows(app) == []
    for method, tail, body in (("PUT", "", {"goal": "x"}), ("DELETE", "", None), ("POST", "/enabled", {"on": True}),
                               ("PUT", "/password", {"password": "x"})):
        assert app.call(method, f"/api/automations/ffffff{tail}", body)[0] == 404


def test_a_webhook_token_is_shown_once_and_its_hash_never(app):
    status, body, _ = app.call("POST", "/api/automations", {"trigger": "webhook", "goal": "file the order", "port": 18765})
    token = body["token"]
    assert status == 201 and len(token) > 30
    [row] = rows(app)
    text = json.dumps(row)
    digest = auto.token_hash(token)
    assert token not in text and digest not in text and "token_sha256" not in text
    assert row["workdir"].endswith("work")                          # the app's folder, as for a schedule
    assert row["when"] == "when a webhook calls port 18765" and row["url"] == f"http://127.0.0.1:18765/automation/{row['id']}"
    status, row, _ = app.call("PUT", f"/api/automations/{row['id']}", {"port": 18766, "token_sha256": "0" * 64, "trigger": "files"})
    assert status == 200 and row["port"] == 18766 and row["trigger"] == "webhook" and digest not in json.dumps(row)
    root = app.app.config().root
    assert auto.load(root)[0]["token_sha256"] == digest             # the caller's token goes on working


@windows
def test_a_mail_password_is_kept_and_only_said_to_be_there(app):
    _, body, _ = app.call("POST", "/api/automations", {"trigger": "mail", "goal": "file the invoice", "imap_host": "imap.example.com",
                                                       "imap_user": "me", "from": "*@example.com", "subject": "invoice"})
    aid = body["id"]
    [row] = rows(app)
    assert row["password_saved"] is False and row["imap_port"] == 993 and row["folder"] == "INBOX"
    assert row["when"] == "when a mail from *@example.com about “invoice” arrives for me"
    status, got, _ = app.call("PUT", f"/api/automations/{aid}/password", {"password": "hunter2-secret", **HERE})
    assert status == 200 and app.kept() == {aid: "hunter2-secret"} and "hunter2" not in json.dumps(got)
    [row] = rows(app)
    assert row["password_saved"] is True and "hunter2" not in json.dumps(row)
    assert app.call("PUT", f"/api/automations/{aid}/password", {"password": "", **HERE})[0] == 400


@windows
def test_a_saved_password_never_follows_a_mailbox_to_another_server(app):
    _, body, _ = app.call("POST", "/api/automations", {"trigger": "mail", "goal": "x", "imap_host": "imap.example.com", "imap_user": "me"})
    aid, root = body["id"], app.app.config().root
    app.call("PUT", f"/api/automations/{aid}/password", {"password": "p", **HERE})
    place = root / "runs" / f"automation-mail-{aid}.json"
    place.parent.mkdir(exist_ok=True)
    place.write_text("{}", encoding="utf-8")
    app.call("PUT", f"/api/automations/{aid}", {"subject": "invoice"})
    assert app.kept() and place.exists()
    app.call("PUT", f"/api/automations/{aid}", {"folder": "Bills"})
    assert app.kept() and not place.exists()                          # another folder: what is there already never runs
    app.call("PUT", f"/api/automations/{aid}", {"imap_host": "imap.elsewhere.test"})
    assert app.kept() == {} and rows(app)[0]["password_saved"] is False


def test_a_mail_password_needs_the_windows_prompt():
    assert answer_guard.needs_hello("PUT", "/api/automations/abc123/password")
    assert not answer_guard.needs_hello("PUT", "/api/automations/abc123")


def test_an_automation_whose_folder_went_is_listed_with_its_problem(app):
    app.call("POST", "/api/automations", {"trigger": "files", "goal": "x", "watch": str(app.box)})
    assert rows(app)[0]["problem"] == ""
    app.box.rmdir()
    assert "not there" in rows(app)[0]["problem"]


def test_a_damaged_file_is_said_and_left_alone(app):
    p = auto.path(app.app.config().root)
    p.write_text("[[automation]\n", encoding="utf-8")
    for method, body in (("GET", None), ("POST", {"trigger": "files", "goal": "x", "watch": str(app.box)})):
        status, err, _ = app.call(method, "/api/automations", body)
        assert status == 400 and "automations.toml" in err["error"]
    assert p.read_text(encoding="utf-8") == "[[automation]\n"


def test_the_first_automation_starts_the_apps_watcher_once(app):
    """At launch the app starts a watcher only when an automation is on; one added later needs it too."""
    began = []
    app.app.automations_stop = None
    app.app.automations_start = lambda: began.append(1) or "stop"
    _, body, _ = app.call("POST", "/api/automations", {"trigger": "files", "goal": "x", "watch": str(app.box)})
    assert began == [1] and app.app.automations_stop == "stop"
    app.call("POST", f"/api/automations/{body['id']}/enabled", {"on": True})
    assert began == [1]
    app.app.automations_stop = None                                 # as test clean-up expects: nothing to stop


def test_history_names_each_kind_of_trigger(app):
    app.call("POST", "/api/automations", {"trigger": "webhook", "goal": "x", "port": 18765})
    sources = app.call("GET", "/api/schedule-history")[1]["sources"]
    assert [s["when"] for s in sources.values()] == ["when a webhook calls port 18765"]


def test_the_phone_does_not_get_these_routes():
    assert {r: phone_router.CLASSES.get(r) for r in ROUTES} == dict.fromkeys(ROUTES, phone_router.LAPTOP_ONLY)   # said, not by default


# ---- the watcher, when an automation it watches is edited

def test_an_edit_to_another_folder_is_not_a_change_in_it(home):  # noqa: F811
    root, inbox = home
    other = inbox.parent / "other"
    other.mkdir()
    (other / "old.txt").write_text("there before", encoding="utf-8")
    aid = auto.add(root, "sort", inbox)
    w, clock, goals = watcher(root)
    step(w, clock)
    auto.update(root, aid, {"watch": str(other), "workdir": ""})
    for _ in range(4):
        step(w, clock, 10)
    assert goals == []
    touch(other / "new.txt")
    for _ in range(2):
        step(w, clock, 10)
    assert len(goals) == 1 and "new.txt" in goals[0] and "old.txt" not in goals[0]


def test_an_edit_in_the_same_pass_as_a_run_asks_nothing(home):  # noqa: F811
    root, inbox = home
    other = inbox.parent / "other"
    other.mkdir()
    (other / "old.txt").write_text("there before", encoding="utf-8")
    aid = auto.add(root, "sort", inbox)
    hook, _ = auto.add_webhook(root, "file it", 18765, workdir=str(inbox))
    w, clock, _ = watcher(root)
    w.listen, asked = (lambda port: None), []
    w.ask_later = lambda session, question, then: asked.append(question)
    step(w, clock)
    auto.update(root, aid, {"watch": str(other)})
    w.offer(hook, "a call", "x")
    step(w, clock)
    assert w.fired and asked == []
    (other / "by-the-run.txt").write_text("x", encoding="utf-8")
    w.offer(hook, "a call", "x")
    clock.t += 100
    w.run_queued(clock.t, {a["id"]: a for a in w.items})
    assert len(asked) == 1                                          # what a run did change is still asked about


def test_turning_on_starts_from_the_files_as_they_are_then(home):  # noqa: F811
    """Open issue 90: files changed while it was off set off a run."""
    root, inbox = home
    aid = auto.add(root, "sort", inbox)
    w, clock, goals = watcher(root)
    step(w, clock)
    auto.set_enabled(root, aid, False)
    step(w, clock)
    touch(inbox / "while-off.txt")
    step(w, clock)
    auto.set_enabled(root, aid, True)
    for _ in range(4):
        step(w, clock, 10)
    assert goals == []
    touch(inbox / "after.txt")
    for _ in range(2):
        step(w, clock, 10)
    assert len(goals) == 1 and "after.txt" in goals[0] and "while-off" not in goals[0]


# ---- a mail password goes only to the server it was given for: the real store, a mailbox stand-in

class Mailbox:
    """Every sign-in is written down; `during` runs once, inside one."""
    logins: list = []
    during = None
    uids = b"1 2 3"

    def __init__(self, host, port, timeout=None):
        self.where = (host, port)

    def login(self, user, password):
        Mailbox.logins.append((*self.where, user, password))
        during, Mailbox.during = Mailbox.during, None
        if during:
            during()

    def select(self, folder, readonly=False):
        return "OK", [b""]

    def response(self, code):
        return code, [b"1"]

    def uid(self, cmd, *a):
        if cmd == "SEARCH":
            return "OK", [self.uids]
        return "OK", [(b"x", b"From: a@b.example\r\nSubject: s\r\n\r\nhi")]

    def logout(self):
        pass


@pytest.fixture
def mailbox(home):  # noqa: F811
    root, _ = home
    Mailbox.logins, Mailbox.during, Mailbox.uids = [], None, b"1 2 3"
    w, clock, _ = watcher(root)
    w.imap, w.mail_poll = Mailbox, 0
    return root, lambda host="old.test": auto.add_mail(root, "g", host, "me", workdir=str(root)), w, lambda s=1: step(w, clock, s)


class Held:
    """automations.dat held by another program, as a scanner holds it."""

    def __init__(self, root):
        self.k = ctypes.WinDLL("kernel32")
        self.k.CreateFileW.restype, self.k.CloseHandle.argtypes = ctypes.c_void_p, (ctypes.c_void_p,)
        self.path = str(root / auto.SECRETS)

    def __enter__(self):
        self.h = self.k.CreateFileW(self.path, 0x80000000, 0, None, 3, 0, None)

    def __exit__(self, *a):
        self.k.CloseHandle(self.h)


@windows
def test_a_password_store_that_cannot_be_read_stops_the_edit(mailbox):
    root, add, w, look = mailbox
    aid, other = add(), add("other.test")
    auto.keep_mail_password(root, aid, "OLD")
    before = (root / auto.SECRETS).read_bytes()
    with Held(root):
        for change in (lambda: event_runs.edit(root, aid, {"imap_host": "new.test"}), lambda: auto.remove(root, aid),
                       lambda: auto.keep_mail_password(root, other, "OTHER")):
            with pytest.raises(auto.AutomationError, match="automations.dat"):
                change()
        [row, _] = event_runs.listing(root)["automations"]
        assert "automations.dat" in row["problem"] and row["password_saved"] is None    # not "none saved"
        look()                                                      # said in the log, tried again later
    assert (root / auto.SECRETS).read_bytes() == before and auto.load(root)[0]["imap_host"] == "old.test"
    assert Mailbox.logins == [] and "automations.dat" in (root / "runs" / "schedule.log").read_text(encoding="utf-8")
    look()
    assert Mailbox.logins == [("old.test", 993, "me", "OLD")]


@windows
def test_a_damaged_store_is_never_replaced_by_an_emptied_one(mailbox):
    root, add, _, _ = mailbox
    aid = add()
    (root / auto.SECRETS).write_bytes(b"not Windows' encryption")
    with pytest.raises(auto.AutomationError, match="automations.dat"):
        auto.keep_mail_password(root, aid, "NEW")
    assert (root / auto.SECRETS).read_bytes() == b"not Windows' encryption"


@windows
def test_a_new_password_never_goes_to_the_old_server_of_a_row_read_before(mailbox):
    root, add, _, look = mailbox
    slow, aid = add("slow.test"), add()
    auto.keep_mail_password(root, slow, "SLOW")
    auto.keep_mail_password(root, aid, "OLD")

    def meanwhile():                                                # while the first mailbox answers slowly
        event_runs.edit(root, aid, {"imap_host": "new.test"})
        auto.keep_mail_password(root, aid, "NEW")
    Mailbox.during = meanwhile
    look()
    assert Mailbox.logins == [("slow.test", 993, "me", "SLOW")]
    look()
    assert ("new.test", 993, "me", "NEW") in Mailbox.logins and not [x for x in Mailbox.logins if x[0] == "old.test"]


@windows
@pytest.mark.parametrize("change", [{"imap_host": "new.test"}, {"imap_port": 1993}, {"imap_user": "you"}])
def test_a_password_put_back_after_the_edit_is_not_used(mailbox, change):
    """Another cuse writing the store at the same moment can put the entry back: it still names its server."""
    root, add, _, look = mailbox
    aid = add()
    auto.keep_mail_password(root, aid, "OLD")
    store = (root / auto.SECRETS).read_bytes()
    event_runs.edit(root, aid, change)
    (root / auto.SECRETS).write_bytes(store)
    look()
    assert Mailbox.logins == [] and event_runs.listing(root)["automations"][0]["password_saved"] is False


@windows
def test_a_password_in_the_old_form_works_for_its_own_server_only(mailbox):
    root, add, w, look = mailbox
    aid, other = add(), add("other.test")
    auto._secrets_write(root, {aid: "PLAIN", other: "PLAIN2"})      # as cuse kept them before 24 Dec
    assert [a["password_saved"] for a in event_runs.listing(root)["automations"]] == [True, True]
    look()
    assert Mailbox.logins == [("old.test", 993, "me", "PLAIN"), ("other.test", 993, "me", "PLAIN2")]
    event_runs.edit(root, aid, {"imap_host": "new.test"})
    kept = auto._secrets_read(root)                                 # the edit wrote the other one down with its server
    assert aid not in kept and kept[other] == {"password": "PLAIN2", "host": "other.test", "port": 993, "user": "me"}
    Mailbox.logins = []
    look()
    assert Mailbox.logins == [("other.test", 993, "me", "PLAIN2")]


@windows
def test_a_watcher_writes_the_old_form_down_with_its_server_when_it_starts(mailbox):
    root, add, w, look = mailbox
    aid = add()
    auto._secrets_write(root, {aid: "PLAIN"})
    auto.bind_old_passwords(root)
    text = auto.path(root).read_text(encoding="utf-8")              # the file edited by hand, past update()
    auto.path(root).write_text(text.replace("old.test", "new.test"), encoding="utf-8")
    look()
    assert Mailbox.logins == []


@windows
def test_a_password_is_refused_when_the_server_changed_since_it_was_typed(app):
    _, body, _ = app.call("POST", "/api/automations", {"trigger": "mail", "goal": "x", **HERE})
    aid, asked = body["id"], []

    class Guard:                                                    # the Windows prompt, answered late
        def refuse_request(self, *a):
            return ""

        def refuse_hello(self, method, path, body=None):
            if path.endswith("/password"):
                asked.append(body)
                app.call("PUT", f"/api/automations/{aid}", {"imap_host": "imap.elsewhere.test"})
            return ""
    app.app.answer_guard = Guard()
    status, err, _ = app.call("PUT", f"/api/automations/{aid}/password", {"password": "FOR-A", **HERE})
    assert status == 400 and "changed" in err["error"] and app.kept() == {} and len(asked) == 1
    status, err, _ = app.call("PUT", f"/api/automations/{aid}/password", {"password": "FOR-A"})
    assert status == 400 and "server" in err["error"] and app.kept() == {}      # it must say what it is for


def test_the_prompt_says_what_is_saved_and_for_which_server():
    guard, asked = answer_guard.AnswerGuard(own=type("Own", (), {"busy": staticmethod(lambda: False)})), []
    hello = lambda message, action: asked.append((message, action)) or (True, "")
    path = "/api/automations/abc123/password"
    assert guard.refuse_hello("PUT", path, hello, body={"password": "SECRET", **HERE}) == ""
    guard.refuse_hello("PUT", path, hello, body={"imap_host": 'a" & calc\n' + "x" * 500, "imap_port": "9", "imap_user": "m\u202ee"})
    guard.refuse_hello("POST", "/api/sign_ins", hello, body={})
    assert asked[0] == ("cuse: save the mail password of me at imap.example.com:993?", "sign-in")
    # No quote, control or direction character, and not so long that it hides the rest.
    assert len(asked[1][0]) < 260 and not set(asked[1][0]) & set('"\n\u202e') and "SECRET" not in str(asked)
    assert asked[2] == ("cuse: add a sign-in?", "sign-in")


@windows
def test_a_folder_changed_during_a_look_is_not_read_from_the_old_place(mailbox):
    root, add, w, look = mailbox
    aid = add()
    auto.keep_mail_password(root, aid, "P")
    look()
    Mailbox.during = lambda: event_runs.edit(root, aid, {"folder": "Bills"})
    look()
    Mailbox.uids = b"1 2 3 4 5 6 7"                                 # already in the new folder
    look(100)
    look(100)
    assert w.fired == [] and not w.queue
    Mailbox.uids += b" 8"
    look(100)
    assert len(w.queue) + len(w.fired) == 1


@windows
def test_mail_that_came_while_it_was_off_does_not_run(mailbox):
    root, add, w, look = mailbox
    aid = add()
    auto.keep_mail_password(root, aid, "P")
    look()
    auto.set_enabled(root, aid, False)
    Mailbox.uids = b"1 2 3 4"
    look()
    auto.set_enabled(root, aid, True)
    look(100)
    look(100)
    assert w.fired == [] and not w.queue


def test_the_terminal_command_names_the_server_and_keeps_the_password_for_it_only(tmp_path, monkeypatch, capsys):
    """`cuse automation mail-password`: what counts is the server shown when it was asked, not the one the row names after."""
    import getpass
    import sys
    from cuse import automations as auto, cli
    kept = {}
    monkeypatch.setattr(auto, "_secrets_read", lambda root: dict(kept))
    monkeypatch.setattr(auto, "_secrets_write", lambda root, data: (kept.clear(), kept.update(data)))
    aid = auto.add_mail(tmp_path, "read it", "a.test", "me", workdir=str(tmp_path))
    for s in (sys.stdin, sys.stdout):
        monkeypatch.setattr(s, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli.config_module, "load", lambda *a, **k: type("Cfg", (), {"root": tmp_path}))
    asked = []

    def typed(prompt):
        asked.append(prompt)
        if len(asked) == 2:
            auto.update(tmp_path, aid, {"imap_host": "b.test"})
        return "secret"
    monkeypatch.setattr(getpass, "getpass", typed)
    assert cli.automation_command(["mail-password", aid]) == 0
    assert "a.test" in asked[0] and kept[aid]["host"] == "a.test"
    assert cli.automation_command(["mail-password", aid]) != 0
    assert aid not in kept and "changed" in "".join(capsys.readouterr())


# ---- the mail server proves who it is before it gets a password

def _certificate(folder, name):
    """A self-signed certificate and its key for `name`, made here: (certificate, key) files."""
    import datetime as dt
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key, now = ec.generate_private_key(ec.SECP256R1()), dt.datetime.now(dt.timezone.utc)
    who = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    try:
        alt = x509.IPAddress(ipaddress.ip_address(name))
    except ValueError:
        alt = x509.DNSName(name)
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([alt]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(key, hashes.SHA256()))
    c, k = folder / "cert.pem", folder / "key.pem"
    c.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return c, k


@pytest.fixture
def tls_server(tmp_path):
    """serve(name) -> (port, certificate, lines): an IMAP server on 127.0.0.1 that shows a certificate for `name`."""
    open_ones = []

    def serve(name):
        cert, key = _certificate(tmp_path, name)
        context, lines = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), []
        context.load_cert_chain(cert, key)
        listener = socket.create_server(("127.0.0.1", 0))
        open_ones.append(listener)

        def talk():
            while True:
                try:
                    raw, _ = listener.accept()
                except OSError:
                    return
                try:
                    with context.wrap_socket(raw, server_side=True) as s, s.makefile("rwb") as f:
                        f.write(b"* OK ready\r\n")
                        f.flush()
                        while line := f.readline():
                            lines.append(line)
                            tag = line.split()[0]
                            f.write((b"* CAPABILITY IMAP4rev1\r\n" if b"CAPAB" in line else b"") + tag
                                    + (b" NO wrong" if b"LOGIN" in line else b" OK done") + b"\r\n")
                            f.flush()
                except (OSError, ValueError):
                    pass
        threading.Thread(target=talk, daemon=True).start()
        return listener.getsockname()[1], cert, lines
    yield serve
    for x in open_ones:
        x.close()


@windows
@pytest.mark.parametrize("name, trusted, reached", [("127.0.0.1", False, False),        # signed by nobody known
                                                    ("mail.else.test", True, False),    # good, for another server
                                                    ("127.0.0.1", True, True)])         # the check lets a right one in
def test_a_server_that_cannot_prove_its_name_gets_no_password(home, tls_server, monkeypatch, name, trusted, reached):  # noqa: F811
    root, _ = home
    port, cert, lines = tls_server(name)
    if trusted:
        monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    aid = auto.add_mail(root, "g", "127.0.0.1", "me", port=port, workdir=str(root))
    auto.keep_mail_password(root, aid, "SECRET")
    w, clock, _ = watcher(root)
    w.mail_poll = 0
    step(w, clock)
    step(w, clock)
    log = (root / "runs" / "schedule.log").read_text(encoding="utf-8")
    [row] = event_runs.listing(root)["automations"]
    assert any(b"LOGIN" in x and b"SECRET" in x for x in lines) == reached
    if reached:
        assert row["problem"] == ""
        return
    assert lines == [] and log.count("could not prove") == 1 and "127.0.0.1" in log       # said once, not each minute
    assert "could not prove" in row["problem"] and "127.0.0.1" in row["problem"] and row["password_saved"]
    monkeypatch.setenv("SSL_CERT_FILE", str(_certificate(cert.parent, "other.test")[0]))
    event_runs.edit(root, aid, {"imap_port": 1})
    assert event_runs.listing(root)["automations"][0]["problem"] == ""       # that was the old server's


@windows
def test_a_certificate_problem_goes_when_the_server_is_right_again(mailbox):
    root, add, w, look = mailbox
    aid = add()
    auto.keep_mail_password(root, aid, "P")
    look()

    def wrong(*a, **k):
        raise ssl.SSLCertVerificationError(1, "certificate verify failed")
    w.imap = wrong
    look()
    assert "old.test" in event_runs.listing(root)["automations"][0]["problem"]
    w.imap, Mailbox.uids = Mailbox, b"1 2 3 4"
    look()
    assert event_runs.listing(root)["automations"][0]["problem"] == ""
    assert len(w.queue) + len(w.fired) == 1                         # its place in the mailbox was kept


@pytest.mark.parametrize("host", ["old\u200b.test", "\u202etset.dlo", "m\u0430il.test", "a@b.test", "a.test:993", "a.test\x00", "-x.test", "a..test"])
def test_a_server_name_with_a_character_no_server_has_is_refused(home, host):  # noqa: F811
    with pytest.raises(auto.AutomationError, match="server"):
        auto.add_mail(home[0], "g", host, "me", workdir=str(home[0]))


@pytest.mark.parametrize("host", ["imap.example.com", "xn--mil-ula.test", "mail_1", "127.0.0.1", "::1", "localhost."])
def test_ordinary_server_names_are_taken(home, host):  # noqa: F811
    assert auto.add_mail(home[0], "g", host, "me", workdir=str(home[0]))


# ---- two programs, or two threads, that change the files at once

OTHER = """
import pathlib, sys, time
from cuse import automations as auto
root, do, aid = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
def slowly(real):
    def read(r):
        got = real(r)
        (root / "ready").write_text("x")
        time.sleep(0.8)
        return got
    return read
if do == "password":
    auto._secrets_read = slowly(auto._secrets_read)
    auto.keep_mail_password(root, aid, "OTHER")
elif do == "add":
    auto.load = slowly(auto.load)
    auto.add_webhook(root, "theirs", 18766, workdir=str(root))
else:
    with auto.changing(root):
        (root / "ready").write_text("x")
        time.sleep(60)
"""


def _other(root, do, aid="-"):
    child = subprocess.Popen([sys.executable, "-c", OTHER, str(root), do, aid], cwd=Path(auto.__file__).parents[1])
    until = time.monotonic() + 30
    while not (root / "ready").exists():
        assert child.poll() is None and time.monotonic() < until
        time.sleep(0.01)
    return child


@windows
@pytest.mark.parametrize("old_form", [False, True])
def test_another_program_neither_brings_back_a_password_nor_loses_one(mailbox, old_form):
    root, add, _, _ = mailbox
    aid, theirs = add(), add("b.test")
    auto._secrets_write(root, {aid: "OLD"}) if old_form else auto.keep_mail_password(root, aid, "OLD")
    child = _other(root, "password", theirs)
    event_runs.edit(root, aid, {"imap_host": "new.test"})
    assert aid not in auto._secrets_read(root)
    auto.keep_mail_password(root, aid, "NEW")
    assert child.wait(30) == 0
    assert {k: (v["host"], v["password"]) for k, v in auto._secrets_read(root).items()} == {
        aid: ("new.test", "NEW"), theirs: ("b.test", "OTHER")}


def test_two_programs_adding_at_once_both_keep_their_row(home):  # noqa: F811
    root, _ = home
    child = _other(root, "add")
    auto.add_webhook(root, "mine", 18765, workdir=str(root))
    assert child.wait(30) == 0 and {a["goal"] for a in auto.load(root)} == {"mine", "theirs"}


def test_a_held_lock_is_said_soon_and_ends_with_its_program(home, monkeypatch):  # noqa: F811
    root, inbox = home
    aid = auto.add(root, "sort", inbox)
    monkeypatch.setattr(auto, "CHANGE_SECONDS", 0.3)
    child = _other(root, "hold")
    try:
        before = auto.path(root).read_bytes()
        with pytest.raises(auto.AutomationError, match="another cuse"):
            auto.set_enabled(root, aid, False)
        assert auto.path(root).read_bytes() == before
    finally:
        child.kill()
        child.wait(30)
    monkeypatch.setattr(auto, "CHANGE_SECONDS", 5)
    auto.set_enabled(root, aid, False)                              # nothing left behind holds it
    assert auto.load(root)[0]["enabled"] is False


@windows
def test_the_two_files_never_take_each_others_place(mailbox, monkeypatch):
    """They were both written through automations.tmp: a password store could land in automations.toml."""
    root, add, _, _ = mailbox
    aid = add()
    auto._secrets_write(root, {aid: "PLAIN"})
    real, threads = auto.replace, []

    def slow(src, dst, *a):
        if str(dst).endswith(".toml") and not threads:
            threads.append(threading.Thread(target=auto.bind_old_passwords, args=(root,)))
            threads[0].start()
            threads[0].join(0.5)
        return real(src, dst, *a)
    monkeypatch.setattr(auto, "replace", slow)
    auto.set_enabled(root, aid, False)
    threads[0].join(10)
    assert auto.load(root)[0]["id"] == aid and auto._secrets_read(root)[aid]["password"] == "PLAIN"


@windows
def test_a_write_that_fails_leaves_no_file_and_only_ever_a_name_the_gate_keeps(mailbox, monkeypatch):
    from types import SimpleNamespace
    from cuse.gate import HARNESS_SECRET, harness_files
    root, add, _, _ = mailbox
    aid, used = add(), []
    auto.keep_mail_password(root, aid, "P")
    before = sorted(p.name for p in root.iterdir()), auto.path(root).read_bytes(), (root / auto.SECRETS).read_bytes()

    def refused(src, dst, *a):
        used.append(src)
        raise PermissionError("held")
    monkeypatch.setattr(auto, "replace", refused)
    with pytest.raises((OSError, auto.AutomationError)):
        auto.set_enabled(root, aid, False)
    with pytest.raises(auto.AutomationError):
        auto.keep_mail_password(root, aid, "Q")
    assert (sorted(p.name for p in root.iterdir()), auto.path(root).read_bytes(), (root / auto.SECRETS).read_bytes()) == before
    kept = {p.resolve() for p in harness_files(SimpleNamespace(root=root, hooks=[])).values()}
    assert len(used) == 2 and all(p.resolve() in kept and p.name in HARNESS_SECRET for p in used)


def test_off_and_on_between_two_looks_starts_from_then(home):  # noqa: F811
    root, inbox = home
    aid = auto.add(root, "sort", inbox)
    w, clock, goals = watcher(root)
    step(w, clock)
    auto.set_enabled(root, aid, False)
    touch(inbox / "while-off.txt")
    auto.set_enabled(root, aid, True)
    for _ in range(4):
        step(w, clock, 10)
    assert goals == []
    auto.set_enabled(root, aid, True)                               # on already: nothing starts again
    touch(inbox / "after.txt")
    for _ in range(3):
        step(w, clock, 10)
    assert len(goals) == 1 and "after.txt" in goals[0]


@windows
def test_mail_off_and_on_during_a_look_starts_from_then(mailbox):
    root, add, w, look = mailbox
    aid = add()
    auto.keep_mail_password(root, aid, "P")
    look()

    def off_and_on():
        auto.set_enabled(root, aid, False)
        auto.set_enabled(root, aid, True)
    Mailbox.during = off_and_on
    look()                                                          # writes its place back after the switch
    Mailbox.uids = b"1 2 3 4"
    look(100)
    look(100)
    assert w.fired == [] and not w.queue
