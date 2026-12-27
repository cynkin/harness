"""The provider catalog (docs/designs/provider-catalog.md): Models.dev, kept small at home.

Fetched only on the person's command (`cuse providers refresh`). What Models.dev says is outside
data: an address is kept only when it is https, and nothing from it is run. Used for the list of
providers one may add, and for the prices of models `llm.PRICES` does not know.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from .replacing import replace

SOURCE = "https://models.dev/api.json"
MAX_BYTES = 40 * 1024 * 1024
FETCH_SECONDS = 60
# Providers Models.dev leaves to an SDK package: their OpenAI-compatible address. Used only when
# the catalog gives none.
KNOWN_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "xai": "https://api.x.ai/v1",
    "google": "https://generativelanguage.googleapis.com/v1beta/openai",
    "togetherai": "https://api.together.xyz/v1",
    "fireworks-ai": "https://api.fireworks.ai/inference/v1",
    "cerebras": "https://api.cerebras.ai/v1",
    "perplexity": "https://api.perplexity.ai",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com",
}
_cache: dict = {"key": None, "data": None}


def path(root) -> Path:
    return Path(root) / "catalog" / "models.json"


def _https(url) -> str:
    url = str(url or "").strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return ""
    return url


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None


def shrink(raw: dict) -> dict:
    """The fields cuse uses, from Models.dev's api.json."""
    out = {}
    for pid, p in (raw or {}).items():
        if not isinstance(p, dict) or not isinstance(p.get("models"), dict):
            continue
        env = p.get("env") if isinstance(p.get("env"), list) else []
        models = {}
        for mid, m in p["models"].items():
            if not isinstance(m, dict):
                continue
            cost = m.get("cost") if isinstance(m.get("cost"), dict) else {}
            limit = m.get("limit") if isinstance(m.get("limit"), dict) else {}
            mods = (m.get("modalities") or {}).get("input") if isinstance(m.get("modalities"), dict) else []
            models[str(mid)] = {
                "name": str(m.get("name") or mid)[:120],
                "input": _num(cost.get("input")), "output": _num(cost.get("output")),
                "cache_read": _num(cost.get("cache_read")),
                "context": int(limit["context"]) if _num(limit.get("context")) else None,
                "max_output": int(limit["output"]) if _num(limit.get("output")) else None,
                "tools": bool(m.get("tool_call")), "reasoning": bool(m.get("reasoning")),
                "images": "image" in (mods or []), "status": str(m.get("status") or "")[:20],
            }
        out[str(pid)] = {"name": str(p.get("name") or pid)[:80],
                         "env": str(env[0]) if env and isinstance(env[0], str) else "",
                         "url": _https(p.get("api")) or KNOWN_URLS.get(str(pid), ""),
                         "doc": _https(p.get("doc")), "models": models}
    return out


def refresh(root, get=None) -> int:
    """Download Models.dev and keep the small copy; the number of providers kept.
    `get(url) -> bytes` replaces the download in tests."""
    if get is None:
        import requests

        def get(url):
            from . import limits
            most = int(limits.value(None, "catalog.max_bytes") or MAX_BYTES)
            with requests.get(url, timeout=float(limits.value(None, "catalog.fetch_seconds") or FETCH_SECONDS),
                              stream=True) as r:
                r.raise_for_status()
                body = r.raw.read(most + 1, decode_content=True)
            if len(body) > most:
                raise ValueError("the catalog is larger than expected")
            return body
    data = shrink(json.loads(get(SOURCE)))
    if not data:
        raise ValueError("the catalog had no providers")
    p = path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    replace(tmp, p)
    _cache["key"] = None
    return len(data)


def load(root=None) -> dict:
    """The kept catalog ({} when never fetched), read again only when the file changed."""
    if root is None:
        from . import config
        root = config.home()
    p = path(root)
    try:
        st = p.stat()
    except OSError:
        return {}
    key = (str(p), st.st_mtime_ns, st.st_size)
    if _cache["key"] != key:
        try:
            _cache["data"] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache["data"] = {}
        _cache["key"] = key
    return _cache["data"] or {}


def usable(entry: dict) -> bool:
    return bool(entry.get("url")) and bool(entry.get("models"))


def listing(root=None, word: str = "", configured=()) -> list[dict]:
    rows = []
    for pid, p in sorted(load(root).items()):
        if not usable(p):
            continue
        if word and word.lower() not in (pid + " " + p["name"]).lower():
            continue
        rows.append({"id": pid, "name": p["name"], "models": len(p["models"]), "url": p["url"],
                     "env": p["env"], "configured": pid in configured})
    return rows


def entry_for(pid: str, root=None) -> dict:
    """The [providers.<pid>] table for cuse.toml; KeyError when the catalog cannot give one."""
    p = load(root).get(pid)
    if not p or not usable(p):
        raise KeyError(pid)
    env = p["env"] or f"{pid.upper().replace('-', '_')}_API_KEY"
    return {"kind": "openai", "url": p["url"], "key_env": env, "timeout": 120}


def price(model: str, root=None):
    """(cache_read, input, output) USD per 1M tokens for "provider:model", or None."""
    data = load(root)
    if not data:
        return None
    provider, _, mid = model.partition(":")
    m = (data.get(provider) or {}).get("models", {}).get(mid) if mid else None
    if m is None:
        return None
    hit, miss, out = m.get("cache_read"), m.get("input"), m.get("output")
    if miss is None or out is None:
        return None
    return (miss if hit is None else hit, miss, out)
