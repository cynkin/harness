"""Which decision model the engine asks, and the contract both back ends keep.

Two models answer the same questions. TypeSafe's Jev (agent/jev.py) answers over
HTTPS; Laya (agent/laya.py) answers on this machine, with open weights. Both are
System One models: they take a state and a set of typed questions — Choice (one
of these options) and Noul (yes or no) — and return a probability for every
option, all questions in one pass, no text generated. Nothing else in the engine
knows which one answered.

Choose with CUSE_DECIDER=qwen (the default: qwen3:4b on the Ollama host,
agent/qwen_decide.py, the owner's workflow of 28 Sept), jev or laya. The back end is
imported the first time it is asked, so choosing Jev never pays for loading
torch, and choosing Laya never needs a TypeSafe key.

The question builders and the answer check live here because they are the
contract, not either model's business.
"""
import importlib
import math
import os
import re
import time

BACKENDS = ("qwen", "jev", "laya")
MODULES = {"qwen": "qwen_decide"}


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
    chosen = (os.getenv("CUSE_DECIDER") or "qwen").lower()
    if chosen not in BACKENDS:
        raise DecisionError(f"CUSE_DECIDER={chosen!r}: not one of {', '.join(BACKENDS)}")
    return chosen


def backend(chosen=None):
    """The chosen back end module, imported on first use."""
    chosen = chosen or name()
    return importlib.import_module(f".{MODULES.get(chosen, chosen)}", __package__)


# When Jev fails (down, rate-limited past its retries, or out of contract),
# DeepSeek answers in its place for this long before Jev is tried again:
# browser-use's fallback_llm. Without it, one outage ended every run.
STAND_IN_SECONDS = 60
_stand_in_until = 0.0
stood_in = 0            # decisions DeepSeek answered in Jev's place, this process


# qwen3:4b's moves that did not work: two in a row, or the engine seeing it go
# round, and DeepSeek makes the next few (live, 28 Sept: qwen clicked a control
# covered by a privacy notice nine times, and the terminal eight).
ESCALATE_AFTER, HOSTED_TURNS = 2, 3
MISSED = re.compile(r"^(not done|did nothing|refused)", re.I)
_misses, _hosted = [0], [0]


def outcome(action, result):
    """The engine's word on the last move (engine.Run.record)."""
    if name() != "qwen":
        return
    if action == "REFLECT" or MISSED.match(result or ""):
        _misses[0] += 1
        if action == "REFLECT" or _misses[0] >= ESCALATE_AFTER:
            _hosted[0], _misses[0] = HOSTED_TURNS, 0
    elif result and action not in ("ADVICE", "SEARCH", "ASKED"):
        _misses[0] = 0


def ask(state, questions):
    """Every question answered against `state`, in one request.

    Returns (answers, info) where info has the model id, token usage and
    seconds. With Jev down, DeepSeek answers (agent/deepseek.py); with no
    DeepSeek key, Jev's DecisionError stands.
    """
    global _stand_in_until, stood_in
    # The person's details never reach a hosted decider: placeholders instead.
    from . import deepseek, profile
    state, questions = profile.mask(state), profile.mask(questions)
    chosen = name()
    if chosen == "qwen":
        # qwen3:4b first; DeepSeek flash for a decision qwen could not make (the owner, 28 Sept).
        if _hosted[0] and deepseek.available() and os.getenv("CUSE_STAND_IN", "1") != "0":
            if _hosted[0] == HOSTED_TURNS:
                print(f"  .. qwen3:4b's moves are not working; DeepSeek makes the next {HOSTED_TURNS}")
            _hosted[0] -= 1
            stood_in += 1
            return deepseek.ask(state, questions)
        try:
            return backend(chosen).ask(state, questions)
        except DecisionError as e:
            if os.getenv("CUSE_STAND_IN", "1") == "0" or not deepseek.available():
                raise
            print(f"  .. qwen3:4b could not decide ({str(e)[:90]}); DeepSeek decides this one")
            stood_in += 1
            return deepseek.ask(state, questions)
    if chosen != "jev" or os.getenv("CUSE_STAND_IN", "1") == "0" or not deepseek.available():
        return backend(chosen).ask(state, questions)
    if time.monotonic() >= _stand_in_until:
        try:
            return backend(chosen).ask(state, questions)
        except DecisionError as e:
            _stand_in_until = time.monotonic() + STAND_IN_SECONDS
            print(f"  !! Jev failed ({str(e)[:100]}); DeepSeek decides for {STAND_IN_SECONDS} s")
    # Only DeepSeek stands in for Jev (the owner, 26 Sept); qwen3:4b decides
    # only as the chosen back end (CUSE_DECIDER=qwen).
    stood_in += 1
    return deepseek.ask(state, questions)
