"""A media write asks when a local model drives (multimodal.md 3; owner, 7 Dec)."""
import pytest

from cuse.config import Config
from cuse.tools import registry
from cuse.types import Context

from tests.harness.test_gate import FakeSession, make, policy  # noqa: F401


def _ctx(gate_ctx, local):
    gate, ctx = gate_ctx
    url = "http://localhost:11434" if local else "https://api.deepseek.com/v1"
    ctx.config.providers = {"drv": {"kind": "ollama" if local else "openai", "url": url}}
    ctx.config.models = {"driver": ["drv:some-model"]}
    return gate, ctx


@pytest.mark.parametrize("mode", ["ask", "edits", "goal"])
def test_speak_asks_with_a_local_driver(make, mode):  # noqa: F811
    gate, ctx = _ctx(make(mode=mode), local=True)
    assert ctx.config.chain("driver") == ["drv:some-model"]
    d = gate.check(registry.get("speak"), {"text": "hello"}, ctx)
    assert d.verdict == "ask" and d.kind == "media_write"


def test_speak_is_not_asked_with_a_hosted_driver(make):  # noqa: F811
    gate, ctx = _ctx(make(mode="edits"), local=False)
    assert gate.check(registry.get("speak"), {"text": "hello"}, ctx).verdict == "allow"


@pytest.mark.parametrize("name", ["transcribe", "read_document"])
def test_reads_go_ahead_with_a_local_driver(make, name):  # noqa: F811
    gate, ctx = _ctx(make(mode="edits"), local=True)
    (ctx.workdir / "a.wav").write_bytes(b"RIFF")
    assert gate.check(registry.get(name), {"path": "a.wav"}, ctx).verdict == "allow"
