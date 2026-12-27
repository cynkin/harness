"""Jev as part of the driver (docs/designs/speed-screen.md, section 13: two experiments).

The shared piece, `ground`, turns one step written in words ("type \"eggs\" into the search
box") into one action on the window worked in, with one Jev choice question over the window's
controls. Jev never writes text: every value it acts with is a double-quoted string of the
driver's own step. Every action goes through the Run's own path (Run.prepare: the arguments, the
gate, the person, the before_tool hooks; Run.call_tool), exactly like a call the driver sent.

- "exec" (A): the core tool `plan_words(steps, finish_answer)`. The driver writes the whole task
  once as steps in words; the harness grounds and runs them one by one, asks Jev after each
  whether it took effect, and stops at the first unsure pick or failed check. With a finish
  answer and every step done, Jev is asked whether the goal is met; a sure yes sends a finish
  through Run.finish (checked as any finish) at the top of the next turn, before the driver.
- "co" (B): `before_driver(run)`, called at the top of every driver turn. When the plan's step in
  progress is an action on the window worked in, Jev tries it as a recorded call (an assistant
  message with the tool call, then its result, so the history stays valid for the provider);
  a sure "it took effect and the step is done" marks the step done with a recorded update_plan
  and loops without calling the driver. Anything else calls the driver as now.

`[driver] jev = "off"` (the default) changes nothing.
"""
from __future__ import annotations

import json
import re

from . import limits, prompts, typed
from .types import ToolCall, ToolResult

MODES = ("off", "exec", "co")
APP_ACTS = ("app_click", "app_fill", "app_select", "app_key")
NONE = "none"
QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”')
WORD = re.compile(r"[a-z0-9]+")
# Words of a step that say nothing about which control it means.
STOP = {"the", "a", "an", "and", "to", "of", "in", "into", "on", "at", "for", "with", "then", "it", "its",
        "this", "that", "field", "box", "button", "click", "press", "type", "enter", "choose", "select", "pick",
        "fill", "set", "write", "put", "tap", "hit", "key", "keys", "window", "from", "as", "is", "be", "by"}
MAX_STEPS = 25
LINE = 160


def mode(config) -> str:
    """[driver] jev: "off" (default), "exec" or "co"."""
    value = str(((getattr(config, "driver", None) or {}).get("jev")) or "off").strip().lower()
    return value if value in MODES else "off"


def _sure(config) -> float:
    return float(limits.get(config, "jev.exec_sure"))


def quoted(step: str) -> list[str]:
    """The double-quoted strings of a step, in order, each once."""
    out = []
    for m in QUOTED.finditer(str(step or "")):
        s = m.group(1) if m.group(1) is not None else m.group(2)
        if s and s.strip() and s not in out:
            out.append(s)
    return out


def _norm(text) -> str:
    return " ".join(str(text or "").lower().split()).strip(" .:…")


def _is_keys(text: str) -> bool:
    """Would app_key take this as keys? (Plain words like "eggs" are not keys.)"""
    try:
        from .tools.app import _keys
    except Exception:                       # off Windows: names of the common keys and combos
        return bool(re.fullmatch(r"(?i)([a-z0-9]|enter|escape|esc|tab|space|backspace|delete|up|down|left|right|"
                                 r"home|end|pageup|pagedown|f\d{1,2}|(ctrl|alt|shift)\+\S+)"
                                 r"(\s+([a-z0-9]|enter|escape|esc|tab|space|backspace|delete|up|down|left|right|"
                                 r"home|end|pageup|pagedown|f\d{1,2}|(ctrl|alt|shift)\+\S+))*", text.strip()))
    try:
        return bool(_keys(text))
    except ValueError:
        return False


def _words(text) -> set[str]:
    return {w for w in WORD.findall(str(text or "").lower()) if len(w) > 1 and w not in STOP}


# ------------------------------------------------------------------ the shared piece

def _checker(run_or_ctx):
    checker = getattr(run_or_ctx, "checker", None)
    if checker is None:
        ctx = getattr(run_or_ctx, "ctx", run_or_ctx)
        checker = ((getattr(ctx, "state", None) or {}).get("family") or {}).get("checker")
    return checker


def _ctx(run_or_ctx):
    return getattr(run_or_ctx, "ctx", run_or_ctx)


def _goal(ctx) -> str:
    state = getattr(ctx, "state", None) or {}
    return str(state.get("request") or getattr(ctx, "goal", "") or "")


def candidates(step: str, controls: dict, most: int) -> dict[str, tuple[str, dict, str]]:
    """{key: (tool, args, description)} for the step on these controls, "none" last; at most
    `most` in all. When there are more, the controls whose words share most with the step's
    words come first (their order in the window breaks ties)."""
    values = quoted(step)
    want = _words(re.sub(QUOTED, " ", str(step or ""))) | {w for v in values for w in _words(v)}
    labels = [_norm(c.get("label")) for c in controls.values()]

    def score(c) -> int:
        return len(want & _words(f'{c.get("label") or ""} {c.get("role") or ""}'))

    order = sorted(controls.values(), key=lambda c: -score(c))     # stable: window order breaks ties
    keys = [v for v in values if _is_keys(v)]
    room = max(1, most - 1 - len(keys))
    out: dict[str, tuple[str, dict, str]] = {}
    for c in order:
        label = str(c.get("label") or "").strip()
        unique = bool(label) and labels.count(_norm(label)) == 1
        target = {"label": label} if unique else {"id": c.get("sid")}
        if target.get("id") is None and not unique:
            continue
        name = f'{c.get("role") or "control"} "{label[:60]}"'
        kind = c.get("kind")
        made: list[tuple[str, dict, str]] = []
        if kind == "click":
            made.append(("app_click", dict(target), f"click the {name}"))
        elif kind == "fill":
            made += [("app_fill", dict(target, text=v), f'type "{v[:80]}" into the {name}') for v in values]
        elif kind == "select":
            options = [str(o.get("label") or "") for o in c.get("options") or () if isinstance(o, dict)]
            for v in values:
                if not options or any(v.casefold() in o.casefold() for o in options):
                    made.append(("app_select", dict(target, option=v), f'choose "{v[:80]}" in the {name}'))
        for m in made:
            if len(out) >= room:
                break
            out[f"a{len(out) + 1}"] = m
        if len(out) >= room:
            break
    for v in keys:
        out[f"a{len(out) + 1}"] = ("app_key", {"keys": v}, f'press the keys "{v[:60]}"')
    out[NONE] = ("", {}, "none of these: the step asks for something else")
    return out


def _listing(controls: dict, cap: int = 120) -> str:
    lines = []
    for c in list(controls.values())[:cap]:
        line = f'- {c.get("role") or "control"} "{str(c.get("label") or "")[:60]}"'
        value = str(c.get("value") or "").strip()
        if value:
            line += f" holding {json.dumps(value[:60], ensure_ascii=False)}"
        lines.append(line)
    if len(controls) > cap:
        lines.append(f"... and {len(controls) - cap} more")
    return "\n".join(lines)


def ground(run_or_ctx, step_words: str, controls: dict, title: str = "") -> tuple[str, dict, float] | None:
    """One step in words to one action on the window worked in: (tool name, args, Jev's
    probability), or None when Jev picks "none", is not sure (under jev.exec_sure), or cannot be
    asked. `controls` is {sid: control} of the window's last read."""
    ctx = _ctx(run_or_ctx)
    checker = _checker(run_or_ctx)
    if checker is None or not hasattr(checker, "pick") or not controls or not str(step_words or "").strip():
        return None
    config = getattr(ctx, "config", None)
    options = candidates(step_words, controls, int(limits.get(config, "jev.exec_options")))
    if len(options) < 2:
        return None
    facts = (f"Goal: {_goal(ctx)[:600]}\nStep: {step_words}\n"
             + (f'Window "{title[:80]}". ' if title else "") + "Its controls:\n" + _listing(controls))
    try:
        got = checker.pick("Which action on this window is exactly what the step says to do?", facts,
                           {k: d for k, (_, _, d) in options.items()})
    except Exception:
        return None
    if not got or got[0] == NONE or got[0] not in options or got[1] < _sure(config):
        return None
    tool, args, _ = options[got[0]]
    return tool, dict(args), float(got[1])


def took_effect(run_or_ctx, step: str, result_text: str, question: str = "") -> float:
    """Jev's probability that `step` took effect, judged from the action's result (0.0 when Jev
    cannot be asked)."""
    checker = _checker(run_or_ctx)
    jev_p = getattr(checker, "jev_p", None)
    if jev_p is None:
        return 0.0
    try:
        p = jev_p(question or f"Did this step take effect, as the result shows: {step}?",
                  f"Step: {step}\n\nThe result and the window after it:\n{str(result_text)[:6000]}")
    except Exception:
        return 0.0
    return float(p) if isinstance(p, (int, float)) else 0.0


# ------------------------------------------------------------------ the window worked in

def _seen(ctx) -> dict | None:
    """The last read of the window worked in ({"hwnd", "state", "controls"}), or None when the
    window worked in changed since (a dialog came up) or was never read."""
    st = getattr(ctx, "state", None) or {}
    seen = st.get("app_seen")
    if not seen or not seen.get("controls"):
        return None
    if st.get("app_current") and seen.get("hwnd") != st.get("app_current"):
        return None
    return seen


def _title(seen: dict) -> str:
    return str(((seen or {}).get("state") or {}).get("title") or "")


# ------------------------------------------------------------------ A: plan_words

def plan_words(args: dict, ctx) -> ToolResult:
    steps_obj = ctx.state.get("steps")
    run = getattr(steps_obj, "run", None)
    if run is None or mode(ctx.config) != "exec":
        return ToolResult("plan_words is not available in this run: send the calls themselves.", ok=False)
    words = args.get("steps")
    if not isinstance(words, list) or not words or not all(isinstance(w, str) and w.strip() for w in words):
        return ToolResult("steps must be a list of at least one step in words.", ok=False)
    if len(words) > MAX_STEPS:
        return ToolResult(f"At most {MAX_STEPS} steps in one plan_words.", ok=False)
    finish_answer = str(args.get("finish_answer") or "").strip()
    outer = str(ctx.state.get("outer_call") or "plan_words")
    steps_obj.outer_args = {}           # its steps are words, not calls (Steps._masked_outer)
    sure = _sure(ctx.config)
    lines, stop, done, changed, n = [], "", 0, False, 0
    ctx.state["fast_steps"] = True
    try:
        for n, step in enumerate(words, 1):
            if why := steps_obj.cut():
                stop = f"step {n} was not run: {why}"
                break
            seen = _seen(ctx)
            if seen is None and "app_read" in run.tools:
                steps_obj.inner(outer, f"{outer}.read{n}", "app_read", {"window": 0, "mode": "controls"})
                seen = _seen(ctx)
            if seen is None:
                stop = f"step {n} was not run: no window has been read (open or read one first)"
                break
            picked = ground(run, step, seen["controls"], _title(seen))
            if picked is None:
                stop = f"step {n} was not run: no action on the window is surely what it says"
                break
            tool, a, p = picked
            result, _ = steps_obj.inner(outer, f"{outer}.{n}", tool, a)
            _mask_log(run, outer, f"{outer}.{n}", a, args, tool)
            changed = changed or bool(result.changed)
            first = " ".join(result.text.split())[:LINE]
            said = step.replace(a["text"], "•••") if f"{outer}.{n}" in run.masked and a.get("text") else step
            lines.append(f"{n}. {said} -> {tool} {json.dumps(_shown(run, f'{outer}.{n}', a), ensure_ascii=False)}"
                         f" ({p:.2f}): {'ok' if result.ok else 'failed'}: {first}")
            if not result.ok:
                stop = f"step {n} ({tool}) " + ("was refused" if (result.data or {}).get("refused") else "failed")
                break
            if result.changed is False:
                stop = f"step {n} ({tool}) changed nothing"
                break
            if took_effect(run, step, result.text) < sure:
                stop = f"step {n} ({tool}) ran, but it is not sure it did what the step says"
                break
            done += 1
    finally:
        ctx.state.pop("fast_steps", None)
    total = len(words)
    if not stop:
        head = f"All {total} steps ran."
    else:
        head = f"Stopped: {stop}. {done} of {total} steps ran as planned"
        head += f"; steps {n + 1}-{total} were not run." if n < total else "."
    body = [head, *lines]
    now = ""
    if "app_read" in run.tools and not steps_obj.cut():
        read, _ = steps_obj.inner(outer, f"{outer}.read", "app_read", {"window": 0, "mode": "both"})
        now = read.text
        body += ["", "The window now:", prompts.wrap(read.text)]
    finishing = False
    if not stop and finish_answer and not steps_obj.cut():
        p = took_effect(run, "", "\n".join(lines) + "\n\nThe window now:\n" + now,
                        question=f"Is this goal met now, as the window shows? Goal: {_goal(ctx)[:600]}")
        if p >= sure:
            evidence = ("Every step ran and took effect:\n" + "\n".join(lines))[:1500] + \
                       ("\nThe window now: " + " ".join(now.split())[:500] if now else "")
            ctx.state["jev_finish"] = {"answer": finish_answer, "evidence": evidence}
            finishing = True
            body.insert(1, "The goal looks met: your finish_answer goes to the finish check now.")
        else:
            body.insert(1, "Not sure the goal is met: check the window and finish yourself.")
    elif stop:
        body.insert(1, "Carry on from the step that stopped, yourself.")
    return ToolResult("\n".join(body), ok=not stop, changed=changed,
                      data={"ran": done, "of": total, "stopped": stop, "finishing": finishing})


def _shown(run, call_id: str, a: dict) -> dict:
    return {k: ("•••" if k == "text" and v else v) for k, v in a.items()} if call_id in run.masked else a


def _mask_log(run, outer: str, call_id: str, a: dict, args: dict, tool: str = "") -> None:
    """A goal secret typed by a step: the plan_words call's own words keep it as ••• in the log.
    Any other text a typing step typed is hidden there too (internal notes, FF-078)."""
    if not isinstance(a.get("text"), str) or not a["text"]:
        return
    if call_id in run.masked:
        stand_in = "•••"
    elif typed.scrub(tool, a) is not a:
        stand_in = typed.hidden(a["text"])
    else:
        return
    base = run.log_args.get(outer) or json.loads(json.dumps(args, ensure_ascii=False))
    base["steps"] = [str(s).replace(a["text"], stand_in) for s in base.get("steps") or []]
    if isinstance(base.get("finish_answer"), str):
        base["finish_answer"] = base["finish_answer"].replace(a["text"], stand_in)
    run.log_args[outer] = base


# ------------------------------------------------------------------ the hook at the top of a turn

def _call_id(run, kind: str) -> str:
    n = int(run.ctx.state.get("jev_calls", 0)) + 1
    run.ctx.state["jev_calls"] = n
    return f"jev_{kind}_{n}"


def recorded(run, name: str, args: dict, kind: str = "co"):
    """One call made by Jev, as the driver will read it: an assistant message holding the call,
    then Run.act (prepare, the gate, call_tool, record) as for any call of a reply. Returns
    (Outcome or None, the call, its logged result event or {})."""
    call = ToolCall(_call_id(run, kind), name, args)
    message = {"role": "assistant", "content": "",
               "tool_calls": [{"id": call.id, "type": "function",
                               "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}
    run.session.append("assistant", message=message, model="jev", seconds=0.0, jev=kind)
    ended = run.act([call])
    event = next((e for e in reversed(run.session.events())
                  if e.get("type") == "tool" and e.get("call_id") == call.id), {})
    return ended, call, event


def before_driver(run):
    """At the top of a driver turn (speed-screen.md 13). Returns an Outcome when the run ended
    here, True when Jev took this turn (loop again without the driver), None to call the driver."""
    ctx = run.ctx
    m = mode(ctx.config)
    if m == "off":
        return None
    pending = ctx.state.pop("jev_finish", None)
    if pending and "finish" in run.tools:
        ended, _, _ = recorded(run, "finish", {"status": "done", "answer": pending["answer"],
                                               "evidence": pending["evidence"]}, kind="finish")
        return ended if ended is not None else None     # refused: the driver reads why
    if m != "co" or ctx.depth:
        return None
    taken = _co_turn(run)
    if taken:
        ctx.state["jev_co_run"] = int(ctx.state.get("jev_co_run", 0)) + 1
        return taken
    ctx.state["jev_co_run"] = 0
    return None


def _in_progress(plan: list[dict]) -> int:
    return next((i for i, s in enumerate(plan) if s.get("status") == "in_progress"), -1)


def _acted_since_plan(run) -> tuple[int, dict | None]:
    """(seq of the reply that last set the plan, the last action result since that reply began,
    or None). An action in the same reply as the update_plan counts, whichever came first."""
    events = run.session.events()
    reply_seq, plan_seq = -1, -1
    for e in events:
        if e.get("type") == "assistant":
            reply_seq = e.get("seq", -1)
        elif e.get("type") == "tool" and e.get("name") == "update_plan" and e.get("ok"):
            plan_seq = reply_seq
    last = None
    for e in events:
        if e.get("type") == "tool" and e.get("seq", -1) > plan_seq:
            tool = run.tools.get(e.get("name") or "")
            if tool is not None and tool.toolset != "core" and tool.effect != "read":
                last = e
    return plan_seq, last


def _advance(run, plan: list[dict], i: int):
    """Mark step i done and the next pending one in progress, with a recorded update_plan."""
    steps = [{k: v for k, v in s.items() if k in ("text", "status", "done_when")} for s in plan]
    steps[i]["status"] = "done"
    nxt = next((j for j in range(i + 1, len(steps)) if steps[j]["status"] == "pending"), None)
    if nxt is not None:
        steps[nxt]["status"] = "in_progress"
    ended, _, event = recorded(run, "update_plan", {"steps": steps})
    return ended if ended is not None else (True if event.get("ok") else None)


def _co_turn(run):
    ctx = run.ctx
    if int(ctx.state.get("jev_co_run", 0)) >= int(limits.get(ctx.config, "jev.co_max")):
        return None
    plan = ctx.state.get("plan") or []
    i = _in_progress(plan)
    if i < 0:
        return None
    step = str(plan[i].get("text") or "")
    sure = _sure(ctx.config)
    tried = ctx.state.setdefault("jev_co_tried", [])
    plan_seq, acted = _acted_since_plan(run)
    if acted is not None:
        # The driver already acted on this step: is it done? A sure yes moves the plan on, so
        # the next step is Jev's to try; one question per new result.
        key = ("done?", i, step, acted.get("seq"))
        if key in tried or not acted.get("ok"):
            return None
        tried.append(key)
        if took_effect(run, step, str(acted.get("content") or ""),
                       question=f"Is this step of the plan now done, as the last result shows: {step}?") < sure:
            return None
        return _advance(run, plan, i)
    key = ("act", i, step, plan_seq)
    if key in tried:
        return None                     # Jev tried this step once already: it is the driver's
    seen = _seen(ctx)
    if seen is None:
        return None
    tried.append(key)
    picked = ground(run, step, seen["controls"], _title(seen))
    if picked is None:
        return None
    tool, args, _ = picked
    if tool not in run.offered or tool not in run.tools:
        return None
    ended, _, event = recorded(run, tool, args)
    if ended is not None:
        return ended
    if not event.get("ok") or event.get("changed") is False:
        return None
    if took_effect(run, step, str(event.get("content") or ""),
                   question=f"Did this action take effect, and is this step of the plan now done: {step}?") < sure:
        return None
    return _advance(run, plan, i)
