"""The laptop's side of the phone app's relay (docs/designs/phone-app.md 8): sign-in, pairing,
sealed requests, replay, locks, removal and the switches. Against tests/harness/fake_relay.py,
with a stub router and a Python phone."""
import base64
import json
import sys
import threading
import time
import types

import pytest
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from cuse.app import devices as devices_module
from cuse.app import relay_client, seal
from cuse.app.devices import Devices, b64, fingerprint, unb64
from tests.harness.fake_relay import FakeRelay
from tests.harness.test_app_server import Client
from tests.harness.test_remote import fast_password, make  # noqa: F401


def until(fn, seconds=5.0, step=0.02):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = fn()
        if got:
            return got
        time.sleep(step)
    return fn()


def std(data: bytes) -> str:
    return base64.b64encode(data).decode()


class StubRouter:
    def __init__(self, app=None, devices=None):
        self.calls, self.closed_for = [], []
        self.lock = threading.Lock()

    def handle(self, did, rec, msg, send):
        with self.lock:
            self.calls.append((did, rec["level"], msg))
        if msg.get("k") == "req":
            send({"k": "res", "id": msg["id"], "status": 200, "data": {"path": msg.get("path")}})

    def closed(self, did):
        self.closed_for.append(did)


class AppPhone:
    """A phone app as the relay sees one: an X25519 key, sealed frames, a counter that rises."""

    def __init__(self, relay, room, pc_public):
        self.relay, self.room = relay, room
        self.sk, self.pk = seal.keypair()
        self.key = seal.box_key(self.sk, pc_public)
        self.n = -1
        self.ws = None
        self.device = None
        self.last_in = 0

    @property
    def check(self):
        return fingerprint(self.pk).replace(" ", "")[:4]

    def open(self, **query):
        self.ws = connect(self.relay.ws_url(self.room, **query), proxy=None)
        return self

    def box(self, msg, n=None, t=None):
        if n is None:
            self.n += 1
            n = self.n
        body = {"n": n, "t": time.time() if t is None else t, **msg}
        return seal.seal(self.key, json.dumps(body).encode())

    def send(self, msg, pairing=False, **kw):
        frame = {"t": "msg", "box": b64(self.box(msg, **kw))}
        if pairing:
            frame["key"] = b64(self.pk)
        self.ws.send(json.dumps(frame))

    def recv(self, timeout=5.0):
        """The next sealed message from the laptop, opened; presence frames are skipped."""
        end = time.monotonic() + timeout
        while True:
            raw = self.ws.recv(timeout=max(0.05, end - time.monotonic()))
            frame = json.loads(raw)
            if frame.get("t") == "msg":
                msg = json.loads(seal.open_box(self.key, unb64(frame["box"])))
                assert msg["n"] > self.last_in            # the laptop's counter rises within a connection
                self.last_in = msg["n"]
                return msg


class Rig:
    pass


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(devices_module, "COUNTER_START", -1)
    r = Rig()
    r.home = tmp_path
    r.devices = Devices(tmp_path, crypt=lambda data, protect: data)
    r.app = types.SimpleNamespace(config=lambda: types.SimpleNamespace(root=tmp_path), devices=r.devices)
    r.router = StubRouter()
    r.relay_cm = FakeRelay()
    r.relay = r.relay_cm.__enter__()
    r.devices.set_app(relay=r.relay.url, on=True)
    monkeypatch.setattr(relay_client, "_org_allows", lambda: True)
    r.client = relay_client.RelayClient(r.app, r.devices, lambda app, devices: r.router, backoff=(0.05, 0.2))
    r.room = r.devices.room_id()
    r.phones = []

    def pair(level="full", name="Pixel 8"):
        p = r.devices.start_app_pairing()
        h = relay_client.hash_id(p["token"])
        assert until(lambda: r.relay.rooms.get(r.room) and h in r.relay.rooms[r.room].pairing)
        phone = AppPhone(r.relay, r.room, r.devices.pc_public()).open(role="pair", pair=p["token"])
        r.phones.append(phone)
        phone.send({"k": "pair", "code": p["code"], "name": name}, pairing=True)
        assert phone.recv() ["state"] == "waiting"
        r.devices.confirm(p["id"], level, phone.check)
        phone.device = p["id"]
        return phone, p

    def reconnect(phone):
        phone.ws.close()
        phone.ws = None
        phone.open(role="phone", device=phone.device)
        phone.last_in = 0
        assert json.loads(phone.ws.recv(timeout=5)) == {"t": "pc", "on": True}
        return phone

    r.pair, r.reconnect = pair, reconnect
    yield r
    r.client.stop()
    for ph in r.phones:
        try:
            ph.ws.close()
        except Exception:
            pass
    r.relay_cm.__exit__(None, None, None)


# ---- sign-in and rooms -------------------------------------------------------------------------

def test_the_laptop_signs_in_and_owns_its_room(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    room = rig.relay.rooms[rig.room]
    assert room.owner == rig.devices.relay_public()
    assert rig.client.status()["room"] == rig.room and len(rig.room) == 32
    rig.client.stop()
    assert not rig.client.status()["connected"]
    rig.client.start()                                  # the same key signs in again
    assert until(lambda: rig.client.status()["connected"])


def test_another_key_cannot_take_the_room_and_a_bad_signature_is_refused(rig):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    other = Ed25519PrivateKey.generate()
    ws = connect(rig.relay.ws_url(rig.room, role="pc"), proxy=None)
    challenge = json.loads(ws.recv(timeout=5))
    sig = other.sign(f"cuse-relay-v1:{rig.room}:{challenge['n']}".encode())
    ws.send(json.dumps({"t": "auth", "key": std(other.public_key().public_bytes_raw()), "sig": std(sig)}))
    with pytest.raises(ConnectionClosed) as e:
        ws.recv(timeout=5)
    assert e.value.rcvd.code == 4001
    assert rig.relay.rooms[rig.room].owner == rig.devices.relay_public()
    assert rig.client.status()["connected"]


def test_the_relay_key_is_kept_and_the_room_id_is_the_hash_of_it(rig):
    import hashlib
    again = Devices(rig.home, crypt=lambda data, protect: data)
    assert again.relay_public() == rig.devices.relay_public() and again.room_id() == rig.room
    assert rig.room == b64(hashlib.sha256(rig.devices.relay_public()).digest())[:32]


# ---- the switches ------------------------------------------------------------------------------

def test_off_connects_nothing(rig):
    rig.devices.set_app(on=False)
    relay_client.start_if_on(rig.app)
    assert rig.app.__dict__.get("relay") is None or not rig.app.relay.running
    time.sleep(0.4)
    assert rig.relay.rooms == {} and not rig.client.running


def test_the_organization_lock_keeps_it_off(rig, monkeypatch):
    monkeypatch.setattr(relay_client, "_org_allows", lambda: False)
    with pytest.raises(ValueError, match="organization"):
        rig.client.start()
    assert not rig.client.running and "organization" in rig.client.status()["error"]
    time.sleep(0.3)
    assert rig.relay.rooms == {}


def test_relay_address_rules():
    ok = devices_module.check_relay_url
    assert ok("https://cuse-relay.me.workers.dev/") == "https://cuse-relay.me.workers.dev"
    assert ok("http://127.0.0.1:8787") == "http://127.0.0.1:8787" and ok("") == ""
    for bad in ("http://example.com", "https://x.dev/path", "https://x.dev/?a=1", "ftp://x", "https://u:p@x.dev",
                "http://127.0.0.1", "http://localhost:8787", "https://x.dev#a", "x.dev"):
        with pytest.raises(ValueError):
            ok(bad)


def test_it_reconnects_after_a_drop(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    first = rig.relay.rooms[rig.room].pc
    first.close()
    assert until(lambda: rig.relay.rooms[rig.room].pc not in (None, first), 8)
    assert until(lambda: rig.client.status()["connected"])


# ---- pairing and requests ----------------------------------------------------------------------

def test_pairing_over_the_relay_then_a_request_and_its_sealed_reply(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    phone, p = rig.pair()
    state = phone.recv()                                # told on the pair socket the moment the person confirms
    assert state["k"] == "paired" and state["state"] == "paired" and state["device"] == phone.device and state["level"] == "full"
    rec = rig.devices.get(phone.device)
    assert rec["level"] == "full" and rec["pk"] == b64(phone.pk)
    assert rig.devices.app_pairings() == {}
    h = relay_client.hash_id(phone.device)
    assert until(lambda: h in rig.relay.rooms[rig.room].devices)
    assert until(lambda: not rig.relay.rooms[rig.room].pairing)
    rig.reconnect(phone)
    phone.send({"k": "req", "id": "r1", "method": "GET", "path": "/api/state"})
    res = phone.recv()
    assert res["k"] == "res" and res["id"] == "r1" and res["data"] == {"path": "/api/state"}
    assert rig.router.calls[0][0] == phone.device and rig.router.calls[0][1] == "full"
    assert until(lambda: rig.client.status()["phones"] == 1)
    phone.send({"k": "paired"})
    assert phone.recv()["state"] == "paired"
    phone.ws.close()
    assert until(lambda: phone.device in rig.router.closed_for)
    assert until(lambda: rig.client.status()["phones"] == 0)


def test_a_wrong_pairing_code_pairs_nothing(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    p = rig.devices.start_app_pairing()
    h = relay_client.hash_id(p["token"])
    assert until(lambda: rig.relay.rooms.get(rig.room) and h in rig.relay.rooms[rig.room].pairing)
    phone = AppPhone(rig.relay, rig.room, rig.devices.pc_public()).open(role="pair", pair=p["token"])
    rig.phones.append(phone)
    phone.send({"k": "pair", "code": "WRONGCODE1", "name": "x"}, pairing=True)
    assert phone.recv()["why"] == "refused"
    assert [x["claimed"] for x in rig.devices.pending()] == [False]


def test_a_device_below_full_is_not_let_in(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    phone, _ = rig.pair(level="start")
    assert phone.recv()["level"] == "start"
    phone.ws.close()
    time.sleep(0.3)
    with pytest.raises(ConnectionClosed) as e:
        connect(rig.relay.ws_url(rig.room, role="phone", device=phone.device), proxy=None).recv(timeout=5)
    assert e.value.rcvd.code == 4003


def test_a_replayed_or_old_message_is_refused(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    phone, _ = rig.pair()
    phone.recv()
    rig.reconnect(phone)
    box = b64(phone.box({"k": "req", "id": "a", "method": "GET", "path": "/one"}))
    phone.ws.send(json.dumps({"t": "msg", "box": box}))
    assert phone.recv()["id"] == "a"
    phone.ws.send(json.dumps({"t": "msg", "box": box}))                               # the same box again
    phone.send({"k": "req", "id": "b", "method": "GET", "path": "/two"}, n=1)         # a counter already used
    phone.send({"k": "req", "id": "c", "method": "GET", "path": "/three"}, n=phone.n + 5, t=time.time() - 600)   # too old
    phone.send({"k": "req", "id": "d", "method": "GET", "path": "/four"}, n=phone.n + 6)
    assert phone.recv()["id"] == "d"                    # in order: the three before it were dropped
    assert [c[2]["id"] for c in rig.router.calls] == ["a", "d"]
    assert rig.devices.get(phone.device)["fails"] == 0   # replays are not unseal failures
    phone.send({"k": "req", "id": "e", "method": "GET", "path": "/five"}, n=phone.n)  # lower than the last
    phone.send({"k": "req", "id": "f", "method": "GET", "path": "/six"}, n=phone.n + 10)
    assert phone.recv()["id"] == "f"
    assert [c[2]["id"] for c in rig.router.calls] == ["a", "d", "f"]


def test_accept_counter_rules(tmp_path):
    d = Devices(tmp_path, crypt=lambda data, protect: data)
    p = d.start_app_pairing()
    assert d.accept_counter(p["id"], 0) and d.accept_counter(p["id"], 5)
    assert not d.accept_counter(p["id"], 5) and not d.accept_counter(p["id"], 4)
    assert not d.accept_counter(p["id"], True) and not d.accept_counter(p["id"], "9") and not d.accept_counter(p["id"], 1.5)
    assert not d.accept_counter("nobody", 1)
    assert p["token"] and d.app_pairings() == {p["token"]: p["id"]}


def test_wrong_boxes_count_toward_the_lock_and_the_phone_is_told(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    phone, _ = rig.pair()
    phone.recv()
    rig.reconnect(phone)
    assert until(lambda: rig.client.status()["phones"] == 1)
    for i in range(devices_module.MAX_UNSEAL_FAILS):
        phone.ws.send(json.dumps({"t": "msg", "box": b64(bytes([i]) * 80)}))
    assert until(lambda: rig.devices.get(phone.device)["locked_until"])
    bye = phone.recv()
    assert bye == {"n": bye["n"], "e": bye["e"], "k": "bye", "why": "locked"}
    with pytest.raises(ConnectionClosed):
        phone.recv(5)
    assert until(lambda: relay_client.hash_id(phone.device) not in rig.relay.rooms[rig.room].devices)
    assert rig.router.calls == []


def test_removing_a_device_says_bye_and_the_relay_closes_the_phone_within_five_seconds(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    phone, _ = rig.pair()
    phone.recv()
    rig.reconnect(phone)
    assert until(lambda: rig.client.status()["phones"] == 1)
    started = time.monotonic()
    assert rig.devices.remove(phone.device)
    bye = phone.recv()
    assert bye["k"] == "bye" and bye["why"] == "unpaired"
    with pytest.raises(ConnectionClosed) as e:
        phone.recv(5)
    assert e.value.rcvd.code == 4003
    assert time.monotonic() - started < 5
    assert until(lambda: phone.device in rig.router.closed_for)
    h = relay_client.hash_id(phone.device)
    assert h not in rig.relay.rooms[rig.room].devices


def test_lowering_the_level_cuts_the_phone_off(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    phone, _ = rig.pair()
    phone.recv()
    rig.reconnect(phone)
    assert until(lambda: rig.client.status()["phones"] == 1)
    rig.devices.update(phone.device, level="answer")
    assert phone.recv()["why"] == "level"
    with pytest.raises(ConnectionClosed):
        phone.recv(5)


def test_a_declined_pairing_tells_the_phone(rig):
    rig.client.start()
    assert until(lambda: rig.client.status()["connected"])
    p = rig.devices.start_app_pairing()
    h = relay_client.hash_id(p["token"])
    assert until(lambda: rig.relay.rooms.get(rig.room) and h in rig.relay.rooms[rig.room].pairing)
    phone = AppPhone(rig.relay, rig.room, rig.devices.pc_public()).open(role="pair", pair=p["token"])
    rig.phones.append(phone)
    phone.send({"k": "pair", "code": p["code"], "name": "x"}, pairing=True)
    assert phone.recv()["state"] == "waiting"
    assert rig.devices.decline(p["id"])
    assert phone.recv() ["why"] == "declined"


# ---- the routes --------------------------------------------------------------------------------

def test_the_app_routes(make, monkeypatch):
    stub = types.ModuleType("cuse.app.phone_router")
    stub.Router = StubRouter
    monkeypatch.setitem(sys.modules, "cuse.app.phone_router", stub)
    monkeypatch.setattr(relay_client, "_org_allows", lambda: True)
    c = make()
    with FakeRelay() as relay:
        status, body, _ = c.call("GET", "/api/devices/app")
        assert status == 200 and body["on"] is False and body["connected"] is False and len(body["room"]) == 32
        for bad in ("http://example.com", "https://x.dev/a/b", "nonsense"):
            assert c.call("PUT", "/api/devices/app", {"relay": bad})[0] == 400
        assert c.call("PUT", "/api/devices/app", {"on": "yes"})[0] == 400
        assert c.call("POST", "/api/devices/app/pair")[0] == 409                  # not on yet
        assert c.call("PUT", "/api/devices/app", {"on": True})[0] == 409          # no relay address yet
        status, body, _ = c.call("PUT", "/api/devices/app", {"relay": relay.url, "on": True})
        assert status == 200, body
        assert until(lambda: c.call("GET", "/api/devices/app")[1]["connected"])
        status, p, _ = c.call("POST", "/api/devices/app/pair")
        assert status == 200 and p["link"].startswith("cuse://pair#") and len(p["code"]) == 10
        data = json.loads(unb64(p["link"].split("#", 1)[1]))
        assert data["v"] == 2 and data["r"] == relay.url and data["m"] == body["room"] and data["c"] == p["code"]
        assert data["k"] == b64(c.app.devices.pc_public()) and data["p"]
        assert p["expires"] > time.time()
        assert [x["app"] for x in c.call("GET", "/api/devices")[1]["pending"]] == [True]
        assert "full" in c.call("GET", "/api/devices")[1]["levels"]
        # the app pairing is confirmed with the existing route, at the Full level
        h = relay_client.hash_id(data["p"])
        assert until(lambda: h in relay.rooms[body["room"]].pairing)
        phone = AppPhone(relay, body["room"], c.app.devices.pc_public()).open(role="pair", pair=data["p"])
        phone.send({"k": "pair", "code": p["code"], "name": "Pixel"}, pairing=True)
        assert phone.recv()["state"] == "waiting"
        status, rec, _ = c.call("POST", f"/api/devices/pairing/{p['id']}/confirm", {"level": "full", "check": phone.check})
        assert status == 200 and rec["level"] == "full"
        assert phone.recv()["state"] == "paired"
        phone.ws.close()
        assert c.call("PUT", "/api/devices/app", {"on": False})[1]["connected"] is False
        assert until(lambda: not relay.pc_connected(body["room"]))
