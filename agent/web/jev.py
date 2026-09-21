"""The one place that speaks to TypeSafe's Jev.

Jev is a decision model, not a writer: it takes a state and a set of typed
questions — Choice (one of these options) and Noul (yes or no) — and answers all
of them at once, in parallel, with a probability for every option. No text is
generated, so nothing is parsed. See docs/jev/04-rework.md.

This module only carries a request and checks the answers are well formed. What
to ask is the engine's business.
"""
import math
import os
import time

import requests

from .. import timing

URL = "https://api.typesafe.ai/v1/systemone"
# Pinned, not "jev-latest": an alias moves when a new version ships, and a
# benchmark must know which model it measured.
MODEL = os.getenv("TYPESAFE_MODEL", "jev-1.13.0")
TIMEOUT = 20

_HTTP = requests.Session()


class JevError(RuntimeError):
    """No usable answer: the service failed, or answered out of contract."""


def api_key():
    key = os.getenv("TYPESAFE_API_KEY") or os.getenv("JEV_API_KEY")
    if not key:
        raise JevError("No TypeSafe key: set TYPESAFE_API_KEY (or JEV_API_KEY) in .env")
    return key


def choice(instructions, criteria):
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def noul(instructions, yes=None, no=None):
    q = {"type": "noul", "instructions": instructions}
    if yes or no:
        q["criteria"] = {"true": yes, "false": no}
    return q


def check(answers, questions):
    """The answers, or JevError when any is missing or malformed."""
    for qid, q in questions.items():
        a = answers.get(qid)
        if not isinstance(a, dict):
            raise JevError(f"no answer for {qid!r}")
        if q["type"] == "noul":
            n = a.get("noul")
            if not isinstance(n, (int, float)) or not 0 <= n <= 1:
                raise JevError(f"{qid!r}: noul out of range: {n!r}")
            continue
        probs = a.get("probabilities") or {}
        if a.get("choice") not in q["criteria"] or set(probs) != set(q["criteria"]):
            raise JevError(f"{qid!r}: choice {a.get('choice')!r} is not one of the options")
        if not all(isinstance(p, (int, float)) and math.isfinite(p) for p in probs.values()):
            raise JevError(f"{qid!r}: probabilities are not numbers")
    return answers


def ask(state, questions):
    """Every question answered against `state`, in one request.

    Returns (answers, info) where info has the model id, token usage and
    seconds. Retries twice on a rate limit or an overloaded service; anything
    else is a JevError and no action should follow from it.
    """
    body = {"model": MODEL, "state": state, "questions": questions}
    started = time.perf_counter()
    for attempt in range(3):
        try:
            r = _HTTP.post(URL, json=body, timeout=TIMEOUT,
                           headers={"Authorization": f"Bearer {api_key()}"})
        except requests.RequestException as e:
            timing.add("jev calls", time.perf_counter() - started)
            raise JevError(f"could not reach TypeSafe: {e}") from None
        if r.status_code in (429, 503, 529) and attempt < 2:
            time.sleep(float(r.headers.get("retry-after") or 0.5 * 2 ** attempt))
            continue
        break
    elapsed = time.perf_counter() - started
    timing.add("jev calls", elapsed)
    if not r.ok:
        raise JevError(f"TypeSafe answered HTTP {r.status_code}: {r.text[:200]}")
    data = r.json()
    return check(data.get("answers") or {}, questions), {
        "model": data.get("model"), "usage": data.get("usage", {}), "seconds": elapsed}
