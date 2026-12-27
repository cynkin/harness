"""cuse/app/phone_router.py: the phone app's router (docs/designs/phone-app.md, sections 3, 4 and 8).
A real App over a scripted Runs, a real Devices with one Full device, no network."""
import base64
import json
import os
import threading
import time

import pytest

from cuse.app import devices as devices_module
from cuse.app import phone_router
from cuse.app import remote as remote_module
from cuse.app import server
from cuse.app.devices import b64, fingerprint, unb64
from cuse.app.server import App
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_loop import PLAN, done, reply
from tests.harness.test_remote import KindGate

PASSWORD = "correct horse"
KEY_VALUE = "zzSECRETKEYVALUE9876"
SIGN_IN_PASSWORD = "hunter2-SIGNIN-pass"


@pytest.fixture(autouse=True)
def fast_password(monkeypatch):
    monkeypatch.setattr(devices_module, "PHONE_ITERATIONS", 1000)
    monkeypatch.setattr(devices_module, "ARGON2", {"time_cost": 1, "memory_cost": 64, "parallelism": 1})


class Phone:
    """A Full device and a router over a real App; replies are collected in `out`."""

    def __init__(self, tmp_path, *scripts, gate=None, level="full", password=True):
        self.h = Harness(tmp_path, *scripts, gate=gate)
        self.app = App(self.h.runs, self.h.hub, token="t", dev=True, ui=tmp_path)
        self.devices = remote_module.for_app(self.app).devices
        pairing = self.devices.start_pairing()
        did = self.devices.claim(pairing["code"], os.urandom(32), "Pixel 8", os.urandom(32))
        claimed = self.devices.pairings[did]["claimed"]
        self.devices.confirm(did, "start", fingerprint(unb64(claimed["pk"])).replace(" ", "")[:4])
        self.did = did
        self.devices.data["devices"][did]["level"] = level        # "full": the laptop builder adds it to LEVELS
        if password:
            self.devices.set_password(did, PASSWORD)
        self.router = phone_router.Router(self.app, self.devices, threaded=False)
        self.out, self.lock = [], threading.Lock()
        self.n = 0

    def send(self, message):
        with self.lock:
            self.out.append(message)

    def rec(self):
        return self.devices.get(self.did)

    def proof(self, password=PASSWORD):
        info = self.devices.password_info(self.did)
        return b64(devices_module.phone_hash(password, unb64(info["salt"]), info["iterations"]))

    def call(self, method, path, body=None, proof=None, query=None):
        self.n += 1
        rid = f"r{self.n}"
        msg = {"k": "req", "id": rid, "method": method, "path": path}
        if body is not None:
            msg["body"] = body
        if proof is not None:
            msg["proof"] = proof
        if query is not None:
            msg["query"] = query
        before = len(self.out)
        self.router.handle(self.did, self.rec(), msg, self.send)
        got = [m for m in self.out[before:] if m.get("id") == rid]
        if got and got[0].get("parts"):                  # a split reply: joined as the phone joins it
            pieces = got[1:]
            assert len(pieces) == got[0]["parts"] and [m["i"] for m in pieces] == list(range(len(pieces)))
            return {**got[0], "raw": "".join(m["raw"] for m in pieces)}
        return got[0] if len(got) == 1 else got

    def data(self, res):
        if "raw" in res:
            return unb64(res["raw"])
        return res["data"]


@pytest.fixture
def phone(tmp_path):
    made = []

    def start(*scripts, **kw):
        p = Phone(tmp_path, *scripts, **kw)
        made.append(p)
        return p
    yield start
    for p in made:
        p.router.closed(p.did)
        p.app.closing.set()


# ---- every route has a class -------------------------------------------------------------------

def test_every_route_is_classified():
    patterns = {(m, p) for (m, _r, _f), p in zip(server.ROUTES.table, server.ROUTES.patterns)}
    assert len(patterns) == len(server.ROUTES.table)
    missing = [(m, p) for m, p in patterns if not p.startswith("/api/devices") and (m, p) not in phone_router.CLASSES]
    assert not missing, f"a desktop route has no phone class (decide: open, password or laptop): {missing}"
    stale = [k for k in phone_router.CLASSES if k not in patterns]
    assert not stale, stale
    assert all(c in ("open", "password", "laptop") or callable(c) for c in phone_router.CLASSES.values())


def test_devices_routes_are_laptop_by_rule():
    assert phone_router.route_class("POST", "/api/devices/app/anything") == "laptop"
    assert phone_router.route_class("GET", "/api/devices") == "laptop"
    assert phone_router.route_class("GET", "/api/never/heard/of/it") == "laptop"


def test_match_full_gives_the_pattern_and_match_still_works():
    fn, params, pattern = server.ROUTES.match_full("POST", "/api/sessions/abc/stop")
    assert pattern == "/api/sessions/{sid}/stop" and params == {"sid": "abc"}
    assert server.ROUTES.match("POST", "/api/sessions/abc/stop") == (fn, params)
    assert server.ROUTES.match_full("GET", "/api/nope") is None


# ---- who is served ------------------------------------------------------------------------------

@pytest.mark.parametrize("level", ["watch", "answer", "start"])
def test_a_level_below_full_is_refused(phone, level):
    p = phone(level=level)
    res = p.call("GET", "/api/state")
    assert res["status"] == 403 and "data" in res


def test_full_is_served(phone):
    p = phone()
    res = p.call("GET", "/api/state")
    assert res["status"] == 200 and res["k"] == "res"


def test_laptop_routes_are_refused_with_where_laptop(phone):
    p = phone()
    for method, path in (("POST", "/api/pick-folder"), ("POST", "/api/reveal"), ("GET", "/api/devices"),
                         ("POST", "/api/devices/pair"), ("PUT", "/api/devices/dx/password"),
                         ("DELETE", "/api/devices/dx"), ("GET", "/api/devices/log")):
        res = p.call(method, path, body={} if method != "GET" else None, proof=p.proof())
        assert res["status"] == 403 and res["data"] == {"error": "Only at the laptop.", "where": "laptop"}, (method, path)


def test_unknown_routes_and_the_stream_are_not_requests(phone):
    p = phone()
    assert p.call("GET", "/api/nothing/here")["status"] == 404
    assert p.call("GET", "/api/stream")["status"] == 404
    assert p.call("GET", "/api/sessions/x/pane/frames")["status"] == 404
    assert p.call("GET", "/index.html")["status"] == 404


def test_errors_map_like_the_desktop_and_never_show_a_trace(phone, monkeypatch):
    p = phone()
    assert p.call("GET", "/api/sessions/nope/events")["status"] == 404          # ApiError / Refused from runs.dir
    assert p.call("GET", "/api/sessions/x/events", query="after=z")["status"] == 400   # ApiError

    def boom(app, **_):
        raise RuntimeError("secret path C:\\Users\\me")
    i = next(i for i, row in enumerate(server.ROUTES.table) if row[2] is server.state)
    row = server.ROUTES.table[i]
    table = list(server.ROUTES.table)
    table[i] = (row[0], row[1], boom)
    monkeypatch.setattr(server.ROUTES, "table", table)
    res = p.call("GET", "/api/state")
    assert res["status"] == 500 and res["data"] == {"error": "The server failed (RuntimeError)."}


# ---- the password class -------------------------------------------------------------------------

def test_a_key_set_needs_the_password_and_the_right_proof_works(phone):
    p = phone()
    res = p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE})
    info = p.devices.password_info(p.did)
    assert res["status"] == 428
    assert res["data"] == {"error": "This needs the phone password.", "need": "password",
                           "salt": info["salt"], "iterations": info["iterations"]}
    res = p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE}, proof=p.proof("wrong password"))
    assert res["status"] == 403 and res["data"]["wrong"] is True and res["data"]["need"] == "password"
    from cuse.app import store
    assert store.get_key("fake", p.app.config().root) is None
    res = p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE}, proof=p.proof())
    assert res["status"] == 200 and res["data"] == {"provider": "fake", "has_key": True}
    assert store.get_key("fake", p.app.config().root) == KEY_VALUE
    assert any(e["action"] == "PUT /api/keys/{provider}" and e["name"] == "Pixel 8" and e["by"] == "phone"
               for e in devices_module.read_log(p.devices.root))
    assert KEY_VALUE not in json.dumps(devices_module.read_log(p.devices.root))
    assert p.call("DELETE", "/api/keys/fake")["status"] == 428


def test_no_phone_password_set_is_423(phone):
    p = phone(password=False)
    res = p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE})
    assert res["status"] == 423 and res["data"]["locked"] is True and res["data"]["need"] == "password"
    assert "Set a phone password" in res["data"]["error"]


def test_five_wrong_proofs_lock_password_actions(phone):
    p = phone()
    codes = [p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE}, proof=p.proof("nope nope nope"))["status"]
             for _ in range(5)]
    assert codes[:4] == [403] * 4 and codes[4] == 423
    res = p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE}, proof=p.proof())
    assert res["status"] == 423 and res["data"]["locked"] is True
    assert p.call("GET", "/api/state")["status"] == 200               # open routes still work


def test_a_garbled_proof_is_a_wrong_proof(phone):
    p = phone()
    assert p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE}, proof="!!not base64!!")["status"] == 403


def test_the_password_class_routes_all_ask_for_it(phone):
    p = phone()
    for (method, pattern), cls in phone_router.CLASSES.items():
        if cls != "password":
            continue
        res = p.call(method, pattern.replace("{provider}", "fake").replace("{sid}", "x").replace("{name}", "x")
                     .replace("{provider}", "x"), {})
        assert res["status"] == 428, (method, pattern)


# ---- starting a run: the ticks and from_phone ---------------------------------------------------

def test_starting_with_the_admin_tick_needs_the_password(phone):
    p = phone([reply(PLAN), reply(done())], [reply(PLAN), reply(done())], [reply(PLAN), reply(done())])
    assert p.call("POST", "/api/sessions", {"goal": "tidy", "admin": True})["status"] == 428
    assert p.call("POST", "/api/sessions", {"goal": "tidy", "sign_ins": True})["status"] == 428
    assert p.call("POST", "/api/sessions", {"goal": "tidy", "mode": "goal"})["status"] == 428
    assert p.h.runs.list() == []
    res = p.call("POST", "/api/sessions", {"goal": "tidy", "admin": True}, proof=p.proof())
    assert res["status"] == 201
    sid = res["data"]["id"]
    p.h.finished(sid)
    start = p.h.runs.events(sid)[0]
    assert start["admin"] is True and start["from_phone"] is True            # Full keeps the options
    assert json.loads((p.h.runs.dir(sid) / "app.json").read_text())["from_phone"] is True


def test_starting_without_a_tick_works_and_is_marked_from_phone(phone):
    p = phone([reply(PLAN), reply(done())])
    res = p.call("POST", "/api/sessions", {"goal": "open friend.example", "mode": "edits"})
    assert res["status"] == 201
    sid = res["data"]["id"]
    p.h.finished(sid)
    start = p.h.runs.events(sid)[0]
    assert start["from_phone"] is True and start["mode"] == "edits" and start["admin"] is False
    assert phone_router.CURRENT_DEVICE.get() is None                        # only set around the handler


def test_the_desktop_server_cannot_set_from_phone(phone):
    p = phone([reply(PLAN), reply(done())])
    status, data = server.create(p.app, body={"goal": "tidy", "from_phone": True})
    p.h.finished(data["id"])
    assert "from_phone" not in p.h.runs.events(data["id"])[0]


def test_a_follow_up_from_the_phone_is_marked_and_needs_no_password_without_ticks(phone):
    p = phone([reply(PLAN), reply(done())], [reply(PLAN), reply(done())])
    status, data = server.create(p.app, body={"goal": "tidy"})
    sid = data["id"]
    p.h.finished(sid)
    res = p.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "more please"})
    assert res["status"] == 200
    p.h.finished(sid)
    users = [e for e in p.h.runs.events(sid) if e["type"] == "user" and e.get("from_phone")]
    assert users, [(e["type"], e.get("follow_up"), e.get("from_phone")) for e in p.h.runs.events(sid) if e["type"] in ("user", "end")][-8:]


def test_resume_and_follow_up_need_the_password_when_the_run_kept_a_tick(phone):
    p = phone([reply(PLAN), reply(done())])
    status, data = server.create(p.app, body={"goal": "tidy", "admin": True})
    sid = data["id"]
    p.h.finished(sid)
    assert p.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "more"})["status"] == 428
    assert p.call("POST", f"/api/sessions/{sid}/resume", {})["status"] == 428
    assert p.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "more", "mode": "goal"})["status"] == 428


# ---- approvals ----------------------------------------------------------------------------------

def _open_request(p, kind):
    sid = p.call("POST", "/api/sessions", {"goal": "act"})["data"]["id"]
    req = wait_for(lambda: p.h.runs.requests.pending(sid), 10)[0]
    assert req["decision"] == kind
    return sid, req


def test_a_risky_yes_and_always_need_the_password(phone):
    p = phone([reply(PLAN), reply(("act", {"text": "buy"})), reply(done())], gate=KindGate("purchase"))
    sid, req = _open_request(p, "purchase")
    path = f"/api/requests/{req['id']}"
    assert p.call("POST", path, {"answer": "once"})["status"] == 428
    assert p.call("POST", path, {"answer": "always"})["status"] == 428
    assert p.call("POST", path, {"answer": "once"}, proof=p.proof("bad bad bad"))["status"] == 403
    assert p.h.runs.requests.body(req["id"]) is not None
    assert p.call("POST", path, {"answer": "once"}, proof=p.proof())["status"] == 200
    p.h.finished(sid)


def test_a_harmless_yes_and_a_no_are_open_but_always_is_not(phone):
    p = phone([reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=KindGate("create"))
    sid, req = _open_request(p, "create")
    path = f"/api/requests/{req['id']}"
    assert p.call("POST", path, {"answer": "always"})["status"] == 428
    assert p.call("POST", path, {"answer": "once"})["status"] == 200
    p.h.finished(sid)


def test_a_risky_no_is_open(phone):
    p = phone([reply(PLAN), reply(("act", {"text": "buy"})), reply(done())], gate=KindGate("purchase"))
    sid, req = _open_request(p, "purchase")
    assert p.call("POST", f"/api/requests/{req['id']}", {"answer": "no"})["status"] == 200
    p.h.finished(sid)


# ---- no secret value comes back from any route --------------------------------------------------

def test_no_open_get_route_returns_a_secret_value(phone):
    p = phone([reply(PLAN), reply(done())])
    assert p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE}, proof=p.proof())["status"] == 200
    res = p.call("POST", "/api/sign_ins", {"site": "https://example.com", "user": "me",
                                           "password": SIGN_IN_PASSWORD}, proof=p.proof())
    assert res["status"] == 200, res
    sid = p.call("POST", "/api/sessions", {"goal": f"say {KEY_VALUE} and {SIGN_IN_PASSWORD}"})["data"]["id"]
    p.h.finished(sid)
    checked = 0
    for (method, pattern), cls in phone_router.CLASSES.items():
        if method != "GET" or cls != "open":
            continue
        path = (pattern.replace("{sid}", sid).replace("{name}", "x").replace("{rid}", "x"))
        res = p.call("GET", path, query="days=7&a=x&b=y&path=.")
        assert isinstance(res, dict), (path, res)
        text = json.dumps(res) if "raw" not in res else unb64(res["raw"]).decode("utf-8", "replace")
        assert KEY_VALUE not in text and SIGN_IN_PASSWORD not in text, path
        checked += 1
    assert checked >= 30
    # The session's own events carry the goal text the person wrote: masked, not left in.
    events = p.call("GET", f"/api/sessions/{sid}/events")
    assert KEY_VALUE not in json.dumps(events) and SIGN_IN_PASSWORD not in json.dumps(events)
    assert p.call("GET", "/api/sign_ins")["data"]["items"][0]["user"] != ""


# ---- the cleaner --------------------------------------------------------------------------------

def test_clean_replaces_secret_named_strings_and_keeps_counts(phone):
    p = phone()
    out = phone_router.clean({"api_key": "abc", "token": "t", "my_secret": "", "Password": "pw", "cookie": "c",
                              "credentials": "x", "passphrase": "p", "tokens": "5", "context_tokens": 7,
                              "input_tokens": "12", "key": 5, "has_key": True, "text": "plain", "key_env": "OPENAI_API_KEY",
                              "nested": [{"auth_token": "zzz"}, "ok"], "token_count": 3}, p.router.masker)
    assert out["api_key"] == "saved" and out["token"] == "saved" and out["my_secret"] == ""
    assert out["Password"] == "saved" and out["cookie"] == "saved" and out["credentials"] == "saved"
    assert out["passphrase"] == "saved"
    assert out["tokens"] == "5" and out["context_tokens"] == 7 and out["input_tokens"] == "12"
    assert out["key"] == 5 and out["has_key"] is True and out["text"] == "plain" and out["key_env"] == "OPENAI_API_KEY"
    assert out["nested"] == [{"auth_token": "saved"}, "ok"] and out["token_count"] == 3


def test_clean_masks_known_keys_inside_text_with_the_shell_masks_helper(phone):
    from cuse.app import store
    from cuse.live_output import MASK
    p = phone()
    store.set_key("fake", KEY_VALUE, p.app.config().root)
    p.router.masker.refresh()
    out = phone_router.clean({"text": f"curl -H 'x: {KEY_VALUE}' and Bearer abcdef123456", "list": [KEY_VALUE]},
                             p.router.masker)
    assert KEY_VALUE not in json.dumps(out) and MASK in out["text"] and "abcdef123456" not in out["text"]
    assert phone_router.clean({"name": "risk-assessment-final"}, p.router.masker) == {"name": "risk-assessment-final"}


# ---- replies in pieces --------------------------------------------------------------------------

def test_a_big_raw_reply_is_a_res_with_parts_then_the_pieces(phone):
    p = phone()
    payload = os.urandom(150_000)
    p.router._reply(p.did, p.send, "big", 200, raw=payload, kind="application/octet-stream")
    mine = [m for m in p.out if m.get("id") == "big"]
    head, pieces = mine[0], mine[1:]
    assert head["k"] == "res" and head["status"] == 200 and head["type"] == "application/octet-stream"
    assert "raw" not in head and head["parts"] == len(pieces) > 1
    assert all(m["k"] == "res_part" for m in pieces)
    assert [m["i"] for m in pieces] == list(range(len(pieces))) and {m["of"] for m in pieces} == {len(pieces)}
    assert all(len(m["raw"]) <= 48 * 1024 and "=" not in m["raw"] for m in pieces)
    assert unb64("".join(m["raw"] for m in pieces)) == payload


def test_a_small_raw_reply_is_one_message_and_text_is_masked(phone):
    from cuse.app import store
    p = phone()
    store.set_key("fake", KEY_VALUE, p.app.config().root)
    p.router.masker.refresh()
    p.router._reply(p.did, p.send, "small", 200, raw=f"<p>{KEY_VALUE}</p>".encode(), kind="text/html")
    (m,) = [m for m in p.out if m.get("id") == "small"]
    assert m["k"] == "res" and m["type"] == "text/html" and KEY_VALUE.encode() not in unb64(m["raw"])


def test_a_big_json_reply_is_joined_the_same_way(phone):
    p = phone()
    p.router._reply(p.did, p.send, "j", 200, {"rows": ["x" * 100] * 1000})
    head, *pieces = [m for m in p.out if m.get("id") == "j"]
    assert len(pieces) > 1 and head["type"].startswith("application/json") and head["parts"] == len(pieces)
    joined = json.loads(unb64("".join(m["raw"] for m in pieces)))
    assert len(joined["rows"]) == 1000


# ---- request bodies in pieces -------------------------------------------------------------------

def _parts(p, rid, raw, size=1000):
    chunks = [raw[i:i + size] for i in range(0, len(raw), size)]
    for i, c in enumerate(chunks):
        p.router.handle(p.did, p.rec(), {"k": "part", "id": rid, "i": i, "of": len(chunks), "data": b64(c)}, p.send)
    return len(chunks)


def test_a_body_in_pieces_is_joined(phone):
    p = phone()
    body = json.dumps({"name": "note.txt", "data": base64.b64encode(b"hello" * 600).decode()}).encode()
    of = _parts(p, "up1", body)
    assert of > 2
    p.router.handle(p.did, p.rec(), {"k": "req", "id": "up1", "method": "POST", "path": "/api/attachments",
                                     "body_parts": of}, p.send)
    (res,) = [m for m in p.out if m.get("id") == "up1"]
    assert res["status"] in (200, 201), res
    saved = next((p.app.runs.workdir(p.app.config()) / "attachments").glob("note*"))
    assert saved.read_bytes() == b"hello" * 600


def test_missing_pieces_and_old_pieces_are_dropped(phone):
    p = phone()
    body = json.dumps({"name": "a.txt", "data": "aGk="}).encode()
    of = _parts(p, "u2", body, size=10)
    d = p.router._device(p.did)
    del d.parts["u2"]["pieces"][1]
    p.router.handle(p.did, p.rec(), {"k": "req", "id": "u2", "method": "POST", "path": "/api/attachments",
                                     "body_parts": of}, p.send)
    assert [m for m in p.out if m.get("id") == "u2"][0]["status"] == 400
    _parts(p, "u3", body, size=10)
    d.parts["u3"]["t"] -= 61
    p.router.handle(p.did, p.rec(), {"k": "part", "id": "u4", "i": 0, "of": 1, "data": b64(b"{}")}, p.send)
    assert "u3" not in d.parts and "u4" in d.parts


def test_the_total_and_the_piece_size_are_capped(phone, monkeypatch):
    p = phone()
    p.router.handle(p.did, p.rec(), {"k": "part", "id": "big", "i": 0, "of": 2, "data": b64(b"x" * (48 * 1024 + 1))}, p.send)
    assert "big" not in p.router._device(p.did).parts
    monkeypatch.setattr(phone_router, "BODY_TOTAL", 100)
    p.router.handle(p.did, p.rec(), {"k": "part", "id": "t", "i": 0, "of": 3, "data": b64(b"x" * 60)}, p.send)
    p.router.handle(p.did, p.rec(), {"k": "part", "id": "t", "i": 1, "of": 3, "data": b64(b"x" * 60)}, p.send)
    assert "t" not in p.router._device(p.did).parts


# ---- the event stream ---------------------------------------------------------------------------

def _events(p):
    return [e for m in p.out if m.get("k") == "events" for e in m["list"]]


def test_sub_sends_hello_then_cleaned_events_joined_and_unsub_stops(phone):
    p = phone()
    base = len(p.app.hub.queues)
    p.router.handle(p.did, p.rec(), {"k": "sub"}, p.send)
    wait_for(lambda: len(p.app.hub.queues) == base + 1, 5)
    for i in range(5):
        p.app.hub.publish({"type": "note", "n": i, "api_key": "abc", "text": f"x {KEY_VALUE}"})
    from cuse.app import store
    store.set_key("fake", KEY_VALUE, p.app.config().root)
    p.router.masker.refresh()
    p.app.hub.publish({"type": "note", "n": 99, "text": f"x {KEY_VALUE}", "token": "t0k"})
    wait_for(lambda: any(e.get("n") == 99 for e in _events(p)), 5)
    got = [e for e in _events(p) if e.get("type") == "note"]
    assert [e["n"] for e in got][:5] == list(range(5)) and got[0]["api_key"] == "saved"
    assert got[-1]["token"] == "saved" and KEY_VALUE not in json.dumps(p.out)
    joined = [m for m in p.out if m.get("k") == "events" and len(m["list"]) > 1]
    assert joined, "several events inside 150 ms go in one message"
    p.router.handle(p.did, p.rec(), {"k": "unsub"}, p.send)
    wait_for(lambda: len(p.app.hub.queues) == base, 5)


def test_closed_stops_the_threads(phone):
    p = phone()
    base = len(p.app.hub.queues)
    p.router.handle(p.did, p.rec(), {"k": "sub"}, p.send)
    wait_for(lambda: len(p.app.hub.queues) == base + 1, 5)
    p.router.closed(p.did)
    wait_for(lambda: len(p.app.hub.queues) == base, 5)
    assert not [t for t in threading.enumerate() if t.name == "cuse-phone-events"]


def test_a_device_below_full_gets_no_stream(phone):
    p = phone(level="start")
    base = len(p.app.hub.queues)
    p.router.handle(p.did, p.rec(), {"k": "sub"}, p.send)
    time.sleep(0.2)
    assert len(p.app.hub.queues) == base and p.out == []


# ---- the browser pane's frames ------------------------------------------------------------------

class FakePanes:
    def __init__(self):
        self.closed = False

    def frames(self, sid, closing=None, keepalive=15.0):
        try:
            seq = 0
            while not (closing and closing.is_set()):
                seq += 1
                yield {"seq": seq, "w": 10, "h": 20, "jpeg": "AAAA"}
                time.sleep(0.02)
        finally:
            self.closed = True


def test_frames_are_at_most_two_a_second_and_stop(phone, monkeypatch):
    p = phone([reply(PLAN), reply(done())])
    sid = p.call("POST", "/api/sessions", {"goal": "x"})["data"]["id"]
    p.h.finished(sid)
    fake = FakePanes()
    monkeypatch.setattr(server, "_panes", lambda app: fake)
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": sid}, lambda m: p.send({**m, "t": time.monotonic()}))
    wait_for(lambda: len([m for m in p.out if m.get("k") == "frame"]) >= 3, 5)
    frames = [m for m in p.out if m.get("k") == "frame"]
    assert {k: v for k, v in frames[0].items() if k != "t"} == {"k": "frame", "sid": sid, "seq": frames[0]["seq"], "w": 10, "h": 20, "jpeg": "AAAA"}
    gaps = [b["t"] - a["t"] for a, b in zip(frames, frames[1:])]
    assert min(gaps) >= 0.4, gaps                                       # two a second at most
    p.router.handle(p.did, p.rec(), {"k": "frames_stop"}, p.send)
    wait_for(lambda: fake.closed, 5)
    assert not [t for t in threading.enumerate() if t.name == "cuse-phone-frames"]


def test_frames_for_no_such_run_end_at_once(phone):
    p = phone()
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": "nope"}, p.send)
    assert p.out[-1] == {"k": "frame", "sid": "nope", "end": True}


def test_closed_stops_frames(phone, monkeypatch):
    p = phone([reply(PLAN), reply(done())])
    sid = p.call("POST", "/api/sessions", {"goal": "x"})["data"]["id"]
    p.h.finished(sid)
    fake = FakePanes()
    monkeypatch.setattr(server, "_panes", lambda app: fake)
    p.router.handle(p.did, p.rec(), {"k": "frames", "sid": sid}, p.send)
    wait_for(lambda: any(m.get("k") == "frame" for m in p.out), 5)
    p.router.closed(p.did)
    wait_for(lambda: fake.closed, 5)


# ---- sends and logs -----------------------------------------------------------------------------

def test_sends_to_one_device_never_overlap(phone):
    p = phone()
    inside, overlap = [0], []

    def slow(message):
        inside[0] += 1
        if inside[0] > 1:
            overlap.append(1)
        time.sleep(0.01)
        inside[0] -= 1
    threads = [threading.Thread(target=p.router._send, args=(p.did, slow, {"k": "x"})) for _ in range(10)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not overlap


def test_only_changes_are_logged_and_never_bodies(phone):
    p = phone()
    p.call("GET", "/api/state")
    p.call("POST", "/api/pick-folder", {"start": "C:\\secret-folder"})
    p.call("PUT", "/api/keys/fake", {"key": KEY_VALUE})
    log = devices_module.read_log(p.devices.root)
    assert not any(e.get("path") == "/api/state" for e in log)
    assert any(e.get("path") == "/api/pick-folder" and e["method"] == "POST" for e in log)
    assert "secret-folder" not in json.dumps(log) and KEY_VALUE not in json.dumps(log)


def test_path_completion_is_laptop_only():
    """The composer's @ menu lists folder names: never from the phone (command-highlight.md)."""
    assert phone_router.route_class("GET", "/api/complete/path") == "laptop"
