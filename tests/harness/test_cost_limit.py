import time
from types import SimpleNamespace

from cuse import loop
from cuse.app import store
from cuse import config as config_module
from cuse.config import Config
from cuse.types import Usage


def _run(config, cost=0.0, tokens=0):
    run = SimpleNamespace(ctx=SimpleNamespace(config=config), steps=0, started=__import__("cuse.awake").awake.clock(),
                          usage=Usage(prompt=tokens), cost=cost, warned=set())
    run.remind = lambda kind, text: None
    run.context_full = lambda: 0
    return run


def test_cost_is_the_default():          # looser-limits.md: one cost guard, $2 a run
    cfg = Config()
    assert cfg.limit_by() == "cost" and cfg.cost_cap() == 2.0
    assert loop.Run.budget(_run(cfg, cost=5.0, tokens=10)) == "cost"


def test_cost_caps_a_run_and_tokens_do_not():
    cfg = Config()
    cfg.limits.update(limit_by="cost", cost=0.5, tokens=10)
    assert loop.Run.budget(_run(cfg, cost=0.1, tokens=10_000)) == ""
    assert loop.Run.budget(_run(cfg, cost=0.6)) == "cost"


def test_cost_without_a_cap_falls_back_to_tokens():
    cfg = Config()
    cfg.limits.update(limit_by="cost", cost=0)
    assert cfg.limit_by() == "tokens"


def test_settings_write_and_read_cost(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text("", encoding="utf-8")
    store.save_settings({"limits": {"limit_by": "cost", "cost": 2.5}}, config_module.load(path), path)
    got = store.settings(config_module.load(path))["limits"]
    assert got["limit_by"] == "cost" and got["cost"] == 2.5


def test_both_stops_at_whichever_comes_first():
    cfg = Config()
    cfg.limits.update(limit_by="both", cost=0.5, tokens=1000)
    assert cfg.limit_by() == "both"
    assert loop.Run.budget(_run(cfg, cost=0.1, tokens=10)) == ""
    assert loop.Run.budget(_run(cfg, cost=0.1, tokens=5000)) == "tokens"
    assert loop.Run.budget(_run(cfg, cost=0.9, tokens=10)) == "cost"
