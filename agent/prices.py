"""What a model call costs, from a price table: no price is written in the code.

browser-use's calculate_cost: LiteLLM's table of every hosted model's price
per token (model_prices_and_context_window.json), fetched once a day and kept
in runs/prices.json; it has DeepSeek's (deepseek/deepseek-flash, with its
cached-input price and off-peak hours) and TypeSafe's Jev (typesafe/jev-...).
policy.toml [prices] says where the table is, how often it is fetched again,
and any model's price set by hand over it (per million tokens).

A model on the person's own host (Ollama, laya) costs nothing per call. A
hosted model the table does not price is said to have no price, never 0: a
cost that is not known is not reported as free.

    [prices]
    table = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
    refresh_hours = 24
    [prices.models]
    "jev:jev-1.13.0" = { in = 0.042, out = 0 }      # dollars per million tokens
"""
import datetime as dt
import json
import time

import requests

from . import config, policy

CACHE = config.RUNS_DIR / "prices.json"
_table = None


def settings():
    return policy.POLICY.get("prices") or {}


def table():
    """The price table: runs/prices.json while it is fresh, else fetched again.
    A fetch that fails keeps the old copy; with none at all, an empty table."""
    global _table
    if _table is not None:
        return _table
    fresh = float(settings().get("refresh_hours", 24)) * 3600
    old = None
    if CACHE.exists():
        try:
            old = json.loads(CACHE.read_text(encoding="utf-8"))
        except ValueError:
            old = None
        if old is not None and time.time() - CACHE.stat().st_mtime < fresh:
            _table = old
            return _table
    url = settings().get("table")
    if url:
        try:
            r = requests.get(url, timeout=10)
            r.raise_for_status()
            _table = r.json()
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(_table), encoding="utf-8")
            return _table
        except (requests.RequestException, ValueError):
            pass
    _table = old or {}
    return _table


def _split(model):
    provider, _, name = model.partition(":")
    return (provider, name) if name else ("", provider)


def rates(model):
    """The table's row for `model` ("deepseek:deepseek-flash", "jev:jev-1.13.0"),
    per token, or None when nothing prices it. A price set in policy.toml wins."""
    provider, name = _split(model)
    hand = settings().get("models") or {}
    for key in (model, name):
        if key in hand:
            set_ = hand[key]
            per = lambda k: None if set_.get(k) is None else float(set_[k]) / 1e6
            return {"input_cost_per_token": per("in"), "output_cost_per_token": per("out"),
                    "cache_read_input_token_cost": per("cached_in")}
    t = table()
    for key in (f"{provider}/{name}", name):
        if key in t and isinstance(t[key], dict):
            return t[key]
    # Named by its maker under another provider name ("jev" is TypeSafe's):
    # taken only when one row of the table has that model's name.
    rows = [k for k in t if k.endswith("/" + name) and k.count("/") == 1]
    return t[rows[0]] if len(rows) == 1 else None


def _off_peak(row, when):
    """The row's off-peak prices when `when` (UTC) is in its windows, else the row."""
    off = row.get("off_peak_pricing")
    if not isinstance(off, dict):
        return row
    for window in off.get("windows") or ():
        if when.isoweekday() not in window.get("weekdays", ()):
            continue
        hours = window.get("hours_utc") or []
        for span in [hours] if isinstance(hours, str) else hours:
            start, _, end = span.partition("-")
            now = when.strftime("%H:%M")
            # "10:00-00:00" runs to midnight; "00:00-00:00" is the whole day.
            if start <= now and (end == "00:00" or now < end):
                return {**row, **{k: v for k, v in off.items() if k != "windows"}}
    return row


def cost(model, tokens_in, tokens_out, cached=0, when=None, hosted=True):
    """Dollars for one call, or None when its price is not known."""
    if not hosted:
        return 0.0
    row = rates(model)
    if row is None or row.get("input_cost_per_token") is None:
        return None
    row = _off_peak(row, when or dt.datetime.now(dt.timezone.utc))
    price_in = float(row["input_cost_per_token"])
    price_cached = row.get("cache_read_input_token_cost")
    price_cached = price_in if price_cached is None else float(price_cached)
    cached = min(cached, tokens_in)
    return ((tokens_in - cached) * price_in + cached * price_cached
            + tokens_out * float(row.get("output_cost_per_token") or 0))


def dollars(amount):
    """$0.0123, or "no price" for an unknown one."""
    if amount is None:
        return "no price"
    return f"${amount:.4f}" if amount < 1 else f"${amount:.2f}"
