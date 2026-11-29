"""The Cloudflare tunnel to the remote listener (docs/designs/reach.md, section 1b). A fake
cloudflared (a Popen stand-in) everywhere; the real one only in the opt-in live test."""
import io
import os
import shutil
import threading
import time

import pytest

from cuse.app import remote as remote_module
from cuse.app import tunnel as tunnel_module
from cuse.app.server import App, serve
from tests.harness.test_app_runs import Harness
from tests.harness.test_app_server import Client
from tests.harness.test_remote import Phone, fast_password, free_port  # noqa: F401

TOKEN = "eyJhIjoiMTIzNDU2Nzg5MCIsInQiOiJhYmNkZWYiLCJzIjoiWFlaIn0abcdefghij"


class FakeProc:
    def __init__(self, lines, stay=True):
        self._r, self._w = os.pipe()
        self.stdout = io.TextIOWrapper(os.fdopen(self._r, "rb"), encoding="utf-8")
        self._out = os.fdopen(self._w, "w", encoding="utf-8")
        self.code = None
        self.terminated = False
        for line in lines:
            self._out.write(line + "\n")
        self._out.flush()
        if not stay:
            self._finish(1)

    def _finish(self, code):
        if self.code is None:
            self.code = code
            self._out.close()

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self._finish(0)

    def kill(self):
        self._finish(-9)

    def wait(self, timeout=None):
        return self.code


class FakePopen:
    def __init__(self, lines, stay=True):
        self.lines, self.stay, self.calls, self.procs = lines, stay, [], []

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        p = FakeProc(self.lines, self.stay)
        self.procs.append(p)
        return p


QUICK = ["INF Requesting new quick Tunnel on trycloudflare.com...",
         "INF |  https://brave-fox-runs-here.trycloudflare.com  |"]


def test_quick_tunnel_reads_its_address_and_stops_its_own_process():
    fake = FakePopen(QUICK)
    t = tunnel_module.Tunnel(popen=fake, exe="cloudflared.exe", wait_seconds=5)
    assert t.start("quick", 47615) == "https://brave-fox-runs-here.trycloudflare.com"
    args, kw = fake.calls[0]
    assert args[1:] == ["tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:47615"]
    assert "TUNNEL_TOKEN" not in kw["env"]
    assert t.running
    t.stop()
    assert fake.procs[0].terminated and not t.running and t.url == ""


def test_named_tunnel_token_goes_in_the_environment_never_the_command_line():
    fake = FakePopen(["INF Registered tunnel connection connIndex=0 location=bom01"])
    t = tunnel_module.Tunnel(popen=fake, exe="cloudflared.exe", wait_seconds=5)
    assert t.start("named", 47615, "CUSE.Example.com", TOKEN) == "https://cuse.example.com"
    args, kw = fake.calls[0]
    assert TOKEN not in " ".join(args) and args[-1] == "run"
    assert kw["env"]["TUNNEL_TOKEN"] == TOKEN
    t.stop()


def test_a_tunnel_that_exits_or_never_comes_up_is_an_error():
    t = tunnel_module.Tunnel(popen=FakePopen(["ERR failed to dial edge"], stay=False), exe="x", wait_seconds=2)
    with pytest.raises(tunnel_module.TunnelError, match="did not come up"):
        t.start("quick", 47615)
    assert not t.running
    slow = FakePopen(["INF starting"])
    t = tunnel_module.Tunnel(popen=slow, exe="x", wait_seconds=0.3)
    with pytest.raises(tunnel_module.TunnelError):
        t.start("quick", 47615)
    assert slow.procs[0].terminated


def test_missing_cloudflared_says_how_to_install(monkeypatch):
    monkeypatch.setattr(tunnel_module, "find", lambda: None)
    t = tunnel_module.Tunnel(popen=FakePopen(QUICK))
    with pytest.raises(tunnel_module.TunnelError, match="winget install Cloudflare.cloudflared"):
        t.start("quick", 47615)


def test_host_and_token_are_checked():
    for bad in ("", "localhost", "http://x.com/path", "a b.com", "-x.com"):
        with pytest.raises(tunnel_module.TunnelError):
            tunnel_module.check_host(bad)
    assert tunnel_module.check_host("https://cuse.example.com/") == "cuse.example.com"
    for bad in ("", "short", "x" * 50 + " y"):
        with pytest.raises(tunnel_module.TunnelError):
            tunnel_module.check_token(bad)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    fake = FakePopen(QUICK)
    monkeypatch.setattr(tunnel_module, "find", lambda: "cloudflared.exe")
    real = tunnel_module.Tunnel.__init__

    def init(self, popen=None, exe=None, wait_seconds=5):
        real(self, popen=fake, exe=exe, wait_seconds=wait_seconds)
    monkeypatch.setattr(tunnel_module.Tunnel, "__init__", init)
    h = Harness(tmp_path)
    app = App(h.runs, h.hub, token="t0ken", dev=True, ui=tmp_path)
    serve(app)
    r = remote_module.for_app(app)
    app.devices.set_remote(port=free_port())
    c = Client(app.port, app.token)
    c.app, c.remote, c.fake = app, r, fake
    yield c
    r.stop()


def test_quick_tunnel_from_the_api_binds_loopback_and_the_qr_uses_its_address(desk):
    desk.app.devices.set_remote(bind="100.64.1.2")          # a tunnel ignores the Tailscale bind
    status, body, _ = desk.call("PUT", "/api/devices/remote", {"via": "quick", "on": True})
    assert status == 200, body
    rem = body["remote"]
    assert rem["running"] and rem["tunnel_running"] and rem["address"].startswith("http://127.0.0.1:")
    assert rem["phone_url"] == "https://brave-fox-runs-here.trycloudflare.com"
    status, pair, _ = desk.call("POST", "/api/devices/pair")
    assert pair["link"].startswith("https://brave-fox-runs-here.trycloudflare.com/#pair=")
    status, body, _ = desk.call("PUT", "/api/devices/remote", {"on": False})
    assert not body["remote"]["tunnel_running"] and desk.fake.procs[0].terminated


def test_named_token_is_write_only(desk):
    status, body, _ = desk.call("PUT", "/api/devices/remote", {"via": "named", "tunnel_host": "cuse.example.com",
                                                              "tunnel_token": TOKEN})
    assert status == 200 and body["remote"]["has_token"]
    assert TOKEN not in str(body) and TOKEN not in str(desk.call("GET", "/api/devices")[1])
    assert desk.app.devices.tunnel_token() == TOKEN
    assert desk.call("PUT", "/api/devices/remote", {"tunnel_token": "nope"})[0] == 400
    assert desk.call("PUT", "/api/devices/remote", {"via": "ngrok"})[0] == 400
    desk.call("PUT", "/api/devices/remote", {"forget_token": True})
    assert desk.app.devices.tunnel_token() == ""


def test_the_tunnel_origin_is_accepted_and_others_are_not(desk):
    desk.call("PUT", "/api/devices/remote", {"via": "quick", "on": True})
    port = desk.app.devices.remote_settings()["port"]
    phone = Phone(port, desk.app.devices.pc_public())
    good = phone.raw("POST", "/r/pair", b"x" * 64, {"Origin": "https://brave-fox-runs-here.trycloudflare.com"})
    bad = phone.raw("POST", "/r/pair", b"x" * 64, {"Origin": "https://evil.trycloudflare.com"})
    assert bad is None                                  # closed, no response
    assert good is None                                 # a junk box is also closed: origin passed, box did not open
    # The origin check itself:
    h = type("H", (remote_module.Handler,), {"remote": desk.remote})
    obj = h.__new__(h)
    obj.headers = {"Origin": "https://brave-fox-runs-here.trycloudflare.com", "Host": f"127.0.0.1:{port}"}
    assert obj._origin_ok()
    obj.headers = {"Origin": "https://evil.trycloudflare.com", "Host": f"127.0.0.1:{port}"}
    assert not obj._origin_ok()


@pytest.mark.skipif(not os.environ.get("CUSE_LIVE_TUNNEL") or not tunnel_module.find(),
                    reason="live: set CUSE_LIVE_TUNNEL=1 with cloudflared installed")
def test_live_quick_tunnel_serves_the_phone_app():
    import http.server
    import urllib.request
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    t = tunnel_module.Tunnel()
    try:
        url = t.start("quick", srv.server_address[1])
        assert url.startswith("https://")
        for _ in range(20):                              # the edge takes a moment to route a new name
            try:
                with urllib.request.urlopen(url + "/", timeout=10) as r:
                    assert r.status == 200
                    break
            except Exception:
                time.sleep(3)
        else:
            pytest.fail("the tunnel address never answered")
    finally:
        t.stop()
        srv.shutdown()
