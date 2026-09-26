"""Which decision model the engine asks, and the contract both back ends keep.

Two models answer the same questions. TypeSafe's Jev (agent/jev.py) answers over
HTTPS; Laya (agent/laya.py) answers on this machine, with open weights. Both are
System One models: they take a state and a set of typed questions — Choice (one
of these options) and Noul (yes or no) — and return a probability for every
option, all questions in one pass, no text generated. Nothing else in the engine
knows which one answered.

Choose with CUSE_DECIDER=jev (the default) or CUSE_DECIDER=laya. The back end is
imported the first time it is asked, so choosing Jev never pays for loading
torch, and choosing Laya never needs a TypeSafe key.

The question builders and the answer check live here because they are the
contract, not either model's business.
"""
import importlib
import math
import os
import time

BACKENDS = ("jev", "laya")


class DecisionError(RuntimeError):
    """No usable answer: the model failed, or answered out of contract."""


def choice(instructions, criteria):
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def noul(instructions, yes=None, no=None):
    q = {"type": "noul", "instructions": instructions}
    if yes or no:
        q["criteria"] = {"true": yes, "false": no}
    return q


def check(answers, questions):
    """The answers, or DecisionError when any is missing or malformed.

    The same check for both models: an answer the engine cannot act on is a
    failure whoever gave it.
    """
    for qid, q in questions.items():
        a = answers.get(qid)
        if not isinstance(a, dict):
            raise DecisionError(f"no answer for {qid!r}")
        if q["type"] == "noul":
            n = a.get("noul")
            if not isinstance(n, (int, float)) or not 0 <= n <= 1:
                raise DecisionError(f"{qid!r}: noul out of range: {n!r}")
            continue
        probs = a.get("probabilities") or {}
        if a.get("choice") not in q["criteria"] or set(probs) != set(q["criteria"]):
            raise DecisionError(f"{qid!r}: choice {a.get('choice')!r} is not one of the options")
        if not all(isinstance(p, (int, float)) and math.isfinite(p) for p in probs.values()):
            raise DecisionError(f"{qid!r}: probabilities are not numbers")
    return answers


def name():
    """Which back end this run asks."""
    chosen = (os.getenv("CUSE_DECIDER") or "jev").lower()
    if chosen not in BACKENDS:
        raise DecisionError(f"CUSE_DECIDER={chosen!r}: not one of {', '.join(BACKENDS)}")
    return chosen


def backend(chosen=None):
    """The chosen back end module, imported on first use."""
    return importlib.import_module(f".{chosen or name()}", __package__)


# When Jev fails (down, rate-limited past its retries, or out of contract),
# DeepSeek answers in its place for this long before Jev is tried again:
# browser-use's fallback_llm. Without it, one outage ended every run.
STAND_IN_SECONDS = 60
_stand_in_until = 0.0
stood_in = 0            # decisions DeepSeek answered in Jev's place, this process


def ask(state, questions):
    """Every question answered against `state`, in one request.

    Returns (answers, info) where info has the model id, token usage and
    seconds. With Jev down, DeepSeek answers (agent/deepseek.py); with no
    DeepSeek key, Jev's DecisionError stands.
    """
    global _stand_in_until, stood_in
    # The person's details never reach a hosted decider: placeholders instead.
    from . import deepseek, profile, qwen
    state, questions = profile.mask(state), profile.mask(questions)
    chosen = name()
    if chosen != "jev" or os.getenv("CUSE_STAND_IN", "1") == "0":
        return backend(chosen).ask(state, questions)
    if time.monotonic() >= _stand_in_until:
        try:
            return backend(chosen).ask(state, questions)
        except DecisionError as e:
            _stand_in_until = time.monotonic() + STAND_IN_SECONDS
            print(f"  !! Jev failed ({str(e)[:100]}); a stand-in decides for {STAND_IN_SECONDS} s")
    # qwen3:4b on the project's own host first (no key, nothing leaves the
    # machines), then DeepSeek. With neither, the last failure stands.
    stood_in += 1
    try:
        return qwen.ask(state, questions)
    except DecisionError as e:
        if not deepseek.available():
            raise
        print(f"  !! {str(e)[:100]}; DeepSeek decides")
    return deepseek.ask(state, questions)
