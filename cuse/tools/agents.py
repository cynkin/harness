"""delegate: hand a part of the goal to a sub-agent with a fresh context.

docs/designs/harness.md, "Phase 2: the contract", "Sub-agents". The child is an ordinary
loop.run with its own session in <parent session>/sub/<n>/, depth 1, a fresh ctx.state
(so its own browser tab and background commands, closed when it ends) and a step limit of
30. It shares the parent's gate, approver, working folder and stop event, so every call it
makes is judged as the parent's would be and Ctrl+C stops it too. Only its status, answer,
steps and session path come back: the reading it did stays out of the parent's context,
which is the point of delegating.

The parent's run leaves what a child needs in ctx.state["family"] (see loop.run): the
checker, strong and helper models, the first-message extra, and `add`, which adds the
child's tokens and cost to the parent's outcome.
"""
from __future__ import annotations

import dataclasses
import threading

from .. import limits as catalogue
from ..types import Context, Tool, ToolResult
from .registry import params, register

MAX_AT_ONCE = 3
CHILD_STEPS = 30
TOOLSETS = ("browser", "shell", "files", "web", "system", "app")
_lock = threading.Lock()

CHILD_NOTE = ("[harness] You are a sub-agent: another agent gave you this task and reads only your "
              "finish answer, not your tool results. Put every value it needs in the answer. Nobody "
              "can answer questions. If you cannot finish, call finish with status \"cannot\" and say "
              "what you found and what is missing.")


TYPES = ("explore", "plan", "general")
TYPE_NOTES = {
    "explore": ("[harness] You are an explore sub-agent: you can only read (search, list, open, fetch), "
                "never change anything. Finish with a short report: the paths you looked at and what you "
                "found in each, the answer to the question first, no long quotes."),
    "plan": ("[harness] You are a plan sub-agent: you can only read, never change anything. Read what "
             "you need, then finish with a numbered step plan: each step names the file or place and the "
             "change, in the order to do them, plus the risks. Do not carry the plan out."),
}
TYPE_SETS = ("files", "web")        # what an explore or plan child gets when the call names no toolsets


def read_tool_names(sets) -> set[str]:
    """The names of the tools in `sets` that only read (effect "read")."""
    from . import registry
    return {t.name for t in registry.tools_for(list(sets)) if t.effect == "read"}


def _slots(ctx: Context) -> threading.Semaphore:
    with _lock:
        return ctx.state.setdefault("delegate_slots", threading.Semaphore(catalogue.get(ctx.config, "agents.at_once")))


class _Lead:
    """The first fresh child of a model in a burst: `begun` is set when its first reply starts
    (or it ends or fails), which frees the siblings waiting behind it."""
    def __init__(self, key):
        self.key, self.begun = key, threading.Event()


def stagger_start(ctx: Context, child: dict, cancel: threading.Event | None = None):
    """Prefix stagger (docs/designs/next-batch.md, section 4). Call just before loop.run for a
    fresh child, with the dict prepare() returned; returns release(), to call when the run is over
    (it is safe to call twice). The first child of a model starts at once and hooks its first
    reply; a sibling with the same model that starts while that is pending waits for it, at most
    `agents.stagger_seconds` (0 = off), and stops waiting when `cancel` is set. Forks are not
    staggered: they already share the parent's cache."""
    nothing = (lambda: None)
    kw = child["kwargs"]
    if kw.get("fork_of") is not None or not isinstance(kw.get("state"), dict):
        return nothing
    cap = float(catalogue.get(ctx.config, "agents.stagger_seconds") or 0)
    if cap <= 0:
        return nothing
    key = (child.get("role"), repr((kw.get("config") or ctx.config).models.get("driver")),
           child.get("agent") is not None)
    with _lock:
        lead = ctx.state.get("stagger_lead")
        waits = lead if lead is not None and lead.key == key and not lead.begun.is_set() else None
        if waits is None:
            lead = ctx.state["stagger_lead"] = _Lead(key)
    if waits is not None:
        cancel = cancel or ctx.cancel
        import time
        end = time.monotonic() + cap
        while not waits.begun.is_set() and not cancel.is_set():
            waits.begun.wait(min(0.1, max(0.0, end - time.monotonic())))
            if time.monotonic() >= end:
                break
        return nothing
    done = lead.begun.set
    state, session = kw["state"], kw.get("session")
    inner = state.get("on_delta")

    def delta(d):
        done()
        if inner:
            inner(d)
    state["on_delta"] = delta               # a streaming driver: the first piece of its reply
    if session is not None:                 # a driver that does not stream: the reply's log event
        before = session.listener

        def heard(event):
            if event.get("type") == "assistant":
                done()
            if before:
                before(event)
        session.listener = heard
    return done


def _child_session(ctx: Context, task: str, kind: str, agent: str):
    """The child's own session, next to its parent's (docs/designs/child-sessions.md): the app
    lists it under the same workspace. n counts children from 1 within the run. The parent's log
    names the child at once, so its view can link to it before the child ends."""
    from ..session import Session
    with _lock:
        n = ctx.state["delegate_count"] = ctx.state.get("delegate_count", 0) + 1
    session = Session.new(task, root=ctx.session.dir.parent, workdir=ctx.workdir, parent=ctx.session.id,
                          parent_n=n, kind=kind, agent=agent,
                          held=dict(getattr(ctx.session, "held", None) or {}),     # the person's secrets,
                          given=set(getattr(ctx.session, "given", None) or ()),  # as placeholders
                          context=str(getattr(ctx.session, "goal", "") or ""))
    ctx.session.append("child", session=session.id, n=n, goal=task[:200], kind=kind)
    return n, session


def _provider(ctx: Context, role: str):
    """The model for the child: a caller's own (tests) or cuse.toml's chain for the role."""
    make = ctx.state.get("provider_for")
    if make is not None:
        return make(role)
    from .. import llm
    return llm.provider(role, ctx.config)


def worktree(workdir, path, n: int, parent: str = "") -> tuple[str, str]:
    """A git worktree of `workdir` at <child session>/worktree on a new branch cuse/sub-<session>-<n>.
    Returns (folder, branch), or ("", why not). The branch stays after the child ends: the
    person (or the parent) merges it or deletes it."""
    import subprocess
    from pathlib import Path
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def git(*a):
        return subprocess.run(["git", "-C", str(workdir), *a], capture_output=True, text=True,
                              timeout=60, creationflags=flags)
    try:
        if git("rev-parse", "--is-inside-work-tree").stdout.strip() != "true":
            return "", "the working folder is not a git repository"
        branch = f"cuse/sub-{parent or Path(path).parent.parent.name}-{n}"
        folder = Path(path) / "worktree"
        done = git("worktree", "add", "-b", branch, str(folder), "HEAD")
    except (OSError, subprocess.SubprocessError) as e:
        return "", f"git could not be run: {e}"
    if done.returncode != 0:
        return "", (done.stderr or done.stdout).strip()[:300]
    return str(folder), branch


def prepare(args: dict, ctx: Context, limits: dict | None = None, kind: str = "delegate"):
    """Check a request for a child and build what loop.run needs. Returns a ToolResult (the
    refusal) or a dict: n, path, agent, role, sets, kwargs (for loop.run, without cancel/state
    extras the caller adds). `limits`: a budget the caller gives the child (tasks), lowered
    further by the definition's own."""
    if ctx.depth != 0:
        return ToolResult("A sub-agent cannot delegate; do the task yourself.", ok=False)
    task = str(args.get("task", "")).strip()
    sets = [str(s) for s in args.get("toolsets") or []]
    kind_of = str(args.get("type") or "").strip().lower()
    if kind_of and kind_of not in TYPES:
        return ToolResult(f"type must be one of: {', '.join(TYPES)}.", ok=False)
    if kind_of and str(args.get("agent") or "").strip():
        return ToolResult('Refused: give either "type" or "agent", not both (an agent has its own prompt '
                          "and tools).", ok=False)
    read_only = kind_of in ("explore", "plan")
    role = args.get("model") or ("helper" if kind_of == "explore" else "driver")
    if read_only and not sets:
        have = (ctx.state.get("family") or {}).get("toolsets")
        sets = [s for s in TYPE_SETS if have is None or s in have]
    agent, sc = None, None
    if str(args.get("agent") or "").strip():
        from .. import agentdefs
        defs, _ = agentdefs.load_all(ctx.config.root, ctx.workdir)
        agent = defs.get(str(args["agent"]).strip())
        if agent is None:
            return ToolResult(f"No agent {args['agent']!r}. The agents are: {', '.join(defs) or 'none'}.", ok=False)
        mine_sets = (ctx.state.get("family") or {}).get("toolsets") or set(TOOLSETS)
        sc = agentdefs.scope(agent, {s for s in mine_sets if s in TOOLSETS}, ctx.config.mode,
                             dict(ctx.config.limits))
        sets = [s for s in sc["toolsets"] if s in TOOLSETS] or sets
        role = agent.model if agent.model in ("helper", "driver", "strong") else "driver"
    if not task:
        return ToolResult("Say what the sub-agent should do and what it should report back.", ok=False)
    if not sets or any(s not in TOOLSETS for s in sets):
        return ToolResult(f"toolsets must be a non-empty list from: {', '.join(TOOLSETS)}.", ok=False)
    if role not in ("helper", "driver") and not (agent is not None and role == "strong"):
        return ToolResult('model must be "helper" or "driver".', ok=False)
    family = ctx.state.get("family") or {}
    mine = family.get("toolsets")
    if mine is not None and any(s not in mine for s in sets):
        # A child never gets more than its parent: a run without the browser has no child with one.
        return ToolResult(f"This run has only these toolsets to give: "
                          f"{', '.join(s for s in TOOLSETS if s in mine) or 'none'}.", ok=False)
    n, session = _child_session(ctx, task, kind, agent.name if agent is not None else "")
    path = session.dir
    config = dataclasses.replace(ctx.config, limits=dict(ctx.config.limits), effort=dict(ctx.config.effort),
                                 models=dict(ctx.config.models))
    config.limits["steps"] = _narrow(catalogue.get(ctx.config, "agents.child_steps"), config.limit("steps"))
    for k, v in (limits or {}).items():
        config.limits[k] = _narrow(v, config.limits.get(k, v))
    prompt, memory_on, own_agent = "", None, ""
    if agent is not None:
        config.mode = sc["mode"]
        if sc.get("mcp") is not None:       # only servers both the parent and the agent have
            config.mcp = {k: v for k, v in (ctx.config.mcp or {}).items() if k in sc["mcp"]}
        for k, v in sc["limits"].items():
            config.limits[k] = _narrow(v, config.limits.get(k, v))
        if agent.effort:
            config.effort["driver"] = agent.effort
        if ":" in agent.model and agent.level == "home":
            config.models["driver"] = [agent.model]
        prompt = f"[agent {agent.name}" + (", project agent" if agent.level == "project" else "") + f"]\n{agent.prompt}"
        memory_on = agent.memory != "none"
        if agent.memory == "own":
            own = config.root / "memory" / "agents" / f"{agent.name}.md"
            own_agent = agent.name
            if own.is_file():
                prompt += "\n\nYour own notes from earlier runs:\n" + own.read_text(encoding="utf-8")[:4000]
    extra = "\n\n".join(p for p in (family.get("extra", ""), prompt, CHILD_NOTE, TYPE_NOTES.get(kind_of, "")) if p)
    # A fresh state: nothing of the parent's browser link, plan or notes. Only a caller's own
    # model factory carries over, so a test's scripted child stays scripted.
    seed = {"provider_for": ctx.state["provider_for"]} if "provider_for" in ctx.state else {}
    from ..gate import person_texts
    seed["person_texts"] = person_texts(ctx)    # the gate trusts these words, not the task
    if ctx.state.get("bot_checks_auto"):        # captcha.md: the person's tick covers the children too
        seed["bot_checks_auto"] = True
    if agent is not None and sc["tools"]:
        seed["only_tools"] = sc["tools"]
    if read_only:                               # explore and plan: reads only (loop keeps the core tools)
        seed["only_tools"] = read_tool_names([*sets, "memory"])
    if own_agent:
        seed["memory_agent"] = own_agent
    if agent is not None:
        session.append("agent", name=agent.name, level=agent.level, path=agent.path)
    workdir, branch = ctx.workdir, ""
    if args.get("isolate") or (agent is not None and agent.isolate):
        folder, branch = worktree(ctx.workdir, path, n, parent=ctx.session.id)
        if not folder:
            return ToolResult(f"Could not give the sub-agent its own worktree: {branch}.", ok=False)
        from pathlib import Path
        workdir = Path(folder)
        extra += (f"\n\n[harness] You work in your own git worktree ({folder}, branch {branch}); "
                  "commit your changes there. Nothing you change touches the main working folder.")
        session.append("worktree", folder=folder, branch=branch)
    kwargs = dict(config=config, approver=ctx.approver, session=session,
                  toolsets=[*sets, "memory"], driver=_provider(ctx, role), gate=ctx.gate,
                  checker=family.get("checker"), strong=family.get("strong"),
                  helper=family.get("helper"), workdir=workdir,
                  extra=extra, depth=1, state=seed,
                  **({"memory": memory_on} if memory_on is not None else {}))
    return {"n": n, "path": path, "session_id": session.id, "agent": agent, "role": role, "sets": sets, "task": task, "kwargs": kwargs,
            "branch": branch}


def _narrow(value, current) -> int:
    """The tighter of two limits, where a limit of 0 (or less) is off: `value` when `current` is off."""
    return value if not current or current <= 0 else min(value, current)


def budget(ctx: Context, want: dict | None = None, held: dict | None = None):
    """What a child may spend: `want` or half of the starter's free tokens and seconds (left,
    less what running children `held`). A ToolResult refusal when nothing is free."""
    family = ctx.state.get("family") or {}
    if not family.get("left"):
        return {}
    left, held, want = family["left"](), held or {}, want or {}
    # A budget that is off (None, looser-limits.md) is not shared out: the child has none either.
    free = {k: left[k] - int(held.get(k, 0)) for k in ("tokens", "seconds") if left.get(k) is not None}
    if free and min(free.values()) <= 0:
        return ToolResult("Refused: no budget left to give a sub-agent (tokens or time). Finish with what you have.",
                          ok=False)
    return {k: max(1, min(int(want.get(k) or free[k] // 2), free[k])) for k in free}


# What a fork carries of the parent's gate memory (cache-forks.md, B2): only what restricts. The
# provenance store (so text read from a page is still known as such: the fork has that page in its
# history) and the hosts already refused for secrets. Never what widens: the person's "session"
# answers (gate_session, gate_folders, gate_sight_apps), the run's created files and started
# processes. Those are asked again, as for a fresh sub-agent.
FORK_CARRIES = ("provenance", "gate_secret_hosts")


def prepare_fork(args: dict, ctx: Context, limits: dict | None = None):
    """A forked child: a Session.fork of the parent's log up to just before the reply that holds
    this delegate call, so the child's first request is the parent's last one plus its task.
    Returns a ToolResult (the refusal) or the same dict as prepare()."""
    import copy
    if ctx.depth != 0:
        return ToolResult("A sub-agent cannot delegate; do the task yourself.", ok=False)
    task = str(args.get("task", "")).strip()
    if not task:
        return ToolResult("Say what the sub-agent should do and what it should report back.", ok=False)
    if str(args.get("type") or "").strip().lower() == "general" and str(args.get("agent") or "").strip():
        return ToolResult('Refused: give either "type" or "agent", not both.', ok=False)
    if str(args.get("agent") or "").strip() or (args.get("model") or "driver") != "driver":
        return ToolResult('A fork uses your own model, prompt and tools: leave out "agent" and "model", or '
                          'use context "fresh" for an agent or the helper model.', ok=False)
    family = ctx.state.get("family") or {}
    parent = family.get("run")
    replies = [e["seq"] for e in ctx.session.events() if e["type"] == "assistant"]
    if parent is None or not replies:
        return ToolResult('A fork is not possible here; use context "fresh".', ok=False)
    seed = {"provider_for": ctx.state["provider_for"]} if "provider_for" in ctx.state else {}
    from ..gate import person_texts
    seed["person_texts"] = person_texts(ctx)
    try:
        for key in FORK_CARRIES:
            if key in ctx.state:
                seed[key] = copy.deepcopy(ctx.state[key])   # copied: the child's records never flow back
    except Exception as e:              # a fork that cannot carry the parent's provenance does not start
        return ToolResult(f'A fork could not copy what this run has read ({type(e).__name__}); use context "fresh".',
                          ok=False)
    with _lock:
        n = ctx.state["delegate_count"] = ctx.state.get("delegate_count", 0) + 1
    session = ctx.session.fork(replies[-1] - 1, parent=ctx.session.id, parent_n=n, kind="fork", agent="")
    ctx.session.append("child", session=session.id, n=n, goal=task[:200], kind="fork")
    path = session.dir
    config = dataclasses.replace(ctx.config, limits=dict(ctx.config.limits), effort=dict(ctx.config.effort),
                                 models=dict(ctx.config.models))
    config.limits["steps"] = _narrow(catalogue.get(ctx.config, "agents.child_steps"), config.limit("steps"))
    for k, v in (limits or {}).items():
        config.limits[k] = _narrow(v, config.limits.get(k, v))
    workdir, branch = ctx.workdir, ""
    if args.get("isolate"):
        folder, branch = worktree(ctx.workdir, path, n, parent=ctx.session.id)
        if not folder:
            return ToolResult(f"Could not give the sub-agent its own worktree: {branch}.", ok=False)
        from pathlib import Path
        workdir = Path(folder)
        task += (f"\n\nYou work in your own git worktree ({folder}, branch {branch}); commit your changes "
                 "there. Nothing you change touches the main working folder.")
        session.append("worktree", folder=folder, branch=branch)
    kwargs = dict(config=config, approver=ctx.approver, session=session, toolsets=None,
                  driver=_provider(ctx, "driver"), gate=ctx.gate, checker=family.get("checker"),
                  strong=family.get("strong"), helper=family.get("helper"), workdir=workdir,
                  extra="", depth=1, state=seed, follow_up=task, fork_of=parent)
    return {"n": n, "path": path, "session_id": session.id, "agent": None, "role": "driver",
            "sets": sorted({t.toolset for t in parent.tools.values()}), "task": task, "kwargs": kwargs,
            "branch": branch}


def _background(args: dict, ctx: Context) -> ToolResult:
    """delegate(background=true): the child runs as a task (tasks.task_start). The call returns at
    once with the task id; the child's end reaches the parent's inbox as a message ("task N ended
    ... Read it with task_result(N)"), which loop.read_inbox shows before its next step."""
    if str(args.get("context") or "fresh") == "fork":
        return ToolResult('A background sub-agent starts fresh; use context "fresh", or wait for a fork.', ok=False)
    from .tasks import task_start
    got = task_start({k: v for k, v in args.items() if k not in ("background", "context")}, ctx)
    if got.ok and isinstance(got.data, dict) and "id" in got.data:
        got.text += f" Read the answer with task_result({got.data['id']}) once it has ended."
    return got


def delegate(args: dict, ctx: Context) -> ToolResult:
    if args.get("background"):
        return _background(args, ctx)
    slots = _slots(ctx)
    while not slots.acquire(timeout=0.2):           # a fourth waits; a stop ends the wait
        if ctx.cancel.is_set():
            return ToolResult("Not run: the run was stopped.", ok=False)
    try:
        if ctx.cancel.is_set():
            return ToolResult("Not run: the run was stopped.", ok=False)
        give = budget(ctx)
        if isinstance(give, ToolResult):
            return give
        fork = str(args.get("context") or "fresh") == "fork"
        child = prepare_fork(args, ctx, limits=give) if fork else prepare(args, ctx, limits=give)
        if isinstance(child, ToolResult):
            return child
        from .. import loop
        release = stagger_start(ctx, child, ctx.cancel) if not fork else (lambda: None)
        try:
            out = loop.run(child["task"], cancel=ctx.cancel, **child["kwargs"])
        finally:
            release()               # a child that failed before its first reply frees the others
    finally:
        slots.release()
    family = ctx.state.get("family") or {}
    if family.get("add"):
        family["add"](out.usage)
    n, path, agent = child["n"], child["path"], child["agent"]
    answer = out.answer.strip() or "(no answer: the sub-agent ended without one)"
    who = f" ({agent.name})" if agent is not None else (" (fork)" if fork else "")
    text = (f"Sub-agent {n}{who}: {out.status}, {out.steps} steps. Its log: {path}\n"
            + (f"Its work is on branch {child['branch']} (a worktree); merge it to keep it.\n" if child.get("branch") else "")
            + f"Answer:\n{answer}")
    return ToolResult(text, ok=out.status in ("done", "gave_up", "out_of_budget"),
                      data={"status": out.status, "steps": out.steps, "session": str(path),
                            "session_id": child["session_id"],
                            "usage": out.usage, "verified": out.verified})


register(Tool(
    name="delegate",
    description=("Hand a part of the goal to a sub-agent; only its answer comes back. For a side "
                 "question whose reading would flood your context, or independent parts that can run "
                 "at once (call it several times in one reply, up to three run together). Never for "
                 "one quick lookup. context: \"fresh\" (default) starts it clean with only the task, "
                 "for reading or searching that would fill your context; \"fork\" gives it this whole "
                 "conversation and your tools and model, for a side task that needs what you know "
                 "(each of its steps re-reads your context, so fresh is cheaper when the task stands "
                 "alone). toolsets (fresh): only ones you have yourself. model (fresh): helper (cheap) "
                 "or driver. agent (fresh): a name from the agents list in your first message to use "
                 "its own prompt and narrower scope, or \"\". type (fresh, not with agent): \"explore\" "
                 "(reads only, helper model, returns a short report with paths), \"plan\" (reads only, "
                 "returns a step plan) or \"general\" (default). background=true: it runs as a task; "
                 "this returns its task id at once, its end arrives as a message, then task_result(id)."),
    parameters=params({"task": {"type": "string",
                                "description": "What to do and exactly what to report back."},
                       "toolsets": {"type": "array", "items": {"type": "string", "enum": list(TOOLSETS)}},
                       "model": {"type": "string", "enum": ["helper", "driver"]},
                       "agent": {"type": "string", "description": "a defined agent's name, or \"\""},
                       "isolate": {"type": "boolean", "description": "true: its own git worktree and branch"},
                       "context": {"type": "string", "enum": ["fresh", "fork"]},
                       "type": {"type": "string", "enum": list(TYPES)},
                       "background": {"type": "boolean"}},
                      optional=("agent", "isolate", "context", "toolsets", "model", "type", "background")),
    run=delegate, toolset="agents", parallel_safe=True))
