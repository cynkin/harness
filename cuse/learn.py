"""The learning pass after a run (internal notes, section 1).

When a run ends `done`, one more model call is made on the driver's own conversation (the same
messages and the same tool list, so the provider's cache covers the whole run) asking whether a
memory or a skill is worth keeping. The answer is JSON: up to `learn.max_writes` items
`{kind: memory|skill, name, text, why}`. Each one is written through the same tools and the same
gate as the model's own `remember` and `skill_save`, after the secret scan and the skill guard.

Nothing here asks the person anything: a write the gate would ask about is dropped. The call is
one step with no tool results; if the model answers with a tool call instead, nothing is learned.
What a pass writes is for later runs; the prefix of this run is never touched.

Not learned from: a run that did not end `done`, a sub-agent, a scheduled run, a plan run, a run
under --yes (an approver that says yes to everything), a run without the `remember` / `skill_save`
tools (--no-memory, a small toolset), and `[limits] learn.on = 0`.
"""
from __future__ import annotations

import json
import re

from . import limits, skills
from .llm import ProviderError

BRIEF = """\
[harness] The run is over and its result was accepted. Before you stop: is there something worth \
keeping for later runs? Two kinds only.
- memory: one short fact that will hold in future runs (where something is, a preference, a route \
that works). Not this run's values, not what the page said.
- skill: how to do a kind of task that took a wrong turn or a non-obvious route, as markdown with the \
headings "When to use", "Procedure", "Pitfalls" and "Verification". An existing skill may be \
changed only if your text is a strict improvement: then set "improves" to one sentence saying what \
is better. Never put keys, passwords or codes in either.
Most runs have nothing worth keeping: say so with an empty list. At most {max_writes} items.
Reply with JSON only, no tools: {{"items": [{{"kind": "memory", "text": "...", "why": "..."}}, \
{{"kind": "skill", "name": "lowercase-with-hyphens", "description": "when it helps, one line", \
"text": "## When to use ...", "why": "...", "improves": "only when the skill exists"}}]}}"""


def skip_reason(run, status: str) -> str:
    """Why this run is not learned from; "" when it is."""
    ctx = run.ctx
    if status != "done":
        return f"the run ended {status}"
    if getattr(ctx.config, "adaptive", {}).get("procedures"):
        # The deterministic learner has already considered the trace. Do not
        # also turn its observed values into free-form persistent instructions.
        return "verified procedures only"
    if getattr(ctx.config, "adaptive", {}).get("verification") and run.verified != "yes":
        return "no verified goal"
    if not limits.get(ctx.config, "learn.on"):
        return "learn.on is off"
    if ctx.depth:
        return "a sub-agent"
    if ctx.state.get("scheduled") or ctx.state.get("schedule_root"):
        return "a scheduled run"
    if ctx.state.get("plan_mode") or getattr(run, "plan", False):
        return "a plan run"
    approver = ctx.approver
    while approver is not None and hasattr(approver, "_inner"):     # the hooked approver wraps the real one
        approver = approver._inner
    from .approve import AutoApprover
    if isinstance(approver, AutoApprover) and getattr(approver, "answers", None) not in (None, "no"):
        return "run under --yes"
    if "remember" not in run.tools and "skill_save" not in run.tools:
        return "the run had no memory tools"
    return ""


def parse(text) -> list[dict]:
    """The items of the model's JSON answer ({"items": [...]} or a bare list); [] when unreadable."""
    text = str(text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    for opener in ("{", "["):
        i = text.find(opener)
        if i < 0:
            continue
        try:
            data, _ = json.JSONDecoder().raw_decode(text[i:])
        except ValueError:
            continue
        if isinstance(data, dict):
            data = data.get("items")
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    return []


def after_run(run, status: str, answer: str = "") -> str:
    """The learning pass for a run that is ending. Returns the one-line summary ("Learned: 1 memory,
    1 skill") or "" when nothing was learned. Never raises, never ends or changes the run."""
    try:
        reason = skip_reason(run, status)
        if reason:
            return ""
        if run.ctx.cancel.is_set():
            return ""
        return _learn(run)
    except Exception as e:  # noqa: BLE001  (a pass that breaks is logged, the run's result stands)
        try:
            run.session.append("learn", error=f"{type(e).__name__}: {e}"[:300])
        except Exception:  # noqa: BLE001
            pass
        return ""


def _learn(run) -> str:
    cap = limits.get(run.ctx.config, "learn.max_writes")
    history = run.session.messages()
    if not history:
        return ""
    messages = [dict(m) for m in history] + [{"role": "user", "content": BRIEF.format(max_writes=cap)}]
    try:
        reply = run.driver.chat(messages, run.schemas, max_tokens=2000)     # the run's own prefix: a cache hit
    except ProviderError as e:
        run.session.append("learn", error=str(e)[:300])
        return ""
    run.count(reply.usage, reply.model)
    items = parse(getattr(reply, "content", None) or (reply.message or {}).get("content"))[:cap]
    done, notes = {"memory": 0, "skill": 0, "proposed": 0}, []
    for item in items:
        kind, ok, note = write(run, item)
        notes.append({"kind": kind, "name": str(item.get("name", ""))[:60], "written": ok, "note": note[:200],
                      "why": str(item.get("why", ""))[:300]})
        if ok:
            done[kind] += 1
    words = {"memory": "memory", "skill": "skill", "proposed": "skill proposed"}
    parts = [f"{n} {words[k]}" for k, n in done.items() if n]
    line = "Learned: " + ", ".join(parts) if parts else ""
    run.session.append("learn", items=notes, line=line, model=getattr(reply, "model", ""))
    return line


def _gate_allows(run, tool, args: dict) -> tuple[str, str]:
    """(verdict, why): ("allow", "") when the run's gate lets this write happen without asking
    anyone; ("ask", why) when it would ask the person; ("deny", why) otherwise."""
    gate = run.ctx.gate
    if gate is None:
        return "allow", ""
    try:
        d = gate.check(tool, args, run.ctx)
    except Exception as e:  # noqa: BLE001
        return "deny", f"the permission check failed ({type(e).__name__})"
    if d.verdict == "allow":
        return "allow", ""
    return ("ask" if d.verdict == "ask" else "deny"), (d.reason or d.kind or d.verdict or "not allowed")


def write(run, item: dict) -> tuple[str, bool, str]:
    """One proposed item through the gate and the secret scan and the same tools the model has.
    (kind, written, note)."""
    kind = str(item.get("kind", "")).strip().lower()
    text = str(item.get("text", "")).strip()
    root = run.ctx.config.root
    if kind not in ("memory", "skill") or not text:
        return kind or "?", False, "not a memory or skill with text"
    if leak := skills.secret_in(text + " " + str(item.get("name", "")) + " " + str(item.get("description", ""))):
        return kind, False, f"refused: it holds {leak}"
    # What a page said must not outlive the run (memory poisoning): an item carrying a distinctive
    # piece (an address, a number, a host) first seen in outside content is refused, and every item,
    # memory too, passes the guard's injection and danger scan.
    store = (run.ctx.state or {}).get("provenance")
    if store is not None:
        outside = [f for f in store.trace(f"{text} {item.get('description', '')}") if f["source"] == "outside"]
        if outside:
            return kind, False, f"refused: it carries {outside[0]['piece'][:60]!r} from {outside[0]['where'] or 'a page'}"
    if found := skills.scan(text):
        return kind, False, "held by the skill guard: " + ", ".join(found)
    if kind == "memory":
        tool = run.tools.get("remember")
        if tool is None:
            return kind, False, "the run had no remember tool"
        line = " ".join(text.split())
        if line.lower() in " ".join(skills.read_memory(root, run.ctx.state.get("memory_agent", "")).lower().split()):
            return kind, False, "already in memory"
        args = {"text": line}
    else:
        tool = run.tools.get("skill_save")
        if tool is None:
            return kind, False, "the run had no skill_save tool"
        name = str(item.get("name", "")).strip()
        if not skills.NAME.match(name):
            return kind, False, "bad skill name"
        if found := skills.scan(text):
            return kind, False, "held by the skill guard: " + ", ".join(found)
        if any(n == name for n, _ in skills.skills(root)):
            if not skills.skill_path(root, name).is_file():
                return kind, False, "a skill of that name comes from a plugin"
            if not str(item.get("improves", "")).strip():
                return kind, False, "a skill of that name exists and no improvement was stated"
        description = " ".join(str(item.get("description") or item.get("why") or "").split())
        args = {"name": name, "description": description[:limits.get(None, "skills.description_chars")], "body": text}
    verdict, why = _gate_allows(run, tool, args)
    if verdict == "ask" and kind == "skill":
        # Nobody is asked after a run: a skill the gate would ask about waits in skills/_proposed/
        # for the person to keep or drop (Settings > Skills), like the helper's own proposals.
        try:
            import datetime
            got = skills.propose(root, args["name"], args["description"], args["body"],
                                 str(getattr(run.session, "id", "")), datetime.date.today().isoformat())
        except Exception as e:  # noqa: BLE001
            return kind, False, f"could not be proposed: {type(e).__name__}: {e}"
        ok = got[0] if isinstance(got, tuple) else bool(got)
        return "proposed", bool(ok), "proposed for the person to keep or drop" if ok else f"not proposed: {got}"
    if verdict != "allow":
        return kind, False, f"the gate did not allow it: {why}"
    try:
        result = tool.run(args, run.ctx)
    except Exception as e:  # noqa: BLE001
        return kind, False, f"{type(e).__name__}: {e}"
    return kind, bool(result.ok), str(result.text)
