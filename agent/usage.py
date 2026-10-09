"""Model tokens a run has used, by model, and what they cost: the third budget
beside steps and time.

Every model call site hands over the usage its server reports, in whichever
shape that server writes it: Ollama's prompt_eval_count and eval_count,
DeepSeek's (OpenAI's) prompt_tokens and completion_tokens, Jev's and Laya's
input_tokens and output_tokens. Hosted tokens are the ones that cost money;
the models on the person's own host are counted too, as they cost time.

Each call is priced as it is counted (agent/prices.py: a price table, with
the input the server read from its cache, and the hour for off-peak prices).

    policy.toml [limits] tokens = 0      no limit, only counted
    policy.toml [limits] dollars = 0     no limit, only counted
"""
import datetime as dt
from collections import defaultdict

from . import prices

# model -> [tokens in, tokens out, calls, cached in, dollars, calls with no price]
_used = defaultdict(lambda: [0, 0, 0, 0, 0.0, 0])
HOSTED = ("deepseek", "jev", "typesafe")


def reset():
    _used.clear()


def _cached(reported):
    """The input tokens the server read from its cache, in any server's words."""
    for key in ("prompt_cache_hit_tokens", "cache_read_input_tokens", "cached_tokens"):
        if isinstance(reported.get(key), (int, float)):
            return int(reported[key])
    details = reported.get("prompt_tokens_details") or reported.get("input_tokens_details") or {}
    return int(details.get("cached_tokens") or 0) if isinstance(details, dict) else 0


def add(model, reported):
    """Count one call to `model` from its server's `reported` usage (a dict, or None)."""
    reported = reported or {}
    got = lambda *keys: next((int(reported[k]) for k in keys if isinstance(reported.get(k), (int, float))), 0)
    model = str(model or "unknown")
    tokens_in = got("prompt_tokens", "input_tokens", "prompt_eval_count")
    tokens_out = got("completion_tokens", "output_tokens", "eval_count")
    cached = _cached(reported)
    row = _used[model]
    row[0] += tokens_in
    row[1] += tokens_out
    row[2] += 1
    row[3] += cached
    try:
        spent = prices.cost(model, tokens_in, tokens_out, cached,
                            dt.datetime.now(dt.timezone.utc), hosted=is_hosted(model))
    except Exception:
        spent = None            # a price table that cannot be read never stops a run
    if spent is None:
        row[5] += 1
    else:
        row[4] += spent
    _notify()


def is_hosted(model):
    return any(word in model.lower() for word in HOSTED)


def totals():
    """{"in", "out", "hosted", "calls", "cost", "unpriced",
        "by_model": {model: {"in", "out", "calls", "cached", "cost"}}}.
    `cost` is dollars for the calls with a price; `unpriced` names the hosted
    models with calls the table does not price (their cost is not in `cost`)."""
    by = {m: {"in": r[0], "out": r[1], "calls": r[2], "cached": r[3],
              "cost": None if r[5] == r[2] and r[2] else round(r[4], 9)}
          for m, r in _used.items()}
    return {"in": sum(r[0] for r in _used.values()), "out": sum(r[1] for r in _used.values()),
            "hosted": sum(r[0] + r[1] for m, r in _used.items() if is_hosted(m)),
            "calls": sum(r[2] for r in _used.values()),
            "cost": round(sum(r[4] for r in _used.values()), 9),
            "unpriced": sorted(m for m, r in _used.items() if r[5]),
            "by_model": by}


def spent():
    """All tokens so far, in and out."""
    t = totals()
    return t["in"] + t["out"]


def cost_lines():
    """What the run cost, a line a model, for the end of a run."""
    t = totals()
    if not t["calls"]:
        return []
    w = 34
    lines = [f"  {'what the models cost':<{w}} {'dollars':>10} {'calls':>6}"]
    for model, m in sorted(t["by_model"].items(), key=lambda kv: -(kv[1]["cost"] or 0)):
        shown = prices.dollars(m["cost"]) if is_hosted(model) else "local"
        lines.append(f"  {model[:w]:<{w}} {shown:>10} {m['calls']:>6}")
    total = prices.dollars(t["cost"]) + (" + unpriced" if t["unpriced"] else "")
    lines.append(f"  {'the whole run':<{w}} {total:>10}")
    return lines


def _notify():
    from . import panel
    panel.stats(tokens=totals())
