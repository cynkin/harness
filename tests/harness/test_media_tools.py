"""speak, transcribe and read_document (docs/designs/multimodal.md, section 3) against a fake
DeepSeek on 127.0.0.1: request shape, files, refusals, cost, and the key never in a result."""
import http.server
import json
import threading

import pytest

from cuse import limits
from cuse.config import Config
from cuse.session import Session
from cuse.tools import media, registry
from cuse.types import Context

KEY = "sk-test-SECRET-key-12345"
CHECKED = []                    # addresses the key lock was asked about
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt fake-wav-bytes"


@pytest.fixture
def api(tmp_path, monkeypatch):
    seen, reply = [], {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append({"path": self.path, "auth": self.headers.get("Authorization"),
                         "ctype": self.headers.get("Content-Type", ""), "body": body})
            status, ctype, out = reply.get(self.path, (404, "application/json", b'{"error":{"message":"no"}}'))
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("FAKE_DEEPSEEK_KEY", KEY)
    monkeypatch.setattr(media, "HOST", "127.0.0.1")
    cfg = Config(providers={"deepseek": {"kind": "openai", "key_env": "FAKE_DEEPSEEK_KEY",
                                         "url": f"http://127.0.0.1:{server.server_address[1]}/v1"}})
    monkeypatch.setattr(limits, "_current", cfg)
    from cuse import keylock
    real_check = keylock.check
    # The fake DeepSeek is on 127.0.0.1: the key lock is asked, and lets the key go there only.
    CHECKED.clear()
    monkeypatch.setattr(keylock, "check", lambda spec, provider, source, url, root=None: CHECKED.append(
        url) if url.startswith("http://127.0.0.1:") else real_check(spec, provider, source, url, root))
    work = tmp_path / "work"
    work.mkdir()
    ctx = Context(goal="t", session=Session.new("t", root=tmp_path / "sessions"), workdir=work, config=cfg)
    yield ctx, seen, reply, cfg
    server.shutdown()


def tool(name):
    return registry.get(name)


def run(name, ctx, **args):
    return tool(name).run(args, ctx)


def test_registered_in_media_toolset(api):
    for name, effect in (("speak", "act"), ("transcribe", "read"), ("read_document", "read")):
        t = tool(name)
        assert t.toolset == "media" and t.effect == effect and t.available()


def test_unavailable_without_provider_or_key(api, monkeypatch):
    ctx, _, _, cfg = api
    monkeypatch.delenv("FAKE_DEEPSEEK_KEY")
    assert not tool("speak").available()
    monkeypatch.setenv("FAKE_DEEPSEEK_KEY", KEY)
    assert tool("speak").available()
    monkeypatch.setattr(limits, "_current", Config())
    assert not tool("speak").available()


def test_speak_request_and_file(api):
    ctx, seen, reply, _ = api
    reply["/v1/tools/tts"] = (200, "audio/wav", WAV)
    r = run("speak", ctx, text="Hello there")
    assert r.ok and "speech-1.wav" in r.text
    req = seen[0]
    assert req["path"] == "/v1/tools/tts" and req["auth"] == f"Bearer {KEY}"
    assert json.loads(req["body"]) == {"text": "Hello there", "voice_id": "stella", "format": "wav"}
    out = ctx.workdir / "speech-1.wav"
    assert out.read_bytes() == WAV and r.data["path"] == str(out.resolve())
    assert r.data["cost"] == pytest.approx(11 * 0.45 / 10000)
    assert "speech-2.wav" in run("speak", ctx, text="again", voice="tide").text
    assert json.loads(seen[1]["body"])["voice_id"] == "tide"
    assert KEY not in r.text


def test_speak_named_file_stays_inside(api):
    ctx, seen, reply, _ = api
    reply["/v1/tools/tts"] = (200, "audio/wav", WAV)
    assert run("speak", ctx, text="hi", file="sub/a.wav").ok
    assert (ctx.workdir / "sub" / "a.wav").exists()
    n = len(seen)
    bad = run("speak", ctx, text="hi", file="../escape.wav")
    assert not bad.ok and "outside the working folder" in bad.text and len(seen) == n
    assert not (ctx.workdir.parent / "escape.wav").exists()


def test_speak_refusals(api):
    ctx, seen, _, _ = api
    assert "empty" in run("speak", ctx, text="  ").text
    long = run("speak", ctx, text="x" * 10001)
    assert not long.ok and "10000" in long.text
    assert seen == []


def test_http_error_has_status_and_message_not_key(api):
    ctx, seen, reply, _ = api
    reply["/v1/tools/tts"] = (402, "application/json", json.dumps({"error": {"message": f"Insufficient balance {KEY}"}}).encode())
    r = run("speak", ctx, text="hi")
    assert not r.ok and "402" in r.text and "Insufficient balance" in r.text and KEY not in r.text
    assert not list(ctx.workdir.glob("*.wav"))


def test_transcribe(api):
    ctx, seen, reply, _ = api
    reply["/v1/tools/asr"] = (200, "application/json", json.dumps({"text": "good morning", "duration_ms": 1_800_000}).encode())
    (ctx.workdir / "a.wav").write_bytes(WAV)
    r = run("transcribe", ctx, path="a.wav")
    assert r.ok and r.text == "good morning"
    req = seen[0]
    assert req["path"] == "/v1/tools/asr" and req["auth"] == f"Bearer {KEY}"
    assert req["ctype"].startswith("multipart/form-data") and b'name="file"' in req["body"] and WAV in req["body"]
    assert r.data["cost"] == pytest.approx(0.116 / 2)


def test_transcribe_refusals(api):
    ctx, seen, _, cfg = api
    (ctx.workdir / "a.mp3").write_bytes(b"x")
    r = run("transcribe", ctx, path="a.mp3")
    assert not r.ok and ".wav" in r.text
    cfg.limits["media.asr_bytes"] = 10
    (ctx.workdir / "big.wav").write_bytes(WAV)
    r = run("transcribe", ctx, path="big.wav")
    assert not r.ok and "limit" in r.text
    assert not run("transcribe", ctx, path="missing.wav").ok
    assert seen == []


def test_read_document(api):
    ctx, seen, reply, _ = api
    body = {"pages": [{"text": "first"}, {"text": "second"}], "page_count": 2}
    reply["/v1/tools/ocr"] = (200, "application/json", json.dumps(body).encode())
    (ctx.workdir / "d.pdf").write_bytes(b"%PDF-fake")
    r = run("read_document", ctx, path="d.pdf")
    assert r.ok and r.text == "--- page 1 ---\nfirst\n--- page 2 ---\nsecond"
    req = seen[0]
    assert req["path"] == "/v1/tools/ocr" and req["auth"] == f"Bearer {KEY}"
    assert b'name="purpose"' in req["body"] and b"text_recognition" in req["body"] and b"%PDF-fake" in req["body"]
    assert r.data["cost"] == pytest.approx(2 * 0.225 / 1000)
    run("read_document", ctx, path="d.pdf", layout=True)
    assert b"rich_layout_recognition" in seen[1]["body"]
    assert KEY not in r.text


def test_read_document_cut_and_size_limit(api):
    ctx, seen, reply, cfg = api
    reply["/v1/tools/ocr"] = (200, "application/json", json.dumps({"pages": [{"text": "a" * 500}]}).encode())
    (ctx.workdir / "d.png").write_bytes(b"png")
    cfg.limits["media.ocr_chars"] = 100
    r = run("read_document", ctx, path="d.png")
    assert r.ok and r.text.startswith("--- page 1 ---\n") and "cut" in r.text
    assert len(r.text.split("\n[cut")[0]) == 100 and r.data["cost"] == pytest.approx(0.225 / 1000)
    cfg.limits["media.ocr_bytes"] = 1
    n = len(seen)
    big = run("read_document", ctx, path="d.png")
    assert not big.ok and "limit" in big.text and len(seen) == n


def test_media_limits_defaults():
    d = limits.get_default
    assert (d("media.tts_chars"), d("media.asr_bytes"), d("media.ocr_bytes")) == (10000, 8 * 1024 ** 2, 100 * 1024 ** 2)
    assert (d("media.ocr_chars"), d("media.timeout_seconds")) == (100000, 180)
    assert (d("media.ocr_usd_per_1000_pages"), d("media.tts_usd_per_10000_chars"), d("media.asr_usd_per_hour")) == (0.225, 0.45, 0.116)


def test_the_key_lock_is_asked_and_a_foreign_address_gets_no_key(api, monkeypatch):
    """key-lock.md: the media tools send the key only where the lock lets it go."""
    ctx, seen, reply, cfg = api
    reply["/v1/tools/tts"] = (200, "audio/wav", WAV)
    assert run("speak", ctx, text="hi").ok
    assert CHECKED and CHECKED[-1].endswith("/v1/tools/tts")
    monkeypatch.setattr(media, "HOST", "deepseek.example.net")
    cfg.providers["deepseek"]["url"] = "https://deepseek.example.net/v1"
    before = len(seen)
    r = run("speak", ctx, text="hi")
    assert not r.ok and KEY not in r.text and len(seen) == before
