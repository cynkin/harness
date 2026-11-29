"""workflow: several sub-agents in a fixed pattern (docs/designs/claude-code-adoption.md, section 6).

A workflow is data, not a program: stages run one after another; the tasks of one stage run
together. A stage is either a list of tasks or `for_each` (a list of items) with one task
template holding {item}. A later task may name an earlier stage's answers: {stage} (all of them,
joined) or {stage[2]} (one, from 1).

Every task is an ordinary delegate call, so it takes its share of the run's budget, waits for a
slot (agents.at_once), and every one of its own tool calls goes through the gate. A program
(run_code) still cannot start agents; this is the only way to fan sub-agents out by pattern.
"""
from __future__ import annotations

import re
import threading

from .. import limits as catalogue
from ..types import Context, Tool, ToolResult
from .agents import TOOLSETS, TYPES, delegate
from .registry import params, register

NAME = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
REF = re.compile(r"\{([a-z][a-z0-9_]{0,30})(?:\[(\d{1,3})\])?\}")
TASK_KEYS = ("task", "type", "model", "toolsets", "agent", "isolate")


def _check(args: dict, ctx: Context):
    """The stages as [(name, [task dict, ...], stop)], or the error text."""
    stages = args.get("stages")
    most_stages = int(catalogue.value(ctx.config, "workflow.max_stages"))
    most_tasks = int(catalogue.value(ctx.config, "workflow.max_tasks"))
    if not isinstance(stages, list) or not stages:
        return "stages is a list of {name, tasks: [...]} or {name, for_each: [...], task: {...}}."
    if len(stages) > most_stages:
        return f"At most {most_stages} stages ([limits] workflow.max_stages)."
    out, seen, total = [], set(), 0
    for i, s in enumerate(stages, 1):
        if not isinstance(s, dict):
            return f"Stage {i} is not an object."
        name = str(s.get("name") or f"s{i}")
        if not NAME.match(name) or name == "item":
            return f"Stage {i}: name is lower-case letters, digits and _, starting with a letter (not \"item\")."
        if name in seen:
            return f"Stage {i}: the name {name} is used twice."
        if "for_each" in s:
            items, tmpl = s.get("for_each"), s.get("task")
            if isinstance(tmpl, str):           # the task text alone is a template too
                tmpl = {"task": tmpl}
            if not isinstance(items, list) or not items or not isinstance(tmpl, dict):
                return f"Stage {name}: for_each is a non-empty list and task an object with its task text."
            if "{item}" not in str(tmpl.get("task") or ""):
                return f"Stage {name}: its task text must hold {{item}}."
            tasks = [dict(tmpl, task=str(tmpl["task"]).replace("{item}", str(it)[:2000])) for it in items]
        else:
            tasks = s.get("tasks")
            if not isinstance(tasks, list) or not tasks or not all(isinstance(t, dict) for t in tasks):
                return f"Stage {name}: tasks is a non-empty list of objects."
        for t in tasks:
            if not str(t.get("task") or "").strip():
                return f"Stage {name}: every task needs its task text."
            if t.get("type") not in (None, *TYPES) or t.get("model") not in (None, "helper", "driver"):
                return f"Stage {name}: type is {', '.join(TYPES)}; model is helper or driver."
            if any(x not in TOOLSETS for x in t.get("toolsets") or []):
                return f"Stage {name}: toolsets are from {', '.join(TOOLSETS)}."
            for ref, _ in REF.findall(str(t["task"])):
                if ref != "item" and ref not in seen:
                    return f"Stage {name}: {{{ref}}} names no earlier stage."
        total += len(tasks)
        if total > most_tasks:
            return f"At most {most_tasks} sub-agents in one workflow ([limits] workflow.max_tasks)."
        seen.add(name)
        out.append((name, [{k: t[k] for k in TASK_KEYS if k in t} for t in tasks], bool(s.get("stop_on_failure"))))
    return out


def _fill(text: str, answers: dict[str, list[str]], cap: int) -> str:
    def one(m):
        got = answers.get(m.group(1))
        if got is None:
            return m.group(0)
        if m.group(2):
            i = int(m.group(2)) - 1
            return got[i][:cap] if 0 <= i < len(got) else "(no such answer)"
        return "\n\n".join(f"[{m.group(1)} {n}] {a[:cap]}" for n, a in enumerate(got, 1))
    return REF.sub(one, text)


def _answer(result: ToolResult) -> str:
    text = result.text
    return text.split("Answer:\n", 1)[1].strip() if "Answer:\n" in text else text.strip()


def workflow(args: dict, ctx: Context) -> ToolResult:
    stages = _check(args, ctx)
    if isinstance(stages, str):
        return ToolResult(stages, ok=False)
    cap = int(catalogue.value(ctx.config, "workflow.answer_chars"))
    answers: dict[str, list[str]] = {}
    report, rows, failed_any = [], [], False
    for name, tasks, stop in stages:
        if ctx.cancel.is_set():
            report.append(f"Stage {name}: not run (the run was stopped).")
            break
        results: list[ToolResult | None] = [None] * len(tasks)

        def go(i, t):
            a = dict(t, task=_fill(str(t["task"]), answers, cap))
            try:
                results[i] = delegate(a, ctx)
            except Exception as e:          # one child's crash is that task's failure, not the workflow's
                results[i] = ToolResult(f"failed: {type(e).__name__}: {e}", ok=False)
        threads = [threading.Thread(target=go, args=(i, t), daemon=True, name=f"cuse-wf-{name}-{i}")
                   for i, t in enumerate(tasks)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        answers[name] = [_answer(r) for r in results]
        bad = [i for i, r in enumerate(results, 1) if not r.ok]
        failed_any = failed_any or bool(bad)
        report.append(f"Stage {name}: {len(tasks) - len(bad)} of {len(tasks)} done" + (f", failed: {bad}" if bad else "") + ".")
        rows.append({"stage": name, "tasks": [{"ok": r.ok, "status": (r.data or {}).get("status") if isinstance(r.data, dict) else None,
                                                "session": (r.data or {}).get("session") if isinstance(r.data, dict) else None}
                                               for r in results]})
        if bad and stop:
            report.append(f"Stopped after stage {name} (stop_on_failure).")
            break
    last = rows[-1]["stage"] if rows else None
    body = report[:]
    if last:
        body += ["", f"Answers of the last stage ({last}):"]
        body += [f"[{last} {n}] {a}" for n, a in enumerate(answers[last], 1)]
        earlier = [s for s in answers if s != last]
        if earlier:
            body += ["", "Earlier stages' answers (shortened):"]
            for s in earlier:
                body += [f"[{s} {n}] {' '.join(a.split())[:300]}" for n, a in enumerate(answers[s], 1)]
    done_all = bool(rows) and len(rows) == len(stages) and not failed_any
    return ToolResult("\n".join(body), ok=bool(rows) and not (failed_any and len(rows) < len(stages)),
                      data={"stages": rows, "complete": done_all})


register(Tool(
    name="workflow",
    description=("Run sub-agents in a fixed pattern: stages one after another, the tasks of a stage at the "
                 "same time. Use it for fan-out and join, for example research five sites at once then "
                 "compare, or one task per file. A stage is {name, tasks: [{task, type?, model?, toolsets?, "
                 "agent?, isolate?}]} or {name, for_each: [items], task: {task: \"... {item} ...\"}}; add "
                 "stop_on_failure: true to stop when one of its tasks fails. A later task may use earlier "
                 "answers: {name} is all of a stage's answers, {name[2]} the second. Each task is a fresh "
                 "sub-agent (as delegate) with its share of the budget. For one sub-agent, use delegate."),
    parameters=params({"stages": {"type": "array", "items": {"type": "object"},
                                  "description": "The stages, in order."}}),
    run=workflow, toolset="agents"))
