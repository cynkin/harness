"""Model tokens a run has used, by model: the third budget beside steps and time.

Every model call site hands over the usage its server reports, in whichever
shape that server writes it: Ollama's prompt_eval_count and eval_count,
DeepSeek's (OpenAI's) prompt_tokens and completion_tokens, Jev's and Laya's
input_tokens and output_tokens. Hosted tokens are the ones that cost money;
the models on the person's own host are counted too, as they cost time.

    policy.toml [limits] tokens = 0      no limit, only counted
"""
from collections import defaultdict

_used = defaultdict(lambda: [0, 0, 0])      # model -> [tokens in, tokens out, calls]
HOSTED = ("deepseek", "jev", "typesafe")


def reset():
    _used.clear()


def add(model, reported):
    """Count one call to `model` from its server's `reported` usage (a dict, or None)."""
    reported = reported or {}
    got = lambda *keys: next((int(reported[k]) for k in keys if isinstance(reported.get(k), (int, float))), 0)
    row = _used[str(model or "unknown")]
    row[0] += got("prompt_tokens", "input_tokens", "prompt_eval_count")
    row[1] += got("completion_tokens", "output_tokens", "eval_count")
    row[2] += 1
    _notify()


def is_hosted(model):
    return any(word in model.lower() for word in HOSTED)


def totals():
    """{"in", "out", "hosted", "calls", "by_model": {model: {"in", "out", "calls"}}}."""
    by = {m: {"in": r[0], "out": r[1], "calls": r[2]} for m, r in _used.items()}
    return {"in": sum(r[0] for r in _used.values()), "out": sum(r[1] for r in _used.values()),
            "hosted": sum(r[0] + r[1] for m, r in _used.items() if is_hosted(m)),
            "calls": sum(r[2] for r in _used.values()), "by_model": by}


def spent():
    """All tokens so far, in and out."""
    t = totals()
    return t["in"] + t["out"]


def _notify():
    from . import panel
    panel.stats(tokens=totals())
