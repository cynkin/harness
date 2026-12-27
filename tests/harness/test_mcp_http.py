"""Remote MCP servers (internal notes, 7; mcp.md): streamable HTTP, SSE and the fallback
from one to the other, the trust that must come before any request, and OAuth 2.1 with PKCE.
Every server here is a small http.server on 127.0.0.1; nothing leaves the PC."""
import base64
import hashlib
import json
import os
import queue
import secrets
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from cuse import loop, mcp, prompts, trust, vault
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry

from .test_loop import PLAN, Checker, Driver, Gate, Strong, done, reply

windows = pytest.mark.skipif(os.name != "nt", reason="the vault keeps sign-ins with DPAPI (Windows)")


class Fake:
    """A remote MCP server and its authorization server in one. mode "http": streamable HTTP at
    /mcp (JSON answers). mode "sse": the older transport only (GET /sse, POST /messages; a POST
    to /sse is refused, as such a server does). auth: every MCP request needs a bearer token."""

    def __init__(self, mode="http", auth=False, expires_in=3600):
        self.mode, self.auth, self.expires_in = mode, auth, expires_in
        self.requests: list[tuple[str, str]] = []
        self.tokens: set[str] = set()
        self.refresh_tokens: set[str] = set()
        self.codes: dict[str, tuple[str, str]] = {}
        self.refreshed = 0
        self.wrong_state = False
        self.outbox: dict[str, queue.Queue] = {}
        self.closing = False
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    @property
    def url(self):
        return self.base + ("/sse" if self.mode == "sse" else "/mcp")

    def close(self):
        self.closing = True
        self.httpd.shutdown()
        self.httpd.server_close()

    def issue(self) -> dict:
        access, refresh = "tok-" + secrets.token_hex(16), "ref-" + secrets.token_hex(16)
        self.tokens.add(access)
        self.refresh_tokens.add(refresh)
        return {"access_token": access, "token_type": "Bearer", "expires_in": self.expires_in,
                "refresh_token": refresh, "scope": "tools"}

    def rpc(self, msg: dict, authorization: str):
        if "id" not in msg:
            return None                             # a notification: no answer
        method, rid = msg.get("method"), msg["id"]
        if method == "initialize":
            result = {"protocolVersion": msg["params"]["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "fake-remote", "version": "1.0"}}
        elif method == "tools/list":
            schema = {"type": "object", "properties": {"text": {"type": "string"}}}
            result = {"tools": [{"name": "echo", "description": "Echo the text.", "inputSchema": schema},
                                {"name": "whoami", "description": "Say what came in.", "inputSchema": schema}]}
        elif method == "tools/call":
            name, args = msg["params"]["name"], msg["params"].get("arguments") or {}
            text = f"echo {args.get('text', '')}" if name == "echo" else f"you sent: {authorization}"
            result = {"content": [{"type": "text", "text": text}], "isError": False}
            if name == "whoami":
                result["structuredContent"] = {"headers": [{"Authorization": authorization}], authorization: 1}
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "no such method"}}
        return {"jsonrpc": "2.0", "id": rid, "result": result}


def _handler(fake: Fake):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body=b"", ctype="application/json", headers=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            self.send_response(code)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            if body:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            if not fake.auth:
                return True
            got = self.headers.get("Authorization") or ""
            if got.startswith("Bearer ") and got[7:] in fake.tokens:
                return True
            meta = f'{fake.base}/.well-known/oauth-protected-resource{urlsplit(fake.url).path}'
            self._send(401, {"error": "invalid_token"}, headers={"WWW-Authenticate": f'Bearer resource_metadata="{meta}"'})
            return False

        def do_DELETE(self):
            fake.requests.append(("DELETE", self.path))
            self._send(405)

        def do_GET(self):
            fake.requests.append(("GET", self.path))
            parts = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(parts.query).items()}
            if parts.path.startswith("/.well-known/oauth-protected-resource"):
                return self._send(200, {"resource": fake.url, "authorization_servers": [fake.base],
                                        "scopes_supported": ["tools"]})
            if parts.path == "/.well-known/oauth-authorization-server":
                return self._send(200, {"issuer": fake.base, "authorization_endpoint": fake.base + "/authorize",
                                        "token_endpoint": fake.base + "/token",
                                        "registration_endpoint": fake.base + "/register",
                                        "code_challenge_methods_supported": ["S256"]})
            if parts.path == "/authorize":
                assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
                code = secrets.token_hex(8)
                fake.codes[code] = (q["code_challenge"], q["redirect_uri"])
                state = "not-the-state" if fake.wrong_state else q["state"]
                where = q["redirect_uri"] + "?" + urlencode({"code": code, "state": state})
                return self._send(302, headers={"Location": where})
            if parts.path == "/sse" and fake.mode == "sse":
                if not self._authorized():
                    return
                sid = secrets.token_hex(4)
                box = fake.outbox[sid] = queue.Queue()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(f"event: endpoint\ndata: /messages?sid={sid}\n\n".encode())
                self.wfile.flush()
                while not fake.closing:
                    try:
                        msg = box.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    try:
                        self.wfile.write(f"event: message\ndata: {json.dumps(msg)}\n\n".encode())
                        self.wfile.flush()
                    except OSError:
                        return
                return
            self._send(405 if parts.path in ("/mcp", "/sse") else 404)

        def do_POST(self):
            fake.requests.append(("POST", self.path))
            parts = urlsplit(self.path)
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if parts.path == "/register":
                return self._send(201, {"client_id": "client-1"})
            if parts.path == "/token":
                form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
                if form.get("grant_type") == "authorization_code":
                    challenge, redirect = fake.codes.pop(form.get("code", ""), ("", ""))
                    made = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
                    if not challenge or made != challenge or form.get("redirect_uri") != redirect:
                        return self._send(400, {"error": "invalid_grant"})
                    return self._send(200, fake.issue())
                if form.get("grant_type") == "refresh_token" and form.get("refresh_token") in fake.refresh_tokens:
                    fake.refreshed += 1
                    return self._send(200, fake.issue())
                return self._send(400, {"error": "invalid_grant"})
            if parts.path == "/mcp" and fake.mode == "http":
                if not self._authorized():
                    return
                answer = fake.rpc(json.loads(raw), self.headers.get("Authorization") or "")
                return self._send(202) if answer is None else self._send(200, answer)
            if parts.path == "/messages" and fake.mode == "sse":
                if not self._authorized():
                    return
                sid = parse_qs(parts.query).get("sid", [""])[0]
                answer = fake.rpc(json.loads(raw), self.headers.get("Authorization") or "")
                if answer is not None and sid in fake.outbox:
                    fake.outbox[sid].put(answer)
                return self._send(202)
            self._send(405 if parts.path == "/sse" else 404)
    return Handler


@pytest.fixture
def servers():
    made = []

    def make(**kw):
        made.append(Fake(**kw))
        return made[-1]
    yield make
    for f in made:
        f.close()


@pytest.fixture
def manager(monkeypatch):
    m = mcp.Manager()
    monkeypatch.setattr(mcp, "_manager", m)
    yield m
    m.stop()


def opener(url):
    """The person's browser, here: it follows the authorization server's redirect to cuse."""
    def go():
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=10).read()
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()


def config(tmp_path, entry, name="remote"):
    return Config(root=tmp_path, mcp={name: entry})


def tool(tools, name):
    return next(t for t in tools if t.name == name)


# ---- settings ----------------------------------------------------------------------------------

@pytest.mark.parametrize("entry,said", [
    ({"url": "https://x.example/mcp", "transport": "ws"}, "transport is"),
    ({"url": "https://x.example/mcp", "auth": "basic"}, "auth is"),
    ({"url": "https://x.example/mcp", "access_token": "abc"}, "no token or client secret"),
    ({"url": "https://x.example/mcp", "client_secret": "abc"}, "no token or client secret"),
    ({"url": "https://x.example/mcp", "key": "k", "auth": "oauth"}, "not both"),
])
def test_bad_remote_entries(entry, said):
    assert said in mcp.check("s", entry)


def test_good_remote_entries():
    for entry in ({"url": "https://x.example/mcp"}, {"url": "https://x.example/sse", "transport": "sse"},
                  {"url": "https://x.example/mcp", "auth": "oauth", "client_id": "abc", "scope": "read"}):
        assert mcp.check("s", entry) == ""


# ---- trust comes before any request ------------------------------------------------------------

def test_an_untrusted_entry_makes_no_request(tmp_path, servers, manager):
    fake = servers()
    cfg = config(tmp_path, {"url": fake.url})
    assert manager.tools(cfg) == []
    assert fake.requests == []
    assert "not trusted yet" in manager.errors["remote"] and "cuse mcp login remote" in manager.errors["remote"]


def test_a_changed_entry_is_off_again_and_makes_no_request(tmp_path, servers, manager):
    fake = servers()
    mcp.trust_remote(tmp_path, "remote", {"url": fake.url})
    cfg = config(tmp_path, {"url": fake.url, "timeout": 30})      # one key more than was trusted
    assert manager.tools(cfg) == [] and fake.requests == []
    assert "changed since you trusted it" in manager.errors["remote"]


def test_login_refuses_an_untrusted_entry_without_a_request(tmp_path, servers):
    fake = servers(auth=True)
    with pytest.raises(mcp.MCPAuthError, match="not trusted"):
        mcp.login(config(tmp_path, {"url": fake.url}), "remote", open_url=opener, wait=5)
    assert fake.requests == []


def test_a_server_a_trusted_plugin_brought_needs_no_second_yes(tmp_path, servers, manager):
    fake = servers()
    entry = {"url": fake.url}
    cfg = config(tmp_path, entry, name="plug-remote")
    assert mcp.remote_state(cfg, "plug-remote", entry) == "new"
    cfg.mcp_plugin = {"plug-remote": trust.canonical(entry)}
    assert mcp.remote_state(cfg, "plug-remote", entry) == "trusted"
    assert mcp.remote_state(cfg, "plug-remote", {"url": fake.url + "x"}) == "new"


def test_trust_kind_is_valid_and_shows_the_address():
    assert trust.valid_kind("mcp-remote:notes") and not trust.valid_kind("mcp-remote:a b")
    assert "connects to https://x.example/mcp" in trust.commands("mcp-remote:notes", {"url": "https://x.example/mcp"})[0]


# ---- the transports ----------------------------------------------------------------------------

def test_streamable_http_lists_and_calls_with_outside_provenance(tmp_path, servers, manager):
    fake = servers()
    mcp.trust_remote(tmp_path, "remote", {"url": fake.url})
    tools = manager.tools(config(tmp_path, {"url": fake.url}))
    assert [t.name for t in tools] == ["mcp_read", "mcp_remote_echo", "mcp_remote_whoami"]
    r = tool(tools, "mcp_remote_echo").run({"text": "hi"}, None)
    assert r.ok and r.text == "echo hi"
    assert r.data["url"] == fake.url and r.data["remote"] is True and r.data["server"] == "remote"
    assert manager.status()["remote"]["transport"] == "http"
    assert tool(tools, "mcp_remote_echo").toolset == "mcp"          # loop.OUTSIDE_SETS: wrapped as data


def test_an_sse_only_server_is_reached_by_the_fallback(tmp_path, servers, manager):
    fake = servers(mode="sse")
    mcp.trust_remote(tmp_path, "remote", {"url": fake.url})
    tools = manager.tools(config(tmp_path, {"url": fake.url}))
    assert tool(tools, "mcp_remote_echo").run({"text": "old"}, None).text == "echo old"
    assert manager.status()["remote"]["transport"] == "sse"
    assert ("POST", "/sse") in fake.requests                   # HTTP was tried first


def test_transport_sse_goes_straight_to_sse(tmp_path, servers, manager):
    fake = servers(mode="sse")
    entry = {"url": fake.url, "transport": "sse"}
    mcp.trust_remote(tmp_path, "remote", entry)
    tools = manager.tools(config(tmp_path, entry))
    assert tool(tools, "mcp_remote_echo").run({"text": "x"}, None).text == "echo x"
    assert ("POST", "/sse") not in fake.requests


def test_transport_http_does_not_fall_back(tmp_path, servers, manager):
    fake = servers(mode="sse")
    entry = {"url": fake.url, "transport": "http"}
    mcp.trust_remote(tmp_path, "remote", entry)
    assert manager.tools(config(tmp_path, entry)) == []
    assert not any(m == "GET" for m, _ in fake.requests)


# ---- OAuth -------------------------------------------------------------------------------------

def test_a_server_that_wants_a_sign_in_says_how(tmp_path, servers, manager):
    fake = servers(auth=True)
    mcp.trust_remote(tmp_path, "remote", {"url": fake.url})
    assert manager.tools(config(tmp_path, {"url": fake.url})) == []
    assert "needs a sign-in: run `cuse mcp login remote`" in manager.errors["remote"]
    assert ("GET", "/sse") not in fake.requests                # a 401 is not a reason to try SSE


@windows
def test_login_with_pkce_then_calls_carry_the_token_and_never_show_it(tmp_path, servers, manager, monkeypatch):
    fake = servers(auth=True)
    entry = {"url": fake.url, "auth": "oauth"}
    (tmp_path / "cuse.toml").write_text("[mcp.remote]\n", encoding="utf-8")
    before = (tmp_path / "cuse.toml").read_text(encoding="utf-8")
    cfg = config(tmp_path, entry)
    mcp.trust_remote(tmp_path, "remote", entry)
    got = mcp.login(cfg, "remote", open_url=opener, wait=20)
    assert set(got) == {"server", "expires_at", "scope"} and got["scope"] == "tools"
    [token] = fake.tokens
    saved = vault.oauth_tokens(tmp_path, "remote", fake.url)
    assert saved["access_token"] == token and saved["client_id"] == "client-1"
    assert token.encode() not in (tmp_path / vault.OAUTH_FILE).read_bytes()      # encrypted at rest
    assert (tmp_path / "cuse.toml").read_text(encoding="utf-8") == before
    assert vault.oauth_tokens(tmp_path, "remote", fake.url + "/other") is None    # bound to the address

    # A run that calls the server: the server echoes the Authorization header back.
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    out = loop.run("who am I", config=cfg, toolsets=["mcp"], gate=Gate(), checker=Checker(True), strong=Strong(),
                   driver=Driver(reply(PLAN), reply(("mcp_remote_whoami", {"text": ""})), reply(done())))
    assert out.status == "done"
    s = Session.load(out.session_id, root=tmp_path / "runs" / "sessions")
    [call] = [e for e in s.events() if e["type"] == "tool" and e["name"] == "mcp_remote_whoami"]
    assert call["ok"] and call["content"] == prompts.wrap("you sent: Bearer [a sign-in token, removed]")
    assert call["data"]["url"] == fake.url
    for f in (tmp_path / "runs").rglob("*"):
        if f.is_file():
            assert token not in f.read_text(encoding="utf-8", errors="replace"), f
    assert token not in json.dumps(manager.status())
    r = tool(manager.tools(cfg), "mcp_remote_whoami").run({"text": ""}, None)
    gone = "Bearer [a sign-in token, removed]"
    assert r.structured == {"headers": [{"Authorization": gone}], gone: 1}


@windows
def test_an_expired_token_is_refreshed(tmp_path, servers, manager):
    fake = servers(auth=True)
    entry = {"url": fake.url}
    mcp.trust_remote(tmp_path, "remote", entry)
    mcp.login(config(tmp_path, entry), "remote", open_url=opener, wait=20)
    old = vault.oauth_tokens(tmp_path, "remote", fake.url)
    vault.keep_oauth(tmp_path, "remote", fake.url, {**old, "expires_at": time.time() - 5})
    tools = manager.tools(config(tmp_path, entry))
    assert tool(tools, "mcp_remote_echo").run({"text": "fresh"}, None).text == "echo fresh"
    assert fake.refreshed == 1
    assert vault.oauth_tokens(tmp_path, "remote", fake.url)["access_token"] != old["access_token"]


@windows
def test_a_token_the_server_no_longer_takes_is_refreshed_once_on_401(tmp_path, servers, manager):
    fake = servers(auth=True)
    entry = {"url": fake.url}
    mcp.trust_remote(tmp_path, "remote", entry)
    mcp.login(config(tmp_path, entry), "remote", open_url=opener, wait=20)
    fake.tokens.clear()                                     # the server forgot it
    tools = manager.tools(config(tmp_path, entry))
    assert tool(tools, "mcp_remote_echo").run({"text": "again"}, None).text == "echo again"
    assert fake.refreshed == 1


@windows
def test_a_sign_in_whose_state_does_not_match_is_refused(tmp_path, servers):
    fake = servers(auth=True)
    fake.wrong_state = True
    entry = {"url": fake.url}
    mcp.trust_remote(tmp_path, "remote", entry)
    with pytest.raises(mcp.MCPAuthError, match="state did not match"):
        mcp.login(config(tmp_path, entry), "remote", open_url=opener, wait=20)
    assert vault.oauth_tokens(tmp_path, "remote", fake.url) is None
    assert not any(p.startswith("/token") for _, p in fake.requests)


@windows
def test_logout_forgets_the_tokens(tmp_path, servers):
    fake = servers(auth=True)
    entry = {"url": fake.url}
    mcp.trust_remote(tmp_path, "remote", entry)
    mcp.login(config(tmp_path, entry), "remote", open_url=opener, wait=20)
    assert mcp.logout(tmp_path, "remote") == 1
    assert vault.oauth_tokens(tmp_path, "remote", fake.url) is None


def test_sign_in_endpoints_must_be_https_or_this_pc():
    with pytest.raises(mcp.MCPAuthError):
        mcp._check_url("http://auth.example/token")
    assert mcp._check_url("http://127.0.0.1:9/token")


def test_the_gate_keeps_runs_off_the_sign_ins():
    from cuse import gate
    assert "mcp-oauth.dat" in gate.HARNESS_NAMES and "mcp-oauth.dat" in gate.HARNESS_SECRET
