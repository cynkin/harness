"""The provider catalog (docs/designs/provider-catalog.md) with a small local copy of the
Models.dev format. No network."""
import json

import pytest

from cuse import catalog, cli
from cuse import config as config_module
from cuse.llm import Usage, cost, prices

RAW = {
    "deepseek": {"id": "deepseek", "name": "DeepSeek", "env": ["DEEPSEEK_API_KEY"], "api": "https://api.deepseek.com",
                 "models": {"deepseek-flash": {"cost": {"input": 9, "output": 9}}}},
    "groq": {"id": "groq", "name": "Groq", "env": ["GROQ_API_KEY"], "npm": "@ai-sdk/groq",
             "models": {"llama-x": {"name": "Llama X", "cost": {"input": 0.05, "output": 0.08, "cache_read": 0.01},
                                    "limit": {"context": 131072, "output": 8192}, "tool_call": True,
                                    "modalities": {"input": ["text", "image"]}}}},
    "sketchy": {"name": "Sketchy", "env": ["S_KEY"], "api": "http://plain.example.com/v1",
                "models": {"m": {"cost": {"input": 1, "output": 1}}}},
    "nomodels": {"name": "Empty", "api": "https://e.example.com", "models": {}},
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    (tmp_path / "cuse.toml").write_text('[providers.deepseek]\nkind = "openai"\nurl = "https://api.deepseek.com"\n',
                                        encoding="utf-8")
    monkeypatch.setenv("CUSE_HOME", str(tmp_path))
    monkeypatch.setenv("CUSE_CONFIG", str(tmp_path / "cuse.toml"))
    monkeypatch.setattr(config_module, "ROOT", tmp_path)
    monkeypatch.setattr(config_module, "home", lambda: tmp_path)
    assert catalog.refresh(tmp_path, get=lambda url: json.dumps(RAW).encode()) == 4
    return tmp_path


def test_refresh_keeps_the_fields_and_drops_plain_http(home):
    data = catalog.load(home)
    g = data["groq"]
    assert g["url"] == catalog.KNOWN_URLS["groq"] and g["env"] == "GROQ_API_KEY"
    m = g["models"]["llama-x"]
    assert (m["input"], m["output"], m["cache_read"], m["context"], m["tools"], m["images"]) == (0.05, 0.08, 0.01, 131072, True, True)
    assert data["sketchy"]["url"] == ""                      # http is never kept as an address
    ids = [r["id"] for r in catalog.listing(home, configured={"deepseek"})]
    assert ids == ["deepseek", "groq"]                      # no address or no models: not usable
    assert catalog.listing(home, configured={"deepseek"})[0]["configured"] is True
    assert [r["id"] for r in catalog.listing(home, "gro")] == ["groq"]


def test_add_writes_a_provider_and_never_replaces_one(home, capsys):
    assert cli.providers_command(["add", "groq"], home) == 0
    cfg = config_module.load(home / "cuse.toml")
    assert cfg.providers["groq"] == {"kind": "openai", "url": catalog.KNOWN_URLS["groq"], "key_env": "GROQ_API_KEY",
                                     "timeout": 120}
    assert "api.groq.com" in capsys.readouterr().out
    before = (home / "cuse.toml").read_text(encoding="utf-8")
    assert cli.providers_command(["add", "deepseek"], home) == 1  # already there: left as it is
    assert cli.providers_command(["add", "sketchy"], home) == 2   # not usable
    assert (home / "cuse.toml").read_text(encoding="utf-8") == before
    assert cli.providers_command(["show", "groq"], home) == 0
    assert "llama-x" in capsys.readouterr().out


def test_cost_uses_prices_first_then_the_catalog(home):
    u = Usage(1_000_000, 0, 1_000_000)
    assert cost("groq:llama-x", u) == pytest.approx(0.05 + 0.08)
    assert cost("groq:llama-x", Usage(1_000_000, 1_000_000, 0)) == pytest.approx(0.01)
    hit, miss, out = prices("deepseek:deepseek-flash")
    assert cost("deepseek:deepseek-flash", u) == pytest.approx(miss + out)   # the built-in price, not the catalog's 9
    assert cost("ollama:llama-x", u) == 0                    # another provider's name: never guessed
    assert cost("groq:unknown", u) == 0 and cost("llama-x", u) == 0


def test_no_catalog_lists_nothing(tmp_path):
    assert catalog.load(tmp_path) == {} and catalog.price("groq:llama-x", tmp_path) is None
