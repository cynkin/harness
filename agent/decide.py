"""Which decision model the engine asks, and the contract both back ends keep.

Two models answer the same questions. TypeSafe's Jev (agent/jev.py) answers over
HTTPS; Laya (agent/laya.py) answers on this machine, with open weights. Both are
System One models: they take a state and a set of typed questions — Choice (one
of these options) and Noul (yes or no) — and return a probability for every
option, all questions in one pass, no text generated. Nothing else in the engine
knows which one answered.

Jev is the decider (the owner, 28 Sept: "the main and only decider at all
times"); CUSE_DECIDER=laya runs the open-weights copy for the course. The back end is
imported the first time it is asked, so choosing Jev never pays for loading
torch, and choosing Laya never needs a TypeSafe key.

The question builders and the answer check live here because they are the
contract, not either model's business.
"""
import importlib
import math
import os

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
    chosen = chosen or name()
    return importlib.import_module(f".{chosen}", __package__)


def ask(state, questions):
    """Every question answered against `state`, in one request.

    Returns (answers, info) where info has the model id, token usage and
    seconds. Jev decides every move, and nothing stands in for it: the owner,
    28 Sept, "Jev is the main and only decider at all times". qwen3:4b and
    DeepSeek do the text work around the moves (advisor, planner), never the
    moves. A failure is Jev's DecisionError, and the run says so.
    """
    # The person's details never reach a hosted decider: placeholders instead.
    from . import profile
    state, questions = profile.mask(state), profile.mask(questions)
    return backend().ask(state, questions)
