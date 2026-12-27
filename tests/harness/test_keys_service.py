"""The key broker's pure parts, in-process (docs/designs/key-broker.md, job 1): no service, no network."""
from __future__ import annotations

import base64
import io
import json
import os

import pytest

from cuse_keys import service
from cuse_keys.send import Redactor, check_call, load_limits
from cuse_keys.vault import Vault, default_paths, origin
from cuse_keys.wire import read_frame, write_frame

KEY = "sk-test-0123456789abcdef"
URL = "https://api.deepseek.com/chat/completions"
LIMITS = load_limits({})


class Who:
    def __init__(self, elevated):
        self.elevated = elevated


class FakeResp:
    def __init__(self, chunks, headers=None, status=200):
        self.chunks, self.headers, self.status_code = chunks, headers or {}, status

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


@pytest.fixture
def vault(tmp_path):
    v = Vault(tmp_path / "vault.dat", lambda b: b[::-1], lambda b: b[::-1])
    v.set("deepseek", KEY, "https://api.deepseek.com", kind="openai")
    return v


def ask(vault, req, elevated=False, session=None, marker=None, log=None, tmp=None):
    buf = io.BytesIO()
    write_frame(buf, req)
    buf.seek(0)
    out = io.BytesIO()

    class Duplex:
        read = buf.read

        def write(self, b):
            out.write(b)
    service.handle(Duplex(), vault, LIMITS, Who(elevated), log, marker or "no-such-marker",
                   service.admin_helper_alive, session)
    out.seek(0)
    frames = []
    while True:
        try:
            frames.append(read_frame(out))
        except EOFError:
            return frames


def call(**over):
    req = {"do": "call", "provider": "deepseek", "url": URL, "method": "POST", "json": {"m": 1}}
    req.update(over)
    return req


def text(frames):
    return json.dumps(frames)


# ---------------------------------------------------------------- frames

def test_frames_round_trip():
    buf = io.BytesIO()
    obj = {"a": 1, "b": "é☃", "c": base64.b64encode(b"\x00\xff").decode()}
    write_frame(buf, obj)
    write_frame(buf, {"x": []})
    buf.seek(0)
    assert read_frame(buf) == obj and read_frame(buf) == {"x": []}
    with pytest.raises(EOFError):
        read_frame(buf)


def test_frame_over_the_limit_and_truncated():
    buf = io.BytesIO()
    write_frame(buf, {"a": "x" * 100})
    buf.seek(0)
    with pytest.raises(ValueError):
        read_frame(buf, 10)
    with pytest.raises(EOFError):
        read_frame(io.BytesIO(buf.getvalue()[:20]))


# ---------------------------------------------------------------- origin and vault

@pytest.mark.parametrize("url,want", [
    ("https://API.DeepSeek.com/x", "https://api.deepseek.com"),
    ("https://api.deepseek.com:443/x", "https://api.deepseek.com"),
    ("http://localhost:80", "http://localhost"),
    ("http://localhost:11434/api/chat", "http://localhost:11434"),
    ("https://evil.com@api.deepseek.com/", "https://api.deepseek.com"),
    ("api.deepseek.com/x", ""), ("", ""), ("https:///x", ""),
])
def test_origin_normalisation(url, want):
    assert origin(url) == want


def test_origin_matches_keylock():
    from cuse import keylock
    for u in ("https://A.b:443/", "http://h:8080/x", "https://h:444", "nope"):
        assert origin(u) == keylock.origin(u)


def test_vault_never_lists_keys(vault, tmp_path):
    shown = json.dumps(vault.list()) + json.dumps(vault.origins("deepseek")) + json.dumps(vault.paths("deepseek"))
    assert KEY not in shown
    assert vault.list() == [{"provider": "deepseek", "origins": ["https://api.deepseek.com"]}]
    assert vault.has("deepseek") and not vault.has("other")
    assert vault.paths("deepseek") == default_paths("openai")
    assert default_paths("ollama") == ["/api/chat", "/api/tags"]
    assert not list(tmp_path.glob("*.tmp"))


def test_vault_allow_delete_and_bad_input(vault):
    vault.allow("deepseek", origin_url="https://Other.example:443/x", path="/v1/embeddings")
    assert "https://other.example" in vault.origins("deepseek")
    assert "/v1/embeddings" in vault.paths("deepseek")
    for bad in ("v1/x", "/a/../b", "/a?b=1"):
        with pytest.raises(ValueError):
            vault.allow("deepseek", path=bad)
    with pytest.raises(ValueError):
        vault.allow("nokey", origin_url="https://x.com")
    vault.delete("deepseek")
    assert not vault.has("deepseek")


# ---------------------------------------------------------------- call checks

def test_good_call_passes_check(vault):
    assert check_call(vault, call(), LIMITS) == ""


def test_call_refuses_foreign_origin(vault):
    err = check_call(vault, call(url="https://evil.example/chat/completions"), LIMITS)
    assert "tied to https://api.deepseek.com" in err and "https://evil.example" in err
    assert KEY not in err
    assert check_call(vault, call(url="http://api.deepseek.com/chat/completions"), LIMITS)
    assert check_call(vault, call(url="https://user@api.deepseek.com/chat/completions"), LIMITS)


def test_call_refuses_unlisted_path_and_no_key(vault):
    assert "paths" in check_call(vault, call(url="https://api.deepseek.com/v1/keys"), LIMITS)
    assert "paths" in check_call(vault, call(url="https://api.deepseek.com/models/../keys"), LIMITS)
    assert check_call(vault, call(provider="nobody"), LIMITS)


@pytest.mark.parametrize("name", ["Authorization", "authorization", "AUTHORIZATION", "Cookie", "cOOkie",
                                  "Proxy-Authorization", "proxy-foo"])
def test_call_refuses_credential_headers(vault, name):
    assert name in check_call(vault, call(headers={name: "x"}), LIMITS)
    assert check_call(vault, call(headers={"Content-Type": "application/json"}), LIMITS) == ""


def test_call_refuses_oversized_body(vault):
    big = base64.b64encode(b"x" * (2 * 1024 * 1024)).decode()
    limits = load_limits({"keys.max_body_mb": 1})
    assert "limit" in check_call(vault, call(json=None, body_b64=big), limits)
    assert check_call(vault, call(json=None, body_b64=big), LIMITS) == ""


def test_limits_defaults_and_clamps():
    assert LIMITS == {"keys.max_body_mb": 32, "keys.timeout_seconds": 600, "keys.max_streams": 16,
                      "keys.idle_frame_seconds": 120}
    got = load_limits({"keys.max_body_mb": 99999, "keys.max_streams": 0, "keys.timeout_seconds": "x"})
    assert got["keys.max_body_mb"] == 256 and got["keys.max_streams"] == 1 and got["keys.timeout_seconds"] == 600


# ---------------------------------------------------------------- changes

@pytest.mark.parametrize("req", [
    {"do": "set", "provider": "p", "key": "k1", "origin": "https://p.example"},
    {"do": "allow", "provider": "deepseek", "origin": "https://p.example"},
    {"do": "delete", "provider": "deepseek"},
    {"do": "export", "provider": "deepseek"},
])
def test_changes_refuse_non_elevated(vault, req):
    frames = ask(vault, req, elevated=False)
    assert "administrator" in frames[0]["error"]
    assert KEY not in text(frames)
    assert vault.has("deepseek") and not vault.has("p")
    assert vault.origins("deepseek") == ["https://api.deepseek.com"]


@pytest.mark.parametrize("do", ["set", "allow", "delete", "export"])
def test_changes_refuse_while_admin_marker_exists(vault, tmp_path, do):
    marker = tmp_path / "admin-session.marker"
    marker.write_text("1")
    frames = ask(vault, {"do": do, "provider": "deepseek", "key": "new", "origin": "https://x.example"},
                 elevated=True, marker=marker)
    assert "admin helper" in frames[0]["error"] and KEY not in text(frames)
    assert vault.secret("deepseek") == KEY
    marker.unlink()
    assert "error" not in ask(vault, {"do": "allow", "provider": "deepseek", "path": "/v1/x"},
                              elevated=True, marker=marker)[0]


def test_elevated_changes_work_and_export_is_the_only_key(vault):
    assert ask(vault, {"do": "set", "provider": "p", "key": "k-p", "origin": "https://p.example"}, True) == [{"ok": True}]
    assert ask(vault, {"do": "allow", "provider": "p", "origin": "https://q.example"}, True) == [{"ok": True}]
    assert vault.origins("p") == ["https://p.example", "https://q.example"]
    assert ask(vault, {"do": "export", "provider": "p"}, True) == [{"key": "k-p"}]
    assert ask(vault, {"do": "delete", "provider": "p"}, True) == [{"ok": True}]
    assert ask(vault, {"do": "set", "provider": "ollama", "key": "k", "origin": "http://localhost:11434"}, True)
    assert vault.paths("ollama") == ["/api/chat", "/api/tags"]


def test_no_answer_contains_the_key(vault):
    for req in ({"do": "has", "provider": "deepseek"}, {"do": "list"}, {"do": "nope", "provider": "deepseek"},
                {"do": "set", "provider": "deepseek", "key": "", "origin": "https://x.example"},
                call(url="https://evil.example/chat/completions"), call(headers={"Authorization": KEY})):
        for elevated in (False, True):
            assert KEY not in text(ask(vault, req, elevated))
    assert ask(vault, {"do": "has", "provider": "deepseek"}) == [{"key": True, "origins": ["https://api.deepseek.com"]}]


# ---------------------------------------------------------------- the answer

def test_call_adds_key_and_never_returns_it(vault):
    resp = FakeResp([b'{"ok":1}'], {"Authorization": f"Bearer {KEY}", "X-Echo": f"hi {KEY}", "Content-Length": "9",
                                     "Content-Type": "application/json"})
    sess = FakeSession(resp)
    frames = ask(vault, call(), session=sess)
    method, url, kw = sess.calls[0]
    assert (method, url) == ("POST", URL)
    assert kw["headers"]["Authorization"] == f"Bearer {KEY}"
    assert kw["proxies"] == {"http": None, "https": None} and kw["allow_redirects"] is False and kw["verify"]
    assert KEY not in text(frames)
    head = frames[0]
    assert head["status"] == 200 and "Authorization" not in head["headers"]
    assert "Content-Length" not in head["headers"] and head["headers"]["X-Echo"] == "hi [key]"
    body = b"".join(base64.b64decode(f["chunk_b64"]) for f in frames if "chunk_b64" in f)
    assert body == b'{"ok":1}' and frames[-1] == {"end": True}


def test_key_echoed_in_body_is_replaced(vault):
    frames = ask(vault, call(), session=FakeSession(FakeResp([f"you sent {KEY}!".encode()])))
    body = b"".join(base64.b64decode(f["chunk_b64"]) for f in frames if "chunk_b64" in f)
    assert body == b"you sent [key]!" and KEY not in text(frames)


@pytest.mark.parametrize("cut", range(1, len(KEY)))
def test_key_split_across_two_chunks_is_replaced(vault, cut):
    data = f"a {KEY} b".encode()
    at = 2 + cut
    frames = ask(vault, call(), session=FakeSession(FakeResp([data[:at], data[at:]])))
    body = b"".join(base64.b64decode(f["chunk_b64"]) for f in frames if "chunk_b64" in f)
    assert body == b"a [key] b" and KEY not in text(frames)


def test_redactor_many_small_chunks_and_flush():
    r = Redactor("abcd")
    out = b"".join(r.feed(bytes([c])) for c in b"xxabcdyyabcz") + r.flush()
    assert out == b"xx[key]yyabcz"


def test_request_error_does_not_leak_key(vault):
    class Boom:
        def request(self, *a, **k):
            raise RuntimeError(f"failed with {KEY}")
    frames = ask(vault, call(), session=Boom())
    assert "error" in frames[-1] and KEY not in text(frames)


# ---------------------------------------------------------------- log

def test_log_chain_verifies_and_detects_tampering(tmp_path):
    log = service.KeyLog(tmp_path / "log.jsonl")
    log.add("set", "deepseek", "origin https://api.deepseek.com")
    log.add("refused", "deepseek", "foreign origin")
    log.add("delete", "deepseek")
    raw = (tmp_path / "log.jsonl").read_text(encoding="utf-8")
    assert service.verify_log(raw) == 3
    lines = raw.splitlines()
    assert service.verify_log("\n".join(lines[:1] + lines[2:])) == -1                       # a line removed
    assert service.verify_log(raw.replace("foreign origin", "something else")) == -1       # a line changed
    assert service.verify_log("") == 0


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x85"])
def test_a_line_separator_in_the_log_does_not_read_as_tampering(vault, tmp_path, sep):
    """Issue 128: splitlines() cut the line there. The name in a refused call is the caller's own words."""
    log = service.KeyLog(tmp_path / "log.jsonl")
    for i in (1, 2, 3):
        ask(vault, {**call(url="https://evil.example/chat/completions"), "provider": f"a{sep}b{i}"}, log=log)
    raw = (tmp_path / "log.jsonl").read_text(encoding="utf-8")
    assert sep in raw and service.verify_log(raw) == 3
    assert service.verify_log(raw.replace("b2", "b9")) == -1            # a changed line still shows
    lines = raw.split("\n")
    assert service.verify_log("\n".join(lines[:1] + lines[2:])) == -1   # and a removed one


def test_handle_logs_changes_and_refusals_without_keys(vault, tmp_path):
    log = service.KeyLog(tmp_path / "log.jsonl")
    ask(vault, call(url="https://evil.example/chat/completions"), log=log)
    ask(vault, {"do": "set", "provider": "p", "key": "super-secret-k", "origin": "https://p.example"}, True, log=log)
    ask(vault, {"do": "delete", "provider": "p"}, False, log=log)
    raw = (tmp_path / "log.jsonl").read_text(encoding="utf-8")
    assert service.verify_log(raw) == 3
    assert "super-secret-k" not in raw and KEY not in raw


def test_limits_file_missing_or_bad(tmp_path):
    assert service.read_limits(tmp_path / "none.json") == LIMITS
    (tmp_path / "l.json").write_text('{"keys.max_streams": 4}')
    assert service.read_limits(tmp_path / "l.json")["keys.max_streams"] == 4
    (tmp_path / "l.json").write_text("not json")
    assert service.read_limits(tmp_path / "l.json") == LIMITS


# ---------------------------------------------------------------- review fixes

def test_folders_do_not_come_from_the_environment(monkeypatch, tmp_path):
    before = (service.data_dir(), service.program_files_dir(), service.marker_path())
    monkeypatch.setenv("ProgramData", str(tmp_path / "pd"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    assert (service.data_dir(), service.program_files_dir(), service.marker_path()) == before
    assert service.data_dir().name == "cuse-keys" and service.program_files_dir().is_absolute()
    assert service.marker_path() == service.data_dir() / "admin-session.marker"
    assert str(tmp_path) not in str(service.data_dir())


def test_stale_marker_is_not_alive_and_is_deleted(tmp_path):
    marker = tmp_path / "admin-session.marker"
    marker.write_text(json.dumps({"pid": 4242, "started": 1}))
    assert service.stale_marker(marker, alive=lambda pid: False) is True
    assert service.stale_marker(marker, alive=lambda pid: True) is False
    assert service.admin_helper_alive(marker, alive=lambda pid: True) is True and marker.exists()
    assert service.admin_helper_alive(marker, alive=lambda pid: False) is False and not marker.exists()
    assert service.admin_helper_alive(marker) is False                      # no marker at all
    marker.write_text("garbage")                                            # unreadable: still refuses
    assert service.stale_marker(marker, alive=lambda pid: False) is False
    assert service.admin_helper_alive(marker, alive=lambda pid: False) is True


def test_pid_alive_knows_this_process_and_a_dead_one():
    assert service.pid_alive(os.getpid())
    assert not service.pid_alive(0x7FFFFFF0)


def test_marker_written_only_when_the_data_folder_exists(monkeypatch, tmp_path):
    from cuse import elevated
    folder = tmp_path / "cuse-keys"
    monkeypatch.setattr(service, "marker_path", lambda: folder / "admin-session.marker")
    assert elevated.write_admin_marker() is None and not folder.exists()    # no service: nothing written
    folder.mkdir()
    (folder / "admin-session.marker").write_text("forged by a same-user process")
    path = elevated.write_admin_marker(pid=77, now=1.0)
    assert json.loads(path.read_text()) == {"pid": 77, "started": 1.0}      # the old file was replaced
    assert elevated.remove_admin_marker(path, pid=77)


def test_marker_write_failure_in_an_existing_folder_raises(monkeypatch, tmp_path):
    from cuse import elevated
    folder = tmp_path / "cuse-keys"
    folder.mkdir()
    (folder / "admin-session.marker").mkdir()                               # cannot be deleted as a file
    monkeypatch.setattr(service, "marker_path", lambda: folder / "admin-session.marker")
    with pytest.raises(OSError):
        elevated.write_admin_marker()


@pytest.mark.parametrize("name", ["Host", "host ", "X-HTTP-Method-Override", "X-Original-URL", "X-Rewrite-URL",
                                  "Forwarded", "X-Forwarded-Host", "Transfer-Encoding", "Authorization", "Cookie",
                                  "Proxy-Authorization", "Bad Name", "A:B", "", "Content-Type\r\nX"])
def test_header_allowlist_refuses_the_rest(vault, name):
    assert check_call(vault, call(headers={name: "x"}), LIMITS)


@pytest.mark.parametrize("name", ["Content-Type", "content-type", "ACCEPT", "Accept-Encoding", "User-Agent",
                                  "OpenAI-Beta", "OpenAI-Organization", "OpenAI-Project", "HTTP-Referer",
                                  "X-Title", "anthropic-version", "anthropic-beta", "TypeSafe-Danger-Zone-Images"])
def test_header_allowlist_allows_these(vault, name):
    assert check_call(vault, call(headers={name: "x"}), LIMITS) == ""


@pytest.mark.parametrize("value", ["a\r\nHost: evil", "a\nb", "a\rb", "a\0b"])
def test_header_values_with_line_breaks_are_refused(vault, value):
    assert "Content-Type" in check_call(vault, call(headers={"Content-Type": value}), LIMITS)


def test_pipe_sddl_owner_cannot_create_pipe_instances():
    sddl = service.pipe_sddl("S-1-5-21-1-2-3-1001", "S-1-5-80-9")
    owner = next(a for a in sddl.split("(") if a.endswith(";;;S-1-5-21-1-2-3-1001)"))
    mask = owner.split(";")[2]
    assert mask == "0x0012019B" and int(mask, 16) & 0x4 == 0
    assert "GW" not in mask and "GA" not in mask and "GENERIC" not in mask
    assert "(A;;GA;;;BA)" in sddl


class Pieces:
    """A stream that records how much each read asked for, and gives at most 64 KB a time."""

    def __init__(self, data):
        self.data, self.asked = data, []

    def read(self, n):
        self.asked.append(n)
        out, self.data = self.data[:n], self.data[n:]
        return out


def test_read_frame_reads_in_pieces_of_at_most_64k():
    big = {"a": "x" * 300_000}
    buf = io.BytesIO()
    write_frame(buf, big)
    s = Pieces(buf.getvalue())
    assert read_frame(s, 10_000_000) == big
    assert max(s.asked) <= 65536 and len(s.asked) >= 6


def test_read_frame_with_a_huge_claimed_length_does_not_allocate_it():
    s = Pieces(b"\x03\xff\xff\xff" + b"x" * 10)                 # claims ~63 MB, sends 10 bytes
    with pytest.raises(EOFError):
        read_frame(s, 100 * 1024 * 1024)
    assert max(s.asked) <= 65536


class FakeTimer:
    made = []

    def __init__(self, seconds, fn):
        self.seconds, self.fn, self.started, self.cancelled, self.daemon = seconds, fn, False, False, False
        FakeTimer.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


class FakePipe(Pieces):
    handle = 1

    def __init__(self, data=b""):
        super().__init__(data)
        self.out, self.aborted = io.BytesIO(), False

    def abort(self):
        self.aborted = True

    def write(self, b):
        self.out.write(b)


def test_idle_connection_is_closed_by_the_watchdog(vault):
    FakeTimer.made = []
    pipe = FakePipe(b"")                                         # the client sends nothing
    service.handle_one(pipe, vault, LIMITS, None, timer=FakeTimer)
    dog = FakeTimer.made[0]
    assert dog.seconds == LIMITS["keys.idle_frame_seconds"] and dog.started and dog.cancelled
    assert dog.fn == pipe.abort                                  # what the clock would call
    dog.fn()
    assert pipe.aborted


def test_watchdog_is_cancelled_once_the_first_frame_is_in(vault):
    FakeTimer.made = []
    buf = io.BytesIO()
    write_frame(buf, {"do": "version"})
    seen = {}

    class Spy(FakeTimer):
        def cancel(self):
            seen.setdefault("at_first_frame", len(pipe.out.getvalue()) == 0)
            super().cancel()
    pipe = FakePipe(buf.getvalue())
    service.handle_one(pipe, vault, LIMITS, None, timer=Spy)
    assert seen["at_first_frame"] is True                        # cancelled before any answer was written


@pytest.mark.parametrize("url", [
    "https://api.deepseek.com/chat/completions\t", "https://api.deepseek.com/chat/completions\n",
    "https://api.deepseek.com/chat/completions\r", "https://api.deepseek.com/chat/ completions",
    "https://api.deepseek.com/chat/completions\x7f", "https://api.deepseek.com/chat/completions ",
    "https://api.deepseek.com/chat/completions　", "https://api.deepseek.com\\@evil.com/chat/completions",
    "https://api.deepseek.com/models/%2e%2e/chat/completions", "https://api.deepseek.com/chat/%2E%2E",
    "https://api.deepseek.com@evil.com/chat/completions", "https://api.deepseek.com.evil.com/chat/completions",
    "https://api.deepseek.com./chat/completions", "https://[::1]/chat/completions",
    "https://[::ffff:93.184.216.34]:443/chat/completions", "https://evil.com#@api.deepseek.com/chat/completions",
])
def test_odd_urls_are_refused(vault, url):
    assert check_call(vault, call(url=url), LIMITS)


def test_good_urls_still_pass_and_match_what_requests_sends(vault):
    for url in ("https://api.deepseek.com/chat/completions", "https://API.deepseek.com:443/chat/completions",
                "https://api.deepseek.com/chat/completions?x=1"):
        assert check_call(vault, call(url=url), LIMITS) == "", url


@pytest.mark.parametrize("asked,want", [
    ((10, 600), (10, 600)), ([0, 1], (1, 5)), ([99, 99999], (30, 600)), ([5, 60], (5, 60)),
    (None, (10, 600)), ("x", (10, 600)), ([1], (10, 600)), ({"a": 1}, (10, 600)), ([None, None], (10, 600)),
    (20, (20, 20)),
])
def test_timeout_is_the_clients_clamped(vault, asked, want):
    sess = FakeSession(FakeResp([b"{}"]))
    req = call()
    if asked is not None:
        req["timeout"] = asked
    ask(vault, req, session=sess)
    assert sess.calls[0][2]["timeout"] == want


def test_timeout_read_is_capped_by_the_service_limit(vault):
    sess = FakeSession(FakeResp([b"{}"]))
    limits = load_limits({"keys.timeout_seconds": 30})
    from cuse_keys.send import do_call
    do_call(vault, call(timeout=[10, 3000]), limits, lambda o: None, sess)
    assert sess.calls[0][2]["timeout"] == (10, 30)


def test_a_long_stream_is_not_cut_by_a_total_cap(vault, monkeypatch):
    import cuse_keys.send as send
    sess = FakeSession(FakeResp([b"a", b"b", b"c"]))
    frames = []
    send.do_call(vault, call(), load_limits({"keys.timeout_seconds": 5}), frames.append, sess)
    assert frames[-1] == {"end": True}
