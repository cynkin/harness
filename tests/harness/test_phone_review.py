"""The security review's fixes on the laptop side of the phone app (H1, H2, M1-M4, M7, L1, L2, L4):
the phone router, runs.guard_full_phone, the /file route and the relay client."""
import json
import queue
import threading
import time

import pytest

from cuse.app import devices as devices_module
from cuse.app import phone_router, relay_client, server
from cuse.app import runs as runs_module
from cuse.app.devices import b64
from tests.harness.test_app_runs import blocking, wait_for  # noqa: F401
from tests.harness.test_loop import PLAN, done, reply
from tests.harness.test_phone_router import PASSWORD, FakePanes, Phone, fast_password, phone  # noqa: F401
from tests.harness.test_relay_client import AppPhone, rig, until  # noqa: F401


def _need(res, p):
    info = p.devices.password_info(p.did)
    assert res["status"] == 428, res
    assert res["data"] == {"error": "This needs the phone password.", "need": "password",
                           "salt": info["salt"], "iterations": info["iterations"]}


def _finished_run(p, **body):
    """A finished run made at the desktop (no phone context) with these options."""
    status, data = server.create(p.app, body={"goal": "tidy", **body})
    p.h.finished(data["id"])
    return data["id"]


# ---- H1: from-prompt follows the saved options --------------------------------------------------

@pytest.mark.parametrize("kept", [{"admin": True}, {"sign_ins": True}, {"mode": "goal"}])
def test_from_prompt_needs_the_password_when_the_run_kept_a_risky_option(phone, kept):
    p = phone([reply(PLAN), reply(done())], [reply(PLAN), reply(done())])
    sid = _finished_run(p, **kept)
    seq = p.h.runs.events(sid)[0]["seq"]
    for action in ("branch", "retry", "edit"):
        res = p.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": seq, "action": action, "text": "again"})
        _need(res, p)
    assert len(p.h.runs.list()) == 1
    res = p.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": seq, "action": "branch"}, proof=p.proof())
    assert res["status"] == 201


def test_from_prompt_of_a_plain_run_stays_open(phone):
    p = phone([reply(PLAN), reply(done())])
    sid = _finished_run(p)
    seq = p.h.runs.events(sid)[0]["seq"]
    assert p.call("POST", f"/api/sessions/{sid}/from-prompt", {"seq": seq, "action": "branch"})["status"] == 201
    assert phone_router.route_class("POST", "/api/sessions/{sid}/from-prompt") is phone_router._from_prompt_class


# ---- H2: the runs refuse goal mode and the ticks for a phone without a proof --------------------

def _goal_by_settings(p):
    base = p.h.runs.config

    def config():
        cfg = base()
        cfg.mode = "goal"
        return cfg
    p.h.runs.config = config


def test_settings_default_goal_mode_needs_the_password_from_the_phone(phone):
    p = phone([reply(PLAN), reply(done())])
    _goal_by_settings(p)
    res = p.call("POST", "/api/sessions", {"goal": "tidy"})
    _need(res, p)
    assert p.h.runs.list() == []
    res = p.call("POST", "/api/sessions", {"goal": "tidy"}, proof=p.proof())
    assert res["status"] == 201
    p.h.finished(res["data"]["id"])


def test_a_profile_with_goal_mode_needs_the_password_from_the_phone(phone):
    p = phone([reply(PLAN), reply(done())])
    (p.h.tmp / "profiles").mkdir()
    (p.h.tmp / "profiles" / "gp.toml").write_text('mode = "goal"\n', encoding="utf-8")
    res = p.call("POST", "/api/sessions", {"goal": "tidy", "profile": "gp"})
    _need(res, p)
    assert p.h.runs.list() == []
    res = p.call("POST", "/api/sessions", {"goal": "tidy", "profile": "gp"}, proof=p.proof())
    assert res["status"] == 201
    p.h.finished(res["data"]["id"])


def test_runs_refuse_a_full_phone_without_the_proof_flag_whatever_the_router_decided(phone):
    p = phone([reply(PLAN), reply(done())], [reply(PLAN), reply(done())])
    sid = _finished_run(p, admin=True)
    token = phone_router.CURRENT_DEVICE.set(p.did)
    try:
        for call in (lambda: p.h.runs.start("x", {"admin": True}),
                     lambda: p.h.runs.start("x", {"sign_ins": True}),
                     lambda: p.h.runs.start("x", {"mode": "goal"}),
                     lambda: p.h.runs.resume(sid),
                     lambda: p.h.runs.follow_up(sid, "more"),
                     lambda: p.h.runs.from_prompt(sid, p.h.runs.events(sid)[0]["seq"], "retry")):
            with pytest.raises(runs_module.Refused) as e:
                call()
            assert e.value.status == 428
        assert len(p.h.runs.list()) == 1
        flag = phone_router.PROOF_CHECKED.set(True)
        try:
            new = p.h.runs.start("x", {"admin": True})
        finally:
            phone_router.PROOF_CHECKED.reset(flag)
    finally:
        phone_router.CURRENT_DEVICE.reset(token)
    p.h.finished(new)


def test_the_desktop_is_not_limited_by_the_phone_guard(phone):
    p = phone([reply(PLAN), reply(done())])
    sid = _finished_run(p, admin=True, mode="goal")
    assert p.h.runs.status(sid) == "done"


# ---- M1: secret approvals are hidden in replies and events --------------------------------------

def _secret_request():
    return {"id": "q1", "kind": "approval", "decision": "secret", "tool": "type_secret",
            "what": "type hunter2plain into the field", "args": {"text": "hunter2plain", "url": "https://a.example"},
            "why": "login"}


def test_clean_hides_the_arguments_of_a_secret_approval_like_phone_request(phone):
    from cuse.app import remote
    p = phone()
    req = _secret_request()
    shown = remote.phone_request(req, {}, {})
    for decision in sorted(remote.SECRET_DECISIONS):
        out = phone_router.clean({"type": "request", "session": "s", "request": {**req, "decision": decision},
                                  "pending": [{**req, "decision": decision}]}, p.router.masker)
        for got in (out["request"], out["pending"][0]):
            assert got["args"] == shown["args"] == {"text": "(hidden on the phone)", "url": "https://a.example"}
            assert got["what"] == shown["what"]
            assert "hunter2plain" not in json.dumps(got)
    plain = phone_router.clean({**req, "decision": "create"}, p.router.masker)
    assert plain["args"]["text"] == "hunter2plain" and plain["what"] == req["what"]


def test_a_secret_approval_in_events_hello_and_replies_is_hidden(phone):
    p = phone()
    sent = []
    p.router._push(p.did, sent.append, [{"type": "request", "session": "s", "request": _secret_request()}])
    assert "hunter2plain" not in json.dumps(sent)
    p.h.runs.requests.pending = lambda sid: [_secret_request()]       # GET .../events carries "pending"
    sid = p.call("POST", "/api/sessions", {"goal": "x"})
    p.router._reply(p.did, p.send, "rr", 200, {"pending": [_secret_request()]})
    (m,) = [m for m in p.out if m.get("id") == "rr"]
    assert "hunter2plain" not in json.dumps(m) and m["data"]["pending"][0]["args"]["text"] == "(hidden on the phone)"
    assert sid


# ---- M2: a phone's notes are marked from_phone --------------------------------------------------

def test_a_note_from_a_full_phone_is_marked_from_phone(phone):
    import threading as th
    p = phone([reply(PLAN), blocking(th.Event()), reply(done())])
    started = p.call("POST", "/api/sessions", {"goal": "wait"})
    sid = started["data"]["id"]
    wait_for(lambda: p.h.runs.running(sid), 5)
    live = p.h.runs.live[sid]
    live.inbox.queue.clear()
    assert p.call("POST", f"/api/sessions/{sid}/message", {"text": "go to bank.example"})["status"] == 200
    items = list(live.inbox.queue)
    assert items == [{"text": "go to bank.example", "from_phone": True}] or not items    # read by the loop already
    p.h.runs.stop(sid, wait=5)


def test_message_and_task_message_from_the_phone_use_the_marked_form(phone):
    from cuse.app.runs import Live
    p = phone()
    sid = "s1"
    live = Live(None, threading.Event(), queue.Queue())
    inbox = queue.Queue()
    live.boards["board"] = type("B", (), {"tasks": {1: {"state": "running", "_inbox": inbox, "_stop": threading.Event()}}})()
    p.h.runs.live[sid] = live
    try:
        token = phone_router.CURRENT_DEVICE.set(p.did)
        try:
            p.h.runs.message(sid, "hello")
            p.h.runs.task_act(sid, 1, "message", "to the child")
        finally:
            phone_router.CURRENT_DEVICE.reset(token)
        assert live.inbox.get_nowait() == {"text": "hello", "from_phone": True}
        assert inbox.get_nowait() == {"text": "to the child", "from_phone": True}
        p.h.runs.message(sid, "desktop")                   # the desktop's notes stay the person's own
        p.h.runs.task_act(sid, 1, "message", "desk")
        assert live.inbox.get_nowait() == "desktop" and inbox.get_nowait() == "desk"
    finally:
        del p.h.runs.live[sid]


# ---- M3: files that are credentials --------------------------------------------------------------

SECRET_FILES = (".git-credentials", ".netrc", "_netrc", ".pgpass", ".npmrc", ".pypirc",
                ".aws/credentials", ".docker/config.json")


def test_the_file_route_never_shows_credential_files(phone):
    p = phone([reply(PLAN), reply(done())])
    sid = _finished_run(p)
    work = p.h.runs.workdir(p.app.config())
    for name in SECRET_FILES:
        f = work / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("token=abc", encoding="utf-8")
        res = p.call("GET", f"/api/sessions/{sid}/file", query=f"path={f}")
        assert res["status"] == 403, name
        with pytest.raises(server.ApiError) as e:
            server.read_file(p.app, sid, {"path": [str(f)]})
        assert e.value.status == 403, name
    plain = work / "notes.txt"
    plain.write_text("fine", encoding="utf-8")
    assert p.call("GET", f"/api/sessions/{sid}/file", query=f"path={plain}")["status"] == 200


def test_the_phone_path_also_runs_the_gates_credential_checks(phone):
    p = phone([reply(PLAN), reply(done())])
    sid = _finished_run(p)
    work = p.h.runs.workdir(p.app.config())
    ssh = work / ".ssh" / "known_hosts_notes.txt"
    ssh.parent.mkdir(parents=True, exist_ok=True)
    ssh.write_text("host key", encoding="utf-8")
    store = work / "Microsoft" / "Credentials" / "blob.txt"
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("blob", encoding="utf-8")
    for f in (ssh, store):
        assert p.call("GET", f"/api/sessions/{sid}/file", query=f"path={f}")["status"] == 403, f
        assert server.read_file(p.app, sid, {"path": [str(f)]})["content"]          # the desktop is as before


def test_a_working_folder_outside_the_known_ones_needs_the_password(phone, tmp_path):
    p = phone([reply(PLAN), reply(done())], [reply(PLAN), reply(done())])
    other = tmp_path / "elsewhere"
    other.mkdir()
    res = p.call("POST", "/api/sessions", {"goal": "x", "workdir": str(other)})
    _need(res, p)
    assert p.h.runs.list() == []
    default = str(p.h.runs.workdir(p.app.config()))
    res = p.call("POST", "/api/sessions", {"goal": "x", "workdir": default})
    assert res["status"] == 201
    p.h.finished(res["data"]["id"])
    # a phone cannot make a folder known without the password either
    _need(p.call("POST", "/api/workspaces", {"name": "other", "folder": str(other)}), p)
    assert p.call("POST", "/api/workspaces", {"name": "other", "folder": str(other)}, proof=p.proof())["status"] == 200
    res = p.call("POST", "/api/sessions", {"goal": "x", "workdir": str(other)})
    assert res["status"] == 201
    p.h.finished(res["data"]["id"])
    assert phone_router._workdir_outside(p.app, 5) is True


# ---- M4: the grant ------------------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _grant(p):
    return p.call("PUT", "/api/keys/fake", {"key": "k1"}, proof=p.proof() , ) if False else \
        p.call_raw("PUT", "/api/keys/fake", {"key": "k1"}, proof=p.proof(), grant=True)


def _raw(self, method, path, body=None, **extra):
    self.n += 1
    rid = f"r{self.n}"
    msg = {"k": "req", "id": rid, "method": method, "path": path, **extra}
    if body is not None:
        msg["body"] = body
    before = len(self.out)
    self.router.handle(self.did, self.rec(), msg, self.send)
    return [m for m in self.out[before:] if m.get("id") == rid][0]


Phone.call_raw = _raw


def test_a_good_proof_with_grant_lets_password_actions_pass_for_300_seconds(phone):
    p = phone()
    clock = Clock()
    p.router.clock = clock
    assert p.call("DELETE", "/api/keys/fake")["status"] == 428
    assert p.call_raw("PUT", "/api/keys/fake", {"key": "k1"}, proof=p.proof())["status"] == 200      # no grant asked
    assert p.call("DELETE", "/api/keys/fake")["status"] == 428
    assert _grant(p)["status"] == 200
    assert p.call("DELETE", "/api/keys/fake")["status"] == 200                                     # no proof needed
    assert p.call("PUT", "/api/keys/fake", {"key": "k2"})["status"] == 200
    clock.t += 299
    assert p.call("DELETE", "/api/keys/fake")["status"] == 200
    clock.t += 2
    res = p.call("DELETE", "/api/keys/fake")
    _need(res, p)
    assert p.router.grants == {}


def test_a_grant_needs_a_good_proof_and_a_grant_flag(phone):
    p = phone()
    res = p.call_raw("PUT", "/api/keys/fake", {"key": "k1"}, grant=True)
    _need(res, p)
    assert p.router.grants == {}
    assert p.call_raw("PUT", "/api/keys/fake", {"key": "k1"}, proof=p.proof("wrong wrong"), grant=True)["status"] == 403
    assert p.router.grants == {}
    assert p.call_raw("PUT", "/api/keys/fake", {"key": "k1"}, proof=p.proof(), grant="yes")["status"] == 200
    assert p.router.grants == {}


def test_a_wrong_proof_ends_the_grant(phone):
    p = phone()
    assert _grant(p)["status"] == 200
    assert p.call_raw("DELETE", "/api/keys/fake", proof=p.proof("wrong wrong"))["status"] == 403
    assert p.router.grants == {}
    _need(p.call("DELETE", "/api/keys/fake"), p)


def test_a_grant_ends_on_a_level_change_unpair_lock_and_a_closed_socket(phone):
    p = phone()
    assert _grant(p)["status"] == 200 and p.did in p.router.grants
    p.devices.update(p.did, level="start")
    assert p.router.grants == {}
    p.devices.update(p.did, level="full")
    _need(p.call("DELETE", "/api/keys/fake"), p)
    assert _grant(p)["status"] == 200
    for _ in range(devices_module.MAX_UNSEAL_FAILS):
        p.devices.note_unseal_failure(p.did)
    assert p.router.grants == {}
    p.devices.data["devices"][p.did]["locked_until"] = None
    assert _grant(p)["status"] == 200
    p.router.closed(p.did)
    assert p.router.grants == {}
    assert _grant(p)["status"] == 200
    p.devices.remove(p.did)
    assert p.router.grants == {}


def test_a_grant_ends_when_the_phone_password_changes_and_lets_a_start_with_a_tick_through(phone):
    p = phone([reply(PLAN), reply(done())])
    assert _grant(p)["status"] == 200
    res = p.call("POST", "/api/sessions", {"goal": "tidy", "admin": True})
    assert res["status"] == 201
    p.h.finished(res["data"]["id"])
    p.devices.set_password(p.did, "another password")
    _need(p.call("POST", "/api/sessions", {"goal": "tidy", "admin": True}), p)


def test_a_detached_router_stops_listening(phone):
    p = phone()
    assert p.router._devices_changed in p.devices.watchers
    p.router.detach()
    assert p.router._devices_changed not in p.devices.watchers


# ---- M7: secrets in command lines and URLs ------------------------------------------------------

def _mask(p, text):
    return phone_router.clean({"x": text}, p.router.masker)["x"]


def test_flags_env_assignments_query_values_and_userinfo_are_masked(phone):
    from cuse.live_output import MASK
    p = phone()
    for secret, text in (
            ("sk-live-aaa111", "npx srv --api-key sk-live-aaa111 --verbose"),
            ("tok222zzz", "npx srv --auth-token=tok222zzz -v"),
            ("p w d", "run --password 'p w d' now"),
            ("pw333", 'tool -p --db-password "pw333"'),
            ("val444", "API_TOKEN=val444 node server.js"),
            ("val555", "env DB_PASSWORD=val555 SECRET_KEY=val555 run"),
            ("qq666", "GET https://h.example/p?access_token=qq666&page=2"),
            ("u777:pw777", "git clone https://u777:pw777@github.com/a/b.git"),
            ("tkn888", "git clone https://tkn888@github.com/a/b.git")):
        out = _mask(p, text)
        assert secret not in out, (text, out)
        assert MASK in out
    assert "--verbose" in _mask(p, "npx srv --api-key sk-live-aaa111 --verbose")
    assert "page=2" in _mask(p, "https://h.example/p?access_token=qq666&page=2")
    assert "github.com/a/b.git" in _mask(p, "git clone https://u777:pw777@github.com/a/b.git")
    for harmless in ("npx server --port 80 --name x", "PATH=/usr/bin make", "the key is under the mat; reset your password",
                     "--password --verbose", "https://example.com/a?page=3&q=hello", "mailto:me@example.com"):
        assert _mask(p, harmless) == harmless, harmless


def test_mcp_and_hooks_routes_are_masked_on_the_phone(phone):
    p = phone()
    base = p.h.runs.config

    def config():
        cfg = base()
        cfg.mcp = {"srv": {"command": "npx srv --api-key SECRETFLAGVALUE1 API_TOKEN=SECRETENVVALUE2"}}
        cfg.hooks = [{"on": "pre", "match": "", "run": "curl https://bob:SECRETUSERPASS3@h.example/x?token=SECRETQUERY4",
                      "timeout": 5}]
        return cfg
    p.h.runs.config = config
    p.app.config = config
    for path in ("/api/mcp", "/api/hooks"):
        text = json.dumps(p.call("GET", path))
        assert "SECRET" not in text, text
        assert "npx srv" in text or "curl" in text


# ---- L1: "c" and "e" ----------------------------------------------------------------------------

def test_sub_and_frames_carry_the_phones_c_in_every_message(phone, monkeypatch):
    p = phone([reply(PLAN), reply(done())])
    sid = p.call("POST", "/api/sessions", {"goal": "x"})["data"]["id"]
    p.h.finished(sid)
    fake = FakePanes()
    monkeypatch.setattr(server, "_panes", lambda app: fake)
    base = len(p.app.hub.queues)
    p.router.handle(p.did, p.rec(), {"k": "sub", "c": "nonce-sub-1"}, p.send)
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": sid, "c": "nonce-frm-1"}, p.send)
    wait_for(lambda: any(m.get("k") == "frame" for m in p.out) and len(p.app.hub.queues) == base + 1, 5)
    p.app.hub.publish({"type": "note", "n": 1})
    wait_for(lambda: any(e.get("n") == 1 for m in p.out if m.get("k") == "events" for e in m["list"]), 5)
    assert all(m["c"] == "nonce-sub-1" for m in p.out if m.get("k") == "events")
    assert all(m["c"] == "nonce-frm-1" for m in p.out if m.get("k") == "frame")
    p.router.handle(p.did, p.rec(), {"k": "frames_stop"}, p.send)
    wait_for(lambda: fake.closed, 5)


def test_without_c_or_with_a_bad_c_no_c_is_sent(phone, monkeypatch):
    p = phone()
    p.router.handle(p.did, p.rec(), {"k": "sub", "c": "x" * 65}, p.send)
    p.app.hub.publish({"type": "note", "n": 7})
    wait_for(lambda: any(e.get("n") == 7 for m in p.out if m.get("k") == "events" for e in m["list"]), 5)
    assert [m for m in p.out if m.get("k") == "events"] and all("c" not in m for m in p.out if m.get("k") == "events")
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": "nope"}, p.send)
    assert p.out[-1] == {"k": "frame", "sid": "nope", "end": True}
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": "nope2", "c": 5}, p.send)
    assert nonce_less(p.out)


def nonce_less(out):
    return all("c" not in m for m in out)


def test_the_frame_end_message_carries_c(phone):
    p = phone()
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": "nope", "c": "cc1"}, p.send)
    assert p.out[-1] == {"k": "frame", "sid": "nope", "end": True, "c": "cc1"}


def test_every_message_to_the_phone_has_the_connections_epoch(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    phone, p = rig.pair()
    first = phone.recv()
    assert first["k"] == "paired" and isinstance(first["e"], str) and len(first["e"]) >= 8
    rig.reconnect(phone)
    phone.send({"k": "req", "id": "r1", "method": "GET", "path": "/api/state"})
    second = phone.recv()
    assert second["e"] == first["e"]                               # one relay connection, one epoch
    phone.send({"k": "paired"})
    assert phone.recv()["e"] == first["e"]
    old = first["e"]
    rig.client.restart()
    assert until(lambda: rig.client.status()["connected"])
    rig.reconnect(phone)
    phone.send({"k": "paired"})
    assert phone.recv()["e"] != old


# ---- L2: the pairing counter -------------------------------------------------------------------

def test_the_pairing_counter_moves_only_after_the_claim_and_only_for_the_claiming_key(rig):
    p = rig.devices.start_app_pairing()
    token, did = p["token"], p["id"]
    real = AppPhone(rig.relay, rig.room, rig.devices.pc_public())
    evil = AppPhone(rig.relay, rig.room, rig.devices.pc_public())

    def feed(phone, msg, n):
        box = phone.box(msg, n=n)
        rig.client._on_pair(token, {"key": b64(phone.pk)}, box)

    def seen():
        return rig.devices.pairings[did].get("n_seen", devices_module.COUNTER_START)
    before = seen()
    feed(evil, {"k": "pair", "code": "WRONGCODE1", "name": "evil"}, 9000)       # wrong code: no claim
    feed(evil, {"k": "paired"}, 9001)                                           # not claimed yet: ignored
    assert seen() == before
    feed(real, {"k": "pair", "code": p["code"], "name": "Pixel"}, 0)
    assert seen() == 0 and rig.devices.pairing_state(did)["claimed"]
    feed(evil, {"k": "paired"}, 9002)                                           # claimed by another key
    feed(evil, {"k": "pair", "code": p["code"], "name": "evil"}, 9003)
    assert seen() == 0
    feed(real, {"k": "pair", "code": p["code"], "name": "Pixel"}, 0)            # a replay of the claim
    assert seen() == 0
    feed(real, {"k": "paired"}, 1)
    assert seen() == 1


# ---- L4: sub and frames at most once a second ---------------------------------------------------

def test_sub_is_restarted_at_most_once_a_second_per_device(phone):
    p = phone()
    clock = Clock()
    p.router.clock = clock
    base = len(p.app.hub.queues)
    p.router.handle(p.did, p.rec(), {"k": "sub", "c": "a"}, p.send)
    wait_for(lambda: len(p.app.hub.queues) == base + 1, 5)
    first = p.router._device(p.did).sub
    for _ in range(5):
        clock.t += 0.1
        p.router.handle(p.did, p.rec(), {"k": "sub", "c": "b"}, p.send)
    assert p.router._device(p.did).sub is first and len(p.app.hub.queues) == base + 1
    clock.t += 1.0
    p.router.handle(p.did, p.rec(), {"k": "sub", "c": "c"}, p.send)
    assert p.router._device(p.did).sub is not first
    wait_for(lambda: len(p.app.hub.queues) == base + 1, 5)
    p.router.closed(p.did)
    wait_for(lambda: len(p.app.hub.queues) == base, 5)
    assert not [t for t in threading.enumerate() if t.name == "cuse-phone-events"]


def test_frames_are_restarted_at_most_once_a_second_and_closed_stops_them(phone, monkeypatch):
    p = phone([reply(PLAN), reply(done())])
    sid = p.call("POST", "/api/sessions", {"goal": "x"})["data"]["id"]
    p.h.finished(sid)
    fake = FakePanes()
    monkeypatch.setattr(server, "_panes", lambda app: fake)
    clock = Clock()
    p.router.clock = clock
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": sid}, p.send)
    first = p.router._device(p.did).frames
    clock.t += 0.5
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": sid}, p.send)
    assert p.router._device(p.did).frames is first
    clock.t += 0.6
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": sid}, p.send)
    assert p.router._device(p.did).frames is not first
    wait_for(lambda: any(m.get("k") == "frame" for m in p.out), 5)
    p.router.closed(p.did)
    wait_for(lambda: fake.closed, 5)
    wait_for(lambda: not [t for t in threading.enumerate() if t.name == "cuse-phone-frames"], 5)


def test_unsub_then_sub_is_not_a_repeat(phone):
    p = phone()
    p.router.handle(p.did, p.rec(), {"k": "sub"}, p.send)
    first = p.router._device(p.did).sub
    p.router.handle(p.did, p.rec(), {"k": "unsub"}, p.send)
    p.router.handle(p.did, p.rec(), {"k": "sub"}, p.send)
    assert p.router._device(p.did).sub not in (None, first)
    p.router.closed(p.did)
