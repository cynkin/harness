"""The phone remote (docs/designs/mobile.md steps 1-2, reach.md 1): pairing, sealing, levels, the
phone password, and what the remote listener refuses. Everything on 127.0.0.1."""
import http.client
import json
import socket
import threading
import time

import pytest

from cuse.app import devices as devices_module
from cuse.app import remote as remote_module
from cuse.app import seal
from cuse.app.devices import b64, unb64
from cuse.app.server import App, serve, shutdown
from cuse.types import Decision
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_app_server import Client
from tests.harness.test_loop import PLAN, done, reply


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class KindGate:
    """Asks for "act" with the given decision kind; everything else is allowed."""

    def __init__(self, kind):
        self.kind = kind

    def check(self, tool, args, ctx):
        if tool.name == "act":
            return Decision("ask", self.kind, "it does the thing")
        return Decision("allow", "", "fine")


class Phone:
    """A paired phone as the server sees one: its own key pair, sealed bodies, the device header."""

    def __init__(self, port, pc_public: bytes):
        self.port = port
        self.sk, self.pk = seal.keypair()
        self.key = seal.box_key(self.sk, pc_public)
        self.device = None
        self.last_t = 0.0

    def now(self) -> float:
        self.last_t = max(time.time() * 1000, self.last_t + 1)
        return self.last_t

    @property
    def check(self) -> str:
        """What the person types at the PC: the first four characters of the phone's fingerprint."""
        return devices_module.fingerprint(self.pk).replace(" ", "")[:4]

    def raw(self, method, path, body=b"", headers=None):
        """(status, body) or None when the server closed the connection without any response."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
        h = {"Content-Type": "application/octet-stream", **(headers or {})}
        try:
            conn.request(method, path, body=body, headers=h)
            r = conn.getresponse()
            return r.status, r.read()
        except (http.client.RemoteDisconnected, ConnectionResetError, ConnectionAbortedError, http.client.BadStatusLine):
            return None
        finally:
            conn.close()

    def box(self, msg: dict, key=None) -> bytes:
        return seal.seal(key or self.key, json.dumps(msg).encode())

    def reply(self, got, sent: bytes, key=None):
        if got is None:
            return None
        status, body = got
        assert status == 200
        msg = json.loads(seal.open_box(key or self.key, body))
        assert msg["re"] == b64(sent[:24])
        return msg

    def pair(self, code, name="Pixel 8"):
        sent = self.box({"op": "pair", "code": code, "name": name, "t": time.time() * 1000})
        msg = self.reply(self.raw("POST", "/r/pair", sent, {"X-Cuse-Key": b64(self.pk)}), sent)
        if msg is not None:
            self.device = msg["data"]["device"]
        return msg

    def call(self, op, args=None, t=None, device=None):
        sent = self.box({"op": op, "args": args or {}, "t": self.now() if t is None else t})
        return self.reply(self.raw("POST", "/r/api", sent, {"X-Cuse-Device": device or self.device}), sent)


@pytest.fixture(autouse=True)
def fast_password(monkeypatch):
    """The real costs (600k PBKDF2, 64 MiB Argon2id) are for the owner; the tests use small ones."""
    monkeypatch.setattr(devices_module, "PHONE_ITERATIONS", 1000)
    monkeypatch.setattr(devices_module, "ARGON2", {"time_cost": 1, "memory_cost": 64, "parallelism": 1})


@pytest.fixture
def make(tmp_path):
    made = []

    def start(*scripts, gate=None, wait_seconds=25.0):
        h = Harness(tmp_path, *scripts, gate=gate)
        app = App(h.runs, h.hub, token="t0ken", dev=True, ui=tmp_path)
        srv = serve(app)
        made.append((app, srv))
        r = remote_module.for_app(app)
        r.wait_seconds = wait_seconds
        app.devices.set_remote(bind="127.0.0.1", port=free_port())
        c = Client(app.port, app.token)
        status, body, _ = c.call("PUT", "/api/devices/remote", {"on": True})
        assert status == 200 and body["remote"]["running"], body
        c.h, c.app, c.remote, c.rport = h, app, r, app.devices.remote_settings()["port"]
        return c
    yield start
    for app, srv in made:
        shutdown(app, srv, wait=2)


def paired(c, level="answer", name="Pixel 8"):
    """A phone paired and confirmed at the PC."""
    status, p, _ = c.call("POST", "/api/devices/pair")
    assert status == 200
    phone = Phone(c.rport, c.app.devices.pc_public())
    assert phone.pair(p["code"], name)["ok"]
    status, rec, _ = c.call("POST", f"/api/devices/pairing/{phone.device}/confirm", {"level": level, "check": phone.check})
    assert status == 200, rec
    return phone


def pairing_code(link: str) -> dict:
    return json.loads(unb64(link.split("#pair=", 1)[1]))


# ---- the box itself ----------------------------------------------------------------------------

def test_box_matches_nacl_and_round_trips():
    # RFC 7748's Alice and Bob; HSalsa20 of their shared secret is NaCl's "firstkey".
    alice = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
    bob_pk = bytes.fromhex("de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f")
    key = seal.box_key(alice, bob_pk)
    assert key.hex() == "1b27556473e985d462cd51197a9a46c76009549eac6474f206c4ee0844f68389"
    nonce = bytes.fromhex("69696ee955b62b73cd62bda875fc73d68219e0036b7a0b37")
    msg = bytes((i * 7 + 3) & 255 for i in range(200))
    box = seal.seal(key, msg, nonce)
    # Computed with the vendored @noble/ciphers 1.3.0 (mobile/vendor), the phone's own code.
    assert box[24:].hex().startswith("70cca9740c13fe6a7f70bacb5c5074ae339475426bcfcd9236c00afc8e491fd9")
    assert box[24:].hex().endswith("8eb89e90d7e2fa")
    assert seal.open_box(key, box) == msg
    for bad in (box[:-1] + bytes([box[-1] ^ 1]), box[:30], b"", bytes(24) + box[24:]):
        with pytest.raises(seal.SealError):
            seal.open_box(key, bad)
    with pytest.raises(seal.SealError):
        seal.box_key(alice, bytes(32))              # a small-order key: all-zero shared secret


def test_box_agrees_with_pynacl_when_installed():
    nacl = pytest.importorskip("nacl.bindings")
    sk, pk = seal.keypair()
    sk2, pk2 = seal.keypair()
    key = seal.box_key(sk, pk2)
    assert key == nacl.crypto_box_beforenm(pk2, sk)
    nonce = bytes(range(24))
    assert seal.seal(key, b"hello", nonce)[24:] == nacl.crypto_box_afternm(b"hello", nonce, key)


def test_phone_javascript_seals_what_the_pc_opens(tmp_path):
    """mobile/crypto.js (WebCrypto X25519 + vendored noble) against seal.py, run under node."""
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    crypto_js = (Path(__file__).resolve().parents[2] / "mobile" / "crypto.js").as_uri()
    pc_sk, pc_pk = seal.keypair()
    script = tmp_path / "t.mjs"
    script.write_text(f"""
import {{ newKeys, boxKey, seal, open, b64, unb64, phoneHash }} from '{crypto_js}';
const k = await newKeys();
const key = await boxKey(k.priv, unb64('{b64(pc_pk)}'));
const box = seal(key, 'from the phone');
const h = await phoneHash('correct horse', '{b64(b"0123456789abcdef")}', 1000);
console.log(JSON.stringify({{ pub: b64(k.pub), box: b64(box), h: b64(h) }}));
""", encoding="utf-8")
    out = json.loads(subprocess.run([node, str(script)], capture_output=True, text=True, timeout=60, check=True).stdout)
    key = seal.box_key(pc_sk, unb64(out["pub"]))
    assert seal.open_box(key, unb64(out["box"])) == b"from the phone"
    assert unb64(out["h"]) == devices_module.phone_hash("correct horse", b"0123456789abcdef", 1000)


def test_the_phone_app_pairs_and_talks_to_the_listener(make, tmp_path):
    """mobile/client.js (the PWA's own code, under node) against the live remote listener."""
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    c = make()
    p = c.call("POST", "/api/devices/pair")[1]
    client_js = (Path(__file__).resolve().parents[2] / "mobile" / "client.js").as_uri()
    script = tmp_path / "phone.mjs"
    script.write_text(f"""
import {{ newKeys, fingerprint }} from '{client_js.replace("client.js", "crypto.js")}';
import {{ claim, readPairing, Remote }} from '{client_js}';
const base = 'http://127.0.0.1:{c.rport}/';
const p = readPairing({json.dumps(p["link"])});
const keys = await newKeys();
const mine = await fingerprint(keys.pub);
const got = await claim(base, p.k, p.c, 'Node phone', keys);
console.log(JSON.stringify({{ device: got.device, fingerprint: got.fingerprint, mine }}));
const r = new Remote(base, got.device, got.key);
for (let i = 0; i < 100; i++) {{
  const s = await r.call('paired');
  if (s.state === 'paired') break;
  await new Promise((ok) => setTimeout(ok, 100));
}}
const hello = await r.call('hello');
let refused = '';
try {{ await r.call('settings'); }} catch (e) {{ refused = e.message; }}
console.log(JSON.stringify({{ hello, refused }}));
""", encoding="utf-8")
    proc = subprocess.Popen([node, str(script)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        first = json.loads(proc.stdout.readline())
        assert first["mine"] == first["fingerprint"]          # the phone's own sum is the PC's
        pending = c.call("GET", "/api/devices")[1]["pending"]
        assert pending[0]["name"] == "Node phone"
        check = first["mine"].replace(" ", "")[:4]
        assert c.call("POST", f"/api/devices/pairing/{first['device']}/confirm", {"level": "watch", "check": check})[0] == 200
        out, err = proc.communicate(timeout=60)
    finally:
        proc.kill()
    last = json.loads(out.strip().splitlines()[-1])
    assert last["hello"]["name"] == "Node phone" and last["hello"]["level"] == "watch", err
    assert "not something a phone can do" in last["refused"]


# ---- where it listens --------------------------------------------------------------------------

def test_bind_refuses_anything_but_loopback_or_the_tailscale_adapter():
    fake = {"Wi-Fi": ["192.168.1.8"], "Tailscale": ["100.101.102.13"], "ISP": ["100.70.0.5"]}
    assert remote_module.check_bind("127.0.0.1", fake) == "127.0.0.1"
    assert remote_module.check_bind("100.101.102.13", fake) == "100.101.102.13"
    for bad in ("0.0.0.0", "", "localhost", "::", "::1", "192.168.1.8", "10.0.0.2", "172.16.0.1", "127.0.0.2",
                "100.70.0.5",        # carrier NAT on another adapter
                "100.101.102.14",     # not on this PC
                "8.8.8.8", "fd7a:115c:a1e0::1"):
        with pytest.raises(ValueError):
            remote_module.check_bind(bad, fake)


def test_the_desktop_refuses_a_bind_to_all_addresses(make):
    c = make()
    for bad in ("0.0.0.0", "192.168.1.8"):
        status, body, _ = c.call("PUT", "/api/devices/remote", {"bind": bad, "on": True})
        assert status == 400, body
    assert c.app.devices.remote_settings()["bind"] == "127.0.0.1"
    assert c.call("PUT", "/api/devices/remote", {"port": 80})[0] == 400


def test_remote_is_off_by_default_and_turns_off(make, tmp_path):
    d = devices_module.Devices(tmp_path / "fresh")
    assert d.remote_settings()["on"] is False
    c = make()
    port = c.rport
    assert Phone(port, c.app.devices.pc_public()).raw("GET", "/")[0] == 200
    status, body, _ = c.call("PUT", "/api/devices/remote", {"on": False})
    assert status == 200 and not body["remote"]["running"]
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()


# ---- pairing -----------------------------------------------------------------------------------

def test_pairing_flow(make):
    c = make()
    assert c.call("GET", "/api/devices")[1]["devices"] == []
    status, p, _ = c.call("POST", "/api/devices/pair")
    assert status == 200 and p["expires_in"] == 120
    link = pairing_code(p["link"])
    assert p["link"].startswith(f"http://127.0.0.1:{c.rport}/#pair=")
    assert link == {"v": 1, "k": b64(c.app.devices.pc_public()), "c": p["code"]}
    phone = Phone(c.rport, unb64(link["k"]))
    msg = phone.pair(link["c"])
    assert msg["ok"] and msg["data"]["fingerprint"] == devices_module.fingerprint(phone.pk)
    # Waiting for the person: the only question a pending phone may ask.
    assert phone.call("paired")["data"] == {"state": "waiting"}
    assert phone.call("sessions") is None
    pending = c.call("GET", "/api/devices")[1]["pending"]
    assert [(x["name"], x["claimed"], x["contested"]) for x in pending] == [("Pixel 8", True, False)]
    assert "fingerprint" not in pending[0]                      # the person types it from the phone
    status, body, _ = c.call("POST", f"/api/devices/pairing/{phone.device}/confirm", {"level": "answer", "check": "ZZZZ"})
    assert status == 400 and "first four" in body["error"]
    status, rec, _ = c.call("POST", f"/api/devices/pairing/{phone.device}/confirm",
                            {"level": "answer", "check": phone.check.lower()})
    assert status == 200 and rec["name"] == "Pixel 8" and rec["level"] == "answer" and rec["password"]["set"] is False
    assert phone.call("paired")["data"] == {"state": "paired", "level": "answer"}
    hello = phone.call("hello")["data"]
    assert hello["level"] == "answer" and hello["password"] == {"set": False}
    assert [d["name"] for d in c.call("GET", "/api/devices")[1]["devices"]] == ["Pixel 8"]
    # The file is DPAPI-sealed: no name or key in clear; it reloads.
    raw = (c.app.devices.root / "devices.dat").read_bytes()
    assert b"Pixel" not in raw and b64(phone.pk).encode() not in raw
    again = devices_module.Devices(c.app.devices.root)
    assert again.pc_public() == c.app.devices.pc_public() and again.get(phone.device)["name"] == "Pixel 8"
    log = c.call("GET", "/api/devices/log")[1]
    assert any(e["action"] == "paired" and e["name"] == "Pixel 8" for e in log)
    assert any(e["action"] == "connected" and e["name"] == "Pixel 8" for e in log)


def test_a_code_runs_out_and_five_wrong_codes_cancel_pairing(make, monkeypatch):
    c = make()
    p = c.call("POST", "/api/devices/pair")[1]
    phone = Phone(c.rport, c.app.devices.pc_public())
    now = [time.time()]
    monkeypatch.setattr(c.app.devices, "clock", lambda: now[0])
    now[0] += 121
    assert phone.pair(p["code"]) is None
    monkeypatch.setattr(c.app.devices, "clock", time.time)
    p = c.call("POST", "/api/devices/pair")[1]
    for _ in range(5):
        assert Phone(c.rport, c.app.devices.pc_public()).pair("WRONGCODE1") is None
    assert phone.pair(p["code"]) is None            # cancelled by the five wrong tries
    assert c.call("GET", "/api/devices")[1]["pending"] == []


def test_a_declined_phone_gets_nothing(make):
    c = make()
    p = c.call("POST", "/api/devices/pair")[1]
    phone = Phone(c.rport, c.app.devices.pc_public())
    phone.pair(p["code"])
    assert c.call("DELETE", f"/api/devices/pairing/{phone.device}")[0] == 200
    assert phone.call("paired") is None
    assert c.call("POST", f"/api/devices/pairing/{phone.device}/confirm", {})[0] == 404


def test_pairing_needs_remote_on(make):
    c = make()
    c.call("PUT", "/api/devices/remote", {"on": False})
    assert c.call("POST", "/api/devices/pair")[0] == 409


# ---- sealed requests ---------------------------------------------------------------------------

def test_sealed_round_trip_and_sessions(make):
    c = make([reply(PLAN), reply(("echo", {"text": "hi"})), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "say hi"})[1]["id"]
    c.h.finished(sid)
    phone = paired(c)
    rows = phone.call("sessions")["data"]
    assert rows[0]["id"] == sid and rows[0]["goal"] == "say hi" and rows[0]["status"] == "done"
    assert "folder" not in rows[0] and "workdir" not in rows[0]
    ev = phone.call("events", {"session": sid, "after": -1})["data"]
    assert ev["events"][0]["type"] == "start" and ev["status"] == "done" and ev["pending"] == []
    bad = phone.call("events", {"session": "../../etc", "after": -1})
    assert bad["ok"] is False and "No such session" in bad["error"]


def test_wrong_or_missing_key_gets_nothing_not_even_an_error(make):
    c = make()
    phone = paired(c)
    stranger = Phone(c.rport, c.app.devices.pc_public())       # never paired: another key
    sent = stranger.box({"op": "hello", "t": time.time() * 1000})
    assert stranger.raw("POST", "/r/api", sent, {"X-Cuse-Device": phone.device}) is None      # wrong key
    assert stranger.raw("POST", "/r/api", sent, {"X-Cuse-Device": "d0000000000000000"}) is None
    assert stranger.raw("POST", "/r/api", sent) is None                                       # no device id
    assert stranger.raw("POST", "/r/api", b"", {"X-Cuse-Device": phone.device}) is None
    assert stranger.raw("POST", "/r/pair", sent, {"X-Cuse-Key": "nope"}) is None
    # Not one byte comes back: read the raw socket.
    s = socket.create_connection(("127.0.0.1", c.rport), timeout=5)
    s.sendall(b"POST /r/api HTTP/1.1\r\nHost: x\r\nX-Cuse-Device: " + phone.device.encode()
              + b"\r\nContent-Length: " + str(len(sent)).encode() + b"\r\n\r\n" + sent)
    data = b""
    try:
        while chunk := s.recv(4096):
            data += chunk
    except (ConnectionResetError, ConnectionAbortedError):
        pass
    s.close()
    assert data == b""
    # Stale and replayed messages get nothing too, without counting against the phone.
    assert phone.call("hello", t=time.time() * 1000 - 10 * 60 * 1000) is None
    sent = phone.box({"op": "hello", "t": phone.now()})
    assert phone.reply(phone.raw("POST", "/r/api", sent, {"X-Cuse-Device": phone.device}), sent)["ok"]
    assert phone.raw("POST", "/r/api", sent, {"X-Cuse-Device": phone.device}) is None      # the same box again
    assert phone.call("hello")["ok"]


def test_five_boxes_that_do_not_open_lock_the_device(make):
    c = make()
    phone = paired(c)
    wrong = seal.box_key(*[seal.keypair()[0], c.app.devices.pc_public()])
    for i in range(5):
        sent = phone.box({"op": "hello", "t": phone.now()}, key=wrong)
        assert phone.raw("POST", "/r/api", sent, {"X-Cuse-Device": phone.device}) is None
        if i == 3:
            assert c.call("GET", "/api/devices")[1]["devices"][0]["locked"] is False
    assert phone.call("hello") is None                                  # the right key does not help for now
    dev = c.call("GET", "/api/devices")[1]["devices"][0]
    assert dev["locked"] is True and dev["locked_until"] - time.time() == pytest.approx(60, abs=5)
    assert any("locked" in e["action"] for e in c.call("GET", "/api/devices/log")[1])
    # A back-off, not a lock for ever: after a minute it answers again; the next lockout is twice as long.
    now = [time.time() + 61]
    c.app.devices.clock = lambda: now[0]
    assert phone.call("hello")["ok"]
    rec = c.app.devices.data["devices"][phone.device]
    assert rec["lockouts"] == 0                                         # a good box after it starts over
    rec["lockouts"] = 1
    for _ in range(5):
        phone.raw("POST", "/r/api", phone.box({"op": "hello", "t": phone.now()}, key=wrong), {"X-Cuse-Device": phone.device})
    assert rec["locked_until"] - now[0] == pytest.approx(120, abs=1)
    rec["lockouts"] = 30
    rec["fails"] = 4
    c.app.devices.note_unseal_failure(phone.device)
    assert rec["locked_until"] - now[0] == pytest.approx(3600, abs=1)   # at most an hour


def test_a_good_box_resets_the_count(make):
    c = make()
    phone = paired(c)
    wrong = seal.box_key(seal.keypair()[0], c.app.devices.pc_public())
    for round_ in range(2):
        for _ in range(4):
            phone.raw("POST", "/r/api", phone.box({"op": "hello", "t": phone.now()}, key=wrong),
                      {"X-Cuse-Device": phone.device})
        assert phone.call("hello")["ok"]
    assert c.call("GET", "/api/devices")[1]["devices"][0]["locked"] is False


def test_unpairing_cuts_a_waiting_phone_off_within_five_seconds(make):
    c = make()
    phone = paired(c)
    cursor = phone.call("wait", {"cursor": -1})["data"]["cursor"]
    got = {}

    def waiting():
        got["reply"] = phone.call("wait", {"cursor": cursor})
        got["at"] = time.monotonic()
    th = threading.Thread(target=waiting)
    th.start()
    time.sleep(0.7)
    removed = time.monotonic()
    assert c.call("DELETE", f"/api/devices/{phone.device}")[0] == 200
    th.join(10)
    assert got["reply"] is None and got["at"] - removed < 5.0
    assert phone.call("hello") is None
    assert c.call("GET", "/api/devices")[1]["devices"] == []


def test_the_wait_carries_requests_without_always(make):
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=KindGate("message"))
    phone = paired(c)
    cursor = phone.call("wait", {"cursor": -1})["data"]["cursor"]
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    seen = []

    def got_request():
        nonlocal cursor
        data = phone.call("wait", {"cursor": cursor})["data"]
        cursor = data["cursor"]
        seen.extend(data["messages"])
        return next((m["request"] for m in seen if m["type"] == "request" and m["session"] == sid), None)
    req = wait_for(got_request, 10)
    assert req["always"] is False and req["answers"] == ["once", "session", "no"] and req["needs_password"] is False
    assert phone.call("answer", {"request": req["id"], "answer": "once"})["ok"]
    c.h.finished(sid)
    act = [e for e in c.h.runs.events(sid) if e["type"] == "tool" and e["name"] == "act"][0]
    assert act["ok"] is True


# ---- levels and what is never reachable -----------------------------------------------------------

def test_the_watch_level_cannot_answer_or_stop(make):
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())], gate=KindGate("message"))
    phone = paired(c, level="watch")
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    req = wait_for(lambda: c.h.runs.requests.pending(sid), 10)[0]
    for op, args in (("answer", {"request": req["id"], "answer": "once"}), ("stop", {"session": sid}),
                     ("message", {"session": sid, "text": "hi"}), ("pause", {"session": sid})):
        out = phone.call(op, args)
        assert out["ok"] is False and "level" in out["error"], op
    assert c.h.runs.requests.body(req["id"]) is not None                # still open
    assert phone.call("start", {"goal": "x"})["ok"] is False            # Start is not in this version
    c.call("POST", f"/api/requests/{req['id']}", {"answer": "no"})
    c.h.finished(sid)


def test_desktop_routes_are_not_on_the_remote_listener(make):
    c = make()
    phone = paired(c)
    for method, path in [("GET", "/api/state"), ("GET", "/api/sessions"), ("GET", "/api/devices"),
                         ("GET", "/api/settings"), ("GET", "/api/policy"), ("GET", "/api/hooks"), ("GET", "/api/mcp"),
                         ("GET", "/api/stream?token=t0ken"), ("GET", "/api/sign_ins"), ("GET", "/index.html/../../x")]:
        got = phone.raw(method, path, headers={"X-Cuse-Token": "t0ken"})
        assert got == (404, b""), (path, got)
    for method, path in [("POST", "/api/sessions"), ("PUT", "/api/settings"), ("PUT", "/api/keys/deepseek"),
                         ("DELETE", "/api/devices/" + phone.device), ("PUT", "/api/devices/remote"),
                         ("POST", "/api/devices/pair"), ("POST", "/r/other"), ("OPTIONS", "/r/api")]:
        assert phone.raw(method, path, b"{}", {"X-Cuse-Token": "t0ken"}) is None, path
    for op in ("settings", "keys", "policy", "hooks", "mcp", "devices", "pair", "_op_hello", "__init__"):
        out = phone.call(op)
        assert out["ok"] is False, op
    # The PWA's own files are served, with no data in them.
    status, body = phone.raw("GET", "/")
    assert status == 200 and b"<title>cuse</title>" in body
    assert phone.raw("GET", "/vendor/noble-ciphers/salsa.js")[0] == 200
    assert c.call("GET", "/api/devices")[1]["devices"][0]["locked"] is False


# ---- approvals from the phone --------------------------------------------------------------------

def _open_request(c, kind):
    sid = c.call("POST", "/api/sessions", {"goal": "act"})[1]["id"]
    req = wait_for(lambda: c.h.runs.requests.pending(sid), 10)[0]
    assert req["decision"] == kind
    return sid, req


def _act_ok(c, sid):
    c.h.finished(sid)
    return [e for e in c.h.runs.events(sid) if e["type"] == "tool" and e["name"] == "act"][0]["ok"]


def _proof(c, phone, password):
    info = phone.call("hello")["data"]["password"]
    return b64(devices_module.phone_hash(password, unb64(info["salt"]), info["iterations"]))


def test_a_risky_kind_is_refused_without_a_password_and_allowed_with_the_right_proof(make):
    c = make([reply(PLAN), reply(("act", {"text": "buy"})), reply(done())], gate=KindGate("purchase"))
    phone = paired(c)
    sid, req = _open_request(c, "purchase")
    shown = phone.call("events", {"session": sid, "after": -1})["data"]["pending"][0]
    assert shown["needs_password"] is True and shown["pc_only"] is True and shown["always"] is False
    out = phone.call("answer", {"request": req["id"], "answer": "once"})
    assert out["ok"] is False and "phone password" in out["error"]
    assert c.h.runs.requests.body(req["id"]) is not None
    assert c.call("PUT", f"/api/devices/{phone.device}/password", {"password": "short"})[0] == 400
    assert c.call("PUT", f"/api/devices/{phone.device}/password", {"password": "correct horse"})[0] == 200
    assert phone.call("events", {"session": sid, "after": -1})["data"]["pending"][0]["pc_only"] is False
    out = phone.call("answer", {"request": req["id"], "answer": "once"})                     # no proof
    assert out["ok"] is False and "Wrong phone password" in out["error"]
    out = phone.call("answer", {"request": req["id"], "answer": "once", "proof": _proof(c, phone, "correct horse")})
    assert out["ok"] is True, out
    assert _act_ok(c, sid) is True
    dev = c.call("GET", "/api/devices")[1]["devices"][0]
    assert dev["password"] == {"set": True, "locked": False, "fails": 0}            # a right one resets the count
    assert any(e["action"] == "answered once" and e["name"] == "Pixel 8" for e in c.call("GET", "/api/devices/log")[1])


def test_wrong_proofs_are_counted_and_lock_at_five(make):
    c = make([reply(PLAN), reply(("act", {"text": "rm"})), reply(done())], gate=KindGate("system"))
    phone = paired(c)
    c.call("PUT", f"/api/devices/{phone.device}/password", {"password": "correct horse"})
    sid, req = _open_request(c, "system")
    for i in range(5):
        out = phone.call("answer", {"request": req["id"], "answer": "once", "proof": _proof(c, phone, f"wrong {i}")})
        assert out["ok"] is False and "Wrong phone password" in out["error"]
    assert "now off" in out["error"]
    dev = c.call("GET", "/api/devices")[1]["devices"][0]
    assert dev["password"]["locked"] is True and dev["password"]["fails"] == 5
    out = phone.call("answer", {"request": req["id"], "answer": "once", "proof": _proof(c, phone, "correct horse")})
    assert out["ok"] is False and "Five wrong passwords" in out["error"]
    assert phone.call("hello")["ok"]                                    # the phone itself is not locked
    assert c.call("POST", f"/api/devices/{phone.device}/password/unlock")[0] == 200
    out = phone.call("answer", {"request": req["id"], "answer": "once", "proof": _proof(c, phone, "correct horse")})
    assert out["ok"] is True
    assert _act_ok(c, sid) is True


def test_always_is_never_taken_from_a_phone_and_no_is_always_taken(make):
    c = make([reply(PLAN), reply(("act", {"text": "go"})), reply(done())],
             [reply(PLAN), reply(("act", {"text": "buy"})), reply(done())], gate=KindGate("message"))
    phone = paired(c)
    sid, req = _open_request(c, "message")
    out = phone.call("answer", {"request": req["id"], "answer": "always"})
    assert out["ok"] is False and "Always" in out["error"]
    assert c.h.runs.requests.body(req["id"]) is not None
    assert phone.call("answer", {"request": req["id"], "answer": "maybe"})["ok"] is False
    assert phone.call("answer", {"request": req["id"], "answer": "once"})["ok"] is True
    assert _act_ok(c, sid) is True
    # A risky one: "no" needs no password.
    c.h.gate.kind = "purchase"
    sid, req = _open_request(c, "purchase")
    assert phone.call("answer", {"request": req["id"], "answer": "no"})["ok"] is True
    assert _act_ok(c, sid) is False
    assert any(e["action"] == "refused: always" for e in c.call("GET", "/api/devices/log")[1])


def test_a_kind_switched_off_stays_at_the_pc_even_with_the_password(make):
    c = make([reply(PLAN), reply(("act", {"text": "buy"})), reply(done())], gate=KindGate("purchase"))
    phone = paired(c)
    c.call("PUT", f"/api/devices/{phone.device}/password", {"password": "correct horse"})
    assert c.call("PUT", f"/api/devices/{phone.device}", {"kinds": {"purchase": False}})[0] == 200
    sid, req = _open_request(c, "purchase")
    out = phone.call("answer", {"request": req["id"], "answer": "once", "proof": _proof(c, phone, "correct horse")})
    assert out["ok"] is False and "only at the PC" in out["error"]
    c.call("POST", f"/api/requests/{req['id']}", {"answer": "no"})
    c.h.finished(sid)


def test_kinds_ranked_above_a_risky_one_need_the_password():
    assert remote_module.needs_password("purchase") == ["purchase"]
    assert remote_module.needs_password("message") == []
    assert remote_module.needs_password("download") == []
    assert set(remote_module.needs_password("delete")) == set(devices_module.RISKY)       # may hide a purchase
    assert set(remote_module.needs_password("install")) == set(devices_module.RISKY)
    assert set(remote_module.needs_password("not-a-kind")) == set(devices_module.RISKY)
    for kind in ("from_content", "private_read", "outside_read"):
        assert set(remote_module.needs_password(kind)) == set(devices_module.RISKY), kind


def test_notes_pause_and_stop_from_the_phone(make):
    from tests.harness.test_app_runs import blocking
    gate_open = threading.Event()
    c = make([reply(PLAN), blocking(gate_open), reply(done())])
    phone = paired(c)
    sid = c.call("POST", "/api/sessions", {"goal": "wait a bit"})[1]["id"]
    wait_for(lambda: c.h.runs.running(sid))
    assert phone.call("message", {"session": sid, "text": "use the other folder"})["ok"]
    assert phone.call("pause", {"session": sid, "on": True})["ok"]
    assert phone.call("stop", {"session": sid})["ok"]
    gate_open.set()
    c.h.finished(sid)
    assert phone.call("stop", {"session": sid})["ok"] is False
    actions = [e["action"] for e in c.call("GET", "/api/devices/log")[1]]
    assert {"note", "pause", "stop"} <= set(actions)


def test_events_reach_the_phone_without_images():
    clean = remote_module._clean({"type": "tool", "data": {"image": "iVBOR" * 100, "text": "ok"},
                                  "content": "data:image/png;base64,AAAA", "blob": "QUJD" * 400}, False)
    assert clean["data"] == {"image": "[image]", "text": "ok"}
    assert clean["content"] == "[image]" and clean["blob"] == "[image]"
    assert remote_module._clean({"content": "a long sentence " * 200}, False)["content"].startswith("a long")
