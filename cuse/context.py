"""Keeping the history under the context limit: a token estimate and two-stage compaction.

Compaction never rewrites the log. It appends a `compaction` event, and Session.messages()
applies it. Stage 1 needs no model: old observations become one-line stubs, and old long
results are trimmed to a head and a tail, both naming the file holding the full text. Stage 2,
only if that was not enough, has the helper model summarise everything before the last few
messages. The cache is rebuilt once each time, which is why this runs only when the prompt is
actually too big (there is no earlier pass). See docs/designs/harness.md, "Context" and
docs/designs/looser-limits.md, section 2.

compaction-next.md: a chat compacts at `context.compact_at_pct` of its size (`threshold`); a side
chat fits a copy of the history under it (`fit`); the person's pins (`pin` events, chosen by
`choose_pins`) are never stubbed, trimmed or summarised.
"""
from __future__ import annotations

import json
import re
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


def window(config) -> int:
    """The context size for `config`: limits.context_tokens, or 0.8 of the smallest window of the
    driver's chain when one is set (as Run.context_limit does with the live model)."""
    limit = int(limits.value(config, "context_tokens"))
    providers = getattr(config, "providers", None) or {}
    try:
        chain = config.chain("driver") if config is not None and hasattr(config, "chain") else []
    except Exception:
        chain = []
    windows = [int((providers.get(s.partition(":")[0]) or {}).get("num_ctx")
                   or (providers.get(s.partition(":")[0]) or {}).get("window") or 0) for s in chain]
    if any(windows):
        limit = min(limit, int(0.8 * min(w for w in windows if w)))
    return limit


def threshold(config, size: int) -> int:
    """Where a chat compacts: `size` x context.compact_at_pct / 100."""
    return int(size * limits.get(config, "context.compact_at_pct") / 100)


def groups(session: Session, seqs) -> list[list[int]]:
    """`seqs` grown to whole groups: an assistant message with tool calls and every result of
    those calls stay together, so a pinned pair never splits the history."""
    events = session.events()
    by_seq = {e["seq"]: e for e in events}
    owner: dict[str, int] = {}
    results: dict[int, list[int]] = {}
    for e in events:
        if e["type"] == "assistant":
            for c in (e.get("message") or {}).get("tool_calls") or []:
                owner[c.get("id")] = e["seq"]
            results.setdefault(e["seq"], [])
        elif e["type"] == "tool" and e.get("call_id") in owner:
            results[owner[e["call_id"]]].append(e["seq"])
    out, seen = [], set()
    for seq in sorted({int(s) for s in seqs}):
        e = by_seq.get(seq)
        if e is None or e["type"] not in ("user", "assistant", "tool", "reminder") or seq in seen:
            continue
        head = owner.get(e.get("call_id")) if e["type"] == "tool" else seq
        if head is None:
            continue
        group = sorted({head, *results.get(head, [])})
        seen.update(group)
        out.append(group)
    return out


def pinned_tokens(session: Session) -> int:
    """What the pinned messages weigh in the history as it is now."""
    pinned = session.pinned()
    return estimate([m for seq, m, real in session.rows() if real and seq in pinned]) if pinned else 0


def preview(m: dict, n: int = 160) -> str:
    """One line of a message: the start of its text and the tools it calls."""
    text = " ".join(str(m.get("content") or "").split())
    calls = ", ".join(c["function"]["name"] for c in m.get("tool_calls") or [] if c.get("function"))
    if calls:
        text = (text + " " if text else "") + f"[calls {calls}]"
    return text[:n] + ("..." if len(text) > n else "")


PIN_ASK = ("The person asked to keep some messages of a conversation word for word: \"{ask}\". Below is "
           "the message list, one per line: index, role and the start of the text. Reply with only a "
           "JSON list of the indexes of the messages the person means, such as [3, 7], or [] if none.")


def choose_pins(session: Session, helper, ask: str, count: Callable | None = None) -> list[list[int]]:
    """The helper's choice of the messages `ask` names, as whole groups; [] when it names none or
    its answer is not a list. Its usage goes to `count(usage, model)`."""
    ask = " ".join(str(ask or "").split())
    if not ask or helper is None:
        return []
    rows = [(seq, m) for seq, m, real in session.rows() if real and m.get("role") != "system"]
    if not rows:
        return []
    listing = "\n".join(f"{i}. {m['role']}: {preview(m)}" for i, (_, m) in enumerate(rows))
    try:
        reply = helper.chat([{"role": "system", "content": PIN_ASK.format(ask=ask[:500])},
                             {"role": "user", "content": listing}], None, max_tokens=300)
    except ProviderError:
        return []
    if count and getattr(reply, "usage", None) is not None:
        count(reply.usage, getattr(reply, "model", "") or "")
    found = re.search(r"\[[\d,\s]*\]", reply.content or "")
    try:
        picks = json.loads(found.group(0)) if found else []
    except ValueError:
        picks = []
    seqs = [rows[i][0] for i in picks if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(rows)]
    return groups(session, seqs)


def cap_pins(session: Session, chosen: list[list[int]], budget: int) -> tuple[list[list[int]], int]:
    """The new groups of `chosen` that fit, with the pins already there, in `budget` tokens
    (half the threshold: compaction-next.md 3), in order; and how many were left out. A pick
    of everything (a helper misled by page text) cannot stop compaction from making room."""
    have = session.pinned()
    by = {s: m for s, m, real in session.rows() if real}
    used = pinned_tokens(session)
    out, left = [], 0
    for g in chosen:
        if set(g) <= have:
            continue
        n = estimate([by[s] for s in g if s in by])
        if used + n > budget:
            left += 1
            continue
        out.append(g)
        used += n
    return out, left


def pin(session: Session, chosen: list[list[int]], ask: str = "") -> dict | None:
    """A `pin` event for the groups not pinned yet; None when there is nothing new."""
    have = session.pinned()
    new = [g for g in chosen if not set(g) <= have]
    if not new:
        return None
    return session.append("pin", groups=new, ask=str(ask or "")[:500])


def unpin(session: Session, seq: int) -> dict:
    """Drop the pinned group holding `seq`; ValueError when none does."""
    if not any(seq in g for g in session.pins()):
        raise ValueError("That message is not pinned.")
    return session.append("unpin", seq=int(seq))


def fit(entries: list[tuple[int, dict]], limit: int, pinned: set[int] | None = None) -> list[dict]:
    """A copy of the history brought under `limit` tokens with no model and nothing written (a
    side chat's view): older long results are cut to a head and a tail, as stage 1 does, then the
    oldest messages after the goal go, a call and its results together, never a pin."""
    pinned = pinned or set()
    msgs = [(seq, dict(m)) for seq, m in entries]
    if not limit or estimate([m for _, m in msgs]) <= limit:
        return [m for _, m in msgs]
    keep_n = limits.get(None, "context.keep")
    trim_over = limits.get(None, "context.trim_over") or TRIM_OVER
    head_n, tail_n = limits.get(None, "context.trim_head"), limits.get(None, "context.trim_tail")
    for seq, m in (msgs[:-keep_n] if keep_n else msgs):
        text = m.get("content") or ""
        if m.get("role") == "tool" and seq not in pinned and isinstance(text, str) and len(text) > trim_over:
            m["content"] = (text[:head_n] + f"\n[... {len(text) - head_n - tail_n} characters left out of this "
                            "side question ...]\n" + text[-tail_n:])
    first = next((i + 1 for i, (_, m) in enumerate(msgs) if m["role"] == "user"), len(msgs))
    head, body = msgs[:first], msgs[first:]
    blocks: list[list[tuple[int, dict]]] = []      # a call and its results are one block
    for item in body:
        if item[1].get("role") == "tool" and blocks:
            blocks[-1].append(item)
        else:
            blocks.append([item])
    dropped = 0
    fixed = estimate([m for _, m in head]) + 30         # and the line saying what was left out
    while blocks and fixed + sum(estimate([m for _, m in b]) for b in blocks) > limit:
        i = next((j for j, b in enumerate(blocks[:-1]) if not any(s in pinned for s, _ in b)), None)
        if i is None:
            break
        dropped += len(blocks.pop(i))
    out = [m for _, m in head]
    if dropped:
        out.append({"role": "user", "content": f"[harness] {dropped} earlier messages are left out of this side "
                                               "question to fit the context."})
    return out + [m for b in blocks for _, m in b]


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
    tools = [(seq, m) for seq, m, real in session.rows()
             if real and m["role"] == "tool" and events.get(seq, {}).get("type") == "tool"]
    done = set(session.stubbed())                       # an unpinned result may be stubbed again
    done |= session.pinned()                            # a pin is never stubbed nor trimmed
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
    done |= session.pinned()
    return [e["seq"] for e in events if e["type"] == "assistant" and e["seq"] < current and e["seq"] not in done
            and (e.get("message") or {}).get("reasoning_content")]


def drop(session: Session, seq: int) -> dict:
    """The person's "Drop from context" (conversation.md, section 2): tool result `seq` becomes
    its stub, as stage 1 would make it; the log keeps the full text. ValueError when `seq` is
    not a tool result the model still reads whole."""
    event = next((e for e in session.events() if e["seq"] == seq), None)
    if event is None or event["type"] != "tool":
        raise ValueError("That is not a tool result of this session.")
    if seq in session.pinned():
        raise ValueError("That result is pinned; unpin it first.")
    current = next((m for s, m, real in session.rows() if real and s == seq), None)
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
    whole history is a cache hit (DSH's way, internal notes); the helper is the fallback."""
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
    rows = session.rows()
    span = entries[first:cut]
    pinned = session.pinned()
    # Pins stay word for word. An earlier summary shares its seq with a pin on the first event it
    # covered: it is a made-up row, so it is always folded into the new summary.
    covered = [(s, m) for s, m, real in rows[first:cut] if not (real and s in pinned)]
    kept = sorted({s for s, _, real in rows[first:cut] if real and s in pinned})
    if not covered:
        return event
    instruction = prompts.SUMMARY + (prompts.SUMMARY_KEEP.format(keep=keep.strip()) if keep.strip() else "")
    reply = None
    if driver is not None:
        try:
            ask = (f"[harness] {instruction}\n\nSummarise only the part of this conversation from after the "
                   f"goal up to the {len(covered)} messages before the newest {len(entries) - cut}. "
                   "Reply with the summary text only; call no tool.")
            if kept:
                by = {s: m for s, m, real in rows if real}
                ask += (" Leave out these messages the person pinned; they stay word for word: "
                        + "; ".join(preview(by[s], 80) for s in kept[:20]))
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
        count(reply.usage, getattr(reply, "model", "") or "")
    lo, hi = span[0][0], span[-1][0]
    notes = [e["args"].get("text", "") for e in session.events()
             if e["type"] == "tool" and e.get("name") == "note" and e.get("ok") and lo <= e["seq"] <= hi]
    summary = prompts.SUMMARY_HEAD + reply.content.strip()
    if notes:
        summary += "\n\nNotes:\n" + "\n".join(f"- {n}" for n in notes)
    return session.append("compaction", stage=2, covers=[lo, hi], summary=summary,
                          **({"kept": kept} if kept else {}),
                          **({"reasoning": old} if (old := old_reasoning(session)) else {}))
