"""Keys and tokens are taken out of error texts (internal notes, FF-079)."""
import pytest

from cuse import llm
from cuse.redact import MARK, redact
from tests.harness.test_llm import completion, config, fake  # noqa: F401  (fixtures)


@pytest.mark.parametrize("text,gone", [
    ('{"error":"bad key sk-ant-api03-abcdefghijklmnopqrstu"}', "sk-ant-api03-abcdefghijklmnopqrstu"),
    ("sk-proj-ABCDEFGHIJKLMNOPQRSTUV in use", "sk-proj-ABCDEFGHIJKLMNOPQRSTUV"),
    ("https://x.example/v1?key=AIzaSyAbcdefghijklmnopqrstuvwxyz0123456&alt=json", "AIzaSyAbcdefghij"),
    ("GET /a?access_token=abc.def.ghi&x=1", "abc.def.ghi"),
    ("https://b.s3.amazonaws.com/o?X-Amz-Signature=deadbeef1234", "deadbeef1234"),
    ("Authorization: Bearer abcdefghijklmnop", "abcdefghijklmnop"),
    ("authorization=Token zzzzyyyyxxxx", "zzzzyyyyxxxx"),
    ("headers {'x-api-key': 'k-123456789'}", "k-123456789"),
    ("http://user:pa55w0rd@proxy.example:8080", "pa55w0rd"),
    ('{"api_key": "abc123secret"}', "abc123secret"),
    ("token ghp_abcdefghijklmnopqrstuvwxyz0123", "ghp_abcdefghijklmnopqrstuvwxyz0123"),
    ("xoxb-1234567890-abcdefghij", "xoxb-1234567890-abcdefghij"),
])
def test_key_shaped_values_are_redacted(text, gone):
    out = redact(text)
    assert gone not in out and MARK in out, out


@pytest.mark.parametrize("text", [
    "model gpt-4o not found", "req_abc123 failed", "HTTP 503 overloaded", "https://example.com/a?q=cats",
    "error 7f3e2a1c-1234-4cde-8f00-123456789abc", "the task was skipped",
])
def test_ordinary_text_is_kept(text):
    assert redact(text) == text


def test_configured_values_are_redacted_and_short_ones_ignored():
    assert redact("key is mysecretvalue12!", ["mysecretvalue12"]) == f"key is {MARK}!"
    assert redact("a b c", ["b"]) == "a b c"


def test_long_text_is_cut():
    assert len(redact("a" * 200_000)) < 70_000


def test_a_provider_error_never_carries_the_key(fake, monkeypatch):
    monkeypatch.setenv("CUSE_TEST_KEY", "sekret-value-0123456789")
    cfg = config(fake, {"driver": ["a:x"]}, key_env="CUSE_TEST_KEY")
    fake.script += [(401, {"error": {"message": "invalid key sekret-value-0123456789 (Bearer sekret-value-0123456789)"}}, 0)] * 3
    monkeypatch.setattr(llm.keylock, "check", lambda *a, **k: None)     # the fake server is no key's home
    model = llm.Model("a:x", cfg)
    with pytest.raises((llm.ProviderError, llm._Failed)) as e:
        model.chat([{"role": "user", "content": "hi"}])
    assert "HTTP 401" in str(e.value) and "invalid key" in str(e.value), e.value
    assert "sekret-value-0123456789" not in str(e.value)
