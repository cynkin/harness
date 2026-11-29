"""Background tasks, the task board (docs/designs/platform.md, section 5).

task_start runs a child (the same child `delegate` builds) on its own thread and returns at
once; task_list / task_result / task_send / task_cancel manage it, and a child talks back with
report(). Every change is an event in <session>/tasks.jsonl, which the app's board reads.

- Budget tree: a child gets part of what is left of the starter's tokens and seconds, less
  what running children already hold. A start with nothing left to give is refused.
- Claims: the paths (globs) a task will write. A start whose claims overlap a running task's
  is refused (worktrees, which would allow it, are not built yet).
- Messages between agents reach the receiver labelled as another agent's words, never as the
  person's (loop.read_inbox), and never count toward person_texts.
- Cancel sets the child's own stop event; its run ends, closing the processes and tabs it
  started (by id), and the task becomes cancelled.
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import json
import queue
import re
import threading
import time

from ..types import Context, Tool, ToolResult
from .registry import params, register

MAX_TASKS = 20
STATES = ("queued", "running", "waiting", "blocked", "done", "failed", "cancelled")
ENDED = ("done", "failed", "cancelled")


class Board:
    def __init__(self, ctx: Context):
        self.lock = threading.Lock()
        self.tasks: dict[int, dict] = {}
        self.file = ctx.session.dir / "tasks.jsonl"
        self.on_task = ctx.state.get("on_task")    # the app: publish each change to the board

    def log(self, task: dict, **change) -> None:
        with self.lock:
            task.update(change)
            row = {"t": round(time.time(), 3), "id": task["id"],
                   **{k: v for k, v in task.items() if not k.startswith("_")}}
            try:
                with self.file.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row, default=str) + "\n")
            except OSError:
                pass
        if self.on_task:
            try:
                self.on_task(row)
            except Exception:  # noqa: BLE001
                pass

    def running(self) -> list[dict]:
        return [t for t in self.tasks.values() if t["state"] not in ENDED]

    def summary(self) -> str:
        counts = {}
        for t in self.tasks.values():
            counts[t["state"]] = counts.get(t["state"], 0) + 1
        return f"{len(self.tasks)} tasks: " + ", ".join(f"{n} {s}" for s, n in counts.items()) if counts else "no tasks"


class _TaskApprover:
    """A task child's approvals: they go to the person with the task's label in front, and the
    card shows "waiting" while the person decides. No agent answers for another."""

    def __init__(self, inner, b: "Board", task: dict):
        self._inner, self._b, self._t = inner, b, task

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def ask(self, tool, args, decision):
        who = label(self._t)
        try:
            decision = type(decision)(**{**decision.__dict__, "reason": f"[{who}] " + str(decision.reason or "")})
        except Exception:  # noqa: BLE001
            pass
        self._b.log(self._t, state="waiting")
        try:
            return self._inner.ask(tool, args, decision)
        finally:
            if self._t["state"] == "waiting":
                self._b.log(self._t, state="running")


def board(ctx: Context) -> Board:
    with _lock:
        b = ctx.state.get("board")
        if b is None:
            b = ctx.state["board"] = Board(ctx)
            if isinstance(ctx.state.get("board_box"), dict):
                ctx.state["board_box"]["board"] = b     # the app's handle for Message and Cancel
        return b


_lock = threading.Lock()


def overlap(a: list[str], b: list[str]) -> str:
    """The first pair of claims that could name the same file, as "x / y", else ""."""
    def norm(p):
        return str(p).replace("\\", "/").strip().lower().rstrip("/")
    for x in map(norm, a):
        for y in map(norm, b):
            if (x == y or fnmatch.fnmatch(x, y) or fnmatch.fnmatch(y, x)
                    or x.startswith(y + "/") or y.startswith(x + "/")
                    or _stem(x) and _stem(x) == _stem(y)):
                return f"{x} / {y}"
    return ""


def _stem(p: str) -> str:
    """The fixed folder in front of a glob ("src/*.py" -> "src"), "" for a plain path."""
    if not any(c in p for c in "*?["):
        return ""
    head = p.split("*")[0].split("?")[0].split("[")[0]
    return head.rsplit("/", 1)[0] if "/" in head else ""


def label(t: dict) -> str:
    return f"task {t['id']}" + (f" ({t['agent']})" if t.get("agent") else "")


def _view(t: dict) -> str:
    line = f"{t['id']}. [{t['state']}] {t['title']}"
    if t.get("agent"):
        line += f" ({t['agent']})"
    if t.get("steps"):
        line += f", {t['steps']} steps"
    if t.get("claims"):
        line += f", writes {', '.join(t['claims'])}"
    return line


def task_start(args: dict, ctx: Context) -> ToolResult:
    if ctx.depth != 0:
        return ToolResult("A sub-agent cannot start tasks; use report to tell your starter.", ok=False)
    b = board(ctx)
    from .. import limits as catalogue
    cap = min(MAX_TASKS, int(catalogue.value(ctx.config, "tasks") or MAX_TASKS))
    if len(b.tasks) >= cap:
        return ToolResult(f"This session has started its {cap} tasks; wait for results instead.", ok=False)
    claims = [str(c) for c in args.get("claims") or [] if str(c).strip()]
    for other in ([] if args.get("isolate") else b.running()):     # a worktree writes elsewhere
        hit = overlap(claims, other.get("claims") or [])
        if hit:
            return ToolResult(f"Refused: {label(other)} is running and writes the same files ({hit}). "
                              "Wait for it, or give this task other paths.", ok=False)
    family = ctx.state.get("family") or {}
    from .agents import _slots, budget, prepare, stagger_start
    held = {k: sum(int((t.get("budget") or {}).get(k, 0)) for t in b.running()) for k in ("tokens", "seconds")}
    give = budget(ctx, args.get("budget") or {}, held)
    if isinstance(give, ToolResult):
        return give
    child = prepare(args, ctx, limits=give, kind="task")
    if isinstance(child, ToolResult):
        return child
    with b.lock:
        tid = len(b.tasks) + 1
    stop, inbox = threading.Event(), queue.Queue()
    task = {"id": tid, "title": child["task"][:120], "agent": child["agent"].name if child["agent"] else "",
            "state": "queued", "parent": None, "budget": give, "spent": {}, "claims": claims,
            "result": "", "steps": 0, "session": str(child["path"]), "session_id": child["session_id"], "branch": child.get("branch", ""),
            "_stop": stop, "_inbox": inbox}
    with b.lock:
        b.tasks[tid] = task
    b.log(task)
    parent_inbox = ctx.state.setdefault("inbox", queue.Queue())
    if child["kwargs"].get("approver") is not None:
        child["kwargs"]["approver"] = _TaskApprover(child["kwargs"]["approver"], b, task)
    seed = child["kwargs"]["state"]
    seed["inbox"] = inbox
    seed["report_to"] = (parent_inbox, label(task))
    if claims:
        child["kwargs"]["extra"] += ("\n\n[harness] You may write only: " + ", ".join(claims)
                                     + ". Another task may be writing elsewhere.")

    def link():                                    # the starter's stop stops its children
        while not stop.wait(0.3):
            if ctx.cancel.is_set():
                stop.set()

    def work():
        from .. import loop
        slots = _slots(ctx)
        while not slots.acquire(timeout=0.2):
            if stop.is_set():
                b.log(task, state="cancelled", result="cancelled before it started")
                return
        threading.Thread(target=link, daemon=True, name=f"cuse-task-{tid}-link").start()
        release = (lambda: None)
        try:
            b.log(task, state="running")
            release = stagger_start(ctx, child, stop)
            out = loop.run(child["task"], cancel=stop, **child["kwargs"])
        except Exception as e:  # noqa: BLE001
            b.log(task, state="failed", result=f"the task broke: {e}")
            return
        finally:
            release()
            slots.release()
        if family.get("add"):
            family["add"](out.usage)
        state = "cancelled" if stop.is_set() and out.status != "done" else (
            "done" if out.status in ("done", "gave_up") else "failed")
        stop.set()
        b.log(task, state=state, result=out.answer.strip() or f"(ended {out.status}, no answer)",
              steps=out.steps, spent=out.usage, status=out.status)
        parent_inbox.put((label(task), f"ended {state}. Read it with task_result({tid})."))

    thread = threading.Thread(target=work, daemon=True, name=f"cuse-task-{tid}")
    task["_thread"] = thread
    thread.start()
    if args.get("background", True) is False:
        while thread.is_alive():
            thread.join(0.2)
            if ctx.cancel.is_set():
                stop.set()
        return task_result({"id": tid}, ctx)
    return ToolResult(f"Started {label(task)} in the background (budget {give or 'the default'}). "
                      f"Its end arrives as a message; task_list shows where it is.",
                      data={"id": tid, "session": task["session"]})


def task_list(args: dict, ctx: Context) -> ToolResult:
    b = board(ctx)
    if not b.tasks:
        return ToolResult("No tasks started.")
    return ToolResult(b.summary() + "\n" + "\n".join(_view(t) for t in b.tasks.values()))


def _get(args, ctx):
    b = board(ctx)
    try:
        return b, b.tasks[int(args.get("id"))]
    except (KeyError, TypeError, ValueError):
        return b, None


def task_result(args: dict, ctx: Context) -> ToolResult:
    b, t = _get(args, ctx)
    if t is None:
        return ToolResult(f"No task {args.get('id')!r}.", ok=False)
    if t["state"] not in ENDED:
        return ToolResult(f"{label(t)} is {t['state']}; no result yet.")
    return ToolResult(f"{label(t)}: {t['state']}, {t.get('steps', 0)} steps. Its log: {t['session']}\n"
                      f"Answer:\n{t['result']}", ok=t["state"] == "done",
                      data={"id": t["id"], "state": t["state"], "usage": t.get("spent")})


def task_send(args: dict, ctx: Context) -> ToolResult:
    b, t = _get(args, ctx)
    if t is None:
        return ToolResult(f"No task {args.get('id')!r}.", ok=False)
    if t["state"] in ENDED:
        return ToolResult(f"{label(t)} has ended.", ok=False)
    t["_inbox"].put(("the agent that started you", str(args.get("text") or "")))
    return ToolResult(f"Sent to {label(t)}.")


def task_cancel(args: dict, ctx: Context) -> ToolResult:
    b, t = _get(args, ctx)
    if t is None:
        return ToolResult(f"No task {args.get('id')!r}.", ok=False)
    if t["state"] in ENDED:
        return ToolResult(f"{label(t)} had already ended ({t['state']}).")
    t["_stop"].set()
    return ToolResult(f"Stopping {label(t)}: its run ends and the processes it started are closed.")


def report(args: dict, ctx: Context) -> ToolResult:
    to = ctx.state.get("report_to")
    if not to:
        return ToolResult("Nobody started you as a task; put what you found in your finish answer.", ok=False)
    inbox, who = to
    inbox.put((who, str(args.get("text") or "")))
    return ToolResult("Sent.")


_WHEN = re.compile(r"^\s*in\s+(\d+)\s*(minutes?|mins?|hours?|hrs?|h|m)\s*$", re.I)


def parse_when(text: str, now: dt.datetime | None = None) -> dt.datetime:
    """"in N minutes|hours" or an ISO local time -> the local time to run (to the minute)."""
    now = now or dt.datetime.now()
    m = _WHEN.match(str(text or ""))
    if m:
        n = int(m.group(1))
        delta = dt.timedelta(hours=n) if m.group(2).lower().startswith("h") else dt.timedelta(minutes=n)
        when = now + delta
    else:
        try:
            when = dt.datetime.fromisoformat(str(text or "").strip())
        except ValueError:
            raise ValueError('when must be "in N minutes", "in N hours" or a local time like 2026-11-26T09:30') from None
        if when.tzinfo is not None:
            when = when.astimezone().replace(tzinfo=None)
    when = when.replace(second=0, microsecond=0)
    if when <= now:
        raise ValueError("when is not in the future")
    return when


def schedule_next(args: dict, ctx: Context) -> ToolResult:
    """Set this scheduled run's next run: same permissions, never more; once per run."""
    from .. import schedule
    sid = ctx.state.get("scheduled")
    if not sid or ctx.depth != 0:
        return ToolResult("schedule_next works only in a scheduled run, not here.", ok=False)
    if ctx.state.get("schedule_next_done"):
        return ToolResult("schedule_next was already called in this run; one call per run.", ok=False)
    root = ctx.state.get("schedule_root") or getattr(ctx.config, "root", ".")
    goal = str(args.get("goal") or "").strip()
    try:
        when = parse_when(args.get("when"))
        new = schedule.add_next(root, sid, goal, when)
    except (ValueError, schedule.ScheduleError) as e:
        return ToolResult(f"Not scheduled: {e}", ok=False)
    ctx.state["schedule_next_done"] = True
    return ToolResult(f"Next run {new} set for {when.isoformat(sep=' ', timespec='minutes')}, with this run's "
                      "own permissions.", data={"id": new})


def rows(folder) -> list[dict]:
    """The latest row per task from a session's tasks.jsonl (for the app's board)."""
    latest = {}
    try:
        for line in (folder / "tasks.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                latest[r["id"]] = r
            except (ValueError, KeyError):
                continue
    except OSError:
        pass
    return [latest[k] for k in sorted(latest)]


def cancel_all(ctx: Context) -> None:
    """The starter ends: its tasks stop too."""
    b = ctx.state.get("board")
    for t in (b.running() if b else []):
        t["_stop"].set()


_ID = {"id": {"type": "integer"}}
register(Tool(
    name="task_start",
    description=("Start a sub-agent on a part of the goal in the background and keep working; its end "
                 "arrives as a message. Like delegate, plus: claims lists the files (globs) it will "
                 "write, and two running tasks may not claim the same files; budget {tokens, seconds} "
                 "is taken from yours (default half of what is left). background=false waits for it."),
    parameters=params({"task": {"type": "string", "description": "What to do and exactly what to report back."},
                       "toolsets": {"type": "array", "items": {"type": "string",
                                    "enum": ["browser", "shell", "files", "web", "system", "app"]}},
                       "model": {"type": "string", "enum": ["helper", "driver"]},
                       "agent": {"type": "string", "description": "a defined agent's name, or \"\""},
                       "claims": {"type": "array", "items": {"type": "string"}},
                       "background": {"type": "boolean"},
                       "isolate": {"type": "boolean", "description": "true: its own git worktree and branch"},
                       "budget": {"type": "object", "properties": {"tokens": {"type": "integer"},
                                                                   "seconds": {"type": "integer"}}}},
                      optional=("agent", "claims", "background", "budget", "isolate")),
    run=task_start, toolset="agents"))
register(Tool(name="task_list", description="The tasks you started and their state.",
              parameters=params({}), run=task_list, toolset="agents", effect="read"))
register(Tool(name="task_result", description="A task's answer, once it has ended.",
              parameters=params(_ID), run=task_result, toolset="agents", effect="read"))
register(Tool(name="task_send", description="Send a running task a message (it sees it as yours, not the person's).",
              parameters=params({**_ID, "text": {"type": "string"}}), run=task_send, toolset="agents"))
register(Tool(name="task_cancel", description="Stop a running task and what it started.",
              parameters=params(_ID), run=task_cancel, toolset="agents"))
register(Tool(name="report", description=("As a task: send a short progress note or question to the "
                                          "agent that started you. Your finish answer is still the result."),
              parameters=params({"text": {"type": "string"}}), run=report, toolset="memory"))
register(Tool(name="schedule_next",
              description=("Scheduled runs only: set your own next run, once. when is \"in N minutes\", "
                           "\"in N hours\" or a local ISO time; goal is what that run should do. It has "
                           "your permissions and no more; a chain stops after 24 self-set runs."),
              parameters=params({"when": {"type": "string"}, "goal": {"type": "string"}}),
              run=schedule_next, toolset="agents", effect="act",
              available=lambda: __import__("cuse.schedule", fromlist=["x"]).IN_SCHEDULED_RUN))
