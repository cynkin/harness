"""A bounded graph of ordinary delegates and gated tool calls.

Earlier edges only. The coordinator owns progress, answers and direct calls. Each
child gets an isolated Run and the parent's worker, spend and journal constraints.
"""
from __future__ import annotations

import re
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass

from .. import limits as catalogue, prompts
from ..types import Context, Tool, ToolResult
from ..workflow_checkpoint import CheckpointError, checkpoint
from .agents import TOOLSETS, TYPES, delegate
from .registry import params, register
from .tasks import overlap

NAME = re.compile(r"[a-z][a-z0-9_]{0,30}")
REF = re.compile(r"\{([a-z][a-z0-9_]{0,30})(?:\[(\d{1,3})\])?\}")
TASK_KEYS = ("task", "type", "model", "toolsets", "agent", "isolate", "claims")
FILE_CALLS = ("read_file", "write_file", "remote_copy")
DIRECT = (*FILE_CALLS, "list_dir", "find_files", "search_text", "app_read", "app_list", "browser_read")


@dataclass
class Stage:
    name: str
    tasks: list[dict]
    stop: bool
    deps: set[str]
    when: dict
    source: str = ""
    height: int = 1
    explicit: bool = False


def _check_tool(task, ctx, durable):
    from ..loop import schema_fault
    from .files import IMAGES, resolve
    name, args = task.get("tool"), task.get("args")
    if name not in (FILE_CALLS if durable else DIRECT) or not isinstance(args, dict) or "task" in task:
        return "Expected a supported direct tool and literal args."
    run = getattr(ctx.state.get("steps"), "run", None)
    if not run or name not in run.tools or name not in run.offered:
        return "The requested direct tool is unavailable."
    if fault := schema_fault(run.tools[name].parameters, args):
        return fault
    if name == "remote_copy" and args.get("direction") != "get":
        return "Direct remote_copy is limited to incoming transfers."
    if name in FILE_CALLS:
        path = args.get("local_path") if name == "remote_copy" else args["path"]
        if resolve(path, ctx).suffix.lower() in IMAGES:
            return "Use a separate, explicit image request."
    if durable and "read_file" not in run.offered:
        return "Resumable work requires read_file to recheck artifacts."
    return ""


def _check(args: dict, ctx: Context):
    """Reject malformed or unbounded graphs before any action or child launch."""
    stages = args.get("stages")
    most_stages = int(catalogue.value(ctx.config, "workflow.max_stages"))
    most_tasks = int(catalogue.value(ctx.config, "workflow.max_tasks"))
    if getattr(ctx, "depth", 0):
        return "A sub-agent cannot start a workflow."
    if not isinstance(stages, list) or not stages:
        return "stages is a list of {name, tasks: [...]} or {name, for_each: [...], task: {...}}."
    if len(stages) > most_stages:
        return f"At most {most_stages} stages ([limits] workflow.max_stages)."
    out, seen, total = [], {}, 0
    destinations = set()
    for i, s in enumerate(stages, 1):
        if not isinstance(s, dict):
            return f"Stage {i} is not an object."
        name = str(s.get("name") or f"s{i}")
        if not NAME.fullmatch(name) or name == "item":
            return f"Stage {i}: use a lower-case name starting with a letter, excluding item."
        if name in seen:
            return f"Stage {i}: the name {name} is used twice."
        deps = s.get("depends_on", list(seen))
        if not isinstance(deps, list) or any(not isinstance(d, str) or d not in seen for d in deps):
            return f"Stage {name}: depends_on must list earlier stage names."
        deps = set(deps)
        deps.update(prev.name for prev in out if prev.stop)
        when = s.get("when", {})
        if "when" in s:
            if (not isinstance(when, dict) or set(when) != {"stage", "status"}
                    or not isinstance(when["stage"], str) or when["stage"] not in seen
                    or when["status"] not in ("success", "failed", "verified")):
                return f"Stage {name}: when needs an earlier stage and status success, failed or verified."
            deps.add(when["stage"])
        source = ""
        if "for_each" in s:
            items, tmpl = s["for_each"], s.get("task")
            if isinstance(tmpl, str):
                tmpl = {"task": tmpl}
            if not isinstance(tmpl, dict) or "{item}" not in str(tmpl.get("task") or ""):
                return f"Stage {name}: the task text must hold {{item}}."
            if isinstance(items, dict):
                source = items.get("stage")
                if set(items) != {"stage"} or not isinstance(source, str) or source not in seen:
                    return f"Stage {name}: for_each needs an earlier stage."
                deps.add(source)
                # Reserve the worst case up front. Fill the values only after the checks.
                tasks = [tmpl] * len(seen[source].tasks)
            elif isinstance(items, list) and items and total + len(items) <= most_tasks:
                tasks = [dict(tmpl, task=str(tmpl["task"]).replace("{item}", str(it)[:2000])) for it in items]
            else:
                return f"Stage {name}: provide a non-empty list within workflow.max_tasks."
        else:
            tasks = s.get("tasks")
            if not isinstance(tasks, list) or not tasks or not all(isinstance(t, dict) for t in tasks):
                return f"Stage {name}: tasks is a non-empty list of objects."
        total += len(tasks)
        if total > most_tasks:
            return f"At most {most_tasks} tasks in one workflow ([limits] workflow.max_tasks)."
        checked = []
        for t in tasks:
            claims = t.get("claims", [])
            if not isinstance(claims, list) or any(not isinstance(p, str) or not p.strip() for p in claims):
                return f"Stage {name}: claims must list paths."
            if "tool" in t:
                if fault := _check_tool(t, ctx, bool(args.get("checkpoint"))):
                    return f"Stage {name}: {fault}"
                if t["tool"] in ("write_file", "remote_copy"):
                    from .files import resolve
                    dest = resolve(t["args"].get("local_path") or t["args"].get("path"), ctx)
                    if dest in destinations:
                        return f"Stage {name}: duplicate output destination."
                    destinations.add(dest)
                checked.append({k: t[k] for k in ("tool", "args", "claims") if k in t})
                continue
            if args.get("checkpoint"):
                return "Use direct file tasks for a checkpoint. Delegated effects cannot be replayed safely."
            if not str(t.get("task") or "").strip():
                return f"Stage {name}: every task needs its task text."
            if t.get("type") not in (None, *TYPES) or t.get("model") not in (None, "helper", "driver"):
                return f"Stage {name}: type is {', '.join(TYPES)} and model is helper or driver."
            if not isinstance(t.get("toolsets", []), list) or any(x not in TOOLSETS for x in t.get("toolsets", [])):
                return f"Stage {name}: toolsets are from {', '.join(TOOLSETS)}."
            for ref, index in REF.findall(str(t["task"])):
                if ref == "item" and source:
                    continue
                if ref not in seen or index and not 1 <= int(index) <= len(seen[ref].tasks):
                    return f"Stage {name}: invalid answer reference to {ref}."
                deps.add(ref)
            checked.append({k: t[k] for k in TASK_KEYS if k in t})
        stage = seen[name] = Stage(name, checked, bool(s.get("stop_on_failure")), deps, when, source)
        stage.explicit = "depends_on" in s
        out.append(stage)
    for stage in reversed(out):
        for dep in stage.deps:
            seen[dep].height = max(seen[dep].height, stage.height + 1)
    return out


def _answer(result: ToolResult) -> str:
    text = result.text
    return text.split("Answer:\n", 1)[1].strip() if result.data.get("session") and "Answer:\n" in text else text.strip()


def _verified(result):
    return result.ok and result.confidence == "verified" and bool(result.evidence)


def _status(result):
    if result.uncertain:
        return "uncertain"
    if result.cancelled:
        return "cancelled"
    if result.data.get("refused") or result.data.get("refusal") or result.data.get("status") in ("gave_up", "doubted", "out_of_budget", "stopped"):
        return "blocked"
    if not result.ok or result.data.get("status", "done") != "done":
        return "failed"
    return "restored" if result.data.get("restored") else "done"


def _owner(name, i):
    return f"{name}[{i+1}]"


def _fill(text, answers, cap, item=None, protect=True):
    def one(m):
        if m[1] == "item":
            return prompts.wrap(item[:cap])
        got = answers[m[1]]
        if m[2]:
            value = got[int(m[2]) - 1][:cap]
        else:
            value = "\n\n".join(f"[{m[1]} {n}] {a[:cap]}" for n, a in enumerate(got, 1))
        return prompts.wrap(value) if protect else value
    return REF.sub(one, text)


class Workflow:
    def __init__(self, ctx, stages, store):
        self.ctx, self.stages, self.store = ctx, stages, store
        self.steps = ctx.state.get("steps")
        self.workers = int(catalogue.get(ctx.config, "agents.at_once"))
        self.cap = int(catalogue.value(ctx.config, "workflow.answer_chars"))
        self.slots = {s.name: [None] * len(s.tasks) for s in stages}
        self.total = sum(map(len, self.slots.values()))
        self.completed = self.verified = self.restored = self.serial = 0
        self.usage = {"calls": 0, "prompt": 0, "completion": 0, "cached": 0, "cost": 0.}
        self.running, self.aliases, self.answers, self.statuses = {}, {}, {}, {}
        self.reason = ""

    def stopped(self):
        if self.ctx.cancel.is_set():
            return "cancelled"
        family = self.ctx.state.get("family") or {}
        if parent := family.get("run"):
            if parent.interrupted() or parent.person_waiting():
                return "waiting for the person"
            if parent.budget():
                return "parent budget reached"
        if family.get("left") and any(n is not None and n <= 0 for n in family["left"]().values()):
            return "parent budget reached"
        return ""

    def progress(self, name, i, status):
        session = getattr(self.ctx, "session", None)
        if hasattr(session, "append"):
            session.append("workflow_progress", stage=name, task=i + 1, status=status,
                           completed=self.completed, total=self.total, active=len(self.running),
                           cost=self.usage["cost"], verified=self.verified)

    def record(self, name, i, result):
        self.slots[name][i] = result
        status = _status(result)
        self.completed += 1
        self.verified += int(_verified(result))
        self.restored += int(status == "restored")
        if (name, i) not in self.aliases:
            for k in self.usage:
                self.usage[k] += (result.data.get("usage") or {}).get(k, 0)
        self.progress(name, i, status)

    def call(self, name, args):
        if reason := self.stopped():
            return ToolResult(reason, cancelled=True), None
        self.serial += 1
        outer = self.ctx.state["outer_call"]
        result, _ = self.steps.inner(outer, f"{outer}.wf.{self.serial}", name, dict(args))
        version = None
        if result.ok and name in FILE_CALLS:
            path = result.data.get("path")
            if name == "read_file":
                version = self.ctx.state.get("file_versions", {}).get(path)
                if version and version.get("sha256"):
                    result.confidence, result.evidence = "verified", "File version observed."
            elif _verified(result):
                version = result.data.get("file_evidence", {}).get(path)
        return result, version

    def direct(self, stage, i, task):
        key = _owner(stage.name, i)
        if self.store:
            self.store.begin(key, task)
        self.progress(stage.name, i, "running")
        result, version = self.call(task["tool"], task["args"])
        if self.store:
            self.store.end(key, task, result, version)
            if result.ok and not version:
                result.mark_uncertain("No file receipt for checkpoint.")
        self.record(stage.name, i, result)

    def restore(self):
        if self.store:
            for s in self.stages:
                for i, task in enumerate(s.tasks):
                    key = _owner(s.name, i)
                    if key in self.store.rows:
                        self.record(s.name, i, self.store.restore(key, task, self.call))

    def ready(self, s):
        """One decision per stage. A blocked predecessor cannot release a fallback."""
        if any(self.statuses[d] == "blocked" for d in s.deps):
            return "blocked"
        failed = {d for d in s.deps if self.statuses[d] == "failed"}
        if any(prev.stop and prev.name in failed for prev in self.stages):
            return "blocked"
        if s.when:
            source = s.when["stage"]
            want = s.when["status"]
            if self.statuses[source] == "skipped":
                return "skipped"
            if want == "verified":
                if not all(map(_verified, self.slots[source])):
                    return "blocked"
            elif self.statuses[source] != want:
                return "skipped"
            failed.discard(source)
        # Legacy delegate stages can inspect partial answers after a failed stage.
        # Direct actions must explicitly opt into a failed dependency.
        if failed and (s.explicit or any("tool" in t for t in s.tasks)):
            return "blocked"
        for t in s.tasks:
            if any(self.statuses.get(ref) == "skipped" for ref, _ in REF.findall(str(t.get("task", "")))):
                return "blocked"
        return "ready"

    def release(self, s, pending):
        name = s.name
        status = self.ready(s)
        if status != "ready":
            self.statuses[name] = status
            for i in range(len(s.tasks)):
                if status == "skipped":
                    self.completed += 1
                self.progress(name, i, status)
            return
        for i, task in enumerate(s.tasks):
            if self.slots[name][i] is not None:
                continue
            if "tool" in task:
                pending.append((s, i, task))
                continue
            item = None
            if s.source:
                source = self.slots[s.source][i]
                if source is None or not _verified(source):
                    self.record(name, i, ToolResult("Missing verified input.", ok=False, data={"refused": True}))
                    continue
                item = _answer(source)
            # In a live run earlier answers are always untrusted information.
            text = _fill(str(task["task"]), self.answers, self.cap, item, hasattr(self.ctx, "session"))
            filled = dict(task, task=text)
            if task.get("type") == "explore" and not task.get("isolate") and not task.get("claims"):
                first = next((j for previous, j, t in pending if previous is s and t == filled), None)
                if first is not None:
                    self.aliases[name, i] = first
                    continue
            pending.append((s, i, filled))

    def close_ready(self, pending, waiting):
        for s in self.stages:
            name = s.name
            if name in self.statuses:
                continue
            if name in waiting:
                if not s.deps.issubset(self.statuses):
                    continue
                waiting.remove(name)
                self.release(s, pending)
                if name in self.statuses:
                    continue
            results = self.slots[name]
            for i, result in enumerate(results):
                owner = self.aliases.get((name, i))
                if result is None and owner is not None and results[owner] is not None:
                    self.record(name, i, results[owner])
            if None not in results:
                self.answers[name] = [_answer(r) for r in results]
                statuses = {_status(r) for r in results}
                self.statuses[name] = ("blocked" if statuses & {"blocked", "cancelled", "uncertain"}
                                       else "failed" if "failed" in statuses else "success")
        pending.sort(key=lambda job: -job[0].height)

    def dispatch(self, task):
        if self.ctx.cancel.is_set():
            return ToolResult("Cancelled before dispatch.", cancelled=True)
        return delegate(task, self.ctx)

    def run(self):
        self.restore()
        pending = []
        waiting = set(self.slots)
        with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="cuse-wf") as pool:
            while True:
                self.close_ready(pending, waiting)
                self.reason = self.stopped()
                if self.reason:
                    for future in self.running:
                        future.cancel()
                else:
                    for job in pending.copy():
                        if len(self.running) >= self.workers or self.stopped():
                            break
                        stage, i, task = job
                        if "tool" in task:
                            # One parent state (gate, step log and surface selection).
                            # Never call Steps concurrently with another parent action.
                            if not self.running:
                                pending.remove(job)
                                self.direct(stage, i, task)
                            break
                        if any(overlap(task.get("claims", []), other.get("claims", []))
                               for _, _, other in self.running.values()):
                            continue
                        pending.remove(job)
                        self.running[pool.submit(self.dispatch, task)] = job
                        self.progress(stage.name, i, "running")
                if not self.running:
                    if self.reason or not (pending or waiting):
                        break
                    continue
                finished, _ = wait(self.running, timeout=.05, return_when=FIRST_COMPLETED)
                for future in finished:
                    stage, i, _ = self.running.pop(future)
                    try:
                        result = ToolResult("Cancelled.", cancelled=True) if future.cancelled() else future.result()
                    except Exception as e:
                        result = ToolResult(f"Child failed: {type(e).__name__}", uncertain=True)
                    self.record(stage.name, i, result)
        self.close_ready(pending, waiting)
        return self.report()

    def report(self):
        rows, body, started = [], [], []
        for s in self.stages:
            name = s.name
            status = self.statuses.get(name, "blocked")
            results = self.slots[name]
            bad, tasks = [], []
            for i, r in enumerate(results):
                state = _status(r) if r is not None else status
                ok = state in ("done", "restored")
                if r is not None and not r.cancelled:
                    started.append(r)
                if not ok:
                    bad.append(i+1)
                tasks.append({"ok": ok, "status": state, "owner": _owner(name, self.aliases.get((name, i), i)),
                              "verified": bool(r and _verified(r)), "session": r.data.get("session") if r else None})
            rows.append({"stage": name, "status": status, "tasks": tasks})
            if status == "skipped":
                body.append(f"Stage {name}: skipped (condition not met).")
            elif None in results:
                body.append(f"Stage {name}: not run in full ({self.reason or 'blocked'}).")
                for i, r in enumerate(results, 1):
                    if r is not None:
                        body.append(f"[{name} {i}] {_answer(r)[:self.cap]}")
            else:
                suffix = f", failed: {bad}" if bad else ""
                body.append(f"Stage {name}: {len(results)-len(bad)} of {len(results)} done{suffix}.")
                if bad and s.stop:
                    body.append(f"Stopped after stage {name} (stop_on_failure).")
        finished = [s.name for s in self.stages if s.name in self.answers]
        if finished:
            last = finished[-1]
            body += ["", f"Answers of the last stage ({last}):"]
            body += [f"[{last} {n}] {a}" for n, a in enumerate(self.answers[last], 1)]
            if len(finished) > 1:
                body += ["", "Earlier stages' answers (shortened):"]
                for name in finished[:-1]:
                    body += [f"[{name} {n}] {' '.join(a.split())[:300]}" for n, a in enumerate(self.answers[name], 1)]
        done = bool(started) and all(row["status"] in ("success", "skipped") for row in rows)
        verified = done and all(map(_verified, started))
        return ToolResult("\n".join(body), ok=done, uncertain=any(r.uncertain for r in started),
                          confidence="verified" if verified else "unknown",
                          evidence="All dispatched tasks have verified receipts." if verified else "",
                          data={"stages": rows, "complete": done, "partial": bool(started and not done),
                                "usage": self.usage, "duplicates": len(self.aliases), "restored": self.restored})


def workflow(args: dict, ctx: Context) -> ToolResult:
    try:
        stages = _check(args, ctx)
        if isinstance(stages, str):
            return ToolResult(stages, ok=False)
        with checkpoint(ctx, args, stages) as store:
            return Workflow(ctx, stages, store).run()
    except CheckpointError as exc:
        return ToolResult(str(exc), ok=False)
    except OSError:
        return ToolResult("Workflow storage unavailable or busy. Check progress before continuing.", uncertain=True)


register(Tool(
    name="workflow",
    description=("Run a graph of tasks. Stages run in order by default. depends_on lists earlier stage names "
                 "([] for independent work). A stage is {name, tasks: [{task, type?, model?, toolsets?, "
                 "agent?, isolate?, claims?: [paths]}]} or {name, for_each: [items], task: {task: '... {item} ...'}}. "
                 "For direct work use {tool, args} with literal args for read_file, write_file, list_dir, find_files, "
                 "search_text, browser_read, app_list, app_read or incoming remote_copy. Other tasks are fresh "
                 "sub-agents as delegate. Earlier answers in task text add dependencies: {name} for all, "
                 "{name[2]} for the second. for_each: {stage: name} uses verified results only. "
                 "Stage options: stop_on_failure: true, when: {stage: name, status: success|failed|verified}."),
    parameters=params({"stages": {"type": "array", "items": {"type": "object"}},
                       "checkpoint": {"type": "string", "description": "Session name for a file-only graph."},
                       "resume": {"type": "boolean", "description": "Recheck and resume the same named graph."}},
                      optional=("checkpoint", "resume")),
    run=workflow, toolset="agents", parallel_safe=False))
