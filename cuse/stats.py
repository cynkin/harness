"""Where a session's time went (bridge.md section 3, "measure first").

Read from the log alone: an `assistant` event carries the model call's seconds; a `tool` event
(and a `substep`, one action run inside do_steps or replay) carries the tool's seconds, the
gate's seconds and the tool's split: waiting for the surface to settle and building the
observation. Whatever is in none of those (the verifier, writing the log) is "other".
"""
from __future__ import annotations

import statistics

ACTION_PREFIXES = ("browser_",)     # what counts as a browser action


def _calls(events: list[dict]) -> list[dict]:
    return [e for e in events if e.get("type") in ("tool", "substep")]


def summarize(events: list[dict]) -> dict:
    # Calls Jev made for the driver (speed-screen.md 13: model "jev") are not driver replies.
    replies = [float(e.get("seconds") or 0) for e in events if e.get("type") == "assistant" and not e.get("jev")
               and e.get("model") != "replay"]          # a replay's list is not a driver reply (part 7)
    jev_turns = sum(1 for e in events if e.get("type") == "assistant" and e.get("jev"))
    calls = _calls(events)
    # A do_steps or replay call's own seconds hold its substeps' seconds: count them once.
    outer = {e.get("within") for e in calls if e.get("type") == "substep"}
    leaves = [e for e in calls if not (e.get("type") == "tool" and e.get("call_id") in outer)]
    wait = sum(float((e.get("split") or {}).get("wait", 0)) for e in leaves)
    observe = sum(float((e.get("split") or {}).get("observe", 0)) for e in leaves)
    tool = sum(float(e.get("seconds") or 0) for e in leaves)
    gate = sum(float(e.get("gate") or 0) for e in calls)
    times = [float(e["t"]) for e in events if isinstance(e.get("t"), (int, float))]
    wall = (max(times) - min(times)) if len(times) > 1 else 0.0
    browser = [e for e in leaves if str(e.get("name", "")).startswith(ACTION_PREFIXES)]
    model = sum(replies)
    out = {
        "wall": round(wall, 2), "replies": len(replies), "jev_turns": jev_turns, "calls": len(leaves),
        "browser_actions": len(browser),
        "model": round(model, 2), "gate": round(gate, 2),
        "tool": round(max(tool - wait - observe, 0.0), 2), "wait": round(wait, 2), "observe": round(observe, 2),
        "other": round(max(wall - model - gate - tool, 0.0), 2),
        "median_reply": round(statistics.median(replies), 2) if replies else 0.0,
        "median_browser_call": round(statistics.median(float(e.get("seconds") or 0) for e in browser), 2)
        if browser else 0.0,
    }
    out["per_browser_action"] = round(wall / len(browser), 2) if browser else 0.0
    return out


def report(session_id: str, events: list[dict]) -> str:
    s = summarize(events)
    lines = [f"session {session_id}: {s['replies']} model replies, {s['calls']} tool calls "
             f"({s['browser_actions']} browser actions), {s['wall']:.1f}s from first event to last"]
    if s["browser_actions"]:
        lines.append(f"  per browser action: {s['per_browser_action']:.2f}s of the run "
                     f"(a browser call itself: median {s['median_browser_call']:.2f}s)")
    lines.append(f"  {'where the time went':<26} {'seconds':>8}")
    for key, label in (("model", f"model calls (median {s['median_reply']:.1f}s)"), ("gate", "the gate"),
                       ("tool", "the tools' own work"), ("wait", "waiting for the surface"),
                       ("observe", "building observations"), ("other", "everything else")):
        lines.append(f"  {label:<26} {s[key]:>8.1f}")
    return "\n".join(lines)
