"""The local-model side of cuse/llm.py (docs/designs/local-models.md): the context limit of a
chain, and the sampling and thinking settings sent to Ollama."""
from cuse import llm
from cuse.config import Config

from .test_llm import USER, completion, config, fake  # noqa: F401  (fake is a fixture)

OLLAMA_REPLY = {"message": {"role": "assistant", "content": "ok"}, "done": True}


def test_context_limit_smallest_num_ctx(fake):
    cfg = config(fake, {"driver": ["a:x", "ol:q", "ol2:q"]})
    cfg.providers["ol2"] = {**cfg.providers["ol"], "num_ctx": 16384}
    assert llm.provider("driver", cfg).context_limit() == 16384


def test_context_limit_none_for_hosted_only(fake):
    chain = llm.provider("driver", config(fake, {"driver": ["a:x", "b:y"]}))
    assert chain.context_limit() is None
    assert chain.models[0].context_limit() is None
    assert llm.Provider().context_limit() is None


def test_model_context_limit(fake):
    m = llm.Model("ol:q", config(fake, {}))
    assert m.context_limit() == 32768


def test_ollama_defaults_temperature_and_leaves_thinking(fake):
    fake.script.append((200, OLLAMA_REPLY, 0))
    llm.provider("driver", config(fake, {"driver": ["ol:q"]})).chat(USER)
    body = fake.seen[0][1]
    assert body["options"] == {"temperature": 0.2, "num_ctx": 32768}
    assert "think" not in body


def test_ollama_settings_from_the_provider(fake):
    cfg = config(fake, {"driver": ["ol:q"]})
    cfg.providers["ol"].update(temperature=0.6, top_p=0.9, think=False)
    fake.script += [(200, OLLAMA_REPLY, 0), (200, OLLAMA_REPLY, 0)]
    chain = llm.provider("driver", cfg)
    chain.chat(USER)                            # thinking=None: cuse.toml's think applies
    chain.chat(USER, thinking=True)             # the caller's choice wins
    first, second = fake.seen[0][1], fake.seen[1][1]
    assert first["options"] == {"temperature": 0.6, "top_p": 0.9, "num_ctx": 32768}
    assert first["think"] is False and second["think"] is True


def test_hosted_providers_get_no_sampling_settings(fake):
    cfg = config(fake, {"driver": ["a:x"]}, temperature=0.1, top_p=0.5, think=True)
    fake.script.append((200, completion("hi"), 0))
    llm.provider("driver", cfg).chat(USER)
    body = fake.seen[0][1]
    assert not {"temperature", "top_p", "think", "thinking", "options"} & set(body)


def test_context_limit_with_a_real_config_shape():
    cfg = Config(models={"driver": ["deepseek:deepseek-flash", "ollama:qwen3:14b"]},
                 providers={"deepseek": {"kind": "openai", "url": "https://x"},
                            "ollama": {"kind": "ollama", "url": "http://{host}:11434", "num_ctx": 24576}})
    assert llm.provider("driver", cfg).context_limit() == 24576
