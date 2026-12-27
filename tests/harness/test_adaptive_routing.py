"""Exercise the real driver selection and retry boundary without a network provider."""
from types import SimpleNamespace

import pytest

from cuse import llm, loop
from cuse.config import Config
from cuse.session import Session
from cuse.types import Context, Reply, ToolCall, Usage


@pytest.fixture
def run(tmp_path, monkeypatch):
    cfg = Config(root=tmp_path, toolsets=["core"], models={
        "driver": ["local:base"], "helper": ["local:small"],
        "strong": ["local:large"], "vision": ["local:sight"],
    }, profiles={"small": {"tier": "small"}, "sight": {"vision": True}},
        providers={"local": {"url": "http://localhost:1234"},
                   "remote": {"url": "https://elsewhere.invalid"}})
    cfg.adaptive = {"routing": True}
    session = Session.new("sort three items", root=tmp_path / "sessions", workdir=tmp_path)
    ctx = Context(session.goal, session, tmp_path, cfg)
    monkeypatch.setattr(loop, "RETRY_WAIT", 0)
    monkeypatch.setattr(llm.Model, "_post", lambda *a, **k: pytest.fail("unexpected network request"))
    r = loop.Run(ctx, {}, driver=llm.provider("driver", cfg), helper=None, strong=None, checker=None)
    r.planned = True
    r.steps = 1
    return r


def test_shape_and_recovery(run):
    assert run.routed([]).role == "helper"
    run.think_next = True
    assert run.routed([]).role == "strong"
    run.think_next = False
    run.steps = 0
    run.ctx.goal = "complex " * 100
    assert run.routed([]).role == "strong"
    assert all("complex" not in str(e) for e in run.session.events() if e["type"] == "route")


def test_attached_image_requires_capability(run):
    msgs = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:..."}}]}]
    assert run.routed(msgs + [{"role": "user", "content": "text"}] * 5).role == "vision"
    run.ctx.config.profiles["sight"]["vision"] = False
    run.ctx.config.profiles["large"] = {"vision": True}
    assert run.routed(msgs).role == "strong"


def test_stays_within_primary_provider_and_role_order(run):
    cfg = run.ctx.config
    cfg.models["helper"] = ["remote:other", "local:small"]
    assert run.routed([]) is run.driver
    cfg.models["helper"] = ["local:small", "remote:other"]
    assert [m.spec for m in run.routed([]).models] == ["local:small"]
    cfg.models["helper"] = ["local:base"]
    assert run.routed([]) is run.driver


@pytest.mark.parametrize("limit", [{"window": 12}, {"max_tools": 1}, {"tools": False}])
def test_rejects_incompatible_limits(run, limit):
    run.schemas = [{"type": "function"}] * 2
    run.ctx.config.profiles["small"].update(limit)
    assert run.routed([{"role": "user", "content": "x" * 100}]) is run.driver


def test_cost_and_token_limits(run):
    cfg = run.ctx.config
    cfg.limits.update(limit_by="both", cost=0.30, tokens=100_000)
    cfg.pricing["small"] = {"peak": [5, 10, 50]}
    run.cost = 0.299
    assert run.routed([{"content": "x" * 5000}]) is run.driver
    cfg.pricing["small"] = {"peak": [0, 0, 0]}
    assert run.routed([]).role == "helper"
    run.usage.prompt = 99_950
    assert run.routed([{"content": "x" * 1000}]) is run.driver


def test_opt_out_injected_and_child_driver_stay_pinned(run):
    run.ctx.config.adaptive["routing"] = False
    assert run.routed([]) is run.driver
    run.ctx.config.adaptive["routing"] = True
    run.ctx.depth = 1
    assert run.routed([]) is run.driver
    run.ctx.depth = 0
    run.driver = SimpleNamespace(name="custom")
    assert run.routed([]) is run.driver


def test_route_hook_wins(run, monkeypatch):
    run.hooks = [SimpleNamespace(on="route")]
    monkeypatch.setattr(run, "hook", lambda *a, **kw: SimpleNamespace(model="driver"))
    assert run.routed([]) is run.driver


def response(spec, latency=.2, tokens=32):
    return Reply("ok", [ToolCall("a", "note", {})], Usage(prompt=100, completion=tokens),
                 {"role": "assistant", "content": "ok"}, spec, latency)


@pytest.mark.parametrize("lasting", [False, True])
def test_retry_reuses_driver_without_extra_budget(run, monkeypatch, lasting):
    calls = []

    def chat(model, *args, **kw):
        calls.append(model.spec)
        if model.spec == "local:small":
            code = 403 if lasting else 503
            raise llm._Failed(f"{model.spec}: HTTP {code} unavailable", refused=lasting)
        return response(model.spec)

    monkeypatch.setattr(llm.Model, "chat", chat)
    if lasting:
        with pytest.raises(llm.ProviderError):
            run.ask()
        assert calls == ["local:small"]
        return
    assert run.ask().model == "local:base"
    assert calls == ["local:small", "local:base"]
    assert run.calls == 1 and run.usage.prompt == 100
    assert run.routed([]) is run.driver
    assert any(e["type"] == "route" and e.get("reason") == "retry" for e in run.session.events())


@pytest.mark.parametrize("latency,tokens", [(18, 32), (.2, 6000)])
def test_measurements_reduce_waste(run, monkeypatch, latency, tokens):
    def chat(model, *args, **kw):
        if model.spec == "local:small":
            return response(model.spec, latency, tokens)
        return response(model.spec)

    monkeypatch.setattr(llm.Model, "chat", chat)
    assert run.ask().model == "local:small"
    assert any(run.ask().model == "local:base" for _ in range(5))


def test_unpriced_hosted_role_is_ineligible_with_a_dollar_limit(run):
    cfg = run.ctx.config
    cfg.providers["local"]["url"] = "https://configured.invalid"
    run.driver = llm.provider("driver", cfg)
    assert run.routed([]) is run.driver
    cfg.pricing["small"] = {"peak": [1, 2, 4]}
    assert run.routed([]).role == "helper"
    cfg.models["driver"].append("remote:other")
    run.driver = llm.provider("driver", cfg)
    assert run.routed([]) is run.driver


def test_local_zero_cost_still_uses_token_guard(run):
    run.ctx.config.limits.update(limit_by="cost", cost=.5, tokens=100_000)
    run.usage.prompt = 99_990
    assert run.routed([{"content": "x" * 100}]) is run.driver


def test_unknown_call_protocol_and_weaker_recovery_not_selected(run):
    cfg = run.ctx.config
    cfg.profiles["small"]["calls"] = "none"
    assert run.routed([]) is run.driver
    run.think_next = True
    cfg.profiles["large"] = {"tier": "small"}
    assert run.routed([]) is run.driver


def test_ollama_cloud_role_does_not_inherit_local_data(run):
    cfg = run.ctx.config
    cfg.providers["local"]["kind"] = "ollama"
    cfg.models["helper"] = ["local:large:cloud"]
    run.driver = llm.provider("driver", cfg)
    run.profile = run.driver.models[0].profile
    assert run.routed([]) is run.driver


def test_explicit_role_or_endpoint_change_wins(run):
    run.helper = SimpleNamespace(name="custom")
    assert run.routed([]) is run.driver
    run.helper = None
    run.ctx.config.providers["local"]["url"] = "https://changed.invalid"
    assert run.routed([]) is run.driver


def test_access_error_without_lasting_marker_does_not_switch_roles(run, monkeypatch):
    calls = []

    def chat(model, *args, **kw):
        calls.append(model.spec)
        raise llm.ProviderError("key service refused")

    run.ctx.config.limits["run.retries"] = 1
    monkeypatch.setattr(llm.Model, "chat", chat)
    with pytest.raises(llm.ProviderError):
        run.ask()
    assert set(calls) == {"local:small"}


def test_malformed_reply_and_cancel(run, monkeypatch):
    def chat(model, *args, **kw):
        out = response(model.spec)
        out.tool_calls[0].error = "bad JSON"
        return out

    monkeypatch.setattr(llm.Model, "chat", chat)
    assert run.ask().model == "local:small"
    assert run.routed([]) is run.driver
    run.ctx.cancel.set()
    assert run.ask() is None
    assert run.calls == 1


def test_primary_unavailable_can_recover_on_same_provider(run, monkeypatch):
    calls = []
    run.planned = False
    run.steps = 0
    run.ctx.config.limits["plan_first"] = 1

    def chat(model, *args, **kw):
        calls.append(model.spec)
        if model.spec == "local:base":
            raise llm._Failed(f"{model.spec}: no answer in 15s")
        return response(model.spec)

    monkeypatch.setattr(llm.Model, "chat", chat)
    assert run.ask().model == "local:large"
    assert calls == ["local:base", "local:large"]


def test_unavailable_roles_never_ping_pong(run, monkeypatch):
    calls = []

    def chat(model, *args, **kw):
        calls.append(model.spec)
        raise llm._Failed(f"{model.spec}: HTTP 503 busy")

    monkeypatch.setattr(llm.Model, "chat", chat)
    run.ctx.config.limits["run.retries"] = 2
    with pytest.raises(llm.ProviderError):
        run.ask()
    assert calls == ["local:small", "local:base", "local:base"]


def test_read_only_short_request_can_start_with_helper(run):
    run.steps = 0
    run.planned = False
    run.ctx.config.limits["plan_first"] = 0
    assert run.routed([]).role == "helper"


def test_repeated_timeouts_cool_down_the_recovery_model(run, monkeypatch):
    calls = []

    def chat(model, *args, **kw):
        calls.append(model.spec)
        raise llm._Failed(f"{model.spec}: HTTP 503 busy")

    monkeypatch.setattr(llm.Model, "chat", chat)
    run.ctx.config.limits["run.retries"] = 1
    run.ctx.config.limits["plan_first"] = 1
    run.planned = False
    for _ in range(3):
        with pytest.raises(llm.ProviderError):
            run.ask()
    assert calls.count("local:large") == 2
    assert len(calls) == 6


def test_complete_run_keeps_gate_checker_and_usage(run, monkeypatch):
    from .test_loop import Checker, Gate, PLAN, done, reply

    cfg = run.ctx.config
    cfg.limits["plan_first"] = 1
    seen = []
    checker = Checker(True)
    script = iter([reply(PLAN), reply(("note", {"text": "progress"})), reply(done())])

    def chat(model, *args, **kwargs):
        seen.append(model.spec)
        response = next(script)
        response.model = model.spec
        return response

    monkeypatch.setattr(llm.Model, "chat", chat)
    out = loop.run("sort three items", config=cfg, checker=checker, gate=Gate(), extra="",
                   workdir=cfg.root, toolsets=["core"])
    assert seen == ["local:base", "local:small", "local:small"]
    assert out.status == "done" and out.usage["calls"] == 3 and checker.asked
    history = Session.load(out.session_id, cfg.root / "runs" / "sessions").events()
    assert [e["model"] for e in history if e["type"] == "assistant"] == seen
