"""Skills the agent proposes after a run (docs/designs/next-features.md, section 4).

After a verified run that took a wrong turn or many steps, one helper call reads the run's
record and may propose a skill. The record it reads is built from the log alone and holds only
what the harness and the model's own calls made: the goal, the plan, each call's name and
arguments and whether it worked, and the harness's own reminders. Never a tool's result, page
text, file contents, model prose or sub-agent output: nothing a page said can become a skill.
A proposal goes to skills/_proposed/ and waits for the person; nothing here changes a run.
"""
from __future__ import annotations

import datetime
import json
import re
from collections import Counter

from . import limits, prompts, skills

LONG_RUN = 15           # more steps than this is worth a look
FAILED_CALLS = 3        # failed calls of one tool
ARG_CHARS = 200
MASK = "•••"
# Reminder kinds whose text the harness wrote itself (advice is a model's, hook a program's,
# cut and resumed quote the run).
OWN_REMINDERS = {"stall", "budget", "plan", "finish", "plan_alone", "no_tool", "one_at_a_time",
                 "read_streak", "blocked"}
# Arguments that are model prose, not a step: left out.
PROSE_ARGS = {"finish": {"answer", "evidence"}, "note": {"text"}}


def _last_end(events: list[dict]) -> dict | None:
    ends = [e for e in events if e["type"] == "end"]
    return ends[-1] if ends else None


def worth_proposing(session) -> bool:
    """A depth-0 run that ended done and verified, and stalled, had a finish refused, failed one
    tool three times, or took more than LONG_RUN steps."""
    events = session.events()
    if "/sub/" in str(session.id).replace("\\", "/") or (events and events[0].get("parent")):
        return False
    end = _last_end(events)
    if not end or end.get("status") != "done" or end.get("verified") != "yes":
        return False
    stalled = any(e["type"] == "reminder" and "stall" in (e.get("kinds") or []) for e in events)
    refused = any(e["type"] == "verify" and not e.get("ok") for e in events)
    failed = Counter(e.get("name") for e in events if e["type"] == "tool" and not e.get("ok")
                     and e.get("name") != "finish")
    many_failed = any(n >= limits.get(None, "skills.failed_calls") for n in failed.values())
    return stalled or refused or many_failed or int(end.get("steps") or 0) > limits.get(None, "skills.long_run")


def _arg(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= ARG_CHARS else text[:ARG_CHARS] + "…"


def evidence(session) -> str:
    """The run's record for the proposal call. See the module doc for what it may hold."""
    events = session.events()
    lines = [f"Goal: {session.goal}"]
    plan = None
    for e in events:
        if e["type"] == "tool" and e.get("name") == "update_plan" and e.get("ok"):
            plan = (e.get("args") or {}).get("steps") or plan
    if plan:
        lines.append("Plan:")
        lines += [f"- [{s.get('status', '')}] {_arg(s.get('text', ''))}" for s in plan if isinstance(s, dict)]
    lines.append("Steps:")
    secret_tools: set[str] = set()      # the gate marked the next call of this tool goal_secret
    for e in events:
        kind = e["type"]
        if kind == "approval":
            if e.get("kind") == "goal_secret":
                secret_tools.add(e.get("tool"))
        elif kind == "tool":
            name = e.get("name", "")
            args = dict(e.get("args") or {})
            if name in secret_tools:
                secret_tools.discard(name)
                if args.get("text"):
                    args["text"] = MASK
            for key in PROSE_ARGS.get(name, ()):
                args.pop(key, None)
            shown = ", ".join(f"{k}={_arg(v)}" for k, v in args.items())
            lines.append(f"- {name}({shown}) -> {'ok' if e.get('ok') else 'failed'}")
        elif kind == "verify" and not e.get("ok"):
            lines.append("- [harness] the finish was refused by the checker")
        elif kind == "reminder":
            kinds = list(e.get("kinds") or [])
            if kinds and all(k in OWN_REMINDERS for k in kinds):
                lines.append(f"- [harness reminder: {', '.join(kinds)}] {e.get('content', '')}")
            elif kinds:
                lines.append(f"- [harness reminder: {', '.join(kinds)}]")
    end = _last_end(events)
    if end:
        lines.append(f"Ended: {end.get('status')}, {end.get('steps')} steps, verified {end.get('verified')}.")
    return "\n".join(lines)


def _parse(text: str) -> dict | None:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text).strip())
    start, stop = text.find("{"), text.rfind("}")
    if start < 0 or stop < start:
        return None
    try:
        data = json.loads(text[start:stop + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def propose(session, config, helper=None) -> dict | None:
    """One helper call; a valid skill is written to skills/_proposed/ and a `skill_proposed`
    event is logged. Returns {"name", "path"} or None. Never raises."""
    try:
        if helper is None:
            from . import llm
            helper = llm.provider("helper", config)
        reply = helper.chat([{"role": "system", "content": prompts.PROPOSE_SKILL},
                             {"role": "user", "content": evidence(session)}], None, max_tokens=1500)
    except Exception:
        return None
    try:
        u = getattr(reply, "usage", None)
        usage = {k: int(getattr(u, k, 0) or 0) for k in ("prompt", "cached", "completion", "reasoning")}
        model = str(getattr(reply, "model", "") or "")
        data = _parse(getattr(reply, "content", "") or "")
        if not data or not data.get("name"):
            session.append("skill_proposed", name=None, usage=usage, model=model,
                           note="none" if data is not None else "unreadable reply")
            return None
        ok, why = skills.propose(config.root, data.get("name", ""), data.get("description", ""),
                                 data.get("body", ""), session.id, datetime.date.today().isoformat())
        name = str(data.get("name", "")).strip()
        session.append("skill_proposed", name=name if ok else None, usage=usage, model=model,
                       **({"path": why} if ok else {"note": f"rejected: {why}"}))
        return {"name": name, "path": why} if ok else None
    except Exception:
        return None
