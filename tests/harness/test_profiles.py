"""Model profiles (docs/designs/local-harness.md, section 1): matching, precedence, and what the
Ollama body takes from them. Hosted request bodies are unchanged."""
from cuse import config as config_mod, llm
from cuse.config import Config

from .test_llm import USER, completion, config, fake  # noqa: F401  (fake is a fixture)

OLLAMA_REPLY = {"message": {"role": "assistant", "content": "ok"}, "done": True}


def cfg(profiles=None, **ollama):
    return Config(models={"driver": ["ollama:qwen3:14b"]}, profiles=profiles or {},
                  providers={"ollama": {"kind": "ollama", "url": "http://{host}:11434", **ollama},
                             "deepseek": {"kind": "openai", "url": "https://x"}})


def test_kind_defaults():
    c = cfg()
    hosted = llm.profile("deepseek:deepseek-flash", c)
    assert hosted == {"tier": "large", "calls": "native"}
    local = llm.profile("ollama:some-model:7b", c)
    assert local == {"tier": "small", "calls": "native", "parallel_calls": False, "temperature": 0.2,
                     "think": "plan", "result_chars": 2500}


def test_an_openai_url_on_port_11434_is_ollama():
    c = Config(providers={"o": {"kind": "openai", "url": "http://h:11434/v1"}})
    assert llm.profile("o:m", c)["tier"] == "small"


def test_provider_settings_beat_kind_defaults_and_think_is_named():
    p = llm.profile("ollama:other", cfg(temperature=0.5, think=False, result_chars=3000, toolsets=["files"]))
    assert (p["temperature"], p["think"], p["result_chars"], p["toolsets"]) == (0.5, "never", 3000, ["files"])
    assert llm.profile("ollama:other", cfg(think=True))["think"] == "always"


def test_shipped_entry_matches_qwen3_and_the_persons_entry_wins():
    assert llm.profile("ollama:qwen3:14b", cfg())["tier"] == "small"
    assert "qwen3:*" in llm._shipped_profiles()
    mine = cfg({"qwen3:*": {"calls": "constrained", "temperature": 0.1}}, temperature=0.6)
    p = llm.profile("ollama:qwen3:14b", mine)
    assert p["calls"] == "constrained" and p["temperature"] == 0.1    # profile over provider
    assert llm.profile("ollama:llama3:8b", mine)["calls"] == "native"


def test_a_pattern_may_name_the_whole_spec():
    p = llm.profile("deepseek:deepseek-flash", cfg({"deepseek:*": {"tier": "medium"}}))
    assert p["tier"] == "medium"


def test_profiles_read_from_cuse_toml(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('[profiles."qwen3:*"]\ncalls = "constrained"\n[profiles.bad]\n', encoding="utf-8")
    loaded = config_mod.load(path)
    assert loaded.profiles == {"qwen3:*": {"calls": "constrained"}, "bad": {}}


def test_the_ollama_body_takes_temperature_and_think_from_the_profile(fake):
    c = config(fake, {"driver": ["ol:q"]}, temperature=0.6)
    c.profiles = {"q": {"temperature": 0.3, "think": "always"}}
    fake.script += [(200, OLLAMA_REPLY, 0), (200, OLLAMA_REPLY, 0)]
    llm.provider("driver", c).chat(USER)
    c.profiles = {"q": {"think": "plan"}}
    llm.provider("driver", c).chat(USER)
    first, second = fake.seen[0][1], fake.seen[1][1]
    assert first["options"]["temperature"] == 0.3 and first["think"] is True
    assert second["options"]["temperature"] == 0.6 and "think" not in second   # "plan": the loop decides


TOOLS = [{"type": "function", "function": {"name": "add", "description": "adds",
                                           "parameters": {"type": "object", "properties": {"a": {"type": "integer"}}}}}]


def test_hosted_bodies_are_unchanged_by_any_profile(fake):
    """The body a hosted model gets is the same with and without a profile naming it."""
    bodies = []
    for profiles in ({}, {"*": {"tier": "small", "calls": "constrained", "think": "always", "temperature": 0.1,
                                "parallel_calls": False}}):
        c = config(fake, {"driver": ["a:deepseek-flash"]})
        c.profiles = profiles
        fake.script.append((200, completion("hi"), 0))
        llm.provider("driver", c).chat(USER, TOOLS, max_tokens=50, thinking=False)
        bodies.append(fake.seen[-1][1])
    assert bodies[0] == bodies[1]
    assert bodies[0] == {"model": "deepseek-flash", "messages": USER, "tools": TOOLS, "max_tokens": 50,
                         "thinking": {"type": "disabled"}}
