"""The client of the key service (docs/designs/key-broker.md, job 2): cuse.keybroker, Model._post and
media._call against a fake service. The fake serves the real `cuse_keys.service.handle` over a socket
pair, with a fake vault and a fake `requests` session, so the real frames go both ways. No pipe, no
service, no network."""
import base64
import json
import socket
import threading
from types import SimpleNamespace

import pytest
import requests

from cuse import keybroker, keylock, limits, llm
from cuse.config import Config
from cuse.tools import media
from cuse_keys import service
from cuse_keys.send import load_limits
from cuse_keys.vault import Vault

KEY = "sk-broker-held-0123456789"
LIMITS = load_limits({})
MSG = [{"role": "user", "content": "hi"}]
USAGE = {"prompt_tokens": 100, "completion_tokens": 7, "prompt_cache_hit_tokens": 60}


class Who:
    elevated = False


class FakeResp:
    """What the service's `requests` session returns."""

    def __init__(self, chunks, status=200, headers=None):
        self.chunks, self.status_code, self.headers = chunks, status, headers or {}

    def iter_content(self, chunk_size=1):
        yield from self.chunks

    def close(self):
        pass


class FakeSession:
    def __init__(self, resp):
        self.resp, self.calls = resp, []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return self.resp


class End:
    """The client's end of the fake pipe. Records every byte written to it."""

    def __init__(self, sock, broker):
        self.sock, self.broker, self.handle = sock, broker, 1

    def read(self, n):
        return self.sock.recv(n)

    def write(self, data):
        self.broker.written.append(bytes(data))
        self.sock.sendall(data)

    def close(self):
        self.sock.close()


class FakeBroker:
    def __init__(self, vault, session, genuine=True):
        self.vault, self.session, self.genuine = vault, session, genuine
        self.written, self.opened = [], 0

    def open(self):
        a, b = socket.socketpair()
        self.opened += 1

        class Duplex:
            read = staticmethod(b.recv)

            def write(self, data):
                b.sendall(data)

        def serve():
            try:
                service.handle(Duplex(), self.vault, LIMITS, Who(), session=self.session)
            except OSError:         # the client closed early
                pass
            finally:
                b.close()
        threading.Thread(target=serve, daemon=True).start()
        return End(a, self)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    keybroker._reset()
    monkeypatch.setattr(llm, "_stored_key", lambda provider: None)
    monkeypatch.setattr(keylock, "env_key", lambda name: None)      # no local key unless a test sets one
    monkeypatch.setattr(llm, "_sleep", lambda s: None)
    monkeypatch.setattr(llm, "BACKOFF", (0, 0))
    yield
    keybroker._reset()


@pytest.fixture
def vault(tmp_path):
    v = Vault(tmp_path / "vault.dat", lambda b: b[::-1], lambda b: b[::-1])
    v.set("deepseek", KEY, "https://api.deepseek.com", paths=["/chat/completions", "/v1/tools/ocr"])
    return v


def serve(monkeypatch, vault, resp=None, genuine=True):
    fb = FakeBroker(vault, FakeSession(resp or FakeResp([b"{}"])), genuine)
    monkeypatch.setattr(keybroker, "_open", fb.open)
    monkeypatch.setattr(keybroker, "_server_is_genuine", lambda handle: fb.genuine)
    monkeypatch.setattr(keybroker, "installed", lambda: True)
    keybroker._reset()
    return fb


def absent(monkeypatch, installed=False):
    def nothing():
        raise keybroker.Unavailable("the key service is not running")
    monkeypatch.setattr(keybroker, "_open", nothing)
    monkeypatch.setattr(keybroker, "installed", lambda: installed)
    keybroker._reset()


def cfg(url="https://api.deepseek.com", models=None):
    return Config(models=models or {"driver": ["deepseek:m"]},
                  providers={"deepseek": {"kind": "openai", "url": url, "key_env": "DEEPSEEK_API_KEY"}})


def same(a, b):
    assert a.content == b.content and a.message == b.message and a.usage == b.usage
    assert [(c.id, c.name, c.args, c.error) for c in a.tool_calls] == \
           [(c.id, c.name, c.args, c.error) for c in b.tool_calls]


def sse(*chunks):
    return ("\n".join(f"data: {json.dumps(c)}" for c in chunks) + "\ndata: [DONE]\n").encode()


def delta(**d):
    return {"choices": [{"index": 0, "delta": d}]}


class Direct:
    """What the direct path's session returns: a Response-shaped fake."""

    def __init__(self, data=None, lines=None):
        self.data, self.lines = data, lines or []
        self.status_code, self.ok, self.text, self.headers = 200, True, "", {}

    def json(self):
        return self.data

    def iter_lines(self):
        for line in self.lines:
            yield line.encode()

    def close(self):
        pass


def direct(monkeypatch, resp):
    sent = []

    def post(url, json=None, headers=None, timeout=None, **k):
        sent.append((url, headers, k))
        return resp
    monkeypatch.setattr(llm._KEYED, "post", post)
    monkeypatch.setattr(keylock, "env_key", lambda name: "sk-direct" if name else None)
    monkeypatch.setattr(keylock, "check", lambda *a, **k: None)
    return sent


# ---------------------------------------------------------------- model calls

PLAIN = {"choices": [{"message": {"role": "assistant", "content": "hello"}}], "usage": USAGE}


def test_a_non_stream_call_through_the_broker_gives_the_same_reply_as_a_direct_one(monkeypatch, vault):
    fb = serve(monkeypatch, vault, FakeResp([json.dumps(PLAIN).encode()], headers={"x-id": "1"}))
    via_broker = llm.Model("deepseek:m", cfg()).chat(MSG)
    call = fb.session.calls[0]
    assert call[1] == "https://api.deepseek.com/chat/completions" and call[2]["headers"]["Authorization"] == f"Bearer {KEY}"
    assert not any(KEY.encode() in w for w in fb.written)           # the client never held the key
    sent = direct(monkeypatch, Direct(data=PLAIN))
    same(via_broker, llm.Model("deepseek:m", cfg()).chat(MSG))
    assert sent and sent[0][1] == {"Authorization": "Bearer sk-direct"}


def test_a_streamed_call_through_the_broker_gives_the_same_reply_as_a_direct_one(monkeypatch, vault):
    chunks = [delta(role="assistant", content="hel"), delta(content="lo"), {"choices": [], "usage": USAGE}]
    raw = sse(*chunks)
    pieces = [raw[i:i + 7] for i in range(0, len(raw), 7)]          # lines cut across frames
    serve(monkeypatch, vault, FakeResp(pieces))
    got = []
    via_broker = llm.Model("deepseek:m", cfg()).chat(MSG, on_delta=got.append)
    assert [g["text"] for g in got] == ["hel", "lo"]
    direct(monkeypatch, Direct(lines=raw.decode().splitlines()))
    same(via_broker, llm.Model("deepseek:m", cfg()).chat(MSG, on_delta=lambda d: None))


def test_the_answer_arrives_as_frames_do_not_all_at_the_end(monkeypatch, vault):
    gate, seen = threading.Event(), []

    def slow():
        yield b"data: one\n"
        gate.wait(5)
        yield b"data: two\n"
    fb = serve(monkeypatch, vault)
    fb.session.resp = FakeResp(slow())
    r = keybroker.call("deepseek", "https://api.deepseek.com/chat/completions", json={}, stream=True)
    lines = r.iter_lines()
    seen.append(next(lines))
    assert seen == [b"data: one"] and not gate.is_set()          # read before the rest was even produced
    gate.set()
    assert list(lines) == [b"data: two"]
    r.close()


def test_a_refusal_becomes_failed_and_the_chain_moves_on(monkeypatch, vault):
    serve(monkeypatch, vault)
    c = Config(models={"driver": ["deepseek:m", "b:m"]},
               providers={"deepseek": {"kind": "openai", "url": "https://evil.example/v1", "key_env": "DEEPSEEK_API_KEY"},
                          "b": {"kind": "openai", "url": "http://b", "key_env": ""}})
    with pytest.raises(llm._Failed, match="tied to https://api.deepseek.com"):
        llm.Model("deepseek:m", c)._post("/chat/completions", {})
    seen = []

    def post(url, json=None, headers=None, timeout=None, **k):
        seen.append(url)
        return Direct(data=PLAIN)
    monkeypatch.setattr(llm._HTTP, "post", post)
    assert llm.provider("driver", c).chat(MSG).content == "hello"
    assert seen == ["http://b/chat/completions"]


def test_a_server_that_is_not_the_service_is_sent_nothing(monkeypatch, vault):
    fb = serve(monkeypatch, vault, genuine=False)
    assert keybroker.available() is False and fb.written == []
    with pytest.raises(keybroker.NotGenuine, match="not the real one"):
        keybroker.call("deepseek", "https://api.deepseek.com/chat/completions", json={})
    with pytest.raises(keybroker.NotGenuine):
        keybroker.send_change({"do": "set", "provider": "deepseek", "key": "k"})
    with pytest.raises(llm._Failed, match="not the real one"):
        llm.Model("deepseek:m", cfg())._post("/chat/completions", {})
    assert fb.written == [] and fb.session.calls == []


def test_without_the_broker_the_direct_path_is_unchanged(monkeypatch):
    absent(monkeypatch)
    sent = direct(monkeypatch, Direct(data=PLAIN))
    assert llm.Model("deepseek:m", cfg()).chat(MSG).content == "hello"
    extra = sent[0][2]
    assert sent[0][1] == {"Authorization": "Bearer sk-direct"}
    assert extra["proxies"] == {"http": None, "https": None} and extra["allow_redirects"] is False
    monkeypatch.setattr(keylock, "env_key", lambda name: None)       # no key anywhere: today's error
    with pytest.raises(llm._Failed, match="DEEPSEEK_API_KEY is not set"):
        llm.Model("deepseek:m", cfg())._post("/chat/completions", {})


def test_a_local_key_wins_over_the_broker(monkeypatch, vault):
    fb = serve(monkeypatch, vault)
    sent = direct(monkeypatch, Direct(data=PLAIN))
    llm.Model("deepseek:m", cfg())._post("/chat/completions", {})
    assert sent and fb.opened == 0


def test_a_broker_without_this_key_gives_todays_error(monkeypatch, vault):
    serve(monkeypatch, vault)
    c = Config(providers={"other": {"kind": "openai", "url": "https://o.example", "key_env": "OTHER_API_KEY"}})
    with pytest.raises(llm._Failed, match="OTHER_API_KEY is not set"):
        llm.Model("other:m", c)._post("/chat/completions", {})


def test_an_installed_service_that_does_not_answer_fails_the_call(monkeypatch):
    absent(monkeypatch, installed=True)
    with pytest.raises(llm._Failed, match=r"not running \(services.msc, cuse-keys\)"):
        llm.Model("deepseek:m", cfg())._post("/chat/completions", {})


def test_a_keyless_provider_is_not_held_up_by_an_installed_service(monkeypatch):
    absent(monkeypatch, installed=True)
    monkeypatch.setattr(llm._HTTP, "post", lambda *a, **k: Direct(data=PLAIN))
    c = Config(providers={"o": {"kind": "openai", "url": "http://o", "key_env": ""}})
    assert llm.Model("o:m", c)._post("/chat/completions", {}) == PLAIN


def test_the_keyed_session_takes_nothing_from_the_environment():
    assert llm._KEYED.trust_env is False


def test_a_network_failure_at_the_service_is_retried_like_a_direct_one(monkeypatch, vault):
    class Boom(FakeSession):
        def request(self, *a, **k):
            raise requests.ReadTimeout("slow")
    fb = serve(monkeypatch, vault)
    fb.session = Boom(None)
    with pytest.raises(llm._Failed, match="no answer in"):
        llm.Model("deepseek:m", cfg())._post("/chat/completions", {})


# ---------------------------------------------------------------- the client's own surface

def test_has_list_version_and_a_change_answer(monkeypatch, vault):
    serve(monkeypatch, vault)
    assert keybroker.has("deepseek") is True and keybroker.has("nobody") is False
    assert keybroker.list() == [{"provider": "deepseek", "origins": ["https://api.deepseek.com"]}]
    assert keybroker.version()
    ans = keybroker.send_change({"do": "delete", "provider": "deepseek"})
    assert "administrator" in ans["error"]                          # returned, not raised
    assert vault.has("deepseek")


def test_the_response_shape(monkeypatch, vault):
    serve(monkeypatch, vault, FakeResp([b'{"a":', b' 1}'], status=429, headers={"Retry-After": "2"}))
    r = keybroker.call("deepseek", "https://api.deepseek.com/chat/completions", json={})
    assert r.status_code == 429 and not r.ok and r.reason == "Too Many Requests"
    assert r.headers.get("retry-after") == "2" and r.json() == {"a": 1} and r.text == '{"a": 1}' and r.content == b'{"a": 1}'
    r.close()


def test_a_bad_header_is_refused_by_the_service_and_raised(monkeypatch, vault):
    serve(monkeypatch, vault)
    with pytest.raises(keybroker.Refused, match="Authorization"):
        keybroker.call("deepseek", "https://api.deepseek.com/chat/completions", json={},
                       headers={"Authorization": "Bearer x"})


def test_available_is_cached_for_a_few_seconds(monkeypatch, vault):
    fb = serve(monkeypatch, vault)
    assert keybroker.available() and keybroker.available()
    assert fb.opened == 1


# ---------------------------------------------------------------- media

def media_ctx(monkeypatch, url="https://api.deepseek.com/v1"):
    c = Config(providers={"deepseek": {"kind": "openai", "url": url, "key_env": "DEEPSEEK_API_KEY"}})
    monkeypatch.setattr(limits, "_current", c)
    monkeypatch.setattr(media, "HOST", "api.deepseek.com")
    return SimpleNamespace(config=c)


def test_media_call_multipart_goes_through_the_broker(monkeypatch, vault, tmp_path):
    fb = serve(monkeypatch, vault, FakeResp([b'{"text": "hi"}']))
    ctx = media_ctx(monkeypatch)
    assert media.available() is True                                 # the broker holds the key: no local one
    assert media._setup_full(ctx.config) == ("https://api.deepseek.com", "", "broker", "deepseek")
    f = tmp_path / "scan.pdf"
    f.write_bytes(b"%PDF-bytes")
    with open(f, "rb") as fh:
        r, fail = media._call(ctx, "/v1/tools/ocr", "read_document", files={"file": (f.name, fh)},
                              data={"purpose": "text"})
    assert fail is None and r.json() == {"text": "hi"}
    method, url, kw = fb.session.calls[0]
    assert url == "https://api.deepseek.com/v1/tools/ocr" and kw["data"] == {"purpose": "text"}
    name, content, ctype = kw["files"]["file"]
    assert name == "scan.pdf" and content == b"%PDF-bytes" and ctype == "application/pdf"
    assert kw["headers"]["Authorization"] == f"Bearer {KEY}"
    assert not any(KEY.encode() in w for w in fb.written)


def test_media_json_call_and_refusal(monkeypatch, vault):
    fb = serve(monkeypatch, vault, FakeResp([b"RIFFdata"]))
    ctx = media_ctx(monkeypatch)
    r, fail = media._call(ctx, "/v1/tools/tts", "speak", json={"text": "hi"})     # a path the vault does not list
    assert r is None and "paths" in fail.text and not fail.ok
    assert fb.session.calls == []
    r, fail = media._call(ctx, "/chat/completions", "speak", json={"text": "hi"})
    assert fail is None and r.content == b"RIFFdata" and fb.session.calls[0][2]["json"] == {"text": "hi"}


def test_multipart_shape_is_what_the_service_reads():
    m = keybroker.multipart_from({"file": ("a.wav", b"abc")}, {"n": 3})
    f = m["files"]["file"]
    assert m["fields"] == {"n": "3"} and set(f) == {"filename", "content_b64", "content_type"}
    assert f["filename"] == "a.wav" and f["content_b64"] == base64.b64encode(b"abc").decode()
    assert f["content_type"].startswith("audio/")


def test_the_clients_timeout_travels_in_the_frame_and_is_clamped(monkeypatch, vault):
    fb = serve(monkeypatch, vault)
    keybroker.call("deepseek", "https://api.deepseek.com/chat/completions", json={}, timeout=(10, 120))
    keybroker.call("deepseek", "https://api.deepseek.com/chat/completions", json={}, timeout=(500, 2))
    keybroker.call("deepseek", "https://api.deepseek.com/chat/completions", json={})
    assert [c[2]["timeout"] for c in fb.session.calls] == [(10.0, 120.0), (30.0, 5.0), (10.0, 600.0)]


def test_media_says_the_service_is_not_running_when_installed_but_stopped(monkeypatch):
    absent(monkeypatch, installed=True)
    ctx = media_ctx(monkeypatch)
    r, fail = media._call(ctx, "/v1/tools/ocr", "read_document", json={})
    assert r is None and "key service is not running" in fail.text and "services.msc" in fail.text
    absent(monkeypatch, installed=False)
    r, fail = media._call(ctx, "/v1/tools/ocr", "read_document", json={})
    assert "no DeepSeek provider with a key" in fail.text


# ---------------------------------------------------------------- packaging: cuse_keys ships with cuse

def test_cuse_keys_is_in_every_package_list():
    """cuse/keybroker.py imports cuse_keys at the top, so every way cuse is installed must ship it
    (a live run outside the repo folder crashed with "No module named 'cuse_keys'")."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    assert '"cuse_keys", "cuse_keys.*"' in (root / "pyproject.toml").read_text(encoding="utf-8")
    assert 'collect_submodules("cuse_keys")' in (root / "packaging" / "cuse-server.spec").read_text(encoding="utf-8")
    assert "--include-package=cuse_keys" in (root / "packaging" / "build_server_nuitka.ps1").read_text(encoding="utf-8")
    for name in ("site_bundle.py", "check_wheel.py", "check_imports.py"):
        assert '"cuse_keys"' in (root / "packaging" / name).read_text(encoding="utf-8"), name


def test_cuse_imports_from_another_folder(tmp_path):
    """Not only from the repo root, where the current folder happens to be on sys.path."""
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-c", "import cuse.llm, cuse.keybroker, cuse_keys.wire"],
                       cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-500:]
