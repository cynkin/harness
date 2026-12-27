"""The price calendar: each model's prices, peak hours and free days (docs/designs/price-calendar.md).

What cuse ships (SHIPPED) under what `[pricing."<model>"]` in cuse.toml sets, key by key. Any model
may have an entry. Read by llm.prices, so the run's cost, the tally and the budget follow it.
"""
from __future__ import annotations

import datetime as _dt
import re
import time

# The official Chinese public holidays (State Council notices of 4 Nov 2025 and 5 Nov 2026), on
# which DeepSeek has no peak hours. Make-up workdays on a weekend stay off-peak: DeepSeek's peak
# is Monday to Friday.
CN_HOLIDAYS = (
    # 2026
    "2026-01-01", "2026-01-02", "2026-01-03",
    "2026-02-15", "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20",
    "2026-02-21", "2026-02-22", "2026-02-23",
    "2026-04-04", "2026-04-05", "2026-04-06",
    "2026-05-01", "2026-05-02", "2026-05-03", "2026-05-04", "2026-05-05",
    "2026-06-19", "2026-06-20", "2026-06-21",
    "2026-09-25", "2026-09-26", "2026-09-27",
    "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04", "2026-10-05", "2026-10-06", "2026-10-07",
    # 2027
    "2027-01-01", "2027-01-02", "2027-01-03",
    "2027-02-05", "2027-02-06", "2027-02-07", "2027-02-08", "2027-02-09", "2027-02-10",
    "2027-02-11", "2027-02-12", "2027-02-13",
    "2027-04-03", "2027-04-04", "2027-04-05",
    "2027-05-01", "2027-05-02", "2027-05-03", "2027-05-04", "2027-05-05",
    "2027-06-09",
    "2027-09-15",
    "2027-10-01", "2027-10-02", "2027-10-03", "2027-10-04", "2027-10-05", "2027-10-06", "2027-10-07",
)

_DEEPSEEK = {"peak_hours_utc": ["01:00-04:00", "06:00-10:00"], "peak_weekdays": [1, 2, 3, 4, 5],
             "free_days": list(CN_HOLIDAYS)}
# USD per 1M tokens: (cache hit, cache miss, output); DeepSeek's price page, 7 Dec 2026.
SHIPPED = {
    "deepseek-flash": {"peak": [0.006, 0.30, 1.20], "off_peak": [0.003, 0.15, 0.60], **_DEEPSEEK},
    "deepseek-v4-pro": {"peak": [0.044, 1.32, 3.96], "off_peak": [0.022, 0.66, 1.98], **_DEEPSEEK},
}
# Older names billed as another model.
BILLED_AS = {"deepseek-v4-flash": "deepseek-flash", "deepseek-v4-flash-vision-exp": "deepseek-flash"}
KEYS = ("peak", "off_peak", "peak_hours_utc", "peak_weekdays", "free_days")
SPAN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-4]):([0-5]\d)$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _config(config):
    if config is not None:
        return config
    try:
        from . import limits
        return limits.current()
    except Exception:  # noqa: BLE001 - no config: the shipped calendar
        return None


def _own(config) -> dict:
    table = getattr(_config(config), "pricing", None)
    return table if isinstance(table, dict) else {}


def entry(model: str, config=None) -> dict | None:
    """The model's entry ("provider:model" or bare): shipped keys under cuse.toml's, or None when
    neither prices it. cuse.toml may name the model with or without its provider."""
    bare = model.split(":", 1)[-1]
    bare = BILLED_AS.get(bare, bare)
    own = _own(config)
    mine = own.get(model) if isinstance(own.get(model), dict) else own.get(bare)
    shipped = SHIPPED.get(bare)
    if shipped is None and not isinstance(mine, dict):
        return None
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in (shipped or {}).items()}
    if isinstance(mine, dict):
        out.update({k: v for k, v in mine.items() if k in KEYS})
    return out if out.get("peak") else None


def _utc(at) -> _dt.datetime:
    if at is None:
        at = time.time()
    if not isinstance(at, _dt.datetime):
        return _dt.datetime.fromtimestamp(float(at), _dt.timezone.utc)
    return (at.replace(tzinfo=_dt.timezone.utc) if at.tzinfo is None else at).astimezone(_dt.timezone.utc)


def peak(e: dict, at=None) -> bool:
    """Is `at` (UTC datetime or epoch seconds; None: now) in the entry's peak hours?"""
    at = _utc(at)
    if at.isoweekday() not in (e.get("peak_weekdays") or []) or at.date().isoformat() in set(e.get("free_days") or ()):
        return False
    now = at.strftime("%H:%M")
    for span in e.get("peak_hours_utc") or []:
        start, _, end = str(span).partition("-")
        if start <= now < (end if end != "24:00" else "99:99"):
            return True
    return False


def prices(model: str, at=None, config=None):
    """(cache hit, cache miss, output) USD per 1M tokens for `model` at `at`, or None."""
    e = entry(model, config)
    if e is None:
        return None
    use = e["peak"] if not e.get("off_peak") or peak(e, at) else e["off_peak"]
    return tuple(float(x) for x in use)


def check(model: str, values: dict) -> dict:
    """The keys of one PUT /api/pricing entry, checked: {key: value or None (back to shipped)}."""
    if not isinstance(model, str) or not model.strip() or len(model) > 120 or '"' in model:
        raise ValueError("pricing: a model name (provider:model or bare)")
    if not isinstance(values, dict):
        raise ValueError(f"pricing.{model}: an object of settings")
    out = {}
    for k, v in values.items():
        if k not in KEYS:
            raise ValueError(f"pricing.{model}.{k} is not a pricing setting ({', '.join(KEYS)})")
        if v is None:
            out[k] = None
        elif k in ("peak", "off_peak"):
            if not (isinstance(v, list) and len(v) == 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                                and 0 <= x < 10_000 for x in v)):
                raise ValueError(f"pricing.{model}.{k}: three prices in USD per 1M tokens (cache hit, miss, output)")
            out[k] = [float(x) for x in v]
        elif k == "peak_hours_utc":
            if not (isinstance(v, list) and all(isinstance(s, str) and SPAN.match(s.strip()) for s in v)):
                raise ValueError(f'pricing.{model}.peak_hours_utc: spans like "01:00-04:00" (UTC)')
            out[k] = [s.strip() for s in v]
        elif k == "peak_weekdays":
            if not (isinstance(v, list) and all(isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 7 for d in v)):
                raise ValueError(f"pricing.{model}.peak_weekdays: numbers 1 (Monday) to 7 (Sunday)")
            out[k] = sorted(set(v))
        else:   # free_days
            if not isinstance(v, list) or len(v) > 2000:
                raise ValueError(f"pricing.{model}.free_days: dates as YYYY-MM-DD")
            days = []
            for d in v:
                try:
                    if not (isinstance(d, str) and DAY.match(d.strip())):
                        raise ValueError
                    _dt.date.fromisoformat(d.strip())
                except ValueError:
                    raise ValueError(f"pricing.{model}.free_days: {d!r} is not a date (YYYY-MM-DD)") from None
                days.append(d.strip())
            out[k] = sorted(set(days))
    return out


def listing(config) -> list[dict]:
    """Every priced model for Settings: {model, values (in force), shipped, own (cuse.toml's keys)}."""
    own = _own(config)
    names = list(SHIPPED) + [m for m in own if m not in SHIPPED and isinstance(own[m], dict)]
    return [{"model": m, "values": entry(m, config) or {k: v for k, v in own.get(m, {}).items() if k in KEYS},
             "shipped": SHIPPED.get(m), "own": sorted(k for k in (own.get(m) or {}) if k in KEYS)}
            for m in names]
