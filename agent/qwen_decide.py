"""qwen3:4b answering Jev's questions on the project's own Ollama host.

The owner's workflow (28 Sept): MAI-UI reads the screen, qwen3:4b makes each
move, and DeepSeek flash decides only when qwen fails (decide.ask). No key, no
per-call cost, and the state never leaves the machines unless qwen fails.

qwen writes text, so it is asked for the same answers DeepSeek gives (the
option it picks and how sure it is; how likely "yes" is), held by Ollama to a
JSON schema built from the questions: the choice can only be one of the
options' keys. The answers are put in Jev's shape by deepseek.shaped and held
to Jev's contract by decide.check, like DeepSeek's.
"""
import json
import time

from . import ollama, qwen
from .decide import DecisionError, check
from .deepseek import PROMPT, shaped

# A state longer than this does not fit qwen's context with its answer: it
# would be cut silently, so DeepSeek decides instead (a big page, a crowded app).
# Measured on a bing.com state (28 Sept): 3.84 characters a token as compact
# JSON (3.37 with spaces); 3.6 leaves a margin. qwen's context stays 8k: MAI-UI
# (11.1 GB) and qwen at 8k (3.9 GB) just fit wdesktop's 16 GB together.
MAX_PROMPT_CHARS = int((qwen.CTX - 600) * 3.6)
COMPACT = {"ensure_ascii": False, "separators": (",", ":")}


def schema(questions):
    """The reply's JSON schema: one entry per question, a choice among its keys."""
    props = {}
    for qid, q in questions.items():
        if q["type"] == "noul":
            props[qid] = {"type": "object", "properties": {"yes": {"type": "number"}}, "required": ["yes"]}
        else:
            props[qid] = {"type": "object", "properties": {"choice": {"type": "string", "enum": list(q["criteria"])},
                                                            "sure": {"type": "number"}},
                          "required": ["choice", "sure"]}
    return {"type": "object", "required": ["answers"], "properties": {
        "answers": {"type": "object", "properties": props, "required": list(props)}}}


def ask(state, questions):
    """Every question answered against `state`, in one request, in Jev's shape."""
    prompt = PROMPT.format(state=json.dumps(state, **COMPACT), questions=json.dumps(questions, **COMPACT))
    if len(prompt) > MAX_PROMPT_CHARS:
        raise DecisionError(f"the state is too big for {qwen.MODEL} ({len(prompt)} characters)")
    started = time.perf_counter()
    try:
        text = ollama.generate(qwen.MODEL, prompt, num_predict=60 + 40 * len(questions), schema=schema(questions),
                               label="decision calls", num_ctx=qwen.CTX)
        raw = json.loads(text).get("answers") or {}
    except Exception as e:          # a bad reply, or the host down or slow
        raise DecisionError(f"{qwen.MODEL} could not decide: {str(e)[:150]}") from None
    return check(shaped(raw, questions), questions), {
        "model": f"ollama:{qwen.MODEL}", "usage": {}, "seconds": time.perf_counter() - started}
