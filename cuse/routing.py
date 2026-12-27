"""Adaptive choice of a driver role, restricted to the configured primary endpoint.

This module never sends a request. Run.ask retains its normal accounting,
cancellation, context compaction, retry limits and user hooks.
"""
from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import catalog, context, limits, llm, pricing, resources

if TYPE_CHECKING:
    from .loop import Run
    from .types import Reply


@dataclass(frozen=True)
class Sample:
    spec: str
    failed: bool
    seconds: float
    output: int
    cached: int


def _primary(run: Run) -> llm.Model | None:
    """Leave child assignments, custom clients and mixed-provider chains alone."""
    cfg, driver = run.ctx.config, run.driver
    if not cfg.adaptive.get("routing") or run.ctx.depth or any(h.on == "route" for h in run.hooks):
        return None
    if type(driver) is not llm.Chain or driver.role != "driver" or not driver.models:
        return None
    if any(type(m) is not llm.Model or m.config is not cfg for m in driver.models):
        return None
    head = driver.models[0]
    if [m.spec for m in driver.models] != cfg.chain("driver") or head.settings != cfg.driver_provider():
        return None
    if any(m.provider_name != head.provider_name or m.settings != head.settings for m in driver.models):
        return None
    return head


def _shape(run: Run, messages: list[dict]) -> tuple[str, int, int]:
    images = 0
    text_chars = 0
    for m in messages:
        parts = m.get("content")
        if isinstance(parts, list):
            for part in parts:
                if isinstance(part, dict):
                    images += part.get("type") == "image_url"
                    text_chars += len(str(part.get("text", "")))
    schema = context.estimate([{"content": json.dumps(run.schemas)}])
    prompt = max(context.tokens(messages, run.last_prompt),
                 context.estimate(messages) + schema + text_chars // 3 + images * 2048)
    goal = run.ctx.state.get("request") or run.ctx.goal
    if images:
        reason = "vision"
    elif run.think_next or run.stall or run.silent or run.replan:
        reason = "recovery"
    elif run.effort == "high" or (not run.steps and len(goal) > 600) or len(run.progress.items) >= 5:
        reason = "planning"
    elif run.planned and len(goal) <= 600:
        reason = "routine"
    elif len(goal) <= 160 and not run.plan_first() and (
            run.effort in ("off", "low") or not any(resources.mutates(t) for t in run.tools.values())):
        reason = "routine"
    else:
        reason = "driver"
    return reason, prompt, int(run.ctx.config.limit("step_tokens"))


def _price(model: llm.Model, prompt: int, output: int, cached: int = 0) -> float | None:
    cfg = model.config
    rates = pricing.prices(model.spec, config=cfg) or catalog.price(model.spec, root=cfg.root)
    if rates:
        hit, miss, completion = rates
        return (min(prompt, cached) * hit + max(0, prompt - cached) * miss + output * completion) / 1e6
    if model.kind == "ollama" or llm._ON_THIS_PC.match(model.url):
        return 0.
    return None


def _fits(run: Run, model: llm.Model, reason: str, prompt: int, output: int) -> bool:
    cfg = run.ctx.config
    profile = model.profile
    if reason == "vision" and profile.get("vision") is not True:
        return False
    if model.kind == "jev" or profile.get("tools") is False or not output:
        return False
    if profile.get("calls") not in ("native", "constrained"):
        return False
    tiers = ("small", "medium", "large")
    tier_change = tiers.index(profile["tier"]) - tiers.index(run.profile["tier"])
    if (reason in ("planning", "recovery") and tier_change < 0) or (reason == "routine" and tier_change > 0):
        return False
    if profile.get("parallel_calls") is False and run.profile.get("parallel_calls") is not False:
        return False  # Run.ask retains the driver's reply handling
    if profile.get("think") != run.profile.get("think"):
        return False
    if profile.get("max_tools") and len(run.schemas) > int(profile["max_tools"]):
        return False
    if profile.get("toolsets") and any(t.toolset not in profile["toolsets"] and t.toolset != "core"
                                       for t in run.tools.values()):
        return False
    window = model.context_limit()
    if window and prompt + output > window:
        return False
    by = cfg.limit_by()
    cost = _price(model, prompt, output)
    if by != "cost" or run.unpriced or not cost:
        used = run.usage.prompt - run.usage.cached + run.usage.completion
        if used + prompt + output > (cfg.limit("tokens") or limits.get_default("tokens")):
            return False
    return by == "tokens" or (cost is not None and run.cost + cost <= cfg.cost_cap())


def _penalty(run: Run, model: llm.Model, prompt: int) -> float:
    """Shrink noisy timings and reply sizes toward four ordinary calls."""
    rows = [s for s in getattr(run, "_route_samples", ()) if s.spec == model.spec]
    weight = len(rows) + 4
    failures = sum(s.failed for s in rows) / weight
    seconds = (4 * 2 + sum(s.seconds for s in rows)) / weight
    output = (4 * 256 + sum(s.output for s in rows)) / weight
    cached = sum(s.cached for s in rows) // weight
    price = _price(model, prompt, int(output), cached)
    return seconds / 2 + output / 512 + 8 * failures + (price or 0) * 100


def _alternative(run: Run, base: llm.Model, role: str) -> llm.Model | None:
    """Only a role's first model qualifies. Never adopt its fallback endpoints."""
    cfg = run.ctx.config
    chain = cfg.models.get(role)
    if not chain or chain[0] == base.spec or chain[0].partition(":")[0] != base.provider_name:
        return None
    # Two consecutive failures within the last eight calls put the role on
    # hold, including when it would otherwise be used for recovery.
    recent = list(getattr(run, "_route_samples", ()))[-8:]
    if [s.failed for s in recent if s.spec == chain[0]][-2:] == [True, True]:
        return None
    client = getattr(run, role, None)
    if client is not None and (type(client) is not llm.Chain or client.role != role or
                               not client.models or type(client.models[0]) is not llm.Model or
                               client.models[0].config is not cfg or client.models[0].spec != chain[0]):
        return None
    model = llm.Model(chain[0], cfg)
    if model.settings != base.settings or model.kind != base.kind:
        return None
    if model.kind == "ollama" and any(s.endswith("cloud") for s in model.model.lower().split(":")):
        return None
    return model


def _route(run: Run, driver: llm.Chain, reason: str) -> llm.Chain:
    prev = getattr(run, "route_last", "driver")
    if driver.role != prev:
        run.session.append("route", role=driver.role, previous=prev, reason=reason,
                           model=driver.models[0].spec, adaptive=True)
    run.route_last = driver.role
    return driver


def select(run: Run, messages: list[dict]):
    base = _primary(run)
    if base is None:
        return run.driver
    run._route_retried = run._route_unavailable = False
    reason, prompt, output = _shape(run, messages)
    roles = {"vision": ("vision", "strong", "helper"), "routine": ("helper",),
             "recovery": ("strong",), "planning": ("strong",)}.get(reason, ())
    best = run.driver
    if roles:
        try:
            score = _penalty(run, base, prompt) + (.5 if reason == "routine" else 2.)
            if reason == "vision" and not base.profile.get("vision"):
                score = float("inf")
            for role in roles:
                model = _alternative(run, base, role)
                if model and _fits(run, model, reason, prompt, output):
                    value = _penalty(run, model, prompt)
                    if value < score:
                        best = llm.Chain([model], role, run.ctx.config.effort_of(role))
                        score = value
        except (llm.ProviderError, AttributeError, TypeError, ValueError, LookupError, OSError):
            best = run.driver  # an optional role or price record is unusable
    return _route(run, best, reason)


def observe(run: Run, driver, *, reply: Reply | None = None, error=None) -> None:
    """A working model response is not evidence that its requested action succeeded."""
    if _primary(run) is None or run.ctx.cancel.is_set() or run.interrupted():
        return
    if not hasattr(run, "_route_samples"):
        run._route_samples = deque(maxlen=32)
    # Some key-service errors arrive without a lasting marker. Only switch
    # roles after a transport failure reported by the one-model chain.
    if error is not None:
        prefix = f"no model of {driver.role} answered: {driver.models[0].spec}: "
        transient = ("could not connect (", "no answer in ", "HTTP 429 ", "HTTP 5")
        run._route_unavailable = (not error.lasting and len(driver.models) == 1 and
                                  str(error).startswith(tuple(prefix + msg for msg in transient)))
    bad = (error is not None or not reply or getattr(reply, "repeated", False)
           or not reply.tool_calls or any(c.error for c in reply.tool_calls))
    run._route_samples.append(Sample(reply.model if reply else driver.models[0].spec,
                                     bad, reply.seconds if reply else 0,
                                     reply.usage.completion if reply else 0, reply.usage.cached if reply else 0))


def retry(run: Run, driver, messages: list[dict]):
    """At most one change of role per driver step, within ordinary retry limits."""
    base = _primary(run)
    if base is None or not getattr(run, "_route_unavailable", False) or run._route_retried:
        return driver
    run._route_retried = True
    reason, prompt, output = _shape(run, messages)
    try:
        if driver is run.driver:
            # A timeout on the primary can use the reasoning model for recovery.
            role = "vision" if reason == "vision" else "strong"
            model = _alternative(run, base, role)
            if model is None or not _fits(run, model, "vision" if role == "vision" else "recovery", prompt, output):
                return driver
            fallback = llm.Chain([model], role, run.ctx.config.effort_of(role))
        else:
            fallback = run.driver
            if not all(_fits(run, m, reason, prompt, output) for m in fallback.models):
                return driver
    except (llm.ProviderError, AttributeError, TypeError, ValueError, LookupError, OSError):
        return driver
    return _route(run, fallback, "retry")
