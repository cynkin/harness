"""A cost limit and a model with no known price (audit of the app, 25 Dec 2026): the cost of that model's calls
cannot be counted, so the token limit holds the run, and the person is told. A local model costs nothing."""
from types import SimpleNamespace

import pytest

from cuse import catalog, limits, llm, loop
from cuse.app import store
from cuse.config import Config
from cuse.types import Reply, Usage

from .test_loop import GOAL, Checker, Driver, Gate, PLAN, Strong, done, reply

PROVIDERS = {"deepseek": {"kind": "openai", "url": "https://api.deepseek.com"},
             "acme": {"kind": "openai", "url": "https://api.acme.test/v1"},
             "ollama": {"kind": "ollama", "url": "http://localhost:11434"},
             "studio": {"kind": "openai", "url": "http://127.0.0.1:1234/v1"}}


@pytest.fixture(autouse=True)
def no_catalog(monkeypatch):
    monkeypatch.setattr(catalog, "price", lambda model, root=None: None)


def config(tmp_path, **lim):
    cfg = Config(root=tmp_path)
    cfg.providers = {**cfg.providers, **PROVIDERS}
    cfg.limits.update({"bot_checks": 0, **lim})
    return cfg


def go(cfg, *models):
    """A run whose replies come from `models`, one a step (100 prompt, 80 cached, 10 completion tokens each)."""
    script = [reply(PLAN)] + [reply(("echo", {"text": str(n)})) for n in range(len(models) - 2)] + [reply(done())]
    for r, m in zip(script, models):
        r.model = m
    out = loop.run(GOAL, config=cfg, driver=Driver(*script), gate=Gate(), checker=Checker(True), strong=Strong(), toolsets=["test"])
    from cuse.session import Session
    return out, Session.load(out.session_id, root=cfg.root / "runs" / "sessions").events()


def notes(events):
    return [e for e in events if e["type"] == "unpriced"]


# ---- which models have no price ------------------------------------------------------------------

@pytest.mark.parametrize("model, none", [
    ("acme:big-1", True), ("deepseek:deepseek-flash", False), ("ollama:qwen3:14b", False), ("studio:local", False),
    ("nobody:x", False), ("bare", False)])
def test_a_hosted_model_nobody_prices_is_unpriced(tmp_path, model, none):
    assert llm.unpriced(model, config(tmp_path)) is none


def test_a_price_from_the_catalog_or_the_person_counts(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    monkeypatch.setattr(catalog, "price", lambda model, root=None: (0, 0, 0) if model == "acme:free" else None)
    assert not llm.unpriced("acme:free", cfg)
    cfg.pricing = {"acme:big-1": {"peak": [1, 2, 3]}}
    assert not llm.unpriced("acme:big-1", cfg)


# ---- during the run ------------------------------------------------------------------------------

def test_one_priced_call_does_not_turn_the_token_limit_off(tmp_path):
    """The hole: a priced helper or adviser made the run's cost more than 0, and the tokens of the
    main model, which nobody prices, were then held by nothing."""
    cfg = config(tmp_path, tokens=60)                           # 30 new tokens a step
    out, events = go(cfg, "deepseek:deepseek-flash", *["acme:big-1"] * 8)
    assert out.status == "out_of_budget" and out.usage["unpriced"] == ["acme:big-1"]


def test_with_no_token_limit_the_default_one_holds_an_unpriced_run(tmp_path):
    cfg = config(tmp_path, tokens=0, limit_by="both", cost=2.0)
    run = SimpleNamespace(ctx=SimpleNamespace(config=cfg), steps=0, started=loop.awake.clock(), cost=0.5, warned=set(),
                          usage=Usage(prompt=limits.get_default("tokens") + 1), unpriced={"acme:big-1"},
                          remind=lambda *a: None, context_full=lambda: 0)
    assert loop.Run.budget(run) == "tokens"
    run.unpriced = set()
    assert loop.Run.budget(run) == ""


def test_the_run_says_it_once_with_the_limit_that_holds(tmp_path):
    out, events = go(config(tmp_path, tokens=90_000), *["acme:big-1"] * 4)
    (e,) = notes(events)
    assert out.status == "done" and e["model"] == "acme:big-1"
    assert "acme:big-1" in e["note"] and "$2.00" in e["note"] and "90,000" in e["note"]
    assert out.usage["unpriced"] == ["acme:big-1"]


@pytest.mark.parametrize("model", ["ollama:qwen3:14b", "studio:local", "deepseek:deepseek-flash"])
def test_a_local_or_priced_run_hears_nothing(tmp_path, model):
    out, events = go(config(tmp_path), *[model] * 4)
    assert out.status == "done" and not notes(events) and "unpriced" not in out.usage


def test_a_person_who_limits_tokens_only_hears_nothing(tmp_path):
    out, events = go(config(tmp_path, limit_by="tokens"), *["acme:big-1"] * 4)
    assert out.status == "done" and not notes(events)


def test_a_sub_agents_unpriced_calls_count_for_its_parent():
    from threading import Lock
    parent = SimpleNamespace(tally=Lock(), usage=Usage(), calls=0, cost=0.1, children=0, unpriced=set())
    loop.Run.add_child(parent, {"prompt": 10, "cost": 0, "unpriced": ["acme:big-1"]})
    assert parent.unpriced == {"acme:big-1"}


# ---- before the run ------------------------------------------------------------------------------

def test_the_app_is_told_which_chosen_models_have_no_price(tmp_path):
    cfg = config(tmp_path)
    cfg.models = {"driver": ["acme:big-1", "ollama:qwen3:14b"], "strong": ["deepseek:deepseek-flash"]}
    assert store.settings(cfg)["unpriced"] == ["acme:big-1"]
