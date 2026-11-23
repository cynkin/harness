"""Looser limits, job 1: defaults, the old-default mapping, window and timeout."""
import pytest

from cuse import config as cfgmod
from cuse.config import Config, load
from cuse.llm import Model


def _home(tmp_path, monkeypatch, toml):
    path = tmp_path / "cuse.toml"
    path.write_text(toml, encoding="utf-8")
    monkeypatch.setenv("CUSE_CONFIG", str(path))
    return load(None)


@pytest.mark.parametrize("name,old,new", [
    ("steps", 60, 0), ("seconds", 900, 0), ("result_chars", 6000, 40000), ("step_tokens", 4000, 16000),
    ("context_tokens", 60000, 256000), ("context_tokens", 128000, 256000),
])
def test_old_defaults_mapped(tmp_path, monkeypatch, name, old, new):
    cfg = _home(tmp_path, monkeypatch, f"[limits]\n{name} = {old}\n")
    assert cfg.limit(name) == new


def test_own_numbers_kept(tmp_path, monkeypatch):
    cfg = _home(tmp_path, monkeypatch, "[limits]\nsteps = 30\nseconds = 600\nresult_chars = 9000\ncontext_tokens = 90000\n")
    assert (cfg.limit("steps"), cfg.limit("seconds"), cfg.limit("result_chars"), cfg.limit("context_tokens")) == (30, 600, 9000, 90000)


def test_profile_result_chars_not_mapped(tmp_path, monkeypatch):
    cfg = _home(tmp_path, monkeypatch, '[profiles."small*"]\nresult_chars = 6000\n[limits]\nresult_chars = 6000\n')
    assert cfg.profiles["small*"]["result_chars"] == 6000
    assert cfg.limit("result_chars") == 40000


def test_defaults_and_zero():
    cfg = Config()
    assert (cfg.limit("steps"), cfg.limit("seconds"), cfg.limit("tokens")) == (0, 0, 2_000_000)
    assert (cfg.limit("result_chars"), cfg.limit("context_tokens"), cfg.limit("step_tokens")) == (40000, 256000, 16000)
    assert cfg.limit_by() == "cost" and cfg.cost_cap() == 2.0
    cfg.limits["tokens"] = 0
    assert cfg.limit("tokens") == 0


def test_cost_without_cap_falls_back():
    cfg = Config()
    cfg.limits["cost"] = 0
    assert cfg.limit_by() == "tokens"


def test_project_narrowing_with_off_home():
    cfg = Config()
    cfgmod.narrow(cfg, {"limits": {"steps": 40, "seconds": 0}})
    assert cfg.limit("steps") == 40 and cfg.limit("seconds") == 0
    assert "limits.seconds = 0" in cfg.ignored
    cfgmod.narrow(cfg, {"limits": {"steps": 100, "tokens": 0}})
    assert cfg.limit("steps") == 40 and cfg.limit("tokens") == 2_000_000


def _model(extra=None, profiles=None):
    cfg = Config()
    cfg.providers = {"p": {"url": "http://x/v1", "key_env": "", **(extra or {})}}
    cfg.profiles = profiles or {}
    return Model("p:m", cfg)


def test_timeout_default_and_window():
    m = _model()
    assert m.timeout == 300 and m.context_limit() is None
    assert _model({"timeout": 20}).timeout == 20
    assert _model({"window": 1_000_000}).context_limit() == 1_000_000
    assert _model({"num_ctx": 8192, "window": 1000}).context_limit() == 8192
    assert _model(profiles={"m": {"window": 500_000}}).context_limit() == 500_000


def test_settings_put_accepts_zero_for_steps_seconds_tokens_only():
    from cuse.app import store
    for name in ("steps", "seconds", "tokens"):
        assert store._check_settings({"limits": {name: 0}}, Config()) == [("limits", name, 0)]
    for name in ("result_chars", "context_tokens", "step_tokens"):
        with pytest.raises(ValueError):
            store._check_settings({"limits": {name: 0}}, Config())
    with pytest.raises(ValueError):
        store._check_settings({"limits": {"steps": -1}}, Config())
