"""The one place that speaks to TypeSafe's Jev.

Jev is a decision model, not a writer: it takes a state and a set of typed
questions and answers all of them at once, in parallel, with a probability for
every option. No text is generated, so nothing is parsed. See
docs/jev/04-rework.md.

This module only carries a request and hands the answers to the shared check in
agent/decide.py. What to ask is the engine's business; the question builders and
the contract are decide's.
"""
import os
import time

import requests

from . import timing, usage
from .decide import DecisionError, check

URL = os.getenv("TYPESAFE_URL", "https://api.typesafe.ai/v1/systemone")
# Pinned, not "jev-latest": an alias moves when a new version ships, and a
# benchmark must know which model it measured.
MODEL = os.getenv("TYPESAFE_MODEL", "jev-1.13.0")
TIMEOUT = 20

_HTTP = requests.Session()


def api_key():
    key = os.getenv("TYPESAFE_API_KEY") or os.getenv("JEV_API_KEY")
    if not key:
        raise DecisionError("No TypeSafe key: set TYPESAFE_API_KEY (or JEV_API_KEY) in .env")
    return key


def ask(state, questions):
    """Every question answered against `state`, in one request.

    Returns (answers, info) where info has the model id, token usage and
    seconds. Retries twice on a rate limit or an overloaded service; anything
    else is a DecisionError and no action should follow from it.
    """
    body = {"model": MODEL, "state": state, "questions": questions}
    started = time.perf_counter()
    for attempt in range(3):
        try:
            r = _HTTP.post(URL, json=body, timeout=TIMEOUT,
                           headers={"Authorization": f"Bearer {api_key()}"})
        except requests.RequestException as e:
            # A dropped connection is tried again, twice: one reset ended a
            # live run with a traceback (29 Sept).
            if attempt < 2:
                time.sleep(0.5 * 2 ** attempt)
                continue
            timing.add("decision calls", time.perf_counter() - started)
            raise DecisionError(f"could not reach TypeSafe: {e}") from None
        if r.status_code in (429, 503, 529) and attempt < 2:
            time.sleep(float(r.headers.get("retry-after") or 0.5 * 2 ** attempt))
            continue
        break
    elapsed = time.perf_counter() - started
    timing.add("decision calls", elapsed)
    if not r.ok:
        raise DecisionError(f"TypeSafe answered HTTP {r.status_code}: {r.text[:200]}")
    data = r.json()
    usage.add(f"jev:{data.get('model') or 'jev'}", data.get("usage"))
    return check(data.get("answers") or {}, questions), {
        "model": data.get("model"), "usage": data.get("usage", {}), "seconds": elapsed}
