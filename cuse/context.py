"""Keeping the history under the context limit: a token estimate and two-stage compaction.

Compaction never rewrites the log. It appends a `compaction` event, and Session.messages()
applies it. Stage 1 needs no model: old observations become one-line stubs, and old long
results are trimmed to a head and a tail, both naming the file holding the full text. Stage 2,
only if that was not enough, has the helper model summarise everything before the last few
messages. The cache is rebuilt once each time, which is why this runs only when the prompt is
actually too big (there is no earlier pass). See docs/designs/harness.md, "Context" and
docs/designs/looser-limits.md, section 2.
"""
from __future__ import annotations

import json
from typing import Callable

from . import limits, prompts
from .session import Session
from .types import Usage
from .verify import ProviderError

CHARS_PER_TOKEN = 3.5
KEEP = 12               # the newest messages, never stubbed for length nor summarised
TRIM_OVER = 8192        # a result longer than this, outside the newest messages, is trimmed
TRIM_HEAD = 4096        # characters kept from the start of a trimmed result
TRIM_TAIL = 1024        # ... and from its end
SHORT_ENOUGH = 200      # an old observation shorter than this is left alone
MESSAGE_CHARS = 2000    # how much of one message the summary helper reads


def estimate(messages: list[dict]) -> int:
    """Tokens in these messages, roughly: characters / 3.5."""
    chars = 0
    for m in messages:
        chars += len(m.get("content") or "") + len(m.get("reasoning_content") or "")
        for call in m.get("tool_calls") or []:
            chars += len(json.dumps(call.get("function", call)))
    return int(chars / CHARS_PER_TOKEN)


def tokens(messages: list[dict], known: tuple[int, int] | None = None) -> int:
    """The prompt size: the last reply's real prompt count (known = (tokens, messages sent then))
    plus an estimate of what was added since, or a plain estimate when nothing is known."""
    if known and known[0] and known[1] <= len(messages):
        return known[0] + estimate(messages[known[1]:])
    return estimate(messages)


def _surface(event: dict) -> str:
    """Which surface an observation is of: the tool's own say, or else the tool's name family."""
    data = event.get("data") or {}
    return str(data.get("surface") or event["name"].split("_")[0])


def stubs(session: Session) -> dict[int, str]:
    """Stage 1: a one-line stub for every observation but the latest per surface, and a
    head-and-tail trim for every result over TRIM_OVER characters outside the newest messages."""
    entries = session.entries()
    events = {e["seq"]: e for e in session.events()}
    keep = limits.get(None, "context.keep")
    trim_over = limits.get(None, "context.trim_over")      # None: never trimmed
    short_enough = limits.get(None, "context.short_enough")
    recent = {seq for seq, _ in entries[-keep:]}
    tools = [(seq, m) for seq, m in entries
             if m["role"] == "tool" and events.get(seq, {}).get("type") == "tool"]
    done = {int(k) for e in events.values() if e["type"] == "compaction" for k in e.get("stubs") or {}}
    latest = {}
    for seq, _ in tools:
        if events[seq].get("signature"):
            latest[_surface(events[seq])] = seq
    out = {}
    for seq, m in tools:
        event = events[seq]
        text = event.get("content") or m["content"]     # the full original, not a cut version
        if seq in done:
            continue
        if event.get("signature") and latest[_surface(event)] != seq and len(text) > short_enough:
            path = event.get("saved") or session.save_output(text)
            out[seq] = prompts.STUB.format(name=event["name"], chars=len(text), path=path)
        elif trim_over and len(text) > trim_over and seq not in recent:
            path = event.get("saved") or session.save_output(text)
            head, tail = text[:limits.get(None, "context.trim_head")], text[-limits.get(None, "context.trim_tail"):]
            out[seq] = head + prompts.TRIMMED.format(cut=len(text) - len(head) - len(tail), path=path) + tail
    return out


def old_reasoning(session: Session) -> list[int]:
    """Replies of earlier person turns that still carry reasoning_content (cache-forks.md, B1).
    DeepSeek bills old reasoning and keeps it cached (the 24 Nov probe), so it is dropped only
    inside a compaction, which rewrites the history anyway. The current turn's reasoning is never
    dropped: DeepSeek refuses a tool-calling turn without it."""
    events = session.events()
    turns = [e["seq"] for e in events if e["type"] == "user" and (e.get("turn") or e.get("follow_up"))]
    if len(turns) < 2:
        return []
    current = turns[-1]
    done = {int(s) for e in events if e["type"] == "compaction" for s in e.get("reasoning") or []}
    return [e["seq"] for e in events if e["type"] == "assistant" and e["seq"] < current and e["seq"] not in done
            and (e.get("message") or {}).get("reasoning_content")]


def drop(session: Session, seq: int) -> dict:
    """The person's "Drop from context" (conversation.md, section 2): tool result `seq` becomes
    its stub, as stage 1 would make it; the log keeps the full text. ValueError when `seq` is
    not a tool result the model still reads whole."""
    event = next((e for e in session.events() if e["seq"] == seq), None)
    if event is None or event["type"] != "tool":
        raise ValueError("That is not a tool result of this session.")
    current = dict(session.entries()).get(seq)
    if current is None or current.get("content") != event.get("content"):
        raise ValueError("That result is already out of the context.")
    text = event.get("content") or ""
    path = event.get("saved") or session.save_output(text)
    stub = prompts.STUB.format(name=event["name"], chars=len(text), path=path)
    if len(stub) >= len(text):
        raise ValueError("That result is shorter than the line that would replace it.")
    return session.append("compaction", stage="drop", stubs={str(seq): stub})


def _transcript(messages: list[dict]) -> str:
    lines = []
    message_chars = limits.get(None, "context.message_chars")
    for m in messages:
        text = (m.get("content") or "").strip()
        if len(text) > message_chars:
            text = text[:message_chars] + " ...(cut)"
        calls = "; ".join(f"{c['function']['name']}({c['function'].get('arguments', '')})"
                          for c in m.get("tool_calls") or [])
        lines.append(f"{m['role']}: {text}" + (f"\n  calls: {calls}" if calls else ""))
    return "\n".join(lines)


def compact(session: Session, *, limit: int, helper=None, tokens_now: int | None = None,
            count: Callable[[Usage], None] | None = None, keep: str = "",
            driver=None, schemas: list[dict] | None = None) -> dict | None:
    """Bring the history under `limit` tokens if it is over. Returns the last compaction
    event written, or None when nothing was needed or possible. `keep`, the person's words
    from /compact, is added to the summarising instruction. With `driver` (and its `schemas`),
    the summary is asked on the driver's own conversation with the instruction last, so the
    whole history is a cache hit (DSH's way, docs/compare-dsh.md); the helper is the fallback."""
    if (tokens_now if tokens_now is not None else estimate(session.messages())) <= limit:
        return None
    event = None
    found = stubs(session)
    old = old_reasoning(session)
    if found or old:
        event = session.append("compaction", stage=1, stubs={str(k): v for k, v in found.items()},
                               **({"reasoning": old} if old else {}))
        if estimate(session.messages()) <= limit:
            return event
    if helper is None and driver is None:
        return event

    # Stage 2: summarise everything between the goal message and the newest KEEP messages.
    entries = session.entries()
    first = next((i + 1 for i, (_, m) in enumerate(entries) if m["role"] == "user"), len(entries))
    cut = max(len(entries) - limits.get(None, "context.keep"), 0)  # a short history (a few huge messages) has nothing to fold
    while first < cut < len(entries) and entries[cut][1]["role"] == "tool":
        cut -= 1                        # keep a call and its results on the same side
    covered = entries[first:cut]
    if not covered:
        return event
    instruction = prompts.SUMMARY + (prompts.SUMMARY_KEEP.format(keep=keep.strip()) if keep.strip() else "")
    reply = None
    if driver is not None:
        try:
            ask = (f"[harness] {instruction}\n\nSummarise only the part of this conversation from after the "
                   f"goal up to the {len(covered)} messages before the newest {len(entries) - cut}. "
                   "Reply with the summary text only; call no tool.")
            reply = driver.chat([m for _, m in entries] + [{"role": "user", "content": ask}], schemas,
                                max_tokens=1500)
            if reply.tool_calls or not (reply.content or "").strip():
                reply = None            # it tried to act instead: the helper summarises
        except ProviderError:
            reply = None
    if reply is None:
        if helper is None:
            return event
        try:
            reply = helper.chat([{"role": "system", "content": instruction},
                                 {"role": "user", "content": _transcript([m for _, m in covered])}],
                                None, max_tokens=1500)
        except ProviderError:           # no helper reachable: stage 1 is all there is this time
            return event
    if count:
        count(reply.usage)
    lo, hi = covered[0][0], covered[-1][0]
    notes = [e["args"].get("text", "") for e in session.events()
             if e["type"] == "tool" and e.get("name") == "note" and e.get("ok") and lo <= e["seq"] <= hi]
    summary = prompts.SUMMARY_HEAD + reply.content.strip()
    if notes:
        summary += "\n\nNotes:\n" + "\n".join(f"- {n}" for n in notes)
    return session.append("compaction", stage=2, covers=[lo, hi], summary=summary,
                          **({"reasoning": old} if (old := old_reasoning(session)) else {}))
