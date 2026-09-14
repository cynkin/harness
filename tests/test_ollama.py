"""What comes back from Ollama, read the way the engine needs it."""
import pytest

from agent import config, ollama, timing


def _serve(monkeypatch, body):
    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return body

    monkeypatch.setattr(ollama, "_HTTP",
                        type("Session", (), {"post": lambda self, *a, **k: Reply()})())


def test_each_model_always_gets_its_own_context_size(monkeypatch):
    """A size that changed between calls reloads the model; too big, they swap."""
    sent = []

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"response": "ok"}

    monkeypatch.setattr(ollama, "_HTTP", type("Session", (), {
        "post": lambda self, url, json=None, timeout=None: sent.append(json["options"]) or Reply()})())
    ollama.generate(config.VLM, "describe")
    ollama.generate(config.PLANNER, "plan")
    ollama.generate(config.PLANNER, "plan", num_ctx=2048)
    assert [o.get("num_ctx") for o in sent] == [config.VLM_CTX, config.PLANNER_CTX, 2048]
    timing.reset()


def test_the_reply_is_the_response(monkeypatch):
    _serve(monkeypatch, {"response": '{"index": 4}', "done_reason": "stop"})
    assert ollama.generate(config.VLM, "which?") == '{"index": 4}'


def test_an_answer_filed_under_thinking_is_still_read(monkeypatch):
    """qwen3-vl answered correctly into `thinking` and left `response` empty."""
    _serve(monkeypatch, {"response": "", "thinking": '{"index": 4}', "done_reason": "stop"})
    assert ollama.generate(config.VLM, "which?") == '{"index": 4}'


def test_a_model_that_only_thinks_fails_loudly(monkeypatch):
    """Out of tokens while still thinking: say so, rather than return nothing."""
    _serve(monkeypatch, {"response": "", "thinking": "<think>\nGot it, let's break this",
                         "done_reason": "length"})
    with pytest.raises(RuntimeError, match="thinking model"):
        ollama.generate(config.VLM, "describe")
    timing.reset()
