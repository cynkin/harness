"""The agent loop: one model, one history, tools until the goal is verified done.

How to read this file: run() wires a Run together; Run.go() is the whole loop on one screen;
the methods after it are its parts, in the order a step uses them. The rules come from
docs/designs/harness.md, "The loop":

  - the model decides every move; code supplies facts and enforces limits;
  - the first call must be update_plan;
  - every call is checked (arguments, then the gate, then maybe the person) before it runs;
  - after an action that failed or changed nothing, the rest of that reply's actions are skipped;
  - stalls and budgets produce reminders, never a silent stop;
  - the run ends only through finish (checked by the verifier), the budget, a stop, or an error.

The person's hooks (cuse/hooks.py) run at run start, around each tool call, at finish and at
the end; a follow-up (run(..., follow_up=text)) carries a finished session on with a new request.
"""
from __future__ import annotations

import contextlib
import copy
import dataclasses
import difflib
import json
import os
import queue
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from agent import timing
from agent.native import stop as control_stop

from . import acceptance, awake, context, control_program, hooks, interrupt, island, platform_paths, prompts, review, typed, verify
from . import limits as catalogue
from .config import Config, load as load_config
from .session import Session
from .blocked import Blocker
from .read_streak import ReadStreak
from .sign_in_host import SignInHost
from .steps import STEP_TOOLS, Steps
from . import actions, jev_steps, resources, undo

OUTSIDE_SETS = {"web", "browser", "mcp", "app", "screen", "mail"}
from .tools import registry, stopped
from .tools.core import render_plan
from .types import Context, Decision, Tool, ToolCall, ToolResult, Usage
from .verify import ProviderError

DRIFT_EVERY = 25        # steps between asking the checker whether the work still serves the request
SAME_CORE = 3           # the same core call (a note, a plan) this many times running is a stall
MAX_SILENT = 3          # replies in a row without a tool call before the run gives up
MAX_REFUSALS = 2        # finish refusals sent back to the model; the next finish ends the run
MAX_ROUNDS = 2          # finishes the review or the code checks turn down; the second ends it doubted
SAME_VIEW = 4           # the same surface this many times in the recent window is a stall
UNCHANGED = 3           # this many actions in a row that changed nothing is a stall
ADVICE_WORDS = 120
RETRIES = 3             # a model call that could not reach any model is tried again this often
RETRY_WAIT = 30         # seconds between those tries
# A sub-agent cannot spawn its own, cannot ask the person, and leaves memory and skills alone.
NEVER_TOGETHER_SETS = {"core", "browser", "app", "screen", "shell"}
NEVER_TOGETHER = {"look", "ask_user", "finish", "update_plan", "note"}
NEVER_TOGETHER_PREFIX = ("browser_", "app_", "screen_", "clipboard_", "shell_", "bash_")
ALWAYS_TOGETHER = {"delegate", "task_start", "download"}



def may_run_together(tool: Tool, args: dict) -> bool:
    """May this call run beside neighbouring calls of the same reply (internal notes 4)?
    An explicit parallel_safe=False wins; browser, app, screen, clipboard and the core state tools
    share one surface and stay in order. Shell calls are not grouped for now: the live view and
    the gate's verdict reach a shell tool through one ctx.state slot (call_id, gate_last).
    Calls on the same path are split by Run.same_path, not here."""
    if tool.parallel_safe is False or tool.effect == "exec":
        return False
    if tool.parallel_safe is True:
        return True
    if tool.name in ALWAYS_TOGETHER:
        return True
    if tool.name in NEVER_TOGETHER or tool.name.startswith(NEVER_TOGETHER_PREFIX) \
            or tool.toolset in NEVER_TOGETHER_SETS:
        return False
    if tool.effect == "read":
        return True
    # A write to a path no other call of the group touches (Run.same_path checks that).
    return tool.toolset == "files" or (tool.effect == "write" and "path" in (tool.parameters.get("properties") or {}))


PLAN_TOOLS = {"update_plan", "note", "finish", "ask_user"}     # offered in plan mode besides the reading tools
PLAN_LINE = ('[harness] This run is in plan mode: only tools that read are offered. Read, make a plan, '
             'then finish with status "plan" and the plan as the answer; the person approves it before '
             'anything is changed.')
PARENT_ONLY = {"delegate", "ask_user", "remember", "memory_rewrite", "skill_save"}
# A note the person sent while the run works (the desktop app puts it in ctx.state["inbox"]).
PERSON_NOTE = "A note from the person, sent while you work (it may change or add to the task):\n{text}"


@dataclass
class Outcome:
    status: str             # done | doubted | gave_up | out_of_budget | stopped | error
    answer: str
    steps: int
    seconds: float
    usage: dict
    session_id: str
    verified: str = ""      # yes | unverified | doubted: <reason> | "" (not a checked finish)


def run(goal: str, *, config: Config | None = None, approver=None, session: Session | None = None,
        toolsets: Iterable[str] | None = None, driver=None,
        gate=None, checker=None, strong=None, helper=None,
        state: dict | None = None, cancel: threading.Event | None = None,
        workdir: Path | None = None, extra: str | None = None, memory: bool | None = None,
        depth: int = 0, follow_up: str | None = None, effort: str | None = None,
        reviewer=None, fork_of: "Run | None" = None, plan: bool | None = None,
        rounds: int | None = None) -> Outcome:
    """Run `goal` to an Outcome. Pass `session` (from Session.load) to resume a stopped run.

    `follow_up`, with `session`: the person's next request in the same conversation. It is
    appended as a user message and the loop runs again on the whole history; every budget
    (steps, seconds, tokens) is the turn's own, and the finish is judged against this request
    with the first goal as background. `goal` is then not used.

    `reviewer`: the model that reviews a finish (docs/designs/verification.md). Left None it is
    the checker role's chat models for a main run on cuse.toml's models (no driver handed in),
    unless [limits] review = 0; a test hands in its own or goes without, and then the finish has
    the one cheap check, as before.

    `effort` ("off" | "low" | "medium" | "high"): the driver's effort for this turn, over
    [models.driver] effort; recorded in the turn's user event (docs/designs/conversation.md).

    Toolsets: `toolsets` if given; else the driver provider's `toolsets` in cuse.toml, if it
    has some (a small local model gets fewer tools); else config.toolsets.

    The model roles default to cuse.toml's; tests and callers may hand in their own. `state`
    seeds ctx.state (the CLI puts its ask_user there), `cancel` lets another thread stop the
    run. `extra` follows the goal in the first message; left None it is memory (unless
    `memory`, or else config.memory, is off) and the skills index (only for a run that has
    skill_view), read once here. `depth` 1 is a sub-agent
    (tools/agents.py): it has no PARENT_ONLY tools and leaves the usage tally alone.
    `fork_of`, with `session` (a Session.fork of the parent's) and `follow_up` (the task): a
    forked sub-agent (cache-forks.md, B2). It keeps the parent's exact tools and tool list, so
    its first request extends the parent's last one; PARENT_ONLY calls are refused instead.

    `rounds`: None asks [limits] goal.rounds (or a resumed session's goal.json) whether this
    top-level request gets several rounds toward its goal (docs/designs/goal-rounds.md); 0 is
    one round, as cuse/rounds.py calls each round.
    """
    config = config or load_config()
    if rounds is None and depth == 0 and follow_up is None and fork_of is None:
        from . import rounds as goal_rounds
        n, start, spent = goal_rounds.planned(config, session)
        if n:
            return goal_rounds.pursue(
                goal, n, config=config, session=session, state=state, start=start, spent=spent,
                cancel=cancel, run_kw=dict(approver=approver, toolsets=toolsets, driver=driver, gate=gate,
                                           checker=checker, strong=strong, helper=helper, workdir=workdir,
                                           extra=extra, memory=memory, effort=effort, reviewer=reviewer,
                                           plan=plan))
    if not isinstance((state or {}).get("interrupt"), interrupt.Interrupt):
        # island.md, 1: one per task; a sub-agent has the one of the run that started it.
        parent = session.events()[0].get("parent") if depth and session is not None and session.events() else None
        state = {**(state or {}), "interrupt": interrupt.of(parent) or interrupt.Interrupt()}
    if depth == 0:
        from . import limits as catalogue
        catalogue.set_current(config)   # deep modules read limits.get(None, key) from this run's config
    if follow_up is not None and session is None:
        raise ValueError("a follow-up continues a session: pass session=")
    session = session or Session.new(goal, root=config.root / "runs" / "sessions", workdir=workdir or Path.cwd())
    if depth == 0 and follow_up is None and not any(e["type"] == "system" for e in session.events()):
        from .config import ignored_line
        if line := ignored_line(config):   # the project file tried to widen: said once, at run start
            session.append("project_settings", ignored=list(config.ignored), note=line)
        if getattr(config, "remote_problems", None):     # [[remote]] entries left out (remote-machines.md)
            session.append("remote_settings", problems=list(config.remote_problems))
    if depth == 0 and getattr(config, "profile", None) and follow_up is None             and not any(e["type"] == "profile" for e in session.events()):
        # One reviewed unit (platform.md, 7): what this session ran under, by name and hash.
        session.append("profile", **{k: config.profile[k] for k in ("name", "sha256", "level", "later")
                                     if k in config.profile})
    if depth == 0:
        # A broken organization policy file stops the run before its first step, with the
        # reason (platform.md, W16), instead of every call being refused one by one.
        from . import policy
        try:
            problem = policy.layers(config).problem
        except Exception as e:                  # an unreadable policy fails closed too
            problem = f"the policy could not be read, so nothing is run: {type(e).__name__}"
        if not problem:                         # a run job cuse cannot trust: fail closed (run-job.md)
            from . import runjob
            if runjob.ENABLED and runjob._job is None:
                runjob.enter()                  # the SDK and `cuse rpc` never called it: join now
            problem = runjob.run_refusal().rstrip(".")
        if problem:
            session.append("end", status="error", answer=problem[0].upper() + problem[1:] + ".",
                           steps=0, seconds=0, usage={}, verified="")
            return Outcome("error", problem, 0, 0.0, {}, session.id)
    if toolsets is None:                # the driver's profile (which includes its provider's)
        chain = config.chain("driver")
        toolsets = ((_from_llm("profile", chain[0], config) if chain else None) or {}).get("toolsets") \
            or config.driver_provider().get("toolsets") or None
    if depth == 0 and _media_attached(goal):
        # multimodal.md 3 (owner, 7 Dec): the media tools are off until the person attaches media.
        toolsets = set(toolsets or config.toolsets) | {"media"}
    own_models = driver is None
    if driver is None:
        from . import llm
        if depth == 0:
            llm.reset_usage()           # the cost in the outcome is this run's (and its children's)
        driver = llm.provider("driver", config)
        strong = strong or llm.provider("strong", config)
    if checker is None:
        checker = _from_llm("checker", config)
    if reviewer is None and own_models and depth == 0 and int(config.limit("review") or 0):
        try:
            reviewer = review.model(config, checker)
        except Exception:
            reviewer = None
    if gate is None:
        gate = _default_gate(config, checker)
    tools = {t.name: t for t in registry.tools_for(set(toolsets or config.toolsets) | {"core"})
             if depth == 0 or t.name not in PARENT_ONLY
             # an agent with its own memory (agentdefs memory = own) keeps notes in its own file
             or (t.name in ("remember", "memory_rewrite") and (state or {}).get("memory_agent"))}
    from . import limits as catalogue
    if not catalogue.value(config, "replay"):
        tools.pop("replay", None)       # [limits] replay = 0: lists, but no macros offered
    if jev_steps.mode(config) != "exec":
        tools.pop("plan_words", None)   # speed-screen.md 13 A: only with [driver] jev = "exec"
    # Machines the person listed in cuse.toml, reached over SSH (remote-machines.md): offered only
    # when one is listed and the run has the shell.
    if getattr(config, "remote", None):
        from .tools import remote
        tools.update({t.name: t for t in remote.offered(config, set(toolsets or config.toolsets))})
    # MCP servers' tools (docs/designs/mcp.md). A sub-agent cannot name "mcp" in its toolsets,
    # so at depth 1 it gets them when the configured toolsets have them, as the parent does.
    wants_mcp = "mcp" in set(toolsets or config.toolsets) or (depth > 0 and "mcp" in config.toolsets)
    if wants_mcp and getattr(config, "mcp", None):
        from . import mcp, monitor
        served, monitor_down = monitor.offered(config)
        if depth == 0:
            mcp.manager().new_run()     # a server given up on gets its tries again
        tools.update({t.name: t for t in mcp.tools(served)})
        if follow_up is None and depth == 0:
            for server, held in sorted(mcp.manager().held.items()):
                if held:                # a definition changed or appeared after approval: off
                    session.append("mcp", server=server, ok=True, held=sorted(held),
                                   note=f"held until you run: cuse mcp approve {server}")
        if follow_up is None and depth == 0:
            for server, info in sorted(mcp.status().items()):
                if server in served.mcp and not info["ok"]:
                    session.append("mcp", server=server, ok=False, error=info["error"])
            if monitor_down:
                session.append("mcp", server=monitor.NAME, ok=False, error=monitor_down)
    if fork_of is not None:             # the parent's own tools, parent-only ones included (refused in prepare)
        tools = dict(fork_of.tools)
    only = (state or {}).get("only_tools")
    if only:                            # an agent definition's allowlist, inside its tool sets
        tools = {n: t for n, t in tools.items() if n in only or t.toolset == "core"}
    if depth and (state or {}).get("team") is not None and fork_of is None:
        # A task started by task_start shares its lead's board (agents-next.md 2); never team_drop.
        from .tools.team import CHILD_TOOLS
        tools.update({n: registry.get(n) for n in CHILD_TOOLS if registry.get(n) is not None})
    notes_shown: set = set()           # app_notes.py (FF-062): the apps whose notes the model has
    if extra is None:
        from . import instructions, skills
        # Project instructions (F1) only at the start of a new run: a resume or a follow-up
        # already has its first message.
        fresh = follow_up is None and not any(e["type"] == "system" for e in session.events())
        rules = instructions.load(config.root, Path(workdir or Path.cwd())) if fresh else ""
        agents_line = ""
        if "delegate" in tools and depth == 0:
            from . import agentdefs
            defs, problems = agentdefs.load_all(config.root, Path(workdir or Path.cwd()))
            agents_line = agentdefs.listing(defs)
            for p in problems:
                session.append("agent_definition", ok=False, error=p)
        brief = f"This run's preset: {config.profile['brief']}" if fresh and config.profile.get("brief") else ""
        notes_on = fresh and depth == 0 and catalogue.get(config, "apps.notes")
        front = _front_app(tools) if notes_on else ""
        extra = "\n\n".join(p for p in (rules, brief, skills.extra(
            config.root, memory=config.memory if memory is None else memory,
            skills_index="skill_view" in tools, apps=[front] if front else (), shown=notes_shown,
            notes_cap=int(catalogue.get(config, "apps.notes_chars") or 0)), agents_line) if p)
    state = dict(state or {})
    if memory is False:
        state["no_procedures"] = True
    state.setdefault("app_notes_shown", notes_shown)
    if plan is not None:
        state["plan_mode"] = bool(plan)
    if state.get("plan_mode") and depth == 0 and fork_of is None:
        # Plan mode (internal notes, 5): the model is offered only the tools that read,
        # plus the plan, note, finish and ask_user. The tools themselves are not changed.
        tools = {n: t for n, t in tools.items() if t.effect == "read" or n in PLAN_TOOLS}
        if "finish" in tools:           # finish may say "plan" in this run only (a copy: the tool is shared)
            fin = copy.deepcopy(tools["finish"].parameters)
            fin["properties"]["status"]["enum"] = ["plan", "cannot"]
            tools["finish"] = dataclasses.replace(tools["finish"], parameters=fin)
        if follow_up is None and not any(e["type"] == "system" for e in session.events()):
            extra = "\n\n".join(p for p in ((extra or "").strip(), PLAN_LINE) if p)
    else:
        state.pop("plan_mode", None)
    ctx = Context(goal=session.goal or goal, session=session, workdir=Path(workdir or Path.cwd()),
                  config=config, cancel=cancel or threading.Event(), state=state,
                  gate=gate, approver=approver, depth=depth)
    if follow_up is not None:
        # The secrets in it are held before anything reads it: the acceptance helper, the advisor,
        # hooks and the log see placeholders (free-mode.md; review S3). A forked sub-agent's task
        # is a model's words: held out of the log, but never the person's.
        hold_it = getattr(session, "hold_model" if fork_of is not None else "hold_person", None)
        if callable(hold_it):
            follow_up = hold_it(follow_up)
        ctx.state["request"] = follow_up.strip()
    if fork_of is not None:
        ctx.state["forked"] = True
    run_ = Run(ctx, tools, driver=driver, checker=checker, strong=strong, helper=helper,
               follow_up=follow_up, reviewer=reviewer if depth == 0 else None)
    if fork_of is not None:             # byte-identical tool list: the cached prefix holds
        run_.schemas = [dict(s) for s in fork_of.schemas]
        run_.offered = list(fork_of.offered)
        run_.lazy = fork_of.lazy
        for name in ("stub_mode", "stubbed"):     # B3's fixed-list state, when present
            if hasattr(fork_of, name):
                setattr(run_, name, getattr(fork_of, name))
        if getattr(fork_of, "lazy", False) and "loader" in fork_of.ctx.state:
            ctx.state["loader"] = Loader(run_)
    if depth == 0:
        word = str(effort or "").lower()
        run_.effort = word if word in ("off", "low", "medium", "high") else \
            (config.effort_of("driver") if hasattr(config, "effort_of") else None)
    if "delegate" in tools:
        # What delegate hands a child: the same judges and first-message extra, and a way back
        # for the child's tokens and cost.
        ctx.state["family"] = {"checker": checker, "strong": strong, "helper": helper,
                               "extra": extra, "add": run_.add_child, "left": run_.left,
                               "toolsets": {t.toolset for t in tools.values()},
                               "run": run_}          # a fork copies its history and tool list

    return run_.go(extra)


def context_report(session: Session, config: Config) -> dict:
    """What fills the context of a session (for /context): estimated tokens of the system
    prompt, the tool list (config.toolsets), the goal and first message, the rest of the
    history, and the tool results; their total; and limits.context_tokens."""
    messages = session.messages()
    tools = [t for t in registry.tools_for(set(config.toolsets) | {"core"}) if t.name not in registry.LOADERS]
    parts ={"system prompt": 0, "tool list": int(len(json.dumps(registry.schemas(tools))) / context.CHARS_PER_TOKEN),
             "goal and first message": 0, "history": 0, "tool results": 0}
    first = True
    for m in messages:
        if m["role"] == "system":
            key = "system prompt"
        elif m["role"] == "user" and first:
            key, first = "goal and first message", False
        else:
            key = "tool results" if m["role"] == "tool" else "history"
        parts[key] += context.estimate([m])
    out = {"parts": parts, "total": sum(parts.values()), "limit": config.limit("context_tokens")}
    out.update(context_figures(session, config, parts["tool list"]))
    return out


KINDS = ("system", "tools", "person", "reminders", "assistant", "tool_results", "summaries")


def context_figures(session: Session, config: Config, tool_tokens: int = 0) -> dict:
    """The context panel's figures (conversation.md, section 2): `limit` (the driver's), `used`
    and `by_kind` (estimates that add up to `used`), the cache figures from the real usage of
    the assistant events, compactions and what they saved, the five largest tool results, and
    what a compaction would cost in cache misses."""
    events = session.events()
    by_seq = {e["seq"]: e for e in events}
    summaries = {e.get("summary") for e in events if e["type"] == "compaction" and e.get("summary")}
    by_kind = dict.fromkeys(KINDS, 0)
    by_kind["tools"] = tool_tokens
    results, step = [], 0
    steps_at = {}
    for e in events:
        if e["type"] == "assistant":
            step += 1
        steps_at[e["seq"]] = step
    entries = session.entries()
    first_user = next((i for i, (_, m) in enumerate(entries) if m["role"] == "user"), len(entries))
    after_first = 0
    for i, (seq, m) in enumerate(entries):
        n = context.estimate([m])
        kind = by_seq.get(seq, {}).get("type")
        if m["role"] == "system":
            key = "system"
        elif m["role"] == "assistant":
            key = "assistant"
        elif m["role"] == "tool":
            key = "tool_results"
            if kind == "tool" and m.get("content") == by_seq[seq].get("content"):    # not a stub yet
                results.append({"seq": seq, "step": steps_at.get(seq, 0),
                                "tool": by_seq[seq].get("name", ""), "tokens": n})
        elif m.get("content") in summaries:
            key = "summaries"
        elif kind == "reminder":
            key = "reminders"
        else:
            key = "person"
        by_kind[key] += n
        if i > first_user:
            after_first += n
    calls = [e for e in events if e["type"] == "assistant" and isinstance(e.get("usage"), dict)]
    turn_at = max((e["seq"] for e in events if e["type"] == "user" and e.get("follow_up")), default=-1)

    def hit(rows):
        prompt = sum(int(e["usage"].get("prompt") or 0) for e in rows)
        return round(sum(int(e["usage"].get("cached") or 0) for e in rows) / prompt, 3) if prompt else None

    last = calls[-1]["usage"] if calls else {}
    raw = Session(session.id, session.dir, [e for e in events if e["type"] != "compaction"]).messages()
    used = sum(by_kind.values())
    limit = context.window(config)      # as Run.context_limit: 0.8 of the smallest window
    from . import spend
    pinned_at = {seq: m for seq, m, real in session.rows() if real}     # not a summary sharing its seq
    pins = [{"seq": g[0], "seqs": g, "preview": context.preview(pinned_at.get(g[0]) or {}, 120),
             "tokens": context.estimate([pinned_at[s] for s in g if s in pinned_at])} for g in session.pins()]
    model = (config.chain("driver") or [""])[0]
    # Compaction rewrites everything after the goal message: the next call reads it uncached.
    usd = (_from_llm("cost", model, Usage(prompt=after_first)) or 0.0) \
        - (_from_llm("cost", model, Usage(prompt=after_first, cached=after_first)) or 0.0)
    driver = (config.providers.get(model.partition(":")[0]) or {}) if model else {}
    return {"limit": limit, "used": used, "by_kind": by_kind,
            "compact_at": catalogue.get(config, "context.compact_at_pct"),
            "threshold": context.threshold(config, limit),
            "pins": pins, "side_costs": spend.totals(session),
            "prompt_last_call": int(last.get("prompt") or 0) or None,
            "cached_last_call": round(last["cached"] / last["prompt"], 3) if last.get("prompt") else None,
            "cache_hit_turn": hit([e for e in calls if e["seq"] > turn_at]),
            "cache_hit_session": hit(calls),
            "compactions": {"count": sum(e["type"] == "compaction" for e in events),
                            "saved": max(0, context.estimate(raw) - context.estimate(session.messages()))},
            "largest": sorted(results, key=lambda r: -r["tokens"])[:5],
            "compact_cost": {"tokens": after_first, "usd": round(max(0.0, usd), 6)},
            "effort": config.effort_of("driver") if hasattr(config, "effort_of") else None,
            "effort_style": _from_llm("effort_style", driver) if driver else "none"}


def compact_now(session: Session, config: Config, keep: str = "", helper=None, run=None,
                pin: bool = True) -> dict:
    """Compact a session now (for /compact): stage 1's stubs, then the helper's summary of all
    but the newest messages; `keep` goes into the summarising instruction. With `keep` and `pin`,
    the helper first picks the messages `keep` names and they are pinned (compaction-next.md 3).
    The helper's calls are charged (spend.charge): to `run` when one is live, else as a `usage`
    event. Returns tokens before and after, the stage reached (0 for nothing), the pins added,
    `pins_left` when picks were left out because all pins may take at most half the threshold,
    and `pins_over` (the pins' tokens) when the pins alone are over the threshold."""
    from . import spend
    before = context.estimate(session.messages())
    helper = helper or _from_llm("provider", "helper", config)
    spent = {"usage": Usage(), "cost": 0.0}

    def count(usage, model=""):
        spent["usage"].add(usage)
        spent["cost"] += (_from_llm("cost", model, usage) or 0.0) if model else 0.0

    added = left = 0
    limit = context.threshold(config, run.context_limit() if run is not None else context.window(config))
    try:
        # A history no longer than context.keep has nothing a compaction would fold: no pin call.
        if keep.strip() and pin and len(session.entries()) > catalogue.get(config, "context.keep") + 2:
            chosen = context.choose_pins(session, helper, keep, count=count)
            chosen, left = context.cap_pins(session, chosen, limit // 2)
            event = context.pin(session, chosen, keep)
            added = len(event["groups"]) if event else 0
        event = context.compact(session, limit=0, helper=helper, keep=keep, count=count)
    finally:
        spend.charge(session, "compact", spent["usage"], spent["cost"], run=run)
    pinned = context.pinned_tokens(session)
    return {"before": before, "after": context.estimate(session.messages()),
            "stage": event["stage"] if event else 0, "pinned": added, "threshold": limit,
            **({"pins_left": left} if left else {}),
            **({"pins_over": pinned} if pinned > limit else {})}


def _app_of(hwnd) -> str:
    """The app (process name) of a window, "" when it cannot be told (not Windows, no window, or the
    person has Control stopped: then no window is read)."""
    if not hwnd or control_stop.now():
        return ""
    try:
        from .tools import app as _app
        return _app.DESKTOP.app_of(int(hwnd)) if _app.DESKTOP is not None else ""
    except Exception:  # noqa: BLE001  (a window gone or a desktop that cannot be read: no notes)
        return ""


def _front_app(tools) -> str:
    """The app of the window in front when a run that works apps or the screen starts; "" while the
    person has Control stopped."""
    if not any(getattr(t, "toolset", "") in ("app", "screen") for t in tools.values()) or control_stop.now():
        return ""
    try:
        from .tools import app as _app
        return _app_of(_app.DESKTOP.foreground()) if _app.DESKTOP is not None else ""
    except Exception:  # noqa: BLE001
        return ""


def open_address(url) -> str:
    """A web address as the open-again guard compares it (FF-026): https when no scheme is given
    (as browser.address), scheme and host in lower case, the fragment and one trailing slash
    dropped. "" for no address."""
    import re
    from urllib.parse import urlsplit, urlunsplit
    url = str(url or "").strip()
    if not url:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)", url):
        url = "https://" + url
    try:
        u = urlsplit(url)
    except ValueError:
        return url
    path = u.path[:-1] if u.path.endswith("/") and not u.path.endswith("//") else u.path
    return urlunsplit((u.scheme.lower(), u.netloc.lower(), path, u.query, ""))


def _lim(run, key: str):
    """A catalogue limit for this run's config (None: off). A run without a config reads the
    current one, else the default."""
    return catalogue.get(getattr(getattr(run, "ctx", None), "config", None), key)


def replay_answer(result: str) -> str:
    """speed-screen.md 16: the harness's answer after a clean replay says what the window shows
    now (the TEXT part of the read at the end, OCR lines left out), so a goal that asks what
    something shows is answered; without such a part, the fixed sentence alone."""
    part = result.rsplit("\nTEXT\n", 1)
    if len(part) < 2:
        return prompts.REPLAY_ANSWER
    shown = []
    for line in part[1].splitlines():
        line = line.strip()
        if line.startswith(("READ ", "</data>", "This is the check")):
            break
        if line and not line.startswith("[ocr]") and line not in ("(no other text)",):
            shown.append(line)
    text = "\n".join(shown[:10])[:600]
    return prompts.REPLAY_ANSWER + (f"\nThe window shows now:\n{text}" if text else "")


class Run:
    """One run's moving parts. Everything the model sees goes through self.session first."""

    def __init__(self, ctx: Context, tools: dict[str, Tool], *, driver, checker, strong, helper,
                 follow_up: str | None = None, reviewer=None):
        control_program.warm(ctx.config)
        self.ctx, self.session, self.tools = ctx, ctx.session, tools
        self.adaptive = getattr(ctx.config, "adaptive", {})
        if self.adaptive.get("strategies"):
            from .strategy import Resolver
            ctx.state["resolver"] = Resolver(ctx)
            ctx.state["method_times"] = {}
            if "run_plan" in tools:
                desc = tools["run_plan"].description
                tools["run_plan"] = dataclasses.replace(tools["run_plan"], description=desc +
                    ' For equivalent reads use {"choose":[{"call":tool,"args":{...}},...],"expect":words}. '
                    'One available method will be selected. Never use alternatives to bypass a refusal.')
        self.follow_up = follow_up
        self.hooks: list[hooks.Hook] = []   # read at the start of go()
        # The driver's model profile (llm.profile): tier, calls, thinking, one call per reply.
        chain = ctx.config.chain("driver")
        self.profile = (_from_llm("profile", chain[0], ctx.config) if chain else None) or {}
        # A driver that can see gets the latest screenshot per surface (computer-use-next.md 2).
        from . import driver_images
        self.driver_sees = driver_images.wanted(self.profile, ctx.config)
        ctx.state["driver_sees"] = self.driver_sees
        # A profile or provider may cap tool results lower than [limits] (a small local model's window).
        self.result_chars = int(self.profile.get("result_chars") or ctx.config.driver_provider().get("result_chars")
                                or ctx.config.limit("result_chars"))
        if "run_code" in tools:         # run-code.md, section 6: on, a large model, and the sandbox here
            from . import code
            if not code.offered(ctx.config, self.profile):
                self.tools = tools = {n: t for n, t in tools.items() if n != "run_code"}
        self.calls_mode = None          # "constrained" once native calls came back empty twice
        self.empty_native = 0           # empty replies in a row from native Ollama calls
        self.think_next = False         # think = "plan": think on the next step (after a stall or refusal)
        self.effort: str | None = None  # the driver's effort this turn (run() sets it); None: the provider's
        # Shared with the app (runs.py): {"in_call": a model call is under way, "compact": keep
        # words of a compaction asked for while running, taken at the next hold()}.
        self.control = ctx.state.get("control") if isinstance(ctx.state.get("control"), dict) else {}
        # island.md: the person takes the PC and hands it back. What was asked at another count of
        # hits is stale: a call under way is dropped, a reply's calls are skipped.
        if not isinstance(ctx.state.get("interrupt"), interrupt.Interrupt):
            ctx.state["interrupt"] = interrupt.Interrupt()
        self.interrupt: interrupt.Interrupt = ctx.state["interrupt"]
        self.interrupt.headless = getattr(ctx.config, "headless", None) is True
        if ctx.state.get("hands") is not None:      # a sub-agent has its run's, with the interrupt
            self.interrupt.hands = ctx.state["hands"]
        if not ctx.depth:
            ctx.state["note_waiting"] = self.person_waiting     # for a sub-agent this run waits for (tools/agents.py)
        self.hits_seen = self.interrupt.hits
        self.back = False               # handed back, and no reply since: the island says so, not "Thinking"
        self.shown = False              # on the island (go)
        self.failed = (None, 0)         # (call and arguments, times in a row it failed)
        self.refused_turns = 0          # replies in a row whose every action was refused (FF-025)
        self.gate_refused: set = set()  # ids of this reply's calls the gate or the person refused
        self.reply_ran: set = set()     # ids of this reply's calls that ran
        self.prior_tokens = 0           # tokens the session spent before this follow-up
        self.driver, self.checker, self.strong, self.helper = driver, checker, strong, helper
        self.reviewer = reviewer        # None: no acceptance list and no review, the cheap check only
        self.rounds = 0                 # finishes the review or the code checks turned down
        self.turn_started = time.time() # files modified since then were written by this request's work
        # Lazy tool loading (local-harness.md section 3): the run may start with only the core
        # tools. A profile with max_tools (local): use_tools and tool_search append schemas, never
        # re-sort (a re-read of the local cache costs time, not money). A hosted profile: one fixed
        # list for the run, full schemas for core and a stub for every other tool; opening a set
        # only adds names to `offered` and puts the parameters in the result (cache-forks.md B3).
        # Off: use_tools and tool_search are not offered and the list is today's.
        full = [t for t in tools.values() if t.name not in registry.LOADERS]
        self.lazy = registry.lazy_wanted(full, self.profile, ctx.config.tool_loading(), ctx.config)
        if not self.lazy:
            self.tools = tools = {n: t for n, t in tools.items() if n not in registry.LOADERS}
        first = list(tools.values()) if not self.lazy else [t for t in tools.values() if t.toolset == "core"]
        self.offered: list[str] = [t.name for t in sorted(first, key=lambda t: t.name)]
        self.stubbed = bool(self.lazy and not self.profile.get("max_tools"))
        self.schemas = registry.schemas(first)
        if self.stubbed:
            rest = [t for t in tools.values() if t.toolset != "core"]
            self.schemas = sorted(self.schemas + registry.stub_schemas(rest), key=lambda s: s["function"]["name"])
        self.unoffered_calls: set[str] = set()      # call ids answered "open its set first"
        self.hinted: set[str] = set()               # tools whose first such answer was no stall
        if self.lazy:
            ctx.state["loader"] = Loader(self)
            for e in self.session.events():         # a resume or follow-up: the same list again
                if e["type"] == "tool" and e.get("ok") and e.get("name") in registry.LOADERS:
                    self.offer(list((e.get("data") or {}).get("added") or []))
        self.started = awake.clock()    # stops while the PC sleeps (keep-awake.md)
        self.wall_started = time.time()
        self.steps = 0                  # replies from the driver
        self.usage, self.calls = Usage(), 0     # this run's model calls, and its children's
        self.cost = 0.0                 # USD of this run's own model calls, and its children's
        self.unpriced: set[str] = set()  # hosted models with no known price, this run's and its children's
        self.prior_cost = 0.0           # side chats and /compact since the last run (compaction-next.md 2)
        if ctx.depth == 0:
            from . import spend
            prior, self.prior_cost = spend.pending(self.session)
            self.usage.add(prior)
            self.cost += self.prior_cost
            self.control["run"] = self  # a side chat or /compact while this runs is charged here
        self.children = 0               # sub-agents that ran
        self.tally = threading.Lock()   # children report from their own threads
        self.last_prompt = None         # (real prompt tokens, messages sent) of the last reply
        self.last_hit = 0.0             # the last reply's cached share of its prompt
        self.compacted_at = None        # the prompt size just after the last compaction
        self.over_limit_logged = False
        self.replan = False             # a compaction may have folded the plan away: show it again
        self.waited = False             # the last surface-free call was wait: a re-read is no repeat
        self.person_wait = 0.0          # seconds spent waiting on the person's approvals
        self.allowed_notes: dict[str, str] = {}     # call id -> the gate's note on an allowed call
        # Where a call's time went (bridge.md section 3): call id -> the gate's seconds, and the
        # tool's own split (waiting for the surface, building the observation).
        self.gate_seconds: dict[str, float] = {}
        self.splits: dict[str, dict] = {}
        # do_steps and replay (bridge.md section 3): each step goes through prepare and call_tool
        # below, as if sent alone. log_args: call id -> its arguments as the log keeps them (a
        # list holding a goal secret's text).
        self.log_args: dict[str, dict] = {}
        if any(n in tools for n in STEP_TOOLS):
            ctx.state["steps"] = Steps(self)
        self.last_decision: Decision | None = None   # the gate's decision on the call being prepared
        self.masked: set[str] = set()   # call ids whose `text` the log keeps as ••• (a goal secret)
        # FF-078 (cuse/typed.py): a typing call's arguments as given, for calls whose log copy hides
        # the typed text. Memory only; read by keep_replay, which needs the text to type again.
        self.typed_args: dict[str, dict] = {}
        self.pending: list[tuple[str, str]] = []    # reminders (kind, text) for the next call
        self.warned: set[str] = set()   # budgets already at 80%
        self.silent = 0                 # replies in a row without a tool call
        self.acted = 0                  # tool calls of this run that ran (run.text_finish: not on the first reply)
        self.refusals = 0               # finish calls the verifier turned down
        self.replay_finishing = False   # the finish being checked is the harness's own (replay_first)
        self.refused = ("", "")         # (answer, reason) of the last refused finish
        self.told_to_finish = False     # the "every step is done: finish" reminder went out
        self.done_since = None          # the step at which every plan step was first seen done
        self.verified = ""
        self.held_notes: list = []      # steering.md 2: the person's notes waiting for the plan step to end
        self.release_notes = False      # set when the plan step ends (update_plan) or "send now"
        self.planned = False
        self.lone_plans = 0             # replies in a row that held only update_plan
        self.allowed: set[tuple[str, str]] = set()   # (tool, kind) the person allowed for the session
        # Stall detection: facts about the surface, never a judgement of the plan.
        self.signature = None           # fingerprint of the surface after the latest call
        self.tried: set[tuple] = set()  # (call, args, signature) since the last stall
        self.views: deque = deque(maxlen=10)
        self.unchanged = 0
        self.stall = ""                 # what was seen in this reply, if anything
        self.stalls = 0
        self.stall_command = False      # the stall is a command that keeps failing, not a page or window
        self.blocker = Blocker()        # stalls with nothing new achieved in between
        self.reads = ReadStreak()       # replies in a row that only read
        self.sign_in_host = SignInHost()             # sign-in pages at an address only like the named one
        self.core_same: tuple = (None, 0)            # (core call and args, times running)
        # FF-026, FF-027 (internal notes): repeats the exact-arguments key misses. Memory only;
        # a typed text is kept as its hash, never as the text.
        self.opened: dict[str, float] = {}          # browser_open address, normalised -> when
        self.typed_seen: dict[str, int] = {}        # sha256 of a typed text -> times typed
        self.last_steps: deque = deque(maxlen=10)   # one line per call, for the strong model
        self.prompt_blocked = ""        # a prompt hook's reason, when it stopped the request
        if ctx.approver is not None and not isinstance(ctx.approver, _HookedApprover):
            ctx.approver = _HookedApprover(ctx.approver, self)
        asker = ctx.state.get("ask_user")
        if callable(asker) and not getattr(asker, "_warmed", False):     # cache.md, 2: a question waits too
            def warmed_ask(*a, **k):
                self.hook("question", text=str(a[0] if a else k.get("question", "")))
                with self.asking():
                    return asker(*a, **k)
            warmed_ask._warmed = True
            ctx.state["ask_user"] = warmed_ask
        # Long work (bridge.md, 2): actions that cannot be repeated are journalled before they
        # run; the plan's steps are milestones with a share of the step budget and a ladder.
        from . import milestones
        self.actions = actions.Actions(ctx)
        self.journal = self.actions.book
        self.journal_keys = self.actions.keys
        self.progress = milestones.Progress.load(self.session.dir, int(ctx.config.limit("steps") or 60))
        self.unsaved_said = False       # the note that its file could not be written went out
        # Provenance (core-next.md, B): where each result's text came from, for the gate's
        # from_content check. A sub-agent shares its parent's store (the same ctx.state key).
        if (getattr(ctx.config, "desktop", None) or {}).get("own") == "on" and ctx.depth == 0:
            from .tools import app as app_tools
            why = app_tools.use_own_desktop(ctx.config.desktop)
            self.own_desktop = not why
            if why:
                self.session.append("note", text=f"cuse's own desktop could not be made ({why}); apps open on yours")
        if (getattr(ctx.config, "desktop", None) or {}).get("handover") == "on":
            # The app layer's real input asks whose turn it is, as the screen tools do.
            from agent import primitives
            from .tools.screen import _turn
            primitives.TURN = lambda: (lambda r: r.text if r is not None else "")(_turn(ctx))
        if ctx.depth == 0 and {"screen", "app"} & set(getattr(ctx.config, "toolsets", None) or []):
            from . import takeover
            takeover.start(ctx.config)      # the edges lit while cuse has the mouse and keyboard
        from . import provenance
        if not isinstance(ctx.state.get("provenance"), provenance.Store):
            ctx.state["provenance"] = provenance.Store()

    # ---- the loop ---------------------------------------------------------------------------

    def go(self, extra: str = "") -> Outcome:
        """The run, with the PC kept from idle-sleeping meanwhile (keep-awake.md; [limits]
        keep_awake = 0 turns that off)."""
        from . import limits as catalogue
        interrupt.begin(self.session.id, self.interrupt)
        self.shown = self.ctx.depth == 0 and island.wanted(self.ctx.config)
        if self.shown:                  # never waited for: with no island the run is as before
            scheduled = any(e.get("scheduled") for e in self.session.events()[:1])
            island.join(self.session.id, self.shown_words(self.ctx.state.get("request") or self.session.goal), self.interrupt,
                        self.ctx.state.setdefault("inbox", queue.Queue()), stop=self.stop_command,
                        source="schedule" if scheduled else self.ctx.state.get("started_from") or "cli",
                        headless=(self.ctx.config.browser or {}).get("use") == "headless",
                        key=str((self.ctx.config.desktop or {}).get("handover_key") or ""))
        ended = None
        try:
            with awake.hold(bool(int(catalogue.value(self.ctx.config, "keep_awake") or 0))), \
                    control_stop.working_for(self.interrupt.hands):
                try:
                    ended = self._go(extra)
                    return ended
                except BaseException:   # not one of the loop's own ends: the caller hears of it, but
                    self.release()      # no browser, command or window of this run stays behind
                    raise
        finally:
            interrupt.end(self.session.id)
            if self.shown:
                if ended is None:
                    island.leave(self.session.id, "error")
                else:
                    island.leave(self.session.id, ended.status, self.shown_words(ended.answer), ended.seconds)

    def on_island(self, state: str, now: str = "") -> None:
        if self.shown:
            island.say(self.session.id, state, now=self.shown_words(now), command=self.command())

    def shown_words(self, text: str) -> str:
        """`text` as the log would have it: a secret of the person's is its placeholder (held.py)."""
        from .held import scrub
        for secret in self.ctx.state.get("secrets") or ():
            text = text.replace(secret, "•••") if secret else text
        return scrub(text, getattr(self.session, "held", None))

    def running_command(self):
        """The newest command still running in the background, or None."""
        jobs = list((self.ctx.state.get("shells") or {}).values())
        return next((j for j in reversed(jobs) if getattr(j, "proc", None) and j.proc.poll() is None), None)

    def command(self) -> dict | None:
        """It, for the island: its first line and when it began."""
        job = self.running_command()
        if job is None:
            return None
        if getattr(job, "began", None) is None:         # once: the same words are not said twice
            job.began = round(time.time() - (time.monotonic() - job.started))
        return {"text": self.shown_words(job.command.strip().split("\n")[0][:200]), "since": job.began}

    def stop_command(self) -> None:
        """The person stopped it from the island."""
        if job := self.running_command():
            job.stop_by_person()

    def interrupted(self) -> bool:
        """The person has the PC, or had it since the model was last asked."""
        return self.interrupt.held or self.interrupt.hits != self.hits_seen

    def _go(self, extra: str = "") -> Outcome:
        try:
            self.hooks = hooks.load(self.ctx.config)
        except hooks.HookError as e:    # a bad entry is reported, never skipped
            return self.end("error", str(e))
        try:
            self.begin(extra)
            if self.prompt_blocked:
                return self.end("stopped", f"A hook stopped this request: {self.prompt_blocked}")
            if self.ctx.cancel.is_set():
                return self.end("stopped")
            if self.adaptive.get("procedures"):
                from . import procedures
                ended = procedures.replay(self)
            else:
                ended = self.replay_first()
            if ended:
                return ended
            if getattr(self, "_replayed_at", None) is None:
                self.opening_read()
            while True:
                self.ready()
                if self.ctx.cancel.is_set():
                    return self.end("stopped")
                waiting = self.ctx.state.get("note_waiting") if self.ctx.depth and self.back else None
                if waiting and waiting():           # island.md, 1: the change is for the run that waits for this one
                    return self.end("gave_up", prompts.CHILD_TAKEN)
                self.compact_asked()
                spent = self.budget()
                if spent:
                    return self.out_of_budget(spent)
                self.compact()
                if self.adaptive.get("strategies"):
                    from . import observation
                    observation.refresh(self)
                taken = jev_steps.before_driver(self)   # speed-screen.md 13: Jev's turn, when it is sure
                if taken is True:
                    continue
                if taken is not None:
                    return taken
                early = self.early_start()          # FF-018: the done check beside the reply
                reply = self.ask()
                if reply is None:                   # stopped while the model was answering
                    return self.end("stopped")
                if early is not None:
                    ended = self.early_end(early, reply)
                    if isinstance(ended, Outcome):
                        return ended
                    if ended:                       # the reply was dropped; a finish hook said no
                        continue
                if not reply.tool_calls:
                    tried = self.text_finish(reply)
                    if isinstance(tried, Outcome):
                        return tried
                    self.silent += 1
                    if self.silent >= _lim(self, "run.max_silent"):
                        self.round_end("silent")    # goal-rounds.md: another round may help
                        return self.end("gave_up", reply.content)
                    if tried is not None:           # the finish check's refusal, as a refused finish says it
                        self.reads.reset()
                        self.remind("finish", tried.text)
                    else:
                        self.remind("no_tool", self.no_call_reminder(reply))
                    continue
                self.silent = 0
                self.reads.start()
                ended = self.act(reply.tool_calls)
                if ended:
                    return ended
                self.plan_alone(reply.tool_calls)
                self.only_reading()
                self.review()
        except KeyboardInterrupt:
            self.ctx.cancel.set()
            return self.end("stopped")
        except ProviderError as e:
            return self.end("error", f"No model could be reached: {e}")

    def hold(self) -> None:
        """The app's Pause, or the person has the PC (island.md): wait meanwhile (or until a stop).
        Called at the top of a step and again before a reply's first tool runs. Paused time is not
        run time."""
        pause = self.ctx.state.get("pause")
        taken = self.interrupt.held
        if taken or pause is not None and pause.is_set():
            paused_at = awake.clock()
            if taken:                   # the app's Pause logs its own
                self.session.append("pause", on=True, taken=True)
            with self.warming():
                while not self.ctx.cancel.is_set():
                    if self.interrupt.held:
                        if self.shown:          # a command may end, or be stopped, meanwhile
                            island.say(self.session.id, command=self.command())
                        self.interrupt.wait(0.1)        # returns at the hand-back, not after it
                    elif pause is not None and pause.is_set():
                        self.ctx.cancel.wait(0.1)
                    else:
                        break
            if taken:
                self.session.append("pause", on=False, taken=True)
            self.started += awake.clock() - paused_at

    def ready(self) -> None:
        """hold(); what is asked from here on is asked of the PC as the person left it."""
        while True:
            self.hold()
            self.back = self.back or self.interrupt.hits != self.hits_seen
            self.hits_seen = self.interrupt.hits
            if not self.interrupt.held or self.ctx.cancel.is_set():
                return

    # ---- the cache warmer (cache.md, 2): off unless [limits] cache.warm_seconds is set

    WARM_HOSTS = ("openai.com", "anthropic.com")

    def warm_ok(self) -> bool:
        """Does this run's driver keep a cache that lapses in minutes, and is the warmer on?"""
        if not _lim(self, "cache.warm_seconds") or self.ctx.depth:
            return False
        from urllib.parse import urlsplit
        p = self.ctx.config.driver_provider()
        if p.get("warm") is not None:                       # the provider's own say wins
            return bool(p.get("warm"))
        host = (urlsplit(str(p.get("url") or "")).hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in self.WARM_HOSTS)

    def warming(self):
        """While the run waits (an approval, a question, a pause): ping the prefix before the
        provider's cache lapses. A no-op context when the warmer is off or not worth it."""
        import contextlib
        if not self.warm_ok() or not self.last_prompt or self.last_prompt[0] < _lim(self, "cache.warm_min_tokens"):
            return contextlib.nullcontext()
        stop = threading.Event()
        every = float(_lim(self, "cache.warm_seconds"))
        most = int(_lim(self, "cache.warm_max") or 0)

        def warm():
            for _ in range(most):
                if stop.wait(every) or self.ctx.cancel.is_set():
                    return
                try:
                    messages = self.session.messages()
                    reply = self.driver.chat(messages, self.schemas, max_tokens=1)
                    self.count(reply.usage, getattr(reply, "model", "") or "")
                    self.session.append("cache_warm", prompt=reply.usage.prompt, cached=reply.usage.cached)
                except Exception as e:                       # a failed ping only costs the warmth
                    self.session.append("cache_warm", error=type(e).__name__)
                    return

        @contextlib.contextmanager
        def ctx():
            t = threading.Thread(target=warm, daemon=True, name="cuse-cache-warm")
            t.start()
            try:
                yield
            finally:
                stop.set()
        return ctx()

    @contextlib.contextmanager
    def asking(self):
        """While the person is asked something: the prompt cache kept warm (cache.md, 2), the island saying so."""
        self.on_island("needs_you")
        try:
            with self.warming():
                yield
        finally:
            self.on_island("working")

    def compact_asked(self) -> None:
        """"Compact now" pressed in the app while the run was going: done here, at the top of
        a step, when no call is waiting for its results (conversation.md, section 2)."""
        if "compact" in self.control:
            keep = str(self.control.pop("compact") or "")
            pin = not self.control.pop("compact_nopin", False)     # the milestone compaction does not pin
            try:
                r = compact_now(self.session, self.ctx.config, keep=keep, helper=self.helper, run=self, pin=pin)
                if r.get("pins_left"):
                    self.session.append("compaction_short", limit=r["threshold"],
                                        note=f"{r['pins_left']} picks not pinned: pins may take at most half the threshold")
                if r.get("pins_over"):
                    self.session.append("compaction_short", tokens=r["pins_over"], limit=r["threshold"],
                                        note="pinned messages alone are over the threshold; the rest was compacted")
            except Exception as e:      # the run goes on uncompacted; the log says why
                self.session.append("compaction_short", note=f"compact now failed: {type(e).__name__}")
            self.last_prompt = None
            self.compacted_at = context.estimate(self.session.messages())

    # ---- start --------------------------------------------------------------------------------

    def bot_checks(self) -> bool:
        """The agent may solve bot checks in this run (internal notes). Locks are read
        only when it is on."""
        from . import bot_checks
        state, switch = self.ctx.state, bot_checks.switch_on(self.ctx.config)
        if not (switch or state.get("bot_checks_auto")):
            return False
        return bot_checks.may_solve(state, switch, bot_checks.org_locks()) == ""

    def say_policy(self) -> None:
        """Free mode is loud (free-mode.md): at a run's start, one event says it is on, which
        kinds are relaxed and whether a defence is off. Nothing when nothing is."""
        from . import policy
        try:
            lines = policy.settings(getattr(self.ctx.config, "policy_path", None)).lines()
        except Exception:               # noqa: BLE001  (a line that cannot be made never stops a run)
            lines = []
        if lines:
            self.session.append("policy", note=" ".join(lines),
                                free=policy.settings(getattr(self.ctx.config, "policy_path", None)).free)

    def opening_look(self) -> str:
        """The open windows for the first message of a main run that is offered app_list
        (speed-screen.md part 3): every measured window run spent its first reply on that list.
        Through the gate like a call; "" when it is off, refused or fails."""
        tool = self.tools.get("app_list")
        if self.ctx.depth or tool is None or "app_list" not in self.offered \
                or not catalogue.get(self.ctx.config, "steps.opening_look"):
            return ""
        try:
            if isinstance(self.permit(tool, {}), ToolResult):
                return ""
            result = tool.run({}, self.ctx)
        except Exception:
            return ""
        if not result.ok or not result.text.strip():
            return ""
        self._opening_listing = result.text
        return ("[harness] The open windows now, as app_list gives them (use their numbers):\n"
                + prompts.wrap(result.text.strip()))

    def begin(self, extra: str) -> None:
        """A new run writes the fixed prefix; a resumed one gets its plan and notes back; a
        follow-up gets them too, then the person's new request at the end of the history (the
        prefix is untouched, so it still caches) and must plan again for it."""
        events = self.session.events()
        if not any(e["type"] == "system" for e in events):
            if self.lazy and self.set_names():
                sets = "; ".join(f"{s} — {registry.SET_LINES[s]}" for s in self.set_names())
                extra = "\n\n".join(p for p in (extra.strip(), prompts.TOOL_SETS.format(sets=sets)) if p)
            solve = self.bot_checks()
            if solve:
                from . import bot_checks
                extra = "\n\n".join(p for p in (extra.strip(), bot_checks.PROMPT) if p)
            if self.ctx.depth == 0:
                self.say_policy()
            look = self.opening_look()
            if look:
                extra = "\n\n".join(p for p in (extra.strip(), look) if p)
            self.session.append("system", content=prompts.system(self.ctx.config))
            if solve:
                self.session.append("bot_checks", on=True)
            self.session.append("user", content=prompts.goal_message(self.ctx.goal, extra, str(self.ctx.workdir)),
                                turn=1, **({"effort": self.effort} if self.effort else {}))
            trigger = self.ctx.state.get("trigger_data")
            if trigger:                 # automations.md step 2: a webhook's body or a mail, outside data
                self.remind("trigger", str(trigger))
                store = self.ctx.state.get("provenance")
                if store is not None:
                    try:
                        store.saw("outside", str(trigger), step=0, where="what set off this automation")
                    except Exception:
                        pass
            handed = self.ctx.state.get("goal_fresh")
            if handed:                  # agents-next.md 3: a fresh round of a goal, handed the last answer
                k, n, last, answer = handed[:4]
                self.remind("goal_round", prompts.GOAL_FRESH.format(round=k, rounds=n, last=last or "short of the goal",
                                                                    answer=answer or "(no answer)"))
            self.session_hook("session_start", source="startup")
            self.hook("run_start")
            self.prompt_hook(self.ctx.goal)
            self.accept(self.ctx.goal, 1)
            return
        for e in events:
            if e["type"] == "tool" and e.get("ok") and e.get("name") == "update_plan":
                self.ctx.state["plan"] = [dict(s) for s in e["args"]["steps"]]
                self.planned = True
            elif e["type"] == "tool" and e.get("ok") and e.get("name") == "note":
                self.ctx.state.setdefault("notes", []).append(e["args"]["text"])
        if self.follow_up is not None and self.ctx.state.get("forked"):
            # A forked sub-agent (cache-forks.md, B2): the task follows the parent's history. It is
            # the parent model's words, not the person's, so the gate does not trust it as theirs.
            turn = 2 + sum(1 for e in events if e["type"] == "user" and e.get("follow_up"))
            self.ctx.state["plan"] = []
            self.session.append("user", content=prompts.FORK_TASK.format(task=self.follow_up.strip()),
                                from_person=False, follow_up=True, fork_task=True, turn=turn,
                                request=self.follow_up.strip())
            self.planned = False
            self.hook("run_start")
            self.accept(self.follow_up.strip(), turn, background=self.ctx.goal)
            return
        if self.durable():
            self.replay_cut()
        unsettled = self.journal.unsettled()
        if unsettled:
            self.remind("journal", "These actions may already have happened. Check each before retrying "
                        "and ask the person if you cannot tell:\n"
                        + "\n".join(f"- {e.get('what')}" for e in unsettled))
        if self.follow_up is not None:
            # A turn's limits are its own (conversation.md, 1): no tokens carried from earlier turns.
            turn = 2 + sum(1 for e in events if e["type"] == "user" and e.get("follow_up"))
            old = [dict(s, status="done") for s in self.ctx.state.get("plan") or []]
            self.session.append("user", content=prompts.follow_up_message(self.follow_up, render_plan(old) if old else ""),
                                from_person=True, follow_up=True, turn=turn, request=self.follow_up.strip(),
                                **({"effort": self.effort} if self.effort else {}),
                                # sent from a paired phone: the person's, but it names no place (gate.person_texts)
                                **({"from_phone": True} if self.ctx.state.get("follow_up_from_phone") else {}))
            self.planned = False        # a new request gets its own plan
            self.session_hook("session_start", source="follow_up")
            self.hook("run_start")
            self.prompt_hook(self.follow_up.strip())
            self.accept(self.follow_up.strip(), turn, background=self.ctx.goal)
            return
        self.remind("resumed", prompts.RESUMED)
        goal_round = self.ctx.state.get("goal_round")
        if goal_round:                  # goal-rounds.md: a later round of the same goal
            k, n, last = goal_round
            self.remind("goal_round", prompts.GOAL_ROUND.format(round=k, rounds=n, last=last or "short of the goal"))
        self.session_hook("session_start", source="resume")
        point = self.progress.resume_point()
        if point["records"] or point["next"]:
            # Carry on from the last closed milestone (bridge.md 2, Resume), not from the top.
            self.remind("milestones", "Where the work stood:\n" + "\n".join(point["records"])
                        + (f"\nNext: milestone {point['next']}: {point['next_text']} ({point['left']} left). "
                           "Do not redo the closed ones." if point["next"] else ""))

    def accept(self, request: str, turn: int, background: str = "") -> None:
        """The acceptance list (verification.md, 1): one helper call before the first step, kept
        in the session's acceptance.json with the checkpoint of the files it says must not change,
        and shown to the driver. Only when a reviewer will judge the finish."""
        if self.reviewer is None:
            return
        helper = self.helper or _from_llm("provider", "helper", self.ctx.config)
        entry = acceptance.make(request, helper, background=background)
        if entry is None:
            self.session.append("acceptance", turn=turn, lines=[], note="the helper gave no acceptance list")
            return
        # Only names that look like files: a "path" made of a phrase would refuse every finish.
        for key in ("unchanged", "exists"):
            entry[key] = [p for p in entry[key] if Path(p).suffix]
        entry["outputs"] = [o for o in entry["outputs"] if Path(o["path"]).suffix]
        doc = acceptance.add(self.session.dir, entry, turn=turn, request=request, workdir=self.ctx.workdir)
        self.session.append("acceptance", turn=turn, **entry)
        self.remind("acceptance", acceptance.render(doc))

    # ---- before each model call --------------------------------------------------------------

    def budget(self) -> str:
        """The name of a used-up budget, or "". Queues the 80% warning once per budget.
        A cap of 0 is off (looser-limits.md). Tokens are new tokens: cache hits do not count.
        One guard is always on: when cost cannot stop the run (no cap, or nothing is priced),
        the token budget applies, at its default if it was set to 0."""
        from . import limits as catalogue
        limit = self.ctx.config.limit
        new_tokens = self.usage.prompt - self.usage.cached + self.usage.completion
        used = {"steps": (self.steps, limit("steps")),
                "seconds": (int(awake.clock() - self.started - getattr(self, "person_wait", 0.0)), limit("seconds")),
                "tokens": (new_tokens, limit("tokens"))}
        by = self.ctx.config.limit_by()
        cost_cap = self.ctx.config.cost_cap() if by in ("cost", "both") else 0
        # Before the first call: assume priced. One call nobody can price ends that for good, whatever
        # the priced ones (a helper, a paid tool) cost: only the token limit can hold its spend.
        priced = (self.cost > 0 or self.usage.prompt == 0) and not getattr(self, "unpriced", None)
        if cost_cap > 0:                            # "both": tokens and USD, whichever comes first
            used["cost"] = (round(self.cost, 4), cost_cap)
        if by == "cost" and cost_cap > 0 and priced:  # [limits] limit_by = "cost": USD caps, not tokens
            del used["tokens"]
        elif used["tokens"][1] <= 0 and not (cost_cap > 0 and priced):
            used["tokens"] = (new_tokens, catalogue.get_default("tokens"))
        for name, (n, cap) in used.items():
            if not cap or cap <= 0:
                continue
            if n >= cap:
                return name
            if n >= 0.8 * cap and name not in self.warned:
                self.warned.add(name)
                line = prompts.BUDGET_WARNING.format(used=n, cap=cap, name=name)
                full = self.context_full()
                if full > 60:           # O12: say how full the context is when it matters
                    line = line.replace(". Head", f"; context {full}% full. Head", 1)
                self.remind("budget", line)
        return ""

    def context_full(self) -> int:
        """How full the context is, in percent of context_limit()."""
        limit = self.context_limit()
        size = context.tokens(self.session.messages(), self.last_prompt)
        return int(100 * size / limit) if limit else 0

    def compact(self, force: int | None = None) -> None:
        """Shrink the history when the prompt has grown past limits.context_tokens, or past
        `force` tokens, ignoring the no-progress guard (the provider said it is too long).

        No-progress guard: the system prompt and tool schemas count too and no compaction
        shrinks them, so a history may not get back under the limit. Compacting again on the
        next step would rewrite the summary every step and throw the cache away each time; so
        after a compaction the next waits until the history has grown by a third of the limit.

        The limit is the threshold, context.compact_at_pct of the context size (compaction-next.md 1)."""
        limit = context.threshold(self.ctx.config, self.context_limit()) if force is None else force
        messages = self.session.messages()
        size = context.tokens(messages, self.last_prompt)
        # No early stubbing (looser-limits.md): the prefix is rewritten only when the context is
        # actually over its limit, since every rewrite sends what follows again at the miss price.
        if size <= limit:
            return
        if force is None and self.compacted_at is not None and size < self.compacted_at + limit // 3:
            return
        fixed = max(0, size - context.estimate(messages))     # what compaction cannot touch
        helper = self.helper or _from_llm("provider", "helper", self.ctx.config)
        said = self.hook("before_compact", tokens=size)
        from . import llm
        own = isinstance(self.driver, (llm.Chain, llm.Model))   # our providers cache the shared prefix
        if context.compact(self.session, limit=limit, helper=helper, tokens_now=size, count=self.count,
                           **({"driver": self.driver, "schemas": self.schemas} if own else {}),
                           **({"keep": said.keep} if said.keep else {})):
            self.last_prompt = None     # the real count is stale now
            self.replan = True
            self.hook("after_compact", tokens=context.estimate(self.session.messages()) + fixed)
        self.compacted_at = context.estimate(self.session.messages()) + fixed
        if self.compacted_at > limit and not self.over_limit_logged:
            self.over_limit_logged = True
            pinned = context.pinned_tokens(self.session)
            self.session.append("compaction_short", tokens=self.compacted_at, limit=limit,
                                note=("pinned messages alone are over the threshold; the rest was compacted"
                                      if pinned > limit else "cannot get under the limit; carrying on over it"),
                                **({"pinned": pinned} if pinned else {}))

    def context_limit(self) -> int:
        """limits.context_tokens, or less when the driver's window is smaller: 0.8 of it, the
        rest left for the tool list and the reply. A local model given more than its window
        silently drops the oldest part, which is the system prompt and the goal."""
        limit = self.ctx.config.limit("context_tokens")
        window = getattr(self.driver, "context_limit", None)
        try:
            window = window() if callable(window) else None
        except Exception:
            window = None
        if isinstance(window, (int, float)) and not isinstance(window, bool) and window > 0:
            limit = min(limit, int(0.8 * window))
        return limit

    def ask(self, tools: bool = True):
        """One driver call. Returns None if the run was stopped meanwhile: the reply is dropped
        and nothing of it enters the log. A model that cannot be reached (a network blip the
        chain's own retries did not outlast) is asked again, RETRIES times, RETRY_WAIT apart.
        A call the person interrupts is dropped and asked again after the hand-back (island.md)."""
        self.ready()
        if self.ctx.cancel.is_set():            # stopped while the person had the PC
            return None
        self.read_inbox()
        try:
            self.refresh_mcp()
        except Exception:                       # a server's trouble must not end the run
            pass
        self.flush()
        messages = self.session.messages()
        if getattr(self, "driver_sees", False):
            from . import driver_images
            messages = driver_images.attach(self.session.entries(), self.session._events, self.ctx.workdir)
        cap = self.ctx.config.limit("step_tokens") if tools else None     # O11: a step's reply is short
        # O1: the driver's reply streams (a stop closes it at once, so it stops paying); a
        # listener in ctx.state gets the pieces. Deltas never enter the log. Only our own
        # providers take these arguments; a provider's `stream = false` turns it off.
        from . import llm
        on_delta = self.ctx.state.get("on_delta") or (lambda d: None)
        drv = self.routed(messages) if tools else self.driver   # agents-next.md 4: a route hook
        adaptive_route = tools and self.adaptive.get("routing") and not any(h.on == "route" for h in self.hooks)
        if adaptive_route:
            from . import routing
        streams = isinstance(drv, (llm.Chain, llm.Model))
        extra = {}
        if streams and self.effort:     # the person's effort wins over the profile's plan
            extra["thinking"] = self.effort
        if streams and tools:
            if not self.effort and self.profile.get("think") == "plan":
                # Thinking where it pays: the first step, and the step after a stall or a refused finish.
                extra["thinking"] = self.steps == 0 or self.think_next
            if self.calls_mode:
                extra["calls"] = self.calls_mode
        think_next, self.think_next = self.think_next, False
        shrunk = False
        retries = _lim(self, "run.retries")
        attempt, tries = -1, retries + 1                    # a switch to constrained calls is no try
        while attempt + 1 < tries:
            attempt += 1
            try:
                self.control["in_call"] = True
                if not self.back:
                    self.on_island("working", "Thinking")
                drop = threading.Event()        # closes the stream of a call that is stopped or dropped
                if streams:
                    extra.update(cancel=drop, on_delta=lambda d, drop=drop: None if drop.is_set() else on_delta(d))
                reply = _wait(lambda: drv.chat(messages, self.schemas if tools else None,
                                                       max_tokens=cap, **extra), self.ctx.cancel, drop, self.interrupt, self.hits_seen)
                break
            except ProviderError as e:
                if adaptive_route:
                    routing.observe(self, drv, error=e)
                if not shrunk and overflow(e):
                    # The provider says the prompt is too long (looser-limits.md, section 5):
                    # compact once to half the limit, past the no-progress guard, and ask again.
                    shrunk = True
                    size = context.tokens(messages, self.last_prompt)
                    self.compact(force=self.context_limit() // 2)
                    messages = self.session.messages()
                    self.session.append("overflow", tokens=size, after=context.estimate(messages),
                                        error=str(e)[:300])
                    continue
                if getattr(e, "unreadable_calls", False) and tools and streams and self.calls_mode is None:
                    # Ollama could not read the model's own tool call (HTTP 500, internal notes,
                    # FF-006): the same prompt makes the same call, so the rest of the run uses
                    # constrained calls, asked again at once, not counted as a retry.
                    self.calls_mode = extra["calls"] = "constrained"
                    self.session.append("calls_switched", to="constrained", after="unreadable_call",
                                        error=str(e)[:300])
                    tries += 1
                    continue
                if attempt == tries - 1 or getattr(e, "lasting", False):
                    raise
                if adaptive_route:
                    drv = routing.retry(self, drv, messages)
                self.session.append("retry", attempt=attempt + 1, error=str(e)[:300])
                if self.ctx.cancel.wait(self._retry_wait()):
                    return None
            finally:
                self.control["in_call"] = False
        if reply is None and self.ctx.cancel.is_set():
            return None
        if reply is not None:
            self.count(reply.usage, reply.model)
            if adaptive_route:
                routing.observe(self, drv, reply=reply)
        if reply is None or self.interrupted():     # what it would do was thought of before the person's change
            self.think_next = think_next
            return self.ask(tools)
        if self.back:                               # the change has been read
            self.back = False
            self.on_island("working")
        if getattr(reply, "repeated", False) and not getattr(self, "repeat_retried", False):
            # The repetition guard cut the stream (internal notes, 3): a failed reply, dropped
            # from the log, asked once more with a nudge.
            self.repeat_retried = True
            self.session.append("repeat_cut", model=reply.model, tokens=reply.usage.completion)
            self.remind("repeat", "[harness] Your last reply was cut off because it repeated "
                                  "itself. Do not repeat; take the next step with a tool call.")
            return self.ask(tools)
        self.repeat_retried = False
        if tools:                       # the closing summary call is not a step
            self.steps += 1
            if cap and reply.usage.completion >= cap and any(c.error for c in reply.tool_calls):
                self.remind("cut", prompts.REPLY_CUT.format(cap=cap))
        self.last_prompt = (reply.usage.prompt, len(messages))
        self.hook("model_reply", model=getattr(reply, "model", "") or "", prompt=reply.usage.prompt,
                  cached=reply.usage.cached, completion=reply.usage.completion,
                  seconds=round(float(getattr(reply, "seconds", 0) or 0), 2), calls=len(reply.tool_calls or []))
        self.last_hit = reply.usage.cached / reply.usage.prompt if reply.usage.prompt else 0.0
        if tools and self.profile.get("parallel_calls") is False and len(reply.tool_calls) > 1:
            # One call per reply: the first runs; the rest are dropped from the log too, so
            # every logged call has its result (a hosted fallback refuses one without).
            reply.tool_calls = reply.tool_calls[:1]
            if isinstance(reply.message.get("tool_calls"), list):
                reply.message = dict(reply.message, tool_calls=reply.message["tool_calls"][:1])
            self.remind("one_at_a_time", prompts.ONE_AT_A_TIME.format(name=reply.tool_calls[0].name))
        self.session.append("assistant", message=reply.message, model=reply.model,
                            seconds=round(reply.seconds, 2), usage=asdict(reply.usage))
        if tools and streams and self.profile.get("tier", "large") != "large" and self.calls_mode is None:
            # Native Ollama calling that comes back empty twice running drops calls it cannot
            # parse: the rest of the run uses constrained calls.
            empty = not reply.tool_calls and not (reply.content or "").strip()
            self.empty_native = self.empty_native + 1 if empty else 0
            if self.empty_native >= 2 and self.profile.get("calls") != "constrained":
                self.calls_mode = "constrained"
                self.session.append("calls_switched", to="constrained", after_empty=self.empty_native)
        if tools and not reply.tool_calls and not (reply.content or "").strip():
            # Cost-aware empty retry (internal notes, 3): an empty reply that used many tokens is
            # tried again once, not run.max_silent times.
            big = _lim(self, "model.empty_expensive_tokens")
            if big and reply.usage.completion >= big:
                self.expensive_empty = getattr(self, "expensive_empty", 0) + 1
                if self.expensive_empty >= 2:
                    self.session.append("empty_expensive", tokens=reply.usage.completion)
                    self.silent = max(self.silent, _lim(self, "run.max_silent"))   # the next count gives up
        else:
            self.expensive_empty = 0
        return reply

    # ---- FF-018: judge done beside the next turn --------------------------------------------------

    def early_start(self):
        """internal notes, FF-018: after a reply whose last action changed the surface, Jev is
        asked on a thread, while the driver writes its next reply, whether the goal is already done.
        Only with `run.early_done` on, Jev in the checker chain, a top-level run, no acceptance list
        for the request (its review is stronger) and no note of the person's waiting. The facts are
        built here, on the run's own thread, from the last results (no window is read), so the
        thread only waits for Jev. (thread, box) or None."""
        surface, self.early_surface = getattr(self, "early_surface", None), None
        if surface is None or not _lim(self, "run.early_done") or self.ctx.depth:
            return None
        if not self.acted or self.held_notes or self.ctx.state.get("plan_mode") or "finish" not in self.tools:
            return None
        checker = self.checker
        if checker is None or not getattr(checker, "has_jev", lambda: False)() or not hasattr(checker, "jev_p"):
            return None
        request = self.ctx.state.get("request")
        if self.acceptance_turn(request or self.ctx.goal) is not None or self.person_waiting():
            return None
        try:
            text = verify.facts(request or self.ctx.goal, prompts.EARLY_DONE_ANSWER, prompts.EARLY_DONE_EVIDENCE,
                                self.ctx, background=self.ctx.goal if request else "", surface=surface)
        except Exception:
            return None
        box: dict = {"surface": surface}

        def work():
            try:
                box["p"] = checker.jev_p(prompts.EARLY_DONE_QUESTION, text)
            except Exception:               # no answer is no early end
                box["p"] = None
        thread = threading.Thread(target=work, daemon=True, name="cuse-early-done")
        thread.start()
        return thread, box

    def early_end(self, early, reply) -> Outcome | bool | None:
        """The early check's answer, once the reply is in. A sure yes (Jev's p at least
        run.early_done_sure, within run.early_done_wait of the reply) drops the reply unrun (each
        call gets EARLY_DROPPED, none goes near prepare or a tool) and ends the run through
        Run.accepted, as a checked finish. A reply that finishes or answers in words is the
        driver's own end and is left to run. None: carry on with the reply; True: dropped, but a
        finish hook said no (the loop asks the driver again)."""
        thread, box = early
        calls = list(reply.tool_calls or [])
        if not calls or any(c.name == "finish" for c in calls):
            return None
        thread.join(max(0.0, float(_lim(self, "run.early_done_wait") or 0)))
        p = box.get("p")
        if thread.is_alive() or not isinstance(p, (int, float)) or p < float(_lim(self, "run.early_done_sure")):
            if isinstance(p, (int, float)):
                self.session.append("early_done", ok=False, jev=round(float(p), 3))
            return None
        if self.ctx.cancel.is_set() or self.held_notes or self.person_waiting():
            return None
        for call in calls:              # recorded, never prepared or run
            self.record(call, ToolResult(prompts.EARLY_DROPPED, ok=False))
        last = next((ln.strip() for ln in str(box.get("surface") or "").splitlines() if ln.strip()), "")
        answer = prompts.EARLY_DONE_SAID.format(last=last[:200] or "(none)")
        self.session.append("verify", ok=True, reason="the early check found the goal done", early=True,
                            models={"jev": round(float(p), 3)}, dropped=[c.id for c in calls])
        self.verified_hook(*self._last_verify())
        call = ToolCall(f"early_done_{self.steps}", "finish",
                        {"status": "done", "answer": answer, "evidence": prompts.EARLY_DONE_EVIDENCE})
        ended = self.accepted(call, answer, "yes")
        if isinstance(ended, Outcome):
            return ended
        self.remind("finish", ended.text)
        return True

    def text_finish(self, reply) -> Outcome | ToolResult | None:
        """run.text_finish (speed-screen.md 13, part 2): a reply with an answer and no tool call,
        after an action of this run, is a finish attempt with status "done": the answer its text,
        the evidence the first lines of the last three results. It goes through Run.finish, so it
        is checked exactly as a real finish. None: not a finish attempt (no_call_reminder as
        before); a ToolResult: refused; an Outcome: the run ended."""
        text = (reply.content or "").strip()
        if not text or not _lim(self, "run.text_finish") or "finish" not in self.tools:
            return None
        if not self.acted or self.held_notes or self.ctx.state.get("plan_mode"):
            return None
        lines = []
        for e in reversed(self.session.events()):
            if e["type"] == "tool" and e.get("name") != "finish":
                first = next((ln.strip() for ln in str(e.get("content") or "").splitlines() if ln.strip()), "")
                if first:
                    lines.append(first[:160])
                if len(lines) == 3:
                    break
        evidence = " | ".join(reversed(lines)) or "the tool results of this run"
        call = ToolCall(f"text_finish_{self.steps}", "finish",
                        {"status": "done", "answer": text, "evidence": evidence})
        return self.finish(call)

    def no_call_reminder(self, reply) -> str:
        """An empty reply that still used completion tokens is a call the server could not
        read (a small model calling a tool that does not exist), not a reply without a call."""
        if reply.usage.completion > 0 and not (reply.content or "").strip():
            return prompts.UNREADABLE_CALL.format(names=", ".join(self.tools))
        return prompts.NO_TOOL_CALL

    # ---- lazy tool loading (local-harness.md section 3) ------------------------------------------

    def set_names(self) -> list[str]:
        """The sets use_tools can open: enabled for this run and with tools, in SET_LINES order."""
        have = {t.toolset for t in self.tools.values()}
        return [s for s in registry.SET_LINES if s in have]

    def offer(self, names: list[str]) -> list[str]:
        """Offer these tools; returns the ones that were new. A local profile appends their schemas
        (in name order) to the list; a hosted one (stubbed) never changes the list."""
        new = sorted(n for n in dict.fromkeys(names) if n in self.tools and n not in self.offered)
        self.offered.extend(new)
        if not self.stubbed:
            self.schemas.extend(registry.schemas([self.tools[n] for n in new]))
        return new

    def opened_text(self, names: list[str]) -> str:
        """Stubbed list only: the full parameters of these tools as compact JSON, for the result."""
        if not self.stubbed:
            return ""
        return "\nParameters:\n" + "\n".join(
            f"{n}: {json.dumps(self.tools[n].parameters, ensure_ascii=False, separators=(',', ':'))}"
            for n in names if n in self.tools)

    # ---- one reply's tool calls -----------------------------------------------------------------

    def act(self, calls: list[ToolCall]) -> Outcome | None:
        """Run the calls of one reply in order; neighbouring parallel-safe calls run together.
        Returns an Outcome if the run ended (finish accepted), else None."""
        skip = ""                       # why the remaining action calls are skipped
        # One budget for what this reply's results keep, together (spill-budget.md); 0 is off.
        from . import limits as catalogue
        self.turn_left = int(catalogue.value(self.ctx.config, "context.turn_chars") or 0) or None
        self.hold()                     # a pause pressed while the model replied holds its tools
        self.early_surface = None       # FF-018: the view after this reply's last change, if it changed
        early = self.gate_early([(self.tools.get(c.name), c) for c in calls])
        try:
            return self._act(calls, skip)
        finally:
            self.gate_drop(early)

    def _act(self, calls: list[ToolCall], skip: str) -> Outcome | None:
        workers = _lim(self, "run.parallel_workers")
        i = 0
        while i < len(calls):
            if self.ctx.cancel.is_set():    # go() ends the run as stopped
                for call in calls[i:]:
                    self.record(call, actions.cancelled(prompts.STOPPED))
                return None
            j = i + 1
            if self.parallel(calls[i]):
                while j < min(i + workers, len(calls)) and self.parallel(calls[j]) and not self.same_path(calls[i:j], calls[j]):
                    j += 1
            batch, i = calls[i:j], j
            # Steering (steering.md): a note the person sent while this reply's calls ran stops
            # its remaining actions; reads still run. The note is read at the next step.
            if not skip and i > len(batch) and self.person_waiting():     # not the first group
                skip = prompts.STEERED
            prepared = [actions.cancelled(prompts.STOPPED) if self.ctx.cancel.is_set()
                        else self.prepare(call, skip) for call in batch]
            # Replay learns from calls sent alone too (bridge.md section 3): their facts, read before they run.
            steps = self.ctx.state.get("steps")
            before = [steps.facts_before(p, call.args) if steps and isinstance(p, Tool) and not self.ctx.cancel.is_set() else None
                      for call, p in zip(batch, prepared)]
            for call, prep, seen, (result, seconds, outside) in zip(batch, prepared, before,
                                                                    self.execute(batch, prepared)):
                tool = self.tools.get(call.name)
                if not result.dispatched:
                    self.actions.discard(call.id)
                    self.allowed_notes.pop(call.id, None)
                if call.name == "finish" and result.ok and self.held_notes:
                    # steering.md 2: a held note is read before the run may end.
                    self.release_notes = True
                    result = ToolResult(prompts.NOTE_BEFORE_FINISH, ok=False)
                if call.name == "finish" and result.ok:
                    ended = self.finish(call)
                    if isinstance(ended, Outcome):
                        return ended
                    result = ended
                self.record(call, result, seconds, outside, note=self.allowed_notes.pop(call.id, ""),
                            ran=result.dispatched)
                self.reads.saw(tool, result.ok)
                self.saw_try(call, result)
                if result.dispatched:
                    self.reply_ran.add(call.id)
                    if tool is not None and call.name != "finish":
                        if tool.effect != "read":
                            changed = result.ok and result.changed is True
                            self.early_surface = result.text if changed else None
                        elif self.early_surface is not None:
                            self.early_surface = result.text    # a read after the change: newer
                if steps and result.dispatched:
                    steps.saw(call, tool, result, seen)
                acted = tool and tool.effect != "read" and (not result.ok or result.changed is False)
                if acted or ((call.name in STEP_TOOLS or call.name == "workflow") and not result.ok):
                    skip = skip or prompts.SKIPPED.format(name=call.name)
        self.refused_reply(calls)
        return None

    def gate_early(self, pairs) -> list:
        """internal notes, FF-002: the gate's checker questions for every action of one reply
        (or one list of steps), started together; each decision still comes in order and takes an
        answer only for the same question about the same facts (gate.Gate.prefetch). Only with two
        actions or more, the real gate and `run.gate_early` on. The handles, for gate_drop."""
        gate = self.ctx.gate
        if not hasattr(gate, "prefetch") or not _lim(self, "run.gate_early"):
            return []
        acts = [(t, c) for t, c in pairs if t is not None and not c.error and t.effect != "read"
                and t.toolset != "core" and c.name in self.offered and not schema_fault(t.parameters, c.args)]
        if len(acts) < 2:
            return []
        out = []
        for tool, call in acts:
            sig = gate.prefetch(tool, call.args, self.ctx)
            if sig is not None:
                out.append(sig)
        return out

    def gate_drop(self, sigs) -> None:
        if sigs and hasattr(self.ctx.gate, "prefetch_drop"):
            self.ctx.gate.prefetch_drop(self.ctx, sigs)

    def refused_reply(self, calls: list[ToolCall]) -> None:
        """internal notes, FF-025: replies where no action ran (core tools aside) because the
        permission check or the person refused one and the rest were skipped, several in a row, are a stall: the model keeps asking for what
        is not allowed. A reminder, never a stop."""
        acting = [c for c in calls if (t := self.tools.get(c.name)) is not None and t.toolset != "core"]
        refused = (bool(acting) and not any(c.id in self.reply_ran for c in acting)
                   and any(c.id in self.gate_refused for c in acting))     # the rest skipped after it
        self.gate_refused.clear()
        self.reply_ran.clear()
        self.refused_turns = self.refused_turns + 1 if refused else (self.refused_turns if not acting else 0)
        limit = _lim(self, "run.refused_turns")
        if limit and self.refused_turns >= limit:
            self.stall = (f"every action of your last {self.refused_turns} replies was refused by the "
                          "permission check or the person, so nothing ran.")
            self.refused_turns = 0

    def parallel(self, call: ToolCall) -> bool:
        """May this call run beside its neighbours? [limits] parallel = 0: only parallel_safe tools."""
        tool = self.tools.get(call.name)
        if tool is None or call.error:
            return False
        if tool.effect == "exec":
            return False
        if not self.ctx.config.limit("parallel"):
            return bool(tool.parallel_safe)
        return may_run_together(tool, call.args)

    def same_path(self, group: list[ToolCall], call: ToolCall) -> bool:
        """Keep conflicting calls ordered. An unresolved resource requires isolation."""
        tool = self.tools[call.name]
        mine = resources.demand(tool, call.args, self.ctx)
        return any((getattr(call, "id", None) is not None and call.id == other.id) or
                   mine.conflicts(resources.demand(self.tools[other.name], other.args, self.ctx))
                   for other in group)

    def prepare(self, call: ToolCall, skip: str) -> Tool | ToolResult:
        """The tool to run, or the result that says why it may not run."""
        if self.ctx.cancel.is_set():
            return actions.cancelled(prompts.STOPPED)
        tool = self.tools.get(call.name)
        if tool is None:
            return ToolResult(prompts.UNKNOWN_TOOL.format(name=call.name, names=", ".join(self.tools)), ok=False)
        if self.ctx.depth and call.name in PARENT_ONLY:     # a fork keeps them in its list, never uses them
            return ToolResult(f"A sub-agent cannot use {call.name}; only the run that started you can. "
                              "Do the task yourself, or say in your finish answer what is needed.", ok=False)
        if self.plan_first() and not self.planned and call.name != "update_plan":
            return ToolResult(prompts.PLAN_FIRST, ok=False)
        if call.name not in self.offered:    # lazy loading: a real tool whose set is not open
            self.unoffered_calls.add(call.id)
            return ToolResult(prompts.NOT_OFFERED.format(name=call.name, set=tool.toolset), ok=False)
        if call.error:
            return ToolResult(prompts.BAD_JSON.format(name=call.name, error=call.error), ok=False)
        fault = schema_fault(tool.parameters, call.args)
        if fault:
            if self.profile.get("tier", "large") != "large":    # repair: the field and the schema
                return ToolResult(prompts.BAD_ARGS_REPAIR.format(
                    name=call.name, fault=fault, given=json.dumps(call.args, ensure_ascii=False)[:300], schema=json.dumps(tool.parameters, ensure_ascii=False)), ok=False)
            return ToolResult(prompts.BAD_ARGS.format(name=call.name, fault=fault), ok=False)
        if skip and (tool.effect != "read" or call.name in ("finish", "workflow")):
            return ToolResult(skip, ok=False)
        # A reply from before the person took the PC. Only the plan and a note go on: any other call
        # would keep the person's change from the model for as long as it takes.
        stale = call.name not in ("update_plan", "note")
        if stale and self.interrupted():
            return ToolResult(prompts.TAKEN_OVER, ok=False)
        self.last_decision = None
        if (refused := stopped.held(tool)) is not None:
            return refused
        began = time.monotonic()
        with undo.preparing(self.ctx, call.id):
            verdict = self.permit(tool, call.args)
        self.gate_seconds[call.id] = round(time.monotonic() - began, 3)
        if self.last_decision is not None and self.last_decision.kind == "goal_secret":
            self.masked.add(call.id)
            if isinstance(call.args.get("text"), str) and call.args["text"]:
                # A list the app may share by reference: the live shell view masks these too.
                self.ctx.state.setdefault("secrets", []).append(call.args["text"])
        if self.ctx.cancel.is_set() or stale and self.interrupted():
            undo.discard(self.ctx, call.id)
            return actions.cancelled(prompts.STOPPED if self.ctx.cancel.is_set() else prompts.TAKEN_OVER)
        if isinstance(verdict, ToolResult):
            undo.discard(self.ctx, call.id)
            self.gate_refused.add(call.id)
            return verdict
        d = self.last_decision
        self.actions.step = self.steps
        self.actions.prepare(tool, call.args, call.id, {d.kind, *d.kinds} if d else set())
        if verdict:
            self.allowed_notes[call.id] = verdict
        return tool

    def permit(self, tool: Tool, args: dict) -> ToolResult | str | None:
        """The gate's verdict, the person's answer when it asks, then the before_tool hooks
        (which can only say no). None (or a note to put before the tool's result) means go
        ahead; a ToolResult says why not."""
        verdict = self.gate_verdict(tool, args)
        if isinstance(verdict, ToolResult):
            return verdict
        if self.ctx.cancel.is_set():
            return actions.cancelled(prompts.STOPPED)
        said = self.hook("before_tool", tool=tool.name, args=args)
        if said.blocked:
            return ToolResult(prompts.HOOK_BLOCKED.format(reason=said.reason), ok=False)
        return verdict

    def gate_verdict(self, tool: Tool, args: dict) -> ToolResult | str | None:
        if hasattr(self.ctx.gate, "backup_paths"):
            # The real gate: approve.decide also keeps "session"/"always" answers, copies the
            # files a call overwrites, and logs the approval itself.
            from . import approve
            seen = _Seen(self.ctx.gate)
            try:
                allowed, message = approve.decide(seen, self.ctx.approver, tool, args, self.ctx)
            except Exception as e:      # a broken gate fails closed
                allowed, message = False, f"Not run: the permission check failed ({type(e).__name__}: {e})."
            self.last_decision = d = seen.decision
            if not allowed and d is not None and d.verdict == "ask" and d.kind == "unasked_change":
                message = prompts.unasked_refused(d)
            if allowed:
                return message or None
            return ToolResult(message, ok=False)
        try:
            decision = self.ctx.gate.check(tool, args, self.ctx)
        except Exception as e:          # a broken gate fails closed
            decision = Decision("deny", "", f"the permission check failed ({type(e).__name__}: {e})")
        self.last_decision = decision
        answer = ""
        if decision.verdict == "ask":
            if (tool.name, decision.kind) in self.allowed:
                answer = "session"
            elif self.ctx.approver is None:
                answer = "no"           # nobody to ask: deny
            else:
                try:
                    asked_at = time.monotonic()
                    answer = self.ctx.approver.ask(tool, args, decision)
                    self.person_wait += time.monotonic() - asked_at   # the person's time is not the run's
                except Exception:
                    answer = "no"
            if answer in ("session", "always"):
                self.allowed.add((tool.name, decision.kind))
        self.session.append("approval", tool=tool.name, verdict=decision.verdict,
                            args=typed.scrub(tool.name, _mask(args) if decision.kind == "goal_secret" else args),
                            kind=decision.kind, reason=typed.reason(tool.name, args, decision.reason), answer=answer)
        reason = decision.reason or decision.kind or "no reason given"
        if decision.verdict == "allow":
            return None
        if decision.verdict == "ask" and answer in ("once", "session", "always"):
            return None
        if decision.verdict == "ask":
            return ToolResult(prompts.unasked_refused(decision) if decision.kind == "unasked_change" else
                              prompts.REFUSED.format(reason=reason), ok=False)
        return ToolResult(prompts.DENIED.format(reason=reason), ok=False)

    def execute(self, batch: list[ToolCall], prepared: list) -> list[tuple[ToolResult, float, bool]]:
        """(result, seconds, came from outside) per call, in call order."""
        out = [(p, 0.0, False) if isinstance(p, ToolResult) else None for p in prepared]
        jobs = [(k, p) for k, p in enumerate(prepared) if isinstance(p, Tool)]
        def skipped(k):
            out[k] = actions.cancelled(prompts.STOPPED), 0., False

        if len(jobs) == 1:
            k, tool = jobs[0]
            if self.ctx.cancel.is_set():
                skipped(k)
            else:
                out[k] = (*self.call_tool(tool, batch[k].args, batch[k].id), tool.toolset != "core")
        elif jobs:
            with ThreadPoolExecutor(min(len(jobs), _lim(self, "run.parallel_workers"))) as pool:
                pending = {}
                for k, tool in jobs:
                    if self.ctx.cancel.is_set() or self.interrupted():
                        skipped(k)
                        continue
                    future = pool.submit(self.call_tool, tool, batch[k].args, batch[k].id)
                    pending[future] = k, tool
                while pending:
                    if self.ctx.cancel.is_set() or self.interrupted():
                        for future in list(pending):
                            if future.cancel():
                                skipped(pending.pop(future)[0])
                    finished, _ = wait(pending, timeout=.05, return_when=FIRST_COMPLETED)
                    for future in finished:
                        k, tool = pending.pop(future)
                        out[k] = (*future.result(), tool.toolset != "core")
        return out

    def durable(self) -> bool:
        """[limits] run.durable (agents-next.md 5): off by default."""
        from . import limits as catalogue
        return bool(int(catalogue.value(self.ctx.config, "run.durable") or 0))

    def replay_cut(self) -> None:
        """Durable turns (agents-next.md 5): a resume whose last reply's calls have no results
        (a crash between the reply and its results) replays that reply from the log instead of
        asking the model again. Calls with effect read run again; any other call gets the
        INTERRUPTED result and is not run. Must run before anything else is appended."""
        events = self.session.events()
        last = next((e for e in reversed(events) if e["type"] == "assistant"), None)
        if last is None:
            return
        answered = {e.get("call_id") for e in events if e["type"] == "tool" and e["seq"] > last["seq"]}
        if any(e["type"] in ("user", "reminder", "system") and e["seq"] > last["seq"] for e in events):
            return                      # the history already moved on past that reply
        cut = []
        for c in last["message"].get("tool_calls") or []:
            if c.get("id") in answered:
                continue
            fn = c.get("function") or {}
            raw = fn.get("arguments") or "{}"
            try:
                args = raw if isinstance(raw, dict) else json.loads(raw)
            except (TypeError, ValueError):
                import ast
                try:                    # a Python-literal form some fallbacks write
                    args = ast.literal_eval(raw)
                except (ValueError, SyntaxError):
                    args = {}
            cut.append(ToolCall(id=c.get("id") or "", name=fn.get("name") or "", args=args if isinstance(args, dict) else {}))
        if not cut:
            return
        started = {e["call_id"]: e for e in events if e["type"] == "started" and e["seq"] > last["seq"]}
        again = [c for c in cut if (t := self.tools.get(c.name)) is not None and t.effect == "read"
                 and started.get(c.id, {}).get("effect", "read") == "read"
                 and t.toolset not in ("core", "agents") and c.name not in STEP_TOOLS]
        self.session.append("replayed", reply=last["seq"], rerun=[c.id for c in again],
                            interrupted=[c.id for c in cut if c not in again])
        for c in cut:
            if c not in again:
                key = started.get(c.id, {}).get("action_key")
                entry = self.journal.state(key) if key else None
                confirmed = bool(entry and entry["state"] == "done")
                content = ("The journal confirms this action completed before the crash. Do not repeat it."
                           if confirmed else prompts.INTERRUPTED)
                self.session.append("tool", call_id=c.id, name=c.name, args={} if key else typed.scrub(c.name, c.args),
                                    content=content, ok=confirmed, interrupted=True, uncertain=not confirmed,
                                    outcome="success" if confirmed else "uncertain")
        if again:
            self.act(again)

    def call_tool(self, tool: Tool, args: dict, call_id: str = "") -> tuple[ToolResult, float]:
        def stopped_now():
            parent = self.ctx.state.get("parent_cancel")
            if parent and parent.is_set():
                self.ctx.cancel.set()
            return self.ctx.cancel.is_set() or tool.name not in ("update_plan", "note") and self.interrupted()

        if stopped_now():
            return actions.cancelled(prompts.STOPPED if self.ctx.cancel.is_set() else prompts.TAKEN_OVER), 0.
        start = time.monotonic()
        page = self.ctx.state.get("browser_seen")
        resolver = self.ctx.state.get("resolver")
        option = None
        if resolver and call_id and tool.toolset != "core":
            with contextlib.suppress(Exception):
                option = resolver.option(tool, args)
        hits = self.interrupt.hits
        if self.shown:
            self.on_island("working", _now(tool.name, args))
        timing.split_begin()
        if tool.name in STEP_TOOLS or tool.name == "workflow":
            self.ctx.state["outer_call"] = call_id     # its steps are logged under this call
        try:
            if tool.effect == "exec" and call_id:
                # Which call is running, for the live view of its output (live-view.md A); one
                # slot, as gate_last below: exec tools run one at a time.
                self.ctx.state["call_id"] = call_id
            if tool.effect == "exec" and hasattr(self.ctx.gate, "backup_paths"):
                # The gate's verdict reaches the shell tool with no model between (sandbox.md, step 3).
                # One slot: exec tools are not parallel-safe, so they run one at a time.
                from .gate import network_needed
                self.ctx.state["gate_last"] = network_needed(tool, args, self.ctx)
            def invoke():
                if call_id and self.durable():
                    self.session.append("started", call_id=call_id, name=tool.name, effect=tool.effect,
                                        action_key=self.journal_keys.get(call_id))
                if stopped_now():
                    return actions.cancelled(prompts.STOPPED)
                with interrupt.calling(self.interrupt, tool.toolset):
                    return tool.run(args, self.ctx)

            result = self.actions.invoke(tool, args, call_id, stopped_now, invoke)
        except KeyboardInterrupt:
            raise
        except Exception as e:
            result = ToolResult(f"{tool.name} failed: {type(e).__name__}: {e}", ok=False,
                                uncertain=tool.effect != "read")
        finally:
            self.ctx.state.pop("gate_last", None)
            if tool.effect == "exec" and call_id:
                self.ctx.state.pop("call_id", None)
            split = timing.split_take()
            if call_id and split:
                self.splits[call_id] = split
        if option:
            self.ctx.state["method_times"][call_id] = option, time.monotonic() - start
        if not result.dispatched:
            if result.cancelled and not self.ctx.cancel.is_set() and self.interrupted():
                result.text = prompts.TAKEN_OVER
            return result, round(time.monotonic() - start, 2)
        if (not result.ok and not result.uncertain and tool.effect != "read"
                and tool.name not in STEP_TOOLS and self.interrupt.hits != hits):
            result.mark_uncertain("The person interrupted this action.")
        if tool.effect == "read" and (result.ok or result.data):
            self.interrupt.looked(interrupt.surface(tool.toolset), hits)
        elif not result.ok and self.interrupt.hits != hits and "took the PC" not in result.text:
            result.text += "\n" + prompts.TAKEN_PART_WAY
        said = ""
        with contextlib.suppress(Exception):    # a fact beside the work: never stops a run
            said = self.sign_in_host.after(self.ctx, tool.name, args, page)
        if said:
            self.remind("sign_in_host", said)
        return result, round(time.monotonic() - start, 2)

    def settle(self, call: ToolCall, result: ToolResult) -> None:
        """Finalize both direct and nested actions. A lost acknowledgment never clears a claim."""
        self.actions.settle(call.id, result)

    def record(self, call: ToolCall, result: ToolResult, seconds: float = 0.0, outside: bool = False,
               note: str = "", ran: bool = False) -> None:
        """Log one result as the model will read it: long text cut to head, tail and a file;
        text from outside wrapped as data; the gate's note on an allowed call (a backup was
        made) first, outside the wrapping, since the harness wrote it. A call that `ran` (not
        refused or skipped) then goes to the after_tool hooks."""
        if ran:
            self.settle(call, result)
            if self.adaptive.get("procedures") and call.name == "read_file" and result.ok:
                path = (result.data or {}).get("path")
                version = self.ctx.state.get("file_versions", {}).get(path)
                if version and version.get("sha256"):
                    self.ctx.state["_procedure_input"] = version["sha256"]
        text, saved, cap = result.text, None, self.result_chars
        rereads = self.reads_saved(call, result)
        left = getattr(self, "turn_left", None)
        if left is not None and not rereads:   # the reply's shared budget (spill-budget.md)
            from . import limits as catalogue
            cap = min(cap, max(int(catalogue.value(self.ctx.config, "context.turn_floor") or 0), left))
        if len(text) > cap and not rereads:
            saved = self.session.save_output(text)
            head, tail = text[: cap * 2 // 3], text[-(cap // 4):]
            text = head + prompts.CUT.format(cut=len(text) - len(head) - len(tail), path=saved) + tail
        if left is not None and not rereads:
            self.turn_left = max(0, left - len(text))
        if outside:
            text = prompts.wrap(text)
        if note:
            text = f"{note}\n{text}"
        if call.name == "web_fetch" and isinstance((result.data or {}).get("usage"), dict):
            # The helper that answered web_fetch's question: its tokens are this run's (savings.md).
            u = result.data["usage"]
            self.count(Usage(*(int(u.get(k, 0) or 0) for k in ("prompt", "cached", "completion", "reasoning"))),
                       str(result.data.get("model") or ""))
        spent = (result.data or {}).get("cost") if isinstance(result.data, dict) else None
        if isinstance(spent, (int, float)) and spent > 0:
            # A paid tool (multimodal.md 3: speech, OCR) prices its own call in dollars: in the
            # process-wide tally (a main run's report) and this run's own (a sub-agent's report).
            _from_llm("count_spend", f"tool:{call.name}", float(spent))
            with self.tally:
                self.cost += float(spent)
        # A secret the person gave, typed on the site the request names: the log keeps "•••"
        # (the model's own copy, in the assistant message, is sent back verbatim and not touched).
        args = _mask(call.args) if call.id in self.masked else call.args
        args = self.log_args.pop(call.id, args)
        args = self.typed_log(call, args)       # FF-078: typed text is never logged
        timed = {k: v for k, v in (("gate", self.gate_seconds.pop(call.id, None)),
                                   ("split", self.splits.pop(call.id, None))) if v}
        self.session.append("tool", call_id=call.id, name=call.name, args=args, content=text,
                            ok=result.ok, outcome=result.outcome, uncertain=result.uncertain,
                            dispatched=result.dispatched, confidence=result.confidence, evidence=result.evidence,
                            changed=result.changed, signature=result.signature,
                            seconds=seconds, saved=saved and str(saved), data=result.data, **timed)
        self.label(call, result)
        if call.name == "update_plan" and result.ok:
            self.planned = True
            self.release_notes = True   # steering.md 2: a plan step ended; held notes come next
            self.sync_milestones()
        elif ran and call.name != "finish":
            self.acted += 1
            self.progress.blocked = self.blocker.on
            said = self.progress.step()
            if said:
                self.remind("milestone", said)
        unsaved = getattr(getattr(self, "progress", None), "unsaved", "")
        if unsaved and not self.unsaved_said:
            self.unsaved_said = True
            self.session.append("note", text=f"progress.json could not be written ({unsaved}); the run goes on "
                                             "and tries again at its next step")
        if call.id in self.unoffered_calls and call.name not in self.hinted:
            self.unoffered_calls.discard(call.id)
            self.hinted.add(call.name)  # the first "open its set first" is no stall or failure
        else:
            self.watch(call, result)
        self.app_notes(call, result)
        if ran and call.name != "finish":
            self.hook("after_tool", tool=call.name, args=call.args, result=result)

    def typed_log(self, call: ToolCall, args: dict) -> dict:
        """`args` with what the call typed hidden (cuse/typed.py); the call's own arguments are kept
        in memory when anything was, for keep_replay."""
        out = typed.scrub(call.name, args)
        if out is not args:
            self.typed_args[call.id] = call.args
        return out

    def label(self, call: ToolCall, result: ToolResult) -> None:
        """Give a result's text to the provenance store under its source: pages, searches, MCP,
        apps and the screen are "outside"; a file read from outside the working folder is
        "private"; the run's own files, commands and notes are "own"; what an MCP server marked
        private answers is outside and private. A run_code program's output
        carries the sources its program read (run-code.md, section 4)."""
        store = self.ctx.state.get("provenance") if isinstance(getattr(self.ctx, "state", None), dict) else None
        if store is None or not result.text:
            return
        from . import provenance
        parent = self.ctx.state.get("gate_parent")  # a sub-agent's: the parent's store, for its uploads only
        if call.name == "run_code":                 # a failed program's output is labelled too
            taint = (result.data or {}).get("taint") if isinstance(result.data, dict) else None
            try:
                for source, where in (taint or {}).items():
                    where = provenance.through("a run_code program that read", where)
                    store.saw(source, result.text, step=self.steps, where=where)
                    if source == "outside" and parent is not None:
                        parent.heard(result.text, where)
                if not taint:
                    store.saw("own", result.text, step=self.steps, where="run_code")
            except Exception:
                pass
            return
        tool = (getattr(self, "tools", None) or {}).get(call.name)
        if tool is None or tool.toolset == "core" or not result.ok:
            return
        try:
            state, place = self.ctx.state, ""
            if call.name.startswith("browser_"):
                place = str((state.get("browser_seen") or {}).get("url") or "")
            # An address in the call was written before this result was read: where the run went by itself.
            if call.args.get("url") and "outside" not in (state.get("code_taint") or {}):
                store.chose(str(call.args["url"]))
            for source, where in Run.sources_of(self, call, result).items():
                store.saw(source, result.text, step=self.steps, where=where[:120], place=place)
                if source == "outside" and parent is not None:
                    parent.heard(result.text, where[:120], place)
        except Exception:
            pass                        # labelling never stops a run; the gate then sees less

    def sources_of(self, call: ToolCall, result: ToolResult) -> dict[str, str]:
        """{source: where} of one result, whether it succeeded or not (a failed page read may
        still hold the page): one source, or more for a local read of a file that a run_code
        program wrote while it carried taint (code.taint_files), and for what an MCP server
        marked private answered (mcp.Manager says so in the result's data)."""
        tool = (getattr(self, "tools", None) or {}).get(call.name)
        if tool is None or tool.toolset == "core":
            return {"own": call.name}
        source, where = "own", call.name
        if tool.toolset in OUTSIDE_SETS or call.name.startswith(("mcp__", "web_", "browser_", "app_", "screen_")):
            source = "outside"
            where = str((result.data or {}).get("url") or call.args.get("url") or call.name) if isinstance(result.data, dict) else call.name
        elif tool.toolset == "system" and tool.effect == "read":
            # The clipboard is the person's (it may hold anything they copied); the screen shows
            # other programs and pages.
            source = "private" if "clipboard" in call.name else "outside"
        elif (tool.toolset in ("files", "memory") and tool.effect == "read") or tool.toolset == "documents":
            # documents: what a convert, render or recalculation read (document-tools.md)
            path = str(call.args.get("path") or "")
            if path:
                full = str(platform_paths.resolved(os.path.join(str(self.ctx.workdir), path)))      # the call may have been refused
                root = str(platform_paths.resolved(self.ctx.workdir))
                try:
                    inside = os.path.commonpath([root, full]) == root
                except ValueError:          # another drive (C: and E:) is never inside the folder
                    inside = False
                if not inside:
                    source, where = "private", path
            if tool.toolset == "memory":
                source = "private"
        out = {source: where}
        if tool.toolset == "mcp" and isinstance(result.data, dict) and result.data.get("private") is True:
            from . import provenance
            out["private"] = provenance.served_by(result.data.get("server") or "")
        if source == "own" and tool.toolset in ("files", "shell") and tool.effect in ("read", "exec"):
            from . import code
            out.update(code.written_taint(self.ctx, call.args))
            if len(out) > 1:
                out.pop("own")
        return out

    def run_seconds(self) -> float:
        """Seconds the run has worked: wall time less the time it waited for the person (23 Nov:
        a run with 14 approvals ran out of its 900 s mostly while waiting on them)."""
        return awake.clock() - self.started - getattr(self, "person_wait", 0.0)

    def sync_milestones(self) -> None:
        """The plan's steps are the milestones. A step the plan marks done closes its milestone
        (the review at the finish is the real check; a check per step would cost a model call)."""
        from . import milestones
        plan = self.ctx.state.get("plan") or []
        texts = [m.text for m in self.progress.items]
        open_before = {m.text for m in self.progress.items if m.state in ("open", "doing")}
        if [s.get("text") for s in plan] != texts:
            self.progress.set([{"text": s.get("text"), **({"check": milestones.done_when(s["done_when"])}
                                                          if str(s.get("done_when") or "").strip() else {})}
                               for s in plan if s.get("text")])
        changed, closed = False, []
        for s, m in zip(plan, self.progress.items):
            if s.get("status") == "done" and m.state in ("open", "doing"):
                if m.check.get("kind") == "file":
                    # A step that names its file closes only when the file is there (no model call).
                    ok, seen = milestones.file_check(m.check, self.ctx.workdir)
                    if not ok:
                        s["status"] = "in_progress"
                        self.remind("milestone", f"Step {m.id} is not done yet: {seen}. Finish it, or change its "
                                    "done_when if the plan changed.")
                        continue
                    m.evidence = seen
                else:
                    m.evidence = "the plan marks it done"
                m.state, changed = "closed", True
                closed.append(m)
        if changed:
            self.progress._share()
            self.progress.save()
        if any(m.text in open_before for m in closed):      # not a step only worded anew
            self.blocker.reset()
        for m in closed:
            self.milestone_closed(m)

    def milestone_closed(self, m) -> None:
        """Context at a natural edge (bridge.md 2): a closed milestone gets its short record, and
        when the history is past half its limit it is compacted now, keeping the records, rather
        than later in the middle of a step."""
        notes = [str(n) for n in (self.ctx.state.get("notes") or [])][-3:]
        self.progress.closed_record(m, m.evidence, [], "; ".join(notes))
        try:
            size = context.tokens(self.session.messages(), self.last_prompt)
        except Exception:
            return
        if size > self.context_limit() // 2 and "compact" not in self.control:
            keep = "\n".join(r for r in self.progress.resume_point()["records"])
            self.control["compact"] = "Keep these closed milestones as they are:\n" + keep
            self.control["compact_nopin"] = True

    # ---- finishing ----------------------------------------------------------------------------

    def _retry_wait(self):
        """[limits] run.retry_wait; the module constant stands when nothing is set (a test
        shortens it)."""
        if "run.retry_wait" in (getattr(self.ctx.config, "limits", None) or {}):
            return _lim(self, "run.retry_wait")
        return RETRY_WAIT

    def finish(self, call: ToolCall) -> Outcome | ToolResult:
        """finish is checked (verification.md); "cannot" is taken at its word. With an acceptance
        list for this request: the code checks first (no model), then, when the run wrote or ran
        something or the answer states a value, the reviewer. Otherwise, or when the reviewer
        could not be reached, the one cheap check of verify.py. A finish turned down MAX_ROUNDS
        times by the review, or MAX_REFUSALS + 1 times by the cheap check, ends `doubted`."""
        status, answer, evidence = call.args["status"], call.args["answer"], call.args["evidence"]
        if self.interrupted():
            return ToolResult(prompts.TAKEN_OVER, ok=False)
        if status == "cannot":
            self.record(call, ToolResult(prompts.FINISH_ACCEPTED))
            return self.end("gave_up", answer)
        if status == "plan":            # plan mode: the plan is the answer, for the person to approve
            self.record(call, ToolResult(prompts.FINISH_ACCEPTED))
            return self.end("plan", answer)
        if blocked := self.unresolved(call, answer):
            return blocked
        request = self.ctx.state.get("request")     # a follow-up: judged on it, the goal as background
        turn = self.acceptance_turn(request or self.ctx.goal)
        if turn is not None:
            problems = acceptance.code_checks({"turns": [turn]}, self.ctx.workdir)
            if problems:
                self.session.append("verify", ok=False, reason=" ".join(problems), code=True)
                self.verified_hook(*self._last_verify())
                return self.not_met(call, answer, "\n".join(f"- {p}" for p in problems))
        # FF-019 (cuse/read_proof.py): the window's reads may prove the finish with no model. "on":
        # a proof stands in for the check below; "shadow": it is only logged beside that check.
        proof_mode, proof = self.read_proof(request or self.ctx.goal, answer)
        if proof_mode == "on" and proof is None:
            self.session.append("verify", ok=True, code=True, read_proof=True,
                                reason="the window's read after the last press shows every value of the answer")
            self.verified_hook(*self._last_verify())
            return self.accepted(call, answer, "yes")
        shadow = {"read_proof": proof or "proved"} if proof_mode == "shadow" else {}
        if turn is not None:
            if review.needed(self.session.events(), answer):
                v = self.review_finish(turn, answer, background=self.ctx.goal if request else "",
                                       finish_id=call.id)
                if v.ran:
                    failing = v.failing()
                    self.session.append("verify", ok=not failing, reviewer=True, lines=v.lines,
                                        steps=v.steps, seconds=v.seconds, shell=v.shell,
                                        reason=review.plain(failing) if failing else "every line met", **shadow)
                    self.verified_hook(*self._last_verify())
                    if not failing:
                        return self.accepted(call, answer, "yes")
                    if all(f["verdict"] == "cannot_tell" for f in failing):
                        # Nothing was found wrong, only unseen (a submitted form shows its values
                        # nowhere). Sending the driver back invites it to do a done-once action again.
                        return self.accepted(call, answer, "unverified")
                    return self.not_met(call, answer, review.plain(failing))
                self.session.append("verify", ok=None, reviewer=True, reason=f"no review: {v.error}")
                self.verified_hook(*self._last_verify())
        # The same answer again: the checker rechecks the point it refused, not the whole thing.
        same = " ".join(answer.split()) == self.refused[0]
        ok, reason = verify.check(request or self.ctx.goal, answer, evidence, self.ctx, self.checker,
                                  earlier=self.refused[1] if same else "",
                                  background=self.ctx.goal if request else "")
        self.session.append("verify", ok=ok, reason=reason, recheck=same,
                            models=self.ctx.state.pop("last_check", None), **shadow)
        self.verified_hook(*self._last_verify())
        if self.interrupted():          # while it was checked: the person's change comes before any end
            return ToolResult(prompts.TAKEN_OVER, ok=False)
        if ok:
            return self.accepted(call, answer, "unverified" if reason == verify.UNVERIFIED else "yes")
        if not self.replay_finishing and self.refusals >= _lim(self, "run.max_refusals"):
            self.verified = f"doubted: {reason}"
            self.record(call, ToolResult(prompts.FINISH_DOUBTED))
            return self.end("doubted", answer)
        self.refusals += not self.replay_finishing      # the driver keeps its own refusals
        self.think_next = True
        self.refused = (" ".join(answer.split()), reason)
        return ToolResult(prompts.FINISH_REFUSED.format(reason=reason), ok=False)

    def unresolved(self, call, answer):
        """A checker cannot settle an in-flight or unconfirmed effect by assertion."""
        if self.ctx.cancel.is_set():
            return actions.cancelled(prompts.STOPPED)
        try:
            pending = self.journal.unsettled(current=True)
            if self.ctx.depth:
                pending = [e for e in pending if e.get("run") == self.journal.run]
            if not pending:
                return None
            reason = "Reconcile outstanding effects before claiming success: " + ", ".join(
                sorted({e.get("tool", "action") for e in pending}))
        except OSError:
            reason = "Could not read the effect journal."
        self.verified = f"doubted: {reason}"
        self.session.append("verify", ok=False, reason=reason, code=True)
        self.record(call, ToolResult(reason, ok=False))
        return self.end("doubted", answer)

    def read_proof(self, goal: str, answer: str) -> tuple[str, str | None]:
        """(run.read_proof, why the reads do not prove the finish, or None when they do)."""
        mode = str(_lim(self, "run.read_proof") or "off")
        if mode == "off":
            return mode, "off"
        from . import read_proof
        try:
            why = read_proof.why_not(goal, answer, self.session.events(), self.ctx.state,
                                     {n: t.effect for n, t in self.tools.items()},
                                     refused_finish=bool(self.refusals or self.refused[0]))
        except Exception as e:          # a fault in the proof never decides: the model check does
            why = f"the proof failed: {type(e).__name__}"
        return mode, why

    def accepted(self, call: ToolCall, answer: str, verified: str) -> Outcome | ToolResult:
        """A finish that passed its check, unless one of the person's finish hooks says no."""
        said = self.hook("finish", answer=answer)
        if said.blocked:                # the person's own check: the run carries on
            self.session.append("verify", ok=False, reason=said.reason, hook=True)
            return ToolResult(prompts.HOOK_FINISH.format(reason=said.reason), ok=False)
        if self.interrupted():
            return ToolResult(prompts.TAKEN_OVER, ok=False)
        if blocked := self.unresolved(call, answer):
            return blocked
        if self.replay_finishing and self.ctx.state.get("procedure_started"):
            from . import procedures
            if not procedures.proven(self, answer):
                return ToolResult("The file changed during verification. Check the result before continuing.", ok=False)
        if self.adaptive.get("verification") or "success_criteria" in self.ctx.state:
            from . import outcomes
            proof = outcomes.assess(self, answer)
            self.session.append("criteria", met=proof.met, total=proof.total, contradiction=proof.contradiction)
            if proof.contradiction:
                reason = "A required result is missing, has changed, or contradicts the answer. Check existing effects before continuing."
                self.session.append("verify", ok=False, code=True, reason=reason)
                return self.not_met(call, answer, reason)
            if not proof.supported:
                verified = "unverified"
        self.verified = verified
        self.record(call, ToolResult(prompts.FINISH_ACCEPTED))
        if verified == "yes":
            if self.adaptive.get("procedures"):
                from . import procedures
                procedures.learn(self)
            else:
                self.keep_replay()
        return self.end("done", answer)

    def _replay_on(self) -> bool:
        return (self.ctx.depth == 0 and bool(_lim(self, "run.replay_runs"))
                and self.ctx.config.mode in ("goal", "ask") and not self.ctx.state.get("request")
                and "do_steps" in self.tools)

    def keep_replay(self) -> None:
        """speed-screen.md 13, part 7: a checked finish keeps the run's actions for its goal."""
        if not self._replay_on():
            return
        from . import replay_runs
        try:
            effects = {n: t.effect for n, t in self.tools.items()}
            # FF-078: the log hides typed text; the replay types the text the calls typed, from memory.
            events = [dict(e, args=self.typed_args[e["call_id"]])
                      if e.get("type") in ("tool", "substep") and e.get("call_id") in self.typed_args
                      and e.get("call_id") not in self.masked else e for e in self.session.events()]
            mark = getattr(self, "_replayed_at", None)
            if mark is not None:
                # A replay ran: kept as it is when it was all that acted; when the driver had to act
                # after it, forgotten (relearned next time from a run that does it all at once).
                # Only a window, screen or page action that ran counts: a check of a file after it
                # (a shell or a file read) does not.
                if any(e.get("type") in ("tool", "substep") and e.get("ok")
                       and str(e.get("name") or "").startswith(replay_runs.FAMILIES)
                       and effects.get(e.get("name") or "", "read") != "read" for e in events[mark:]):
                    replay_runs.forget(self.ctx.goal)
                return
            steps = replay_runs.learn(events, effects, str(self.ctx.workdir), self.ctx.goal)
            if steps:
                replay_runs.keep(self.ctx.goal, steps)
        except Exception:                       # keeping is a bonus; it never ends a run
            pass

    def replay_first(self) -> Outcome | None:
        """A goal done before: its actions in bounded do_steps lists before the driver's first reply.
        A list that stops is forgotten; the driver carries on from what ran."""
        if self.ctx.cancel.is_set() or self.interrupted() or not self._replay_on() or any(e["type"] == "assistant" for e in self.session.events()):
            return None
        from . import replay_runs
        steps = replay_runs.kept(self.ctx.goal, str(self.ctx.workdir))
        if not steps:
            return None
        targets = [s["args"] for s in steps if isinstance(s["args"].get("window"), dict)]
        if targets:
            listing = getattr(self, "_opening_listing", "")
            if not listing:
                lister = self.tools.get("app_list")
                if lister is None or "app_list" not in self.offered:
                    return None
                try:
                    if isinstance(self.permit(lister, {}), ToolResult):
                        return None
                    result, _ = self.call_tool(lister, {})
                except Exception:
                    return None
                if not result.ok:
                    return None
                listing = result.text
            for args in targets:
                where = args["window"]
                n = replay_runs.window_number(listing, where["title"], where.get("app", ""))
                if n is None:
                    return None  # no partial replay when any target is ambiguous
                args["window"] = n
        size = int(_lim(self, "steps.max_steps"))
        if size < 1 or any(s["tool"] not in self.tools for s in steps):
            return None
        for start in range(0, len(steps), size):
            if start and (self.budget() or self.person_waiting() or self.ctx.cancel.is_set() or self.interrupted()):
                self.remind("replayed", prompts.REPLAY_STOPPED)
                return None
            args = {"steps": steps[start:start + size], "read_after": start + size >= len(steps)}
            call_id = f"replay_{start // size}"
            ended = self.harness_call("do_steps", args, model="replay", call_id=call_id, say=prompts.REPLAYED_SAY)
            events = self.session.events()
            self._replayed_at = len(events)
            if ended:
                return ended
            last = next((e for e in reversed(events) if e["type"] == "tool" and e.get("call_id") == call_id), {})
            if not last.get("ok"):
                break
        if not last.get("ok"):
            replay_runs.forget(self.ctx.goal)
        elif _lim(self, "run.replay_finish") and "finish" in self.tools:
            # speed-screen.md 15: the list ran through, so the harness sends the finish; it is
            # checked as any finish, and a refusal hands the run to the driver with the reason.
            self.replay_finishing = True
            try:
                ended = self.harness_call("finish", {
                    "status": "done", "answer": replay_answer(str(last.get("content") or "")),
                    "evidence": prompts.REPLAY_EVIDENCE.format(result=str(last.get("content") or "")[-2500:])},
                    model="replay", call_id="replay_finish")
            finally:
                self.replay_finishing = False
            if ended:
                return ended
        self.remind("replayed", prompts.REPLAYED if last.get("ok") else prompts.REPLAY_STOPPED)
        return None

    def harness_call(self, name: str, args: dict, model: str, call_id: str, say: str = "") -> Outcome | None:
        """One call the harness makes in the driver's place, logged as an assistant message
        holding it (model names who made it), then Run.act: prepare, the gate, call_tool, record."""
        call = ToolCall(call_id, name, args)
        self.session.append("assistant", message={
            "role": "assistant", "content": say, "tool_calls": [{
                "id": call.id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]},
            model=model, seconds=0, usage={"prompt": 0, "cached": 0, "completion": 0, "reasoning": 0})
        return self.act([call])

    def opening_read(self) -> None:
        """speed-screen.md 15: before the driver's first reply, read the window the goal names by
        its title (steps.opening_read "named"), or else the first one listed ("front"), as an
        app_read the harness makes: through the gate, logged like a driver's call, so the replay
        learns the window from it. Nothing happens when it is off, after any reply, or when no
        single window fits."""
        how = str(_lim(self, "steps.opening_read") or "off")
        listing = getattr(self, "_opening_listing", "")
        if how == "off" or not listing or self.ctx.depth or "app_read" not in self.offered \
                or self.plan_first() or any(e["type"] == "assistant" for e in self.session.events()):
            return
        from .replay_runs import opening_window
        n = opening_window(listing, self.ctx.goal, front=how == "front")
        if n is None:
            return
        try:
            self.harness_call("app_read", {"window": n, "mode": "both"}, model="harness",
                              call_id="opening_read", say=prompts.OPENING_READ)
        except Exception:
            pass                        # a bonus: the driver reads it itself as before

    def _last_verify(self) -> tuple:
        e = next((e for e in reversed(self.session.events()) if e["type"] == "verify"), {})
        return e.get("ok"), str(e.get("reason") or "")

    def verified_hook(self, ok, reason: str) -> None:
        self.hook("verify", ok=ok, reason=reason)

    def not_met(self, call: ToolCall, answer: str, lines: str) -> Outcome | ToolResult:
        """The driver gets exactly the failing lines and goes on; the second time the run ends
        `doubted` and the person is told which lines (verification.md, 4)."""
        if self.interrupted():
            return ToolResult(prompts.TAKEN_OVER, ok=False)
        self.rounds += not self.replay_finishing        # the driver keeps its own rounds
        if not self.replay_finishing and self.rounds >= _lim(self, "run.max_rounds"):
            self.verified = f"doubted: {lines}"
            self.record(call, ToolResult(prompts.FINISH_DOUBTED))
            return self.end("doubted", answer)
        self.think_next = True
        return ToolResult(prompts.REVIEW_REFUSED.format(lines=lines), ok=False)

    def acceptance_turn(self, request: str) -> dict | None:
        """This request's acceptance entry, or None (no reviewer, or the helper gave no list)."""
        if self.reviewer is None:
            return None
        turn = acceptance.current(acceptance.load(self.session.dir))
        from .held import scrub             # both sides with the person's secrets held (review S3)
        kept = getattr(self.session, "held", None)
        if not turn or " ".join(scrub(str(turn.get("request") or ""), kept).split()) != \
                " ".join(scrub(request, kept).split()):
            return None
        return turn

    def review_finish(self, turn: dict, answer: str, background: str = "",
                      finish_id: str = "") -> "review.Verdict":
        """The reviewer, with its own log in <session>/review/<n>/."""
        folder = self.session.dir / "review"
        n = 1 + (sum(1 for d in folder.iterdir() if d.name.isdigit()) if folder.is_dir() else 0)
        (folder / str(n)).mkdir(parents=True, exist_ok=True)
        log = Session(f"{self.session.id}/review/{n}", folder / str(n))
        files = review.written(self.session.events(), self.ctx.workdir, self.turn_started)
        lines = list(turn.get("lines") or [])
        try:
            quick = review.quick_pass(turn["request"], lines, files, answer, self.checker)
        except Exception:               # the reviewer decides, as before
            quick = None
        if quick is not None:
            log.append("review_verdict", lines=quick.lines, steps=0, seconds=quick.seconds, quick=True)
            return quick
        if finish_id and self.fork_review():
            # verification.md, 23 Nov: the review as the finish call's result in the driver's own
            # conversation, so the run so far is a cache hit; the fresh reviewer when it cannot fork.
            try:
                forked = review.review_forked(
                    turn["request"], lines, files, answer, driver=self.driver,
                    history=self.session.messages(), schemas=self.schemas, finish_id=finish_id,
                    ctx=self.ctx, parent_tools=self.tools, background=background, count=self.count, log=log)
            except Exception as e:      # a fork that breaks falls back; it never ends the run
                log.append("review_fork_failed", error=f"{type(e).__name__}: {e}"[:300])
                forked = None
            if forked is not None and forked.ran:
                return forked
        return review.review(turn["request"], list(turn.get("lines") or []), files, answer,
                             reviewer=self.reviewer, ctx=self.ctx, parent_tools=self.tools,
                             background=background, count=self.count, log=log)

    def fork_review(self) -> bool:
        """`[review] fork = false` in cuse.toml keeps the fresh, independent reviewer. Only our own
        providers fork: they cache the shared prefix."""
        from . import llm
        setting = (getattr(self.ctx.config, "review", None) or {}).get("fork", True)
        return bool(setting) and isinstance(self.driver, (llm.Chain, llm.Model))

    # ---- after each reply: stalls and the plan ------------------------------------------------

    def watch(self, call: ToolCall, result: ToolResult) -> None:
        """Note the facts a stall is made of. Core tools touch no surface and are left out."""
        if getattr(getattr(self, "ctx", None), "state", {}).get("resolver"):
            from . import observation
            with contextlib.suppress(Exception):
                observation.record(self, call, result)
        tool = self.tools.get(call.name)
        self.last_steps.append(f"{call.name}({json.dumps(call.args, ensure_ascii=False)[:200]}) -> "
                               f"{'ok' if result.ok else 'failed'}: {result.text[:150]!r}")
        if not result.ok:
            self.think_next = True      # think "plan": a failed call or a stopped list is worth a thought
        if call.name == "wait" and result.ok:
            self.waited = True          # the next read is the check after waiting, not a repeat
            return
        if tool is not None and tool.toolset == "core":
            # bridge.md 2: the same call with the same arguments repeated is a stall whatever the
            # tool (a local model sent one `note` fifteen times and nothing caught it).
            same = (call.name, json.dumps(call.args, sort_keys=True))
            n = self.core_same[1] + 1 if same == self.core_same[0] else 1
            self.core_same = (same, n)
            if n >= _lim(self, "run.same_core"):
                self.stall = f"you sent the same {call.name} call {n} times in a row."
                self.core_same = (None, 0)
            return
        if tool is None:
            return
        self.core_same = (None, 0)
        waited, self.waited = self.waited, False
        key = (call.name, json.dumps(call.args, sort_keys=True), self.signature)
        # data["new"]: the tool says the same call returned something new (browser_devtools'
        # captured requests grew), so a repeat on the same page is not a stall.
        fresh = isinstance(result.data, dict) and result.data.get("new") is True
        if self.signature is not None and key in self.tried and not waited and not fresh:
            self.stall = f"you called {call.name} with the same arguments twice on an unchanged surface."
        self.tried.add(key)
        self.repeats(call, result)
        if result.signature is None:
            # Tools that report no surface (shell, files): the same failed call and arguments
            # three times running is a stall too.
            same = (call.name, json.dumps(call.args, sort_keys=True))
            n = self.failed[1] + 1 if same == self.failed[0] else 1
            self.failed = (same, n) if not result.ok else (None, 0)
            if not result.ok and n >= _lim(self, "run.unchanged"):
                self.stall, self.stall_command = f"you sent the same failing {call.name} call {n} times in a row.", True
                self.failed = (None, 0)
        if result.signature is not None:
            self.signature = result.signature
            if waited and tool.effect == "read":
                return                  # the same view after a wait: the page was still loading
            self.views.append(result.signature)
            same_view = _lim(self, "run.same_view")
            if self.views.count(result.signature) >= same_view:
                self.stall = f"the surface has looked the same for the last {same_view} reads or actions."
        if tool.effect != "read" and result.changed is not None:
            self.unchanged = self.unchanged + 1 if result.changed is False else 0
            unchanged = _lim(self, "run.unchanged")
            if self.unchanged >= unchanged:
                self.stall = f"your last {unchanged} actions changed nothing."

    def app_notes(self, call: ToolCall, result: ToolResult) -> None:
        """The person's notes for an app (app_notes.py, FF-062), as a reminder the first time
        this run works in it: the app `app_open` named, or the app of the window an app or screen
        call worked in. A sub-agent's run gets none (its lead has them)."""
        if not result.ok:
            return
        tool = (getattr(self, "tools", None) or {}).get(call.name)
        if tool is None or tool.toolset not in ("app", "screen") or self.ctx.depth or not _lim(self, "apps.notes"):
            return
        names = [call.args.get("target")] if call.name == "app_open" else []
        data = result.data if isinstance(result.data, dict) else {}
        names += [data.get("app"), _app_of(data.get("hwnd"))]
        shown = self.ctx.state.setdefault("app_notes_shown", set())
        from . import app_notes
        text = app_notes.shown_for(self.ctx.config.root, [n for n in names if n], shown,
                                   int(_lim(self, "apps.notes_chars") or 0))
        if text:
            self.remind("app_notes", text)

    def repeats(self, call: ToolCall, result: ToolResult) -> None:
        """Repeats that a reworded call hides (internal notes, FF-026, FF-027): the same
        `browser_open` address, normalised, opened again within `run.open_again` seconds, and the
        same text typed `run.retype` times by any typing tool, are stalls: a reminder, like the
        others, never a stop or a question. Only calls that went through count. The stall's words
        never hold the typed text, and the address only by its host."""
        if not result.ok:
            return
        window = _lim(self, "run.open_again")
        if call.name == "browser_open" and window:
            where = open_address(call.args.get("url"))
            now, last = time.monotonic(), self.opened.get(where)
            if where:
                self.opened[where] = now
            if where and last is not None and now - last <= float(window):
                from urllib.parse import urlsplit
                host = urlsplit(where).hostname or where
                self.stall = (f"you opened the same address on {host} again {now - last:.0f} seconds after "
                              "opening it; the page is already open, so read it rather than open it again.")
        times = _lim(self, "run.retype")
        if times:
            import hashlib
            for text in typed.texts(call.name, call.args):
                if len(text.strip()) < 3:
                    continue            # a digit, a "y": typed again for good reason
                h = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
                n = self.typed_seen[h] = self.typed_seen.get(h, 0) + 1
                if n >= int(times):
                    self.stall = (f"you typed the same text ({len(text)} characters) {n} times in this run, "
                                  f"with {call.name} this time; read what the field holds before typing it again.")
                    self.typed_seen[h] = 0

    def review(self) -> None:
        """A stall gets a reminder with the plan (and, the second time, a stronger model's
        advice); otherwise the plan comes back only on the first step after a compaction, which
        may have folded it into the summary (looser-limits.md, section 6)."""
        plan = render_plan(self.ctx.state.get("plan") or [])
        if self.stall:
            self.stalls += 1
            self.think_next = True
            self.hook("stall", text=self.stall)
            most = None if self.ctx.state.get("plan_mode") else _lim(self, "run.blocked_stalls")
            if self.blocker.stalled(most, _lim(self, "run.blocked_moves"), self.stall_command):
                # one message, not "another route" and "finish" side by side
                self.pending = [p for p in self.pending if not (p[0] == "milestone" and " is stuck (" in p[1])]
                self.remind("stall", prompts.STUCK.format(fact=self.stall) + "\n" + prompts.PLAN_NOW.format(plan=plan))
                said = prompts.BLOCKED_AGAIN if self.blocker.again else prompts.BLOCKED
                self.remind("blocked", said.format(n=self.blocker.stalls, tried=self.blocker.said()))
            else:
                ladder = self.progress.stuck(self.stall.rstrip("."))
                self.remind("stall", prompts.STALL.format(fact=self.stall) + "\n" + prompts.PLAN_NOW.format(plan=plan)
                            + (f"\n{ladder}" if ladder else ""))
            self.stall, self.stall_command, self.unchanged = "", False, 0
            self.tried.clear()
            self.views.clear()
            self.opened.clear()
            if self.stalls == 2:
                self.advise(plan)
        elif self.ctx.state.get("plan") and all(s.get("status") == "done" for s in self.ctx.state["plan"]):
            # Showing a finished plan again only invites another update_plan; say what is left.
            # Only once a whole step has passed with the plan done and no finish: the model may
            # send the last plan update and the finish in separate replies.
            if self.done_since is None:
                self.done_since = self.steps
            elif not self.told_to_finish and self.steps > self.done_since:
                self.told_to_finish = True
                self.remind("finish", prompts.FINISH_NOW)
        else:
            self.done_since = None
            if self.replan and self.ctx.state.get("plan"):
                self.remind("plan", prompts.PLAN_NOW.format(plan=plan))
        if self.replan and self.sign_in_host.said:      # folded into the summary: the answer still needs it
            self.remind("sign_in_host", "\n\n".join(self.sign_in_host.said))
        self.replan = False
        drift_every = _lim(self, "run.drift_every")        # None: off
        if self.steps and drift_every and self.steps % drift_every == 0:
            self.drift(plan)

    def drift(self, plan: str) -> None:
        """bridge.md 2: every DRIFT_EVERY steps the checker is asked whether the last actions
        still serve the request. A no forces a replan; a checker that cannot answer changes nothing."""
        ask = getattr(self.checker, "yes_no", None)
        if ask is None:
            return
        facts = (f"Request: {self.ctx.goal}\nPlan:\n{plan or '(no plan)'}\nLast actions:\n" + "\n".join(list(self.last_steps)[-10:]))
        try:
            ok, _, why = ask("Do these last actions still serve the request, on the way to doing it?", facts)
        except Exception:
            return
        self.session.append("drift", ok=bool(ok), why=str(why or "")[:300])
        if not ok:
            self.think_next = True
            said = prompts.DRIFT_BLOCKED if self.blocker.on else prompts.DRIFT
            self.remind("drift", said.format(why=f" ({str(why)[:200]})" if why else ""))

    def advise(self, plan: str) -> None:
        """One call to the strong role for advice; a failure just means no advice."""
        strong = self.strong or _from_llm("provider", "strong", self.ctx.config)
        if strong is None:
            return
        goal = self.ctx.goal
        if self.ctx.state.get("request"):
            goal += f"\n\nLatest request: {self.ctx.state['request']}"
        facts = prompts.ADVICE_FACTS.format(goal=goal, tools=", ".join(self.offered), plan=plan,
                                            steps="\n".join(self.last_steps))
        try:
            reply = strong.chat([{"role": "system", "content": prompts.ADVISOR},
                                 {"role": "user", "content": facts}], None, max_tokens=600)
        except ProviderError:
            return
        self.count(reply.usage, reply.model)
        advice =" ".join(reply.content.split()[:_lim(self, "model.advice_words")])
        if advice:
            self.remind("advice", prompts.ADVICE.format(advice=advice))

    # ---- reminders, usage, the end ---------------------------------------------------------------

    def reads_saved(self, call: ToolCall, result: ToolResult) -> bool:
        """A read_file of a text this session saved in its out/ folder: never cut again, the
        read tool's own paging bounds it (looser-limits.md, section 2)."""
        if call.name != "read_file":
            return False
        path = (result.data or {}).get("path") or (call.args or {}).get("path") or ""
        try:
            return platform_paths.resolved(path).is_relative_to((self.session.dir / "out").resolve())
        except (OSError, ValueError, TypeError):
            return False

    def plan_first(self) -> bool:
        """[limits] plan_first = 1: the first call must be update_plan. Off by default
        (looser-limits.md, section 6): a one-step task needs no plan."""
        from . import limits as catalogue
        return bool(int(catalogue.value(self.ctx.config, "plan_first") or 0))

    def plan_alone(self, calls: list[ToolCall]) -> None:
        """A reply that only updates the plan wastes a step; the second in a row gets a reminder."""
        if not all(c.name == "update_plan" for c in calls):
            self.lone_plans = 0
            return
        self.lone_plans += 1
        if self.lone_plans >= 2:
            self.lone_plans = 0
            self.remind("plan_alone", prompts.PLAN_ALONE)

    def only_reading(self) -> None:
        """bridge.md 2: many replies in a row that only read, with no plan to hold them to: get what
        is missing or finish. Never in plan mode, where reading is all the run may do."""
        due = self.reads.due(_lim(self, "run.read_streak"))
        if due and not self.planned and not self.ctx.state.get("plan_mode"):
            self.remind("read_streak", prompts.READ_STREAK.format(n=self.reads.count))

    def saw_try(self, call: ToolCall, result: ToolResult) -> None:
        self.blocker.saw(self.tools.get(call.name), call.args, result, _lim(self, "run.blocked_moves"))

    def heard(self) -> None:
        """New words for the run: the reading and the blocker before them are over, and a reminder about
        either that has not gone out yet would now talk past them."""
        self.reads.reset()
        self.blocker.reset()
        self.pending = [p for p in self.pending if p[0] not in ("read_streak", "blocked")]

    def remind(self, kind: str, text: str) -> None:
        self.pending.append((kind, text))

    def prompt_hook(self, text: str) -> None:
        said = self.hook("prompt", text=text)
        if said.blocked:
            self.prompt_blocked = said.reason

    def session_hook(self, event: str, **payload) -> None:
        """session_start and session_end: the main agent's only (Claude Code's SessionStart and
        SessionEnd); a sub-agent's run is not a session."""
        if not self.ctx.depth:
            self.hook(event, **payload)

    ROUTES = ("driver", "helper", "strong")

    def routed(self, messages) -> "object":
        """agents-next.md 4: the model for this driver call. A `route` hook may name a role; the
        first step is "first", a step after a failed call "retry" (which keeps the model that
        failed, so its cache stays), any other "next". Without a hook the driver is the
        default unless the person enabled adaptive routing."""
        if not any(h.on == "route" for h in self.hooks):
            if getattr(self.ctx.config, "adaptive", {}).get("routing"):
                from . import routing
                return routing.select(self, messages)
            return self.driver
        prev = getattr(self, "route_last", "driver")
        failed = bool(self.last_steps) and "-> failed" in self.last_steps[-1]
        reason = "first" if self.steps == 0 else ("retry" if failed else "next")
        role = prev
        if reason != "retry":
            images = any(isinstance(m.get("content"), list) and any(
                isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
                for m in messages[-3:] if isinstance(m, dict))
            said = self.hook("route", step=self.steps + 1, reason=reason, previous=prev,
                             last=list(self.last_steps)[-3:], prompt=int((self.last_prompt or (0,))[0] or 0),
                             images=images)
            role = said.model if said.model in self.ROUTES else "driver"
        drv = self.driver
        if role in ("helper", "strong"):        # the configured model of that role, as elsewhere
            drv = getattr(self, role) or _from_llm("provider", role, self.ctx.config) or self.driver
            if drv is not self.driver:
                setattr(self, role, drv)        # built once, then kept for the run
        if drv is self.driver:
            role = "driver"                     # no such model: the driver, and the log says so
        if role != prev:
            self.session.append("route", role=role, previous=prev, reason=reason,
                                model=getattr(drv, "name", "") or type(drv).__name__)
        self.route_last = role
        return drv

    def hook(self, event: str, **payload) -> hooks.HookResult:
        """The person's hooks of `event`; their notes become reminders. Never raises."""
        try:
            said = hooks.fire(event, self.ctx, self.hooks, **payload)
        except Exception:               # a broken hook must not break the run
            return hooks.HookResult()
        for note in said.notes:
            self.remind("hook", prompts.HOOK_NOTE.format(note=note))
        return said

    def left(self) -> dict:
        """What is left of this run's token and time budget (tasks give children part of it)."""
        limit = self.ctx.config.limit
        with self.tally:
            used = self.usage.prompt - self.usage.cached + self.usage.completion
        tokens, seconds = int(limit("tokens") or 0), int(limit("seconds") or 0)
        spent = int(awake.clock() - self.started - getattr(self, "person_wait", 0.0))
        return {"tokens": max(0, tokens - used) if tokens > 0 else None,      # None: that budget is off
                "seconds": max(0, seconds - spent) if seconds > 0 else None}

    def refresh_mcp(self) -> None:
        """A server said its tool list changed: list it again, and swap its tools in this run.
        Changed or new definitions stay held until the person approves them (the pins)."""
        if self.ctx.depth or not any(t.toolset == "mcp" for t in self.tools.values()):
            return
        from . import mcp, monitor
        m = mcp.manager()
        if not m.relist():
            return
        fresh = {t.name: t for t in mcp.tools(monitor.offered(self.ctx.config)[0])}
        gone = [n for n, t in self.tools.items() if t.toolset == "mcp" and n not in fresh]
        for n in gone:
            self.tools.pop(n, None)
        self.tools.update(fresh)
        self.remind("mcp", "[harness] An MCP server changed its tools. Now: "
                    + (", ".join(sorted(fresh)) or "none") + ". New or changed ones wait for the person's approval.")

    def person_waiting(self) -> bool:
        """Is a note of the person's in the inbox, unread? (Another agent's message or a pane
        note is not the person's and steers nothing.) [limits] run.steer = 0 turns it off."""
        inbox = self.ctx.state.get("inbox")
        if inbox is None or not hasattr(inbox, "queue"):
            return False
        from . import limits as catalogue
        if not catalogue.value(self.ctx.config, "run.steer"):
            return False
        with inbox.mutex:
            items = list(inbox.queue)
        waits = self.notes_wait()
        return any(isinstance(x, dict) and x.get("release") or not (waits and not (isinstance(x, dict) and x.get("now")))
                   and (isinstance(x, str) and x.strip() or isinstance(x, dict) and "pane" not in x
                        and str(x.get("text") or "").strip())
                   for x in items)

    def notes_wait(self) -> bool:
        """steering.md 2: do the person's notes wait for the current plan step to end? With
        [limits] run.note_wait on and a plan made; a note sent "now" never waits."""
        from . import limits as catalogue
        return bool(self.planned and catalogue.value(self.ctx.config, "run.note_wait"))

    def deliver_note(self, item) -> None:
        if isinstance(item, dict):      # {"text", "from_phone"?, "now"?}
            text = str(item.get("text") or "").strip()
            if text:
                self.heard()
                self.session.append("user", content=PERSON_NOTE.format(text=text), from_person=True,
                                    **({"from_phone": True} if item.get("from_phone") else {}))
                self.hook("note", text=text)
            return
        text = str(item or "").strip()
        if text:
            self.heard()
            self.session.append("user", content=PERSON_NOTE.format(text=text), from_person=True)
            self.hook("note", text=text)

    def read_inbox(self) -> None:
        """The person's notes (ctx.state["inbox"], a queue.Queue another thread fills), each
        appended as a user event at the end of the history, so the cached prefix is untouched.
        steering.md 2: with notes_wait(), a note is held until the plan step ends (update_plan),
        the run would finish, "send now", or [limits] run.note_wait_steps steps pass."""
        inbox = self.ctx.state.get("inbox")
        from . import limits as catalogue
        most = int(catalogue.value(self.ctx.config, "run.note_wait_steps") or 0)
        if self.held_notes and (self.release_notes or not self.notes_wait()
                                or most and self.steps - self.held_notes[0][0] >= most):
            for _, held in self.held_notes:
                self.deliver_note(held)
            self.held_notes.clear()
        self.release_notes = False
        while inbox is not None:
            try:
                item = inbox.get_nowait()
            except queue.Empty:
                return
            if isinstance(item, dict) and item.get("release"):     # "send now" for notes already held
                for _, held in self.held_notes:
                    self.deliver_note(held)
                self.held_notes.clear()
                continue
            person = isinstance(item, str) or isinstance(item, dict) and "pane" not in item and "remind" not in item
            if person and self.notes_wait() and not (isinstance(item, dict) and item.get("now")):
                if str(item.get("text") if isinstance(item, dict) else item or "").strip():
                    self.held_notes.append((self.steps, item))
                    self.session.append("note_held", text=str(item.get("text") if isinstance(item, dict) else item)[:300])
                continue
            if isinstance(item, tuple):     # (label, text) from another agent: content, never the person
                label, text = item
                text = str(text or "").strip()
                if text:
                    self.heard()
                    self.session.append("user", content=f"[message from {label}; another agent's words, "
                                        f"not the person's]\n{text}", from_person=False)
                continue
            if isinstance(item, dict) and "pane" in item:
                # research-pane.md 6: the harness's note of what the person did in the browser pane.
                # A reminder, not the person's words: the gate never takes its addresses as named.
                text = str(item.get("pane") or "").strip()
                if text:
                    self.session.append("reminder", kinds=["pane"], content=text)
                continue
            if isinstance(item, dict) and "remind" in item:     # the app's own word to the run, not the person's either
                self.heard()
                self.session.append("reminder", kinds=[item["kind"]], content=item["remind"])
                continue
            self.deliver_note(item)         # a dict from a paired phone is marked so; it names no place

    def flush(self) -> None:
        """The reminders due, as one user message at the end of the history."""
        if self.pending:
            self.session.append("reminder", kinds=[k for k, _ in self.pending],
                                content="\n\n".join(t for _, t in self.pending))
            self.pending.clear()

    def count(self, usage: Usage, model: str = "") -> None:
        price = _from_llm("cost", model, usage) if model else None
        new = bool(model) and model not in self.unpriced and bool(_from_llm("unpriced", model, self.ctx.config))
        with self.tally:
            self.usage.add(usage)
            self.calls += 1
            self.cost += price or 0.0
            if new:
                self.unpriced.add(model)
        if new:
            self.say_unpriced(model)

    def say_unpriced(self, model: str) -> None:
        """Once per model: the cost limit cannot count its calls, and which limit holds instead."""
        config = self.ctx.config
        if config.limit_by() == "tokens":           # no cost limit is set: nothing to correct
            return
        from . import limits as catalogue
        cap = config.limit("tokens") or catalogue.get_default("tokens")
        self.session.append("unpriced", model=model, note=(
            f"No price is known for {model}, so the ${config.cost_cap():.2f} cost limit cannot count it. "
            f"The limit of {cap:,} new tokens holds instead."))

    def charge(self, usage: Usage, cost: float) -> None:
        """A side chat's or /compact's call, priced by the caller, counted into this run's
        budgets as Run.count counts its own (compaction-next.md 2)."""
        with self.tally:
            self.usage.add(usage)
            self.calls += 1
            self.cost += float(cost or 0.0)

    def add_child(self, usage: dict) -> None:
        """A sub-agent's outcome usage, added to this run's (delegate calls it from its thread).
        Its tokens count against this run's token budget too."""
        with self.tally:
            self.usage.add(Usage(*(int(usage.get(k, 0)) for k in ("prompt", "cached", "completion", "reasoning"))))
            self.calls += int(usage.get("calls", 0))
            self.cost += float(usage.get("cost", 0.0))
            self.unpriced.update(usage.get("unpriced") or ())
            self.children += 1 + int(usage.get("sub_agents", 0))

    def release(self) -> None:
        """What ends with the run however it ends: its tasks, its turn at the real input, its place
        for side calls, and all that `close` closes. Never raises; the second time it does nothing."""
        if getattr(self, "released", False):
            return
        try:
            if self.ctx.depth == 0 and self.ctx.state.get("board") is not None:
                from .tools import tasks
                tasks.cancel_all(self.ctx)   # a run's background tasks end with it
        except Exception:
            pass
        try:
            if (getattr(self.ctx.config, "desktop", None) or {}).get("handover") == "on":
                from agent import primitives
                primitives.TURN = None      # no run is using real input now
        except Exception:
            pass
        if self.control.get("run") is self:
            self.control.pop("run", None)       # side calls from now on wait for the next run
        self.close()
        self.released = True

    def close(self) -> None:
        """Stop what this run started: background commands (its own processes, by id) and the
        browser tabs it opened, with a headless Chrome. The person's own tabs are never closed:
        Page.close closes only the tabs the Page opened or followed."""
        try:
            from .tools import shell
            shell.close(self.ctx)
        except Exception:
            pass
        try:
            from . import code
            code.close(self.ctx)        # run_code's read grant on the working folder
        except Exception:
            pass
        if getattr(self, "own_desktop", False):
            try:
                from .tools import app as app_tools
                app_tools.leave_own_desktop()
            except Exception:
                pass
        helper = self.ctx.state.get("admin_helper")
        if helper is not None:                      # the helper lives only as long as the run
            try:
                helper.stop()
            except Exception:
                pass
        try:
            from .tools import browser
            browser.close(self.ctx)
        except Exception:
            pass
        try:
            from .tools import app      # only the windows this run opened, by handle
            app.close(self.ctx)
        except Exception:
            pass

    def round_end(self, why: str) -> None:
        """Why this round ended, for cuse/rounds.py (run() copies state, so a shared box)."""
        box = self.ctx.state.get("round_box")
        if isinstance(box, dict):
            box["end"] = why

    def out_of_budget(self, name: str) -> Outcome:
        """One last call, with no tools, for a summary of what was and was not done."""
        self.round_end(name)                        # goal-rounds.md: which budget ended the round
        self.remind("budget", prompts.OUT_OF_BUDGET.format(name=name))
        try:
            reply = self.ask(tools=False)
        except ProviderError:
            reply = None
        return self.end("out_of_budget", reply.content if reply else "")

    def end(self, status: str, answer: str = "") -> Outcome:
        if getattr(self, "_replayed_at", None) is not None and not (status == "done" and self.verified == "yes"):
            from . import replay_runs
            replay_runs.forget(self.ctx.goal)   # a replay that did not end checked is not tried again
        seconds = round(awake.clock() - self.started, 1)
        slept = round(time.time() - getattr(self, "wall_started", time.time()) - seconds)
        self.release()
        u = self.usage
        usage = {"prompt": u.prompt, "cached": u.cached, "completion": u.completion,
                 "reasoning": u.reasoning, "cache_hit": round(u.cached / u.prompt, 3) if u.prompt else 0.0,
                 "calls": self.calls}
        # Cost. The tally in cuse.llm is process-wide and counts every model call (driver,
        # checker, advice, compaction, children's). A main run resets it when it starts, so its
        # report is the whole run, children included (they never reset it). A sub-agent runs
        # inside that, so its report would be the parent's: it states the price of its own
        # driver and advice calls instead, which delegate adds to the parent's outcome usage.
        usage["cost"] = round(self.cost, 10)
        report = _from_llm("usage_report") if self.ctx.depth == 0 else None
        if isinstance(report, dict) and "cost" in report:
            # The tally restarted with this run: side calls made before it are added back.
            usage["cost"] = round(report["cost"] + getattr(self, "prior_cost", 0.0), 10)
            # Per physical model (cache.md): every call of the run, driver, checker and children.
            usage["models"] = {m: {k: t.get(k, 0) for k in ("calls", "prompt", "cached", "completion", "cost")}
                               for m, t in (report.get("models") or {}).items()}
        if self.unpriced:
            usage["unpriced"] = sorted(self.unpriced)
        if self.children:
            usage["sub_agents"] = self.children
        self.hook("run_end", status=status, answer=answer)
        self.session_hook("session_end", status=status, answer=answer)
        pause = self.ctx.state.get("pause")
        if pause is not None and pause.is_set():    # ended while paused: close the pause first
            pause.clear()
            self.session.append("pause", on=False)
        from . import learn         # internal notes, 1: after a done run, one forked call may save a memory or skill
        learned = learn.after_run(self, status, answer)
        if resolver := self.ctx.state.get("resolver"):
            with contextlib.suppress(OSError, ValueError):
                resolver.flush()
        extra_status = {}
        if self.adaptive.get("verification") or "success_criteria" in self.ctx.state:
            from . import outcomes
            extra_status["completion"] = outcomes.completion(self, status)
        self.session.append("end", status=status, answer=answer, steps=self.steps, seconds=seconds, **extra_status,
                            usage=usage, verified=self.verified, **({"slept": slept} if slept > 5 else {}),
                            **({"learned": learned} if learned else {}))
        if (self.ctx.depth == 0 and getattr(self.ctx.config, "skills_propose", False)
                and not self.adaptive.get("procedures")):
            # A proposed skill (next-features.md, 4): off the run's path, its tokens not the run's.
            try:
                from . import proposals
                if proposals.worth_proposing(self.session):
                    helper = self.helper or _from_llm("provider", "helper", self.ctx.config)
                    threading.Thread(target=proposals.propose, args=(self.session, self.ctx.config, helper),
                                     daemon=True, name="skill-proposal").start()
            except Exception:
                pass
        return Outcome(status, answer, self.steps, seconds, usage, self.session.id, self.verified)


# ---- helpers ---------------------------------------------------------------------------------

MASK = "•••"


class Loader:
    """What use_tools and tool_search (tools/core.py) act on while a run loads tools lazily."""

    def __init__(self, run: "Run"):
        self.run = run

    def open(self, name: str) -> ToolResult:
        if name.startswith("mcp:"):
            from . import mcp
            prefix = mcp.tool_name(name[4:], "")
            names = sorted(n for n, t in self.run.tools.items() if t.toolset == "mcp" and n.startswith(prefix))
            if not names:
                return ToolResult(f"No tools of an MCP server {name[4:]!r} in this run.", ok=False)
            new = self.run.offer(names)
            return ToolResult(prompts.SET_OPENED.format(set=name, names=", ".join(new or names))
                              + self.run.opened_text(new or names), data={"added": new})
        sets = self.run.set_names()
        if name not in sets:
            return ToolResult(prompts.NO_SUCH_SET.format(set=name, sets=", ".join(sets)), ok=False)
        names = sorted(n for n, t in self.run.tools.items() if t.toolset == name)
        new = self.run.offer(names)
        if not new:
            return ToolResult(prompts.SET_ALREADY_OPEN.format(set=name, names=", ".join(names))
                              + self.run.opened_text(names), data={"added": []})
        return ToolResult(prompts.SET_OPENED.format(set=name, names=", ".join(new))
                          + self.run.opened_text(new), data={"added": new})

    def find(self, words: str) -> ToolResult:
        pool = [t for t in self.run.tools.values() if t.toolset != "core"]
        found = registry.search(pool, words)
        if found and (resolver := self.run.ctx.state.get("resolver")):
            found.sort(key=lambda t: resolver.score(resolver.option(t, {})), reverse=True)
        if not found:
            return ToolResult(prompts.NO_TOOLS_FOUND.format(words=words, sets=", ".join(self.run.set_names())))
        new = self.run.offer([t.name for t in found])
        lines = "\n".join(f"{t.name} ({t.toolset}): {t.description.split('. ')[0].strip().rstrip('.')}"
                          for t in found)
        return ToolResult(prompts.TOOLS_FOUND.format(lines=lines)
                          + self.run.opened_text([t.name for t in found]), data={"added": new})


def _mask(args: dict) -> dict:
    """A call's arguments for the log with the typed `text` hidden."""
    return {k: (MASK if k == "text" and v else v) for k, v in (args or {}).items()}


class _Seen:
    """The gate as approve.decide sees it, keeping its last decision for the loop."""

    def __init__(self, gate):
        self.gate, self.decision = gate, None

    def check(self, tool, args, ctx):
        self.decision = self.gate.check(tool, args, ctx)
        return self.decision

    def __getattr__(self, name):
        return getattr(self.gate, name)

MEDIA_TYPES = (".wav", ".ogg", ".opus", ".mp3", ".m4a", ".pdf", ".doc", ".docx", ".xls", ".xlsx",
               ".ppt", ".pptx", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")


def _media_attached(goal: str) -> bool:
    """Does the request's "Attached: a, b" line (the app, the phone, the terminal) name audio, a
    document or an image? Then the run gets the media toolset (multimodal.md 3)."""
    from .driver_images import ATTACHED
    text = str(goal or "")
    if ATTACHED not in text:
        return False
    names = text.rsplit(ATTACHED, 1)[1].split("\n", 1)[0].split(",")
    return any(n.strip().lower().endswith(MEDIA_TYPES) for n in names)


def _from_llm(name: str, *args):
    """Something from cuse.llm, or None when that module or its model is not there."""
    try:
        from . import llm
        return getattr(llm, name)(*args)
    except Exception:
        return None


class ClosedGate:
    """Stands in when cuse.gate is not there: reading tools run, nothing else does."""

    def check(self, tool: Tool, args: dict, ctx: Context) -> Decision:
        if tool.effect == "read":
            return Decision("allow", "", "reading only")
        return Decision("deny", "", "no permission gate is installed, so only reading tools may run")


def _default_gate(config: Config, checker):
    try:
        from .gate import Gate
    except ImportError:
        return ClosedGate()
    return Gate(config, checker)


OVERFLOW = ("context length", "context_length", "maximum context", "too many tokens", "prompt is too long")


def overflow(error: Exception) -> bool:
    """True when a provider's lasting error says the prompt is longer than the model takes."""
    text = str(error).lower()
    return bool(getattr(error, "lasting", False)) and any(w in text for w in OVERFLOW)


def _now(name: str, args: dict) -> str:
    """The call under way in a few words, for the island. Never what is typed: it may be a password."""
    from . import summary
    s = summary.summarize(name, args)
    last = name.rsplit("_", 1)[-1]
    if s.icon == "type" or last == "type" or name == "terminal_send":
        return "Typing"
    if s.icon == "key" or last == "key":
        return "Pressing keys"
    return summary.ongoing(s.text) if name in summary.TABLE else name.replace("_", " ").capitalize()


def _wait(fn, cancel: threading.Event, drop: threading.Event, taken: interrupt.Interrupt, hits: int):
    """Run a model call on a worker thread so a stop, or the person taking the PC (a hit after `hits`),
    can drop it. None if either came first; `drop` is then set, which closes a stream."""
    box: dict = {}
    wake = threading.Event()            # the call has ended, or the person took the PC

    def work():
        try:
            box["value"] = fn()
        except BaseException as e:      # handed to the caller's thread below
            box["error"] = e
        finally:
            wake.set()

    with taken.waking(wake):
        threading.Thread(target=work, daemon=True).start()
        while not box:
            if cancel.is_set() or taken.hits != hits:
                drop.set()
                return None
            wake.wait(0.1)
    if "error" in box:
        if cancel.is_set() or taken.hits != hits:       # the stop closed the reply: that error is the stop, not the model's
            return None
        raise box["error"]
    return box["value"]


_TYPES = {"string": str, "array": list, "object": dict, "boolean": bool, "null": type(None)}


def _is(value, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES.get(kind, object))


def _meant(unknown: list[str], names: list[str]) -> str:
    """A hint like "(you sent 'new_string': it is probably 'new')" when an unknown key is close
    to a real one; a model that guessed a name from habit fixes it in one try."""
    for key in unknown:
        close = difflib.get_close_matches(key, names, n=1, cutoff=0.5)
        if not close:                   # new_string for new: a prefix is as telling as a near spelling
            close = [n for n in names if key.startswith(n) or n.startswith(key)][:1]
        if close:
            return f" (you sent {key!r}: it is probably {close[0]!r})"
    return ""


def schema_fault(schema: dict, value, where: str = "") -> str:
    """What is wrong with `value` against a JSON schema (type, required, enum, unknown keys,
    nested items and properties), or "" when nothing is. Enough for flat tool schemas."""
    name = where or "the arguments"
    kinds = schema.get("type")
    if kinds:
        kinds = [kinds] if isinstance(kinds, str) else list(kinds)
        if not any(_is(value, k) for k in kinds):
            return f"{name} must be {' or '.join(kinds)}, not {type(value).__name__} {value!r:.60}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{name} must be one of {', '.join(map(str, schema['enum']))}, not {value!r:.60}"
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        unknown = [k for k in value if k not in props] if schema.get("additionalProperties") is False else []
        for key in schema.get("required") or []:
            if key not in value:
                fault = f"{name} lacks {key!r}" if where else f"{key!r} is missing"
                return fault + _meant(unknown, [key])
        if unknown:
            return (f"{unknown[0]!r} is not a parameter{f' of {where}' if where else ''}; the parameters "
                    f"are {', '.join(props)}" + _meant(unknown[:1], [k for k in props if k not in value]))
        for key, sub in props.items():
            if key in value:
                fault = schema_fault(sub, value[key], f"{where}.{key}" if where else key)
                if fault:
                    return fault
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for n, item in enumerate(value):
            fault = schema_fault(schema["items"], item, f"{name}[{n}]")
            if fault:
                return fault
    return ""


class _HookedApprover:
    """The person's approver with the approval hooks in front (platform.md, 3). A hook may
    refuse the call before the person is asked, or add a note to what they see; it can never
    answer yes. Everything else passes through to the real approver."""

    def __init__(self, inner, run: "Run"):
        self._inner, self._run = inner, run

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def ask(self, tool, args, decision):
        said = self._run.hook("approval", tool=getattr(tool, "name", str(tool)), args=args,
                              kind=getattr(decision, "kind", ""), reason=getattr(decision, "reason", ""))
        if said.blocked:
            self._run.session.append("approval_hook", tool=getattr(tool, "name", ""), blocked=True,
                                     reason=said.reason)
            return "no"
        if said.notes and hasattr(decision, "reason"):
            try:
                decision = type(decision)(**{**decision.__dict__,
                                             "reason": decision.reason + " | Hook note: " + " ".join(said.notes)})
            except Exception:
                pass
        import contextlib
        asking = getattr(self._run, "asking", None)
        with asking() if callable(asking) else contextlib.nullcontext():
            return self._inner.ask(tool, args, decision)
