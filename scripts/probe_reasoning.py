"""Probe: does the server drop, or bill and keep, reasoning_content from earlier turns?
(docs/designs/cache-forks.md B1). Uses cuse's own Model for URL, key and body building.
Usage: python scripts/probe_reasoning.py [--model deepseek:deepseek-flash]"""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cuse import config as cfgmod  # noqa: E402
from cuse.llm import Model, ProviderError  # noqa: E402

TOOLS = [{"type": "function", "function": {
    "name": "get_number", "description": "Look up a named number.",
    "parameters": {"type": "object", "properties": {"name": {"type": "string"}}}}}]


def filler() -> str:
    line = "Note %d: the archive keeps ledgers of harvest, tide and weather for each season. "
    return "".join(line % i for i in range(1, 260))      # ~3000+ tokens


def send(m: Model, messages, tools=True, max_tokens=None):
    body = m._body_openai(messages, TOOLS if tools else None, max_tokens, "high", False)
    data = m._post("/chat/completions", body)
    u = data.get("usage") or {}
    cached = u.get("prompt_cache_hit_tokens")
    if cached is None:
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    return data["choices"][0]["message"], u.get("prompt_tokens") or 0, cached, u.get("completion_tokens") or 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="deepseek:deepseek-flash")
    m = Model(ap.parse_args().model, cfgmod.load())
    msgs = [{"role": "user", "content": filler() + "\n\nUse the get_number tool to look up the number named "
             "'alpha', think carefully about what it could mean, then tell me the number."}]
    a1, *_ = send(m, msgs, max_tokens=2000)
    keep = lambda x: {k: x[k] for k in ("role", "content", "tool_calls", "reasoning_content") if k in x}  # noqa: E731
    msgs.append(keep(a1))
    calls = a1.get("tool_calls") or []
    if not calls:
        sys.exit("turn 1 made no tool call; rerun")
    msgs.append({"role": "tool", "tool_call_id": calls[0]["id"], "content": "42"})
    a2, *_ = send(m, msgs, max_tokens=2000)
    msgs.append(keep(a2))
    rchars = sum(len(x.get("reasoning_content") or "") for x in msgs if x["role"] == "assistant")
    print(f"turn-1 reasoning chars: {rchars}")
    msgs.append({"role": "user", "content": "Now add 1 to it."})
    full = msgs
    bare = copy.deepcopy(msgs)
    for x in bare:
        x.pop("reasoning_content", None)

    res = {}
    for name, hist in (("A1", full), ("A2", full), ("B", bare), ("C", full)):
        try:
            _, p, c, o = send(m, hist, max_tokens=50)
            res[name] = (p, c)
            print(f"{name}: prompt={p} cached={c} completion={o}")
        except ProviderError as e:
            res[name] = None
            print(f"{name}: ERROR {e}")
    pa, pb = (res["A2"] or (0, 0))[0], (res["B"] or (0, 0))[0]
    if res["B"] is None:
        print("B got HTTP 400: missing old reasoning is rejected (case needs judging by hand)")
    elif abs(pa - pb) <= 8:
        print(f"CASE 1: dropped on render (A={pa}, B={pb})")
    elif pa > pb:
        print(f"CASE 2: billed and kept (A={pa} > B={pb}, diff {pa - pb} tokens)")
    else:
        print(f"CASE 3: other (A={pa}, B={pb})")


if __name__ == "__main__":
    main()
