"""Side chats (docs/designs/side-chats-forks-tasks.md, section 1): a question put to the driver
about the conversation so far, answered with no tools, written beside the log and never in it.

    ask(session, config, question, run=None)  -> {"text", "cost", "time"}
    list_asides(session_dir)                  -> [{"question", "text", "cost", "time"}, ...]

The answer goes in `asides.jsonl`. `events.jsonl` gets one thing only: a `usage` event with the
call's cost (compaction-next.md 2), which is not a message, so the run's history and its prompt
cache stay as they were. With a live `run`, the run's own counters take the cost. An aside is
refused with one line (SpendLimit) when the spend limit is already used up. The messages are a
snapshot, brought under the compaction threshold on a copy (context.fit) when they are over it,
so it is safe while the run is going.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .session import log_lines

FILE = "asides.jsonl"
SYSTEM = ("[harness] This is a side question. Answer from this conversation only; you have no tools; "
          "you are not changing the task. Reply in plain text.")
MAX_TOKENS = 1500


class SpendLimit(ValueError):
    """The spend limit is used up: the message is the one line to show."""


def ask(session, config, question: str, helper=None, run=None) -> dict:
    """Ask the driver's model `question` over the session's messages with no tools. `helper` is a
    stand-in with .chat(messages, tools, max_tokens=) for tests. `run`: the live run, whose
    counters take the cost. Errors from the model propagate; nothing is written then."""
    from . import context, spend
    question = str(question or "").strip()
    if not question:
        raise ValueError("Ask something: /btw <question>.")
    refused = spend.refusal(session, config, run)
    if refused:
        raise SpendLimit(refused)
    model = helper
    if model is None:
        from . import llm
        model = llm.provider("driver", config)
    limit = context.threshold(config, context.window(config))
    messages = context.fit(session.entries(), limit, session.pinned())
    messages.append({"role": "user", "content": f"{SYSTEM}\n\nSide question: {question}"})
    reply = model.chat(messages, None, max_tokens=MAX_TOKENS)
    text = (getattr(reply, "content", "") or "").strip()
    usage = getattr(reply, "usage", None)
    cost = 0.0
    try:
        from . import llm
        chain = config.chain("driver") if config is not None and hasattr(config, "chain") else []
        name = getattr(reply, "model", "") or (chain[0] if chain else "")
        if name and usage is not None:
            cost = float(llm.cost(name, usage) or 0.0)
    except Exception:
        cost = 0.0
    if usage is not None:               # paid for even when the answer is empty
        spend.charge(session, "aside", usage, cost, run=run)
    if not text:
        raise ValueError("The model sent no answer.")
    row = {"question": question, "text": text, "cost": round(cost, 6), "time": round(time.time(), 3)}
    try:
        with (Path(session.dir) / FILE).open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass
    return row


def list_asides(session_dir) -> list[dict]:
    """The session's asides, oldest first; a damaged line is skipped."""
    out = []
    try:
        for line in log_lines((Path(session_dir) / FILE).read_text(encoding="utf-8")):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
    except OSError:
        pass
    return out
