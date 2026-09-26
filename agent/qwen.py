"""qwen3:4b answering Jev's questions, the first stand-in when Jev is down.

Asked like DeepSeek (agent/deepseek.py: the same prompt, the same answers put
in Jev's shape), but on the project's own Ollama host: no key, no per-call
cost, and nothing leaves the machines. When it fails or is not pulled,
decide.ask goes on to DeepSeek.
"""
import json
import time

from . import config, ollama, timing
from .decide import DecisionError, check
from .deepseek import PROMPT, shaped

MODEL = "qwen3:4b"
# Kept small: the host also holds MAI-UI, and a bigger context would push it out.
CTX = 8192


def ask(state, questions):
    """Every question answered against `state`, in one request, in Jev's shape."""
    started = time.perf_counter()
    try:
        reply = ollama.generate(
            MODEL, PROMPT.format(state=json.dumps(state, ensure_ascii=False),
                                 questions=json.dumps(questions, ensure_ascii=False)),
            num_predict=1500, schema=_schema(questions), label="decision calls", num_ctx=CTX)
        raw = json.loads(reply).get("answers") or {}
    except Exception as e:
        raise DecisionError(f"{MODEL} could not stand in for Jev: {str(e)[:150]}") from None
    return check(shaped(raw, questions), questions), {
        "model": f"{MODEL} (standing in for Jev, on {config.OLLAMA_URL})", "usage": {},
        "seconds": time.perf_counter() - started}


def _schema(questions):
    """The answers' exact shape, for Ollama to hold decoding to: asked for
    plain JSON, a 4B model wrote the questions back instead of answering them."""
    number = {"type": "number", "minimum": 0, "maximum": 1}
    props = {qid: {"type": "object", "properties": {"yes": number}, "required": ["yes"]}
             if q["type"] == "noul" else
             {"type": "object", "properties": {"choice": {"enum": list(q["criteria"])}, "sure": number},
              "required": ["choice", "sure"]}
             for qid, q in questions.items()}
    return {"type": "object", "required": ["answers"], "properties": {"answers": {
        "type": "object", "properties": props, "required": list(props)}}}
