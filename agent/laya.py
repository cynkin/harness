"""The one place that speaks to Laya, running on this machine.

Laya (github.com/NandhaKishorM/laya, Apache-2.0) does the same job as Jev: a
state, typed questions, a probability for every option, no text generated. The
difference is where it happens. The forward pass is here, so nothing about the
page or the person leaves the machine, there is no key and no per-call cost, and
the weights can be fine-tuned on this agent's own runs.

The answers need no translating — Laya returns `choice`, `probabilities` and
`noul` under the same names, and keeps the option keys it was given, so a
control's index comes back as the same int the engine put in. What does need
handling is how little Laya reads:

    [CLS] <type> instructions [SEP] [MASK] opt0 [MASK] opt1 ... [SEP] state [SEP]

512 tokens in all, of which the instructions and every option share 192, and
each option is cut to 48. The state is appended last and cut from the end, in
silence. So this module

  * writes the instructions short — the question and what the question is about.
    The engine's RULES do not go in: ten rules are about 250 tokens, and every
    token they take is taken from the options, which is where the decision is
    made. Jev reads the rules; Laya has nowhere to put them.
  * writes each control as a short phrase rather than the engine's JSON row, for
    the same reason: at ten options there are about 19 tokens each.
  * measures what did not fit and reports it in `info`, because a decision made
    on half a page looks exactly like a decision made on all of it.
"""
import json
import os
import threading
import time

import requests

from . import config, timing, usage
from .decide import DecisionError, check

# Where Laya runs. The default is the box the rest of the project's models are
# on, serving laya-playground's `python server.py`. Set LAYA_URL to an empty
# string to load the weights into this process instead. There is no fallback
# between the two on purpose: which machine answered changes the timing, and a
# silent switch would be measured as if it had not happened.
URL = os.getenv("LAYA_URL", f"http://{config.HOST}:8770")
TIMEOUT = 60

_HTTP = requests.Session()

# The bundle holds three checkpoints. Loading without a subfolder fetches all of
# them (~2.3 GB); naming one fetches only it. English is the calibrated one.
MODEL = os.getenv("LAYA_MODEL", "convaiinnovations/laya")
CHECKPOINT = os.getenv("LAYA_CHECKPOINT", "")     # "", multilingual, typed-decisions
DEVICE = os.getenv("LAYA_DEVICE") or None         # cuda, mps, cpu; None picks the best

# A row's `kind` is the control's ARIA role (engine.View._row), which already
# reads as English. Only the run-together ones are spelt out.
ROLES = {"searchbox": "search box", "combobox": "dropdown", "textbox": "text box",
         "menuitem": "menu item", "menuitemcheckbox": "menu checkbox",
         "menuitemradio": "menu radio button", "treeitem": "tree item",
         "radio": "radio button"}

_model = None
_lock = threading.Lock()   # one forward pass at a time: concurrent calls interleave badly


def _words(value):
    """A value as the plain English Laya matches against, not as JSON."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return ", ".join(_words(v) for v in value)
    if isinstance(value, dict):
        return ", ".join(f"{k.replace('_', ' ')} {_words(v)}" for k, v in value.items())
    return str(value)


def instructions(text):
    """A question's instructions, short enough to leave the options room.

    The engine writes them as an object. The question itself comes first and
    whatever the question is about follows; `rules` and `goal` are dropped —
    both are already at the front of the state, which is where Laya can afford
    them.
    """
    if isinstance(text, str):
        return text
    if not isinstance(text, dict):
        return _words(text)
    parts = [str(text["question"])] if text.get("question") else []
    parts += [f"{k.replace('_', ' ')}: {_words(v)}"
              for k, v in text.items() if k not in ("question", "rules", "goal")]
    return " ".join(parts)


def option(value):
    """One option as a short phrase. A control's row becomes what it looks like."""
    if isinstance(value, str) or not isinstance(value, dict):
        return _words(value)
    if "kind" not in value:     # not a control: a value, a block of text, an app
        return _words(value)
    role = str(value.get("kind"))
    words = [str(value.get("control") or "unnamed"), ROLES.get(role, role)]
    if value.get("value"):
        words.append(f"holding '{str(value['value'])[:40]}'")
    if value.get("checked") is True:
        words.append("already ticked")
    if value.get("checked") is False:
        words.append("not ticked")
    if value.get("required"):
        words.append("required")
    if value.get("invalid"):
        words.append("marked wrong")
    if value.get("where") in ("below", "above"):
        words.append(f"{value['where']} the fold")
    if value.get("part_of"):
        words.append(f"inside {value['part_of']}")
    return ", ".join(words)


def questions_for(questions):
    """The engine's questions, rewritten for what Laya reads."""
    out = {}
    for qid, q in questions.items():
        rewritten = {"type": q["type"], "instructions": instructions(q["instructions"])}
        criteria = q.get("criteria")
        if isinstance(criteria, dict):
            rewritten["criteria"] = {k: option(v) for k, v in criteria.items()}
        elif criteria is not None:
            rewritten["criteria"] = criteria
        out[qid] = rewritten
    return out


def model():
    """The model, loaded once. Loading reads the weights and takes 25-35 s."""
    global _model
    if _model is None:
        try:
            import laya
        except ImportError:
            raise DecisionError("Laya is not installed: pip install laya") from None
        kw = {}
        if CHECKPOINT:
            kw["subfolder"] = CHECKPOINT
        if DEVICE:
            kw["device"] = DEVICE
        try:
            _model = laya.load(MODEL, **kw)
        except Exception as e:
            raise DecisionError(f"could not load Laya: {e}") from None
    return _model


def restore(answers, questions):
    """Put the engine's option keys back after a trip through JSON.

    Over HTTP every key arrives as a string, so a control indexed by the int 3
    would come back as "3" and `decide.check` would refuse the answer. In this
    process the keys are the objects they were given, and this does nothing.
    """
    for qid, q in questions.items():
        crit = q.get("criteria")
        if q["type"] != "choice" or not isinstance(crit, dict):
            continue
        if all(isinstance(k, str) for k in crit):
            continue
        back = {str(k): k for k in crit}
        a = answers.get(qid)
        if not isinstance(a, dict):
            continue
        if "choice" in a:
            a["choice"] = back.get(str(a["choice"]), a["choice"])
        if isinstance(a.get("probabilities"), dict):
            a["probabilities"] = {back.get(str(k), k): v for k, v in a["probabilities"].items()}
    return answers


def _fit(agent, state, asked):
    """How much of the state reached the model, and how much there was.

    Laya cuts the state from the end without saying so, so the engine is told:
    `cut` is the questions whose window filled up, and those read a page that
    stops part way.
    """
    from laya.common import build_sequence, serialize_state
    limit = agent.cfg.get("max_len", 512)
    head = agent.cfg.get("head_max_len", 192)
    tokens = len(agent.tok(serialize_state(state), add_special_tokens=False)["input_ids"])
    cut = []
    for qid, q in asked.items():
        ins = q["instructions"]
        internal = {"t": q["type"], "crit": q.get("criteria"),
                    "ins": ins if isinstance(ins, str) else json.dumps(ins)}
        if isinstance(internal["crit"], list):
            internal["crit"] = {c: None for c in internal["crit"]}
        seq, _ = build_sequence(agent.tok, state, internal, limit, head)
        if len(seq) >= limit:
            cut.append(qid)
    return {"state_tokens": tokens, "state_limit": limit, "truncated": cut}


def ask(state, questions):
    """Every question answered against `state`, in one forward pass.

    Returns (answers, info) where info has the model id, token usage, seconds,
    the device that answered, and what of the state did not fit.
    """
    # A choice with one option has already been made. The server refuses to
    # answer one ("a choice needs at least 2"), and asking would spend a slot of
    # the window on a foregone conclusion — a page with a single field does this
    # on every step.
    alone = {qid: next(iter(q["criteria"])) for qid, q in questions.items()
             if q["type"] == "choice" and isinstance(q.get("criteria"), dict)
             and len(q["criteria"]) == 1}
    rest = {qid: q for qid, q in questions.items() if qid not in alone}
    asked = questions_for(rest)
    answers, info = _remotely(state, asked, rest) if URL else _here(state, asked, rest)
    for qid, only in alone.items():
        answers[qid] = {"type": "choice", "choice": only,
                        "probabilities": {only: 1.0}, "confidence": 1.0}
    return check(answers, questions), info


def _remotely(state, asked, questions):
    """Asked of a laya-playground server, which may be on another machine."""
    started = time.perf_counter()
    try:
        r = _HTTP.post(f"{URL.rstrip('/')}/api/predict", timeout=TIMEOUT,
                       json={"state": state, "questions": asked})
    except requests.RequestException as e:
        timing.add("decision calls", time.perf_counter() - started)
        raise DecisionError(
            f"could not reach Laya at {URL}: {e}. Start it there (`python server.py` in "
            f"laya-playground), or set LAYA_URL= to load the weights in this process.") from None
    elapsed = time.perf_counter() - started
    timing.add("decision calls", elapsed)
    if not r.ok:
        raise DecisionError(f"Laya answered HTTP {r.status_code}: {r.text[:200]}")
    data = r.json()
    routing = data.get("routing") or {}
    info = {"model": f"laya-{routing.get('model') or 'remote'}", "usage": data.get("usage", {}),
            "seconds": elapsed, "device": data.get("device"),
            "server_ms": data.get("latency_ms"), "where": URL,
            **_fit_from_afar(data, asked)}
    usage.add(info["model"], data.get("usage"))
    return check(restore(data.get("answers") or {}, questions), questions), info


def _fit_from_afar(data, asked):
    """What the server's own token count says about the window.

    The tokenizer is on the other machine, so the exact per-question answer
    `_fit` gives is not available here. `usage.input_tokens` is the whole batch
    added up, which can still say how close it came to the ceiling of 512 a
    question — and when it is at the ceiling, state was certainly lost.
    """
    used = (data.get("usage") or {}).get("input_tokens")
    if not used or not asked:
        return {}
    ceiling = 512 * len(asked)
    return {"batch_tokens": used, "batch_ceiling": ceiling, "at_ceiling": used >= ceiling}


def _here(state, asked, questions):
    """Asked of weights loaded into this process."""
    started = time.perf_counter()
    with _lock:
        agent = model()
        try:
            data = agent.predict(state, asked)
        except ValueError as e:
            # Raised when the options alone overflow the 192-token head: too many
            # controls on the page for Laya to be offered all of them at once.
            timing.add("decision calls", time.perf_counter() - started)
            raise DecisionError(f"Laya could not hold the question: {e}") from None
        except Exception as e:
            timing.add("decision calls", time.perf_counter() - started)
            raise DecisionError(f"Laya failed: {e}") from None
        elapsed = time.perf_counter() - started
        info = {"model": f"laya-{CHECKPOINT or 'english'}", "usage": data.get("usage", {}),
                "seconds": elapsed, **_fit(agent, state, asked)}
    timing.add("decision calls", elapsed)
    return check(data.get("answers") or {}, questions), info
