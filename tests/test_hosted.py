"""The hosted text roles (docs/designs/hosted-roles.md), with the SDK stubbed: no network."""
import inspect
import json
import pathlib
import re
import types

import pytest

from agent import config, hosted, loop, timing

ROOT = pathlib.Path(__file__).resolve().parents[1]


class FakeClient:
    """Stands in for anthropic.Anthropic(): records the request, returns `reply`."""

    def __init__(self, text="{}", stop="end_turn", error=None):
        self.sent, self.text, self.stop, self.error = [], text, stop, error
        self.messages = self

    def create(self, **request):
        self.sent.append(request)
        if self.error:
            raise self.error
        return types.SimpleNamespace(
            stop_reason=self.stop,
            content=[types.SimpleNamespace(type="text", text=self.text)],
            usage=types.SimpleNamespace(input_tokens=2000, output_tokens=150))


@pytest.fixture
def client(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(hosted, "_client", lambda: fake)
    timing.reset()
    return fake


def test_generate_returns_the_text_and_records_usage(client):
    client.text = "hello"
    assert hosted.generate("say hello", label="decomposing") == "hello"
    assert client.sent[0]["model"] == config.HOSTED_MODEL
    assert client.sent[0]["messages"] == [{"role": "user", "content": "say hello"}]
    assert "hosted: decomposing" in timing.totals()
    assert hosted.cost("claude-opus-5", 2000, 150) == pytest.approx(0.01375)


def test_a_schema_makes_the_reply_parseable_json(client):
    schema = {"type": "object", "properties": {"steps": {"type": "array"}}}
    client.text = json.dumps({"steps": ["a"]})
    assert json.loads(hosted.generate("split", schema=schema)) == {"steps": ["a"]}
    assert client.sent[0]["output_config"]["format"] == {"type": "json_schema", "schema": schema}
    assert "temperature" not in client.sent[0], "the current models choose their own sampling"


def test_a_failed_hosted_call_falls_back_to_the_local_model_once(monkeypatch, capsys):
    monkeypatch.setattr(config, "DECOMPOSE_MODEL", "hosted")
    monkeypatch.setattr(hosted, "_client", lambda: FakeClient(error=ConnectionError("down")))
    local = []
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: local.append(k) or json.dumps({"steps": ["The page is open"]}))
    assert loop.decompose("open the page") == ["The page is open"]
    assert len(local) == 1
    assert ("(hosted planner: splitting the goal failed: ConnectionError; using the local model)"
            in capsys.readouterr().out)
    monkeypatch.setattr(hosted, "_client", lambda: FakeClient(stop="refusal"))
    with pytest.raises(hosted.Failed, match="refusal"):
        hosted.generate("x")


def test_no_image_can_be_sent(client):
    assert "image" not in inspect.signature(hosted.generate).parameters
    with pytest.raises(TypeError):
        hosted.generate("describe this", image=b"png")


def test_only_the_three_roles_call_hosted():
    """The one caller is loop._text, and only the three text roles call that."""
    source = (ROOT / "agent" / "loop.py").read_text(encoding="utf-8")
    functions = dict(re.findall(r"^def (\w+)\((.*?)(?=^def |\Z)", source, re.S | re.M))
    assert [f for f, body in functions.items() if "hosted.generate(" in body] == ["_text"]
    assert sorted(f for f, body in functions.items() if re.search(r"(?<![\w.])_text\(", body) and f != "_text") == \
        ["decompose", "might_differ", "reflect_from_prompt"]
    for path in (ROOT / "agent").glob("*.py"):
        if path.name not in ("loop.py", "hosted.py"):
            assert "hosted.generate(" not in path.read_text(encoding="utf-8"), path.name


def test_the_timing_report_prints_hosted_cost(client):
    hosted.generate("a")
    hosted.generate("b")
    assert "hosted calls: 2, ~$0.03" in timing.report()
    timing.reset()
    assert "hosted calls" not in timing.report()


def test_roles_default_to_local():
    assert (config.DECOMPOSE_MODEL, config.REFLECT_MODEL, config.DIFFER_MODEL) == \
        ("local", "local", "local")


def test_a_role_set_to_hosted_uses_it(monkeypatch, client):
    monkeypatch.setattr(config, "REFLECT_MODEL", "hosted")
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: pytest.fail("the local model was asked"))
    client.text = json.dumps({"problem": "a dialog is in front", "next": "Click Skip."})
    assert loop.reflect_from_prompt("REFLECT PROMPT") is not None
    assert client.sent[0]["messages"][0]["content"] == "REFLECT PROMPT"
