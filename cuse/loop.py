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

import copy
import dataclasses
import difflib
import json
import os
import queue
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from agent import timing

from . import acceptance, awake, context, hooks, prompts, review, verify
from . import limits as catalogue
from .config import Config, load as load_config
from .session import Session
from .steps import STEP_TOOLS, Steps

OUTSIDE_SETS = {"web", "browser", "mcp", "app", "screen", "mail"}
from .tools import registry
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
PATH_ARGS = ("path", "src", "dst", "source", "dest", "destination", "from", "to", "target")


def may_run_together(tool: Tool, args: dict) -> bool:
    """May this call run beside neighbouring calls of the same reply (claude-code-adoption.md 4)?
    An explicit parallel_safe=False wins; browser, app, screen, clipboard and the core state tools
    share one surface and stay in order. Shell calls are not grouped for now: the live view and
    the gate's verdict reach a shell tool through one ctx.state slot (call_id, gate_last).
    Calls on the same path are split by Loop.same_path, not here."""
    if tool.parallel_safe is False:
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
    # A write to a path no other call of the group touches (Loop.same_path checks that).
    return tool.toolset == "files" or (tool.effect == "write" and "path" in (tool.parameters.get("properties") or {}))


def _call_paths(tool: Tool, args: dict, ctx) -> set[str]:
    """The paths a call names, as the tool resolves them when it can."""
    if tool is None:
        return set()
    out: set[str] = set()
    try:
        if tool.facts is not None:
            p = (tool.facts(args, ctx) or {}).get("path")
            if p:
                out.add(os.path.normcase(str(p)))
    except Exception:
        pass
    for k in PATH_ARGS:
        v = args.get(k)
        if isinstance(v, str) and v:
            out.add(os.path.normcase(os.path.normpath(v)))
    return out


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
        reviewer=None, fork_of: "Run | None" = None, plan: bool | None = None) -> Outcome:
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
    """
    config = config or load_config()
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
        if problem:
            session.append("end", status="error", answer=problem[0].upper() + problem[1:] + ".",
                           steps=0, seconds=0, usage={}, verified="")
            return Outcome("error", problem, 0, 0.0, {}, session.id)
    if toolsets is None:                # the driver's profile (which includes its provider's)
        chain = config.chain("driver")
        toolsets = ((_from_llm("profile", chain[0], config) if chain else None) or {}).get("toolsets") \
            or config.driver_provider().get("toolsets") or None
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
    # MCP servers' tools (docs/designs/mcp.md). A sub-agent cannot name "mcp" in its toolsets,
    # so at depth 1 it gets them when the configured toolsets have them, as the parent does.
    wants_mcp = "mcp" in set(toolsets or config.toolsets) or (depth > 0 and "mcp" in config.toolsets)
    if wants_mcp and getattr(config, "mcp", None):
        from . import mcp
        if depth == 0:
            mcp.manager().new_run()     # a server given up on gets its tries again
        tools.update({t.name: t for t in mcp.tools(config)})
        if follow_up is None and depth == 0:
            for server, held in sorted(mcp.manager().held.items()):
                if held:                # a definition changed or appeared after approval: off
                    session.append("mcp", server=server, ok=True, held=sorted(held),
                                   note=f"held until you run: cuse mcp approve {server}")
        if follow_up is None and depth == 0:
            for server, info in sorted(mcp.status().items()):
                if server in config.mcp and not info["ok"]:
                    session.append("mcp", server=server, ok=False, error=info["error"])
    if fork_of is not None:             # the parent's own tools, parent-only ones included (refused in prepare)
        tools = dict(fork_of.tools)
    only = (state or {}).get("only_tools")
    if only:                            # an agent definition's allowlist, inside its tool sets
        tools = {n: t for n, t in tools.items() if n in only or t.toolset == "core"}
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
        extra = "\n\n".join(p for p in (rules, brief, skills.extra(
            config.root, memory=config.memory if memory is None else memory,
            skills_index="skill_view" in tools), agents_line) if p)
    state = dict(state or {})
    if plan is not None:
        state["plan_mode"] = bool(plan)
    if state.get("plan_mode") and depth == 0 and fork_of is None:
        # Plan mode (claude-code-adoption.md, 5): the model is offered only the tools that read,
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
    limit = config.limit("context_tokens")
    windows = [int((config.providers.get(s.partition(":")[0]) or {}).get("num_ctx")
                   or (config.providers.get(s.partition(":")[0]) or {}).get("window") or 0) for s in config.chain("driver")]
    if any(windows):                    # as Run.context_limit: 0.8 of the smallest window
        limit = min(limit, int(0.8 * min(w for w in windows if w)))
    model = (config.chain("driver") or [""])[0]
    # Compaction rewrites everything after the goal message: the next call reads it uncached.
    usd = (_from_llm("cost", model, Usage(prompt=after_first)) or 0.0) \
        - (_from_llm("cost", model, Usage(prompt=after_first, cached=after_first)) or 0.0)
    driver = (config.providers.get(model.partition(":")[0]) or {}) if model else {}
    return {"limit": limit, "used": used, "by_kind": by_kind,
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


def compact_now(session: Session, config: Config, keep: str = "", helper=None) -> dict:
    """Compact a session that is not running (for /compact): stage 1's stubs, then the
    helper's summary of all but the newest messages; `keep` goes into the summarising
    instruction. Returns tokens before and after, and the stage reached (0 for nothing)."""
    before = context.estimate(session.messages())
    helper = helper or _from_llm("provider", "helper", config)
    event = context.compact(session, limit=0, helper=helper, keep=keep)
    return {"before": before, "after": context.estimate(session.messages()),
            "stage": event["stage"] if event else 0}


def _lim(run, key: str):
    """A catalogue limit for this run's config (None: off). A run without a config reads the
    current one, else the default."""
    return catalogue.get(getattr(getattr(run, "ctx", None), "config", None), key)


class Run:
    """One run's moving parts. Everything the model sees goes through self.session first."""

    def __init__(self, ctx: Context, tools: dict[str, Tool], *, driver, checker, strong, helper,
                 follow_up: str | None = None, reviewer=None):
        if str((getattr(ctx.config, "desktop", None) or {}).get("daemon", "off")) == "on":
            # computer-use-next.md 7: app_*, screen_* and look run in cuse's device daemon; the gate
            # stays here, with facts from the daemon's own state.
            from . import device_daemon
            tools = device_daemon.wrap(tools, ctx)
        self.ctx, self.session, self.tools = ctx, ctx.session, tools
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
        self.failed = (None, 0)         # (call and arguments, times in a row it failed)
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
        self.pending: list[tuple[str, str]] = []    # reminders (kind, text) for the next call
        self.warned: set[str] = set()   # budgets already at 80%
        self.silent = 0                 # replies in a row without a tool call
        self.refusals = 0               # finish calls the verifier turned down
        self.refused = ("", "")         # (answer, reason) of the last refused finish
        self.told_to_finish = False     # the "every step is done: finish" reminder went out
        self.done_since = None          # the step at which every plan step was first seen done
        self.verified = ""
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
        self.core_same: tuple = (None, 0)            # (core call and args, times running)
        self.last_steps: deque = deque(maxlen=10)   # one line per call, for the strong model
        self.prompt_blocked = ""        # a prompt hook's reason, when it stopped the request
        if ctx.approver is not None and not isinstance(ctx.approver, _HookedApprover):
            ctx.approver = _HookedApprover(ctx.approver, self)
        # Long work (bridge.md, 2): actions that cannot be repeated are journalled before they
        # run; the plan's steps are milestones with a share of the step budget and a ladder.
        from . import journal, milestones
        self.journal = journal.Journal(self.session.dir)
        self.journal_keys: dict[str, str] = {}      # call id -> its journal key
        self.progress = milestones.Progress.load(self.session.dir, int(ctx.config.limit("steps") or 60))
        # Provenance (core-next.md, B): where each result's text came from, for the gate's
        # from_content check. A sub-agent shares its parent's store (the same ctx.state key).
        if (getattr(ctx.config, "desktop", None) or {}).get("own") == "on" and ctx.depth == 0:
            from .tools import app as app_tools
            why = app_tools.use_own_desktop()
            self.own_desktop = not why
            if why:
                self.session.append("note", text=f"cuse's own desktop could not be made ({why}); apps open on yours")
        if (getattr(ctx.config, "desktop", None) or {}).get("handover") == "on":
            # The app layer's real input asks whose turn it is, as the screen tools do.
            from agent import primitives
            from .tools.screen import _turn
            primitives.TURN = lambda: (lambda r: r.text if r is not None else "")(_turn(ctx))
        from . import provenance
        if not isinstance(ctx.state.get("provenance"), provenance.Store):
            ctx.state["provenance"] = provenance.Store()

    # ---- the loop ---------------------------------------------------------------------------

    def go(self, extra: str = "") -> Outcome:
        """The run, with the PC kept from idle-sleeping meanwhile (keep-awake.md; [limits]
        keep_awake = 0 turns that off)."""
        from . import limits as catalogue
        with awake.hold(bool(int(catalogue.value(self.ctx.config, "keep_awake") or 0))):
            return self._go(extra)

    def _go(self, extra: str = "") -> Outcome:
        try:
            self.hooks = hooks.load(self.ctx.config)
        except hooks.HookError as e:    # a bad entry is reported, never skipped
            return self.end("error", str(e))
        try:
            self.begin(extra)
            if self.prompt_blocked:
                return self.end("stopped", f"A hook stopped this request: {self.prompt_blocked}")
            while True:
                self.hold()
                if self.ctx.cancel.is_set():
                    return self.end("stopped")
                self.compact_asked()
                spent = self.budget()
                if spent:
                    return self.out_of_budget(spent)
                self.compact()
                reply = self.ask()
                if reply is None:                   # stopped while the model was answering
                    return self.end("stopped")
                if not reply.tool_calls:
                    self.silent += 1
                    if self.silent >= _lim(self, "run.max_silent"):
                        return self.end("gave_up", reply.content)
                    self.remind("no_tool", self.no_call_reminder(reply))
                    continue
                self.silent = 0
                ended = self.act(reply.tool_calls)
                if ended:
                    return ended
                self.plan_alone(reply.tool_calls)
                self.review()
        except KeyboardInterrupt:
            self.ctx.cancel.set()
            return self.end("stopped")
        except ProviderError as e:
            return self.end("error", f"No model could be reached: {e}")

    def hold(self) -> None:
        """The app's Pause: wait while it is set (or until a stop). Called at the top of a step
        and again before a reply's first tool runs. Paused time is not run time."""
        pause = self.ctx.state.get("pause")
        if pause is not None and pause.is_set():
            paused_at = awake.clock()
            while pause.is_set() and not self.ctx.cancel.wait(0.1):
                pass
            self.started += awake.clock() - paused_at

    def compact_asked(self) -> None:
        """"Compact now" pressed in the app while the run was going: done here, at the top of
        a step, when no call is waiting for its results (conversation.md, section 2)."""
        if "compact" in self.control:
            keep = str(self.control.pop("compact") or "")
            try:
                compact_now(self.session, self.ctx.config, keep=keep, helper=self.helper)
            except Exception as e:      # the run goes on uncompacted; the log says why
                self.session.append("compaction_short", note=f"compact now failed: {type(e).__name__}")
            self.last_prompt = None
            self.compacted_at = context.estimate(self.session.messages())

    # ---- start --------------------------------------------------------------------------------

    def bot_checks(self) -> bool:
        """The agent may solve bot checks in this run (docs/designs/captcha.md). Locks are read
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
            self.session.append("system", content=prompts.SYSTEM)
            if solve:
                self.session.append("bot_checks", on=True)
            self.session.append("user", content=prompts.goal_message(self.ctx.goal, extra, str(self.ctx.workdir)),
                                turn=1, **({"effort": self.effort} if self.effort else {}))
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
        self.session_hook("session_start", source="resume")
        point = self.progress.resume_point()
        if point["records"] or point["next"]:
            # Carry on from the last closed milestone (bridge.md 2, Resume), not from the top.
            self.remind("milestones", "Where the work stood:\n" + "\n".join(point["records"])
                        + (f"\nNext: milestone {point['next']}: {point['next_text']} ({point['left']} left). "
                           "Do not redo the closed ones." if point["next"] else ""))
        unsettled = self.journal.unsettled()
        if unsettled:
            self.remind("journal", "Before the run stopped, these were started and never marked done, so they "
                        "may have happened. Check each before doing it again; ask the person if you cannot tell:\n"
                        + "\n".join(f"- {e.get('what')}" for e in unsettled))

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
        priced = self.cost > 0 or self.usage.prompt == 0   # before the first call: assume priced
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
        after a compaction the next waits until the history has grown by a third of the limit."""
        limit = self.context_limit() if force is None else force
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
            self.session.append("compaction_short", tokens=self.compacted_at, limit=limit,
                                note="cannot get under the limit; carrying on over it")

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
        chain's own retries did not outlast) is asked again, RETRIES times, RETRY_WAIT apart."""
        self.read_inbox()
        try:
            self.refresh_mcp()
        except Exception:                       # a server's trouble must not end the run
            pass
        self.flush()
        messages = self.session.messages()
        if getattr(self, "driver_sees", False):
            from . import driver_images
            messages = driver_images.attach(self.session.entries(), self.session._events)
        cap = self.ctx.config.limit("step_tokens") if tools else None     # O11: a step's reply is short
        # O1: the driver's reply streams (a stop closes it at once, so it stops paying); a
        # listener in ctx.state gets the pieces. Deltas never enter the log. Only our own
        # providers take these arguments; a provider's `stream = false` turns it off.
        from . import llm
        on_delta = self.ctx.state.get("on_delta") or (lambda d: None)
        streams = isinstance(self.driver, (llm.Chain, llm.Model))
        extra = {"on_delta": on_delta, "cancel": self.ctx.cancel} if streams else {}
        if streams and self.effort:     # the person's effort wins over the profile's plan
            extra["thinking"] = self.effort
        if streams and tools:
            if not self.effort and self.profile.get("think") == "plan":
                # Thinking where it pays: the first step, and the step after a stall or a refused finish.
                extra["thinking"] = self.steps == 0 or self.think_next
            if self.calls_mode:
                extra["calls"] = self.calls_mode
        self.think_next = False
        shrunk = False
        retries = _lim(self, "run.retries")
        for attempt in range(retries + 1):
            try:
                self.control["in_call"] = True
                reply = _wait(lambda: self.driver.chat(messages, self.schemas if tools else None,
                                                       max_tokens=cap, **extra), self.ctx.cancel)
                break
            except ProviderError as e:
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
                if attempt == retries or getattr(e, "lasting", False):
                    raise
                self.session.append("retry", attempt=attempt + 1, error=str(e)[:300])
                if self.ctx.cancel.wait(self._retry_wait()):
                    return None
            finally:
                self.control["in_call"] = False
        if reply is None:
            return None
        self.count(reply.usage, reply.model)
        if getattr(reply, "repeated", False) and not getattr(self, "repeat_retried", False):
            # The repetition guard cut the stream (next-batch.md, 3): a failed reply, dropped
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
            # Cost-aware empty retry (next-batch.md, 3): an empty reply that used many tokens is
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
        self.hold()                     # a pause pressed while the model replied holds its tools
        i = 0
        while i < len(calls):
            if self.ctx.cancel.is_set():    # go() ends the run as stopped
                for call in calls[i:]:
                    self.record(call, ToolResult(prompts.STOPPED, ok=False))
                return None
            j = i + 1
            if self.parallel(calls[i]):
                while j < len(calls) and self.parallel(calls[j]) and not self.same_path(calls[i:j], calls[j]):
                    j += 1
            batch, i = calls[i:j], j
            prepared = [self.prepare(call, skip) for call in batch]
            # Replay learns from calls sent alone too (bridge.md section 3): their facts, read before they run.
            steps = self.ctx.state.get("steps")
            before = [steps.facts_before(p, call.args) if steps and isinstance(p, Tool) else None
                      for call, p in zip(batch, prepared)]
            for call, prep, seen, (result, seconds, outside) in zip(batch, prepared, before,
                                                                    self.execute(batch, prepared)):
                tool = self.tools.get(call.name)
                if call.name == "finish" and result.ok:
                    ended = self.finish(call)
                    if isinstance(ended, Outcome):
                        return ended
                    result = ended
                self.record(call, result, seconds, outside, note=self.allowed_notes.pop(call.id, ""),
                            ran=isinstance(prep, Tool))
                if steps and isinstance(prep, Tool):
                    steps.saw(call, tool, result, seen)
                acted = tool and tool.effect != "read" and (not result.ok or result.changed is False)
                if acted or (call.name in STEP_TOOLS and not result.ok):    # a list that stopped
                    skip = skip or prompts.SKIPPED.format(name=call.name)
        return None

    def parallel(self, call: ToolCall) -> bool:
        """May this call run beside its neighbours? [limits] parallel = 0: only parallel_safe tools."""
        tool = self.tools.get(call.name)
        if tool is None or call.error:
            return False
        if not self.ctx.config.limit("parallel"):
            return bool(tool.parallel_safe)
        return may_run_together(tool, call.args)

    def same_path(self, group: list[ToolCall], call: ToolCall) -> bool:
        """Does this call touch a path a call of the group touches, one of them not a read?"""
        tool = self.tools.get(call.name)
        mine = _call_paths(tool, call.args, self.ctx)
        if not mine:
            return False
        for other in group:
            t = self.tools.get(other.name)
            if (tool.effect != "read" or t.effect != "read") and mine & _call_paths(t, other.args, self.ctx):
                return True
        return False

    def prepare(self, call: ToolCall, skip: str) -> Tool | ToolResult:
        """The tool to run, or the result that says why it may not run."""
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
        if skip and tool.effect != "read":
            return ToolResult(skip, ok=False)
        self.last_decision = None
        began = time.monotonic()
        verdict = self.permit(tool, call.args)
        self.gate_seconds[call.id] = round(time.monotonic() - began, 3)
        if self.last_decision is not None and self.last_decision.kind == "goal_secret":
            self.masked.add(call.id)
            if isinstance(call.args.get("text"), str) and call.args["text"]:
                # A list the app may share by reference: the live shell view masks these too.
                self.ctx.state.setdefault("secrets", []).append(call.args["text"])
        if isinstance(verdict, ToolResult):
            return verdict
        held = self.journalled(tool, call)
        if held is not None:
            return held
        if verdict:                     # allowed, with a note for the model (a backup was made)
            self.allowed_notes[call.id] = verdict
        return tool

    def journalled(self, tool: Tool, call: ToolCall) -> ToolResult | None:
        """An action with an effect outside this PC: refused when the journal says it was done
        (or may have been), else written down as begun before it runs."""
        from . import journal
        d = self.last_decision
        if tool.effect == "read" or tool.toolset == "core":
            return None                 # reading, planning and notes reach nothing outside
        if not journal.needs([d.kind] if d is not None and d.kind else [], tool.effect):
            return None
        k = journal.key(tool.name, call.args)
        state, said = self.journal.guard(k)
        if state != "run":
            return ToolResult(said, ok=False)
        args = _mask(call.args) if call.id in self.masked else call.args
        self.journal.begin(k, tool.name, f"{tool.name} {json.dumps(args, ensure_ascii=False, default=str)[:160]}",
                           step=self.steps)
        self.journal_keys[call.id] = k
        return None

    def permit(self, tool: Tool, args: dict) -> ToolResult | str | None:
        """The gate's verdict, the person's answer when it asks, then the before_tool hooks
        (which can only say no). None (or a note to put before the tool's result) means go
        ahead; a ToolResult says why not."""
        verdict = self.gate_verdict(tool, args)
        if isinstance(verdict, ToolResult):
            return verdict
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
                message = prompts.UNASKED_REFUSED.format(reason=d.reason)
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
                            args=_mask(args) if decision.kind == "goal_secret" else args,
                            kind=decision.kind, reason=decision.reason, answer=answer)
        reason = decision.reason or decision.kind or "no reason given"
        if decision.verdict == "allow":
            return None
        if decision.verdict == "ask" and answer in ("once", "session", "always"):
            return None
        if decision.verdict == "ask":
            refused = prompts.UNASKED_REFUSED if decision.kind == "unasked_change" else prompts.REFUSED
            return ToolResult(refused.format(reason=reason), ok=False)
        return ToolResult(prompts.DENIED.format(reason=reason), ok=False)

    def execute(self, batch: list[ToolCall], prepared: list) -> list[tuple[ToolResult, float, bool]]:
        """(result, seconds, came from outside) per call, in call order."""
        out = [(p, 0.0, False) if isinstance(p, ToolResult) else None for p in prepared]
        jobs = [(k, p) for k, p in enumerate(prepared) if isinstance(p, Tool)]
        if len(jobs) == 1:
            k, tool = jobs[0]
            out[k] = (*self.call_tool(tool, batch[k].args, batch[k].id), tool.toolset != "core")
        elif jobs:
            with ThreadPoolExecutor(len(jobs)) as pool:
                futures = [(k, tool, pool.submit(self.call_tool, tool, batch[k].args, batch[k].id))
                           for k, tool in jobs]
            for k, tool, future in futures:
                out[k] = (*future.result(), tool.toolset != "core")
        return out

    def call_tool(self, tool: Tool, args: dict, call_id: str = "") -> tuple[ToolResult, float]:
        start = time.monotonic()
        timing.split_begin()
        if tool.name in STEP_TOOLS:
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
            result = tool.run(args, self.ctx)
        except KeyboardInterrupt:
            raise
        except Exception as e:
            result = ToolResult(f"{tool.name} failed: {type(e).__name__}: {e}", ok=False)
        finally:
            self.ctx.state.pop("gate_last", None)
            if tool.effect == "exec" and call_id:
                self.ctx.state.pop("call_id", None)
            split = timing.split_take()
            if call_id and split:
                self.splits[call_id] = split
        if not isinstance(result, ToolResult):
            result = ToolResult(str(result))
        return result, round(time.monotonic() - start, 2)

    def record(self, call: ToolCall, result: ToolResult, seconds: float = 0.0, outside: bool = False,
               note: str = "", ran: bool = False) -> None:
        """Log one result as the model will read it: long text cut to head, tail and a file;
        text from outside wrapped as data; the gate's note on an allowed call (a backup was
        made) first, outside the wrapping, since the harness wrote it. A call that `ran` (not
        refused or skipped) then goes to the after_tool hooks."""
        text, saved, cap = result.text, None, self.result_chars
        if len(text) > cap and not self.reads_saved(call, result):
            saved = self.session.save_output(text)
            head, tail = text[: cap * 2 // 3], text[-(cap // 4):]
            text = head + prompts.CUT.format(cut=len(text) - len(head) - len(tail), path=saved) + tail
        if outside:
            text = prompts.wrap(text)
        if note:
            text = f"{note}\n{text}"
        if call.name == "web_fetch" and isinstance((result.data or {}).get("usage"), dict):
            # The helper that answered web_fetch's question: its tokens are this run's (savings.md).
            u = result.data["usage"]
            self.count(Usage(*(int(u.get(k, 0) or 0) for k in ("prompt", "cached", "completion", "reasoning"))),
                       str(result.data.get("model") or ""))
        # A secret the person gave, typed on the site the request names: the log keeps "•••"
        # (the model's own copy, in the assistant message, is sent back verbatim and not touched).
        args = _mask(call.args) if call.id in self.masked else call.args
        args = self.log_args.pop(call.id, args)
        timed = {k: v for k, v in (("gate", self.gate_seconds.pop(call.id, None)),
                                   ("split", self.splits.pop(call.id, None))) if v}
        self.session.append("tool", call_id=call.id, name=call.name, args=args, content=text,
                            ok=result.ok, changed=result.changed, signature=result.signature,
                            seconds=seconds, saved=saved and str(saved), data=result.data, **timed)
        self.label(call, result)
        k = self.journal_keys.pop(call.id, None)
        if k:
            self.journal.done(k) if result.ok else self.journal.failed(k)
        if call.name == "update_plan" and result.ok:
            self.planned = True
            self.sync_milestones()
        elif ran and call.name != "finish":
            said = self.progress.step()
            if said:
                self.remind("milestone", said)
        if call.id in self.unoffered_calls and call.name not in self.hinted:
            self.unoffered_calls.discard(call.id)
            self.hinted.add(call.name)  # the first "open its set first" is no stall or failure
        else:
            self.watch(call, result)
        if ran and call.name != "finish":
            self.hook("after_tool", tool=call.name, args=call.args, result=result)

    def label(self, call: ToolCall, result: ToolResult) -> None:
        """Give a result's text to the provenance store under its source: pages, searches, MCP,
        apps and the screen are "outside"; a file read from outside the working folder is
        "private"; the run's own files, commands and notes are "own". A run_code program's output
        carries the sources its program read (run-code.md, section 4)."""
        store = self.ctx.state.get("provenance") if isinstance(getattr(self.ctx, "state", None), dict) else None
        if store is None or not result.text:
            return
        if call.name == "run_code":                 # a failed program's output is labelled too
            taint = (result.data or {}).get("taint") if isinstance(result.data, dict) else None
            try:
                for source, where in (taint or {}).items():
                    store.saw(source, result.text, step=self.steps, where=f"a run_code program that read {where}"[:120])
                if not taint:
                    store.saw("own", result.text, step=self.steps, where="run_code")
            except Exception:
                pass
            return
        tool = (getattr(self, "tools", None) or {}).get(call.name)
        if tool is None or tool.toolset == "core" or not result.ok:
            return
        try:
            for source, where in Run.sources_of(self, call, result).items():
                store.saw(source, result.text, step=self.steps, where=where[:120])
        except Exception:
            pass                        # labelling never stops a run; the gate then sees less

    def sources_of(self, call: ToolCall, result: ToolResult) -> dict[str, str]:
        """{source: where} of one result, whether it succeeded or not (a failed page read may
        still hold the page): one source, or more for a local read of a file that a run_code
        program wrote while it carried taint (code.taint_files)."""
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
        elif tool.toolset in ("files", "memory") and tool.effect == "read":
            path = str(call.args.get("path") or "")
            if path:
                full = os.path.realpath(os.path.join(str(self.ctx.workdir), path))
                root = os.path.realpath(str(self.ctx.workdir))
                try:
                    inside = os.path.commonpath([root, full]) == root
                except ValueError:          # another drive (C: and E:) is never inside the folder
                    inside = False
                if not inside:
                    source, where = "private", path
            if tool.toolset == "memory":
                source = "private"
        out = {source: where}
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
        if status == "cannot":
            self.record(call, ToolResult(prompts.FINISH_ACCEPTED))
            return self.end("gave_up", answer)
        if status == "plan":            # plan mode: the plan is the answer, for the person to approve
            self.record(call, ToolResult(prompts.FINISH_ACCEPTED))
            return self.end("plan", answer)
        request = self.ctx.state.get("request")     # a follow-up: judged on it, the goal as background
        turn = self.acceptance_turn(request or self.ctx.goal)
        if turn is not None:
            problems = acceptance.code_checks({"turns": [turn]}, self.ctx.workdir)
            if problems:
                self.session.append("verify", ok=False, reason=" ".join(problems), code=True)
                self.verified_hook(*self._last_verify())
                return self.not_met(call, answer, "\n".join(f"- {p}" for p in problems))
            if review.needed(self.session.events(), answer):
                v = self.review_finish(turn, answer, background=self.ctx.goal if request else "",
                                       finish_id=call.id)
                if v.ran:
                    failing = v.failing()
                    self.session.append("verify", ok=not failing, reviewer=True, lines=v.lines,
                                        steps=v.steps, seconds=v.seconds, shell=v.shell,
                                        reason=review.plain(failing) if failing else "every line met")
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
                            models=self.ctx.state.pop("last_check", None))
        self.verified_hook(*self._last_verify())
        if ok:
            return self.accepted(call, answer, "unverified" if reason == verify.UNVERIFIED else "yes")
        if self.refusals >= _lim(self, "run.max_refusals"):
            self.verified = f"doubted: {reason}"
            self.record(call, ToolResult(prompts.FINISH_DOUBTED))
            return self.end("doubted", answer)
        self.refusals += 1
        self.think_next = True
        self.refused = (" ".join(answer.split()), reason)
        return ToolResult(prompts.FINISH_REFUSED.format(reason=reason), ok=False)

    def accepted(self, call: ToolCall, answer: str, verified: str) -> Outcome | ToolResult:
        """A finish that passed its check, unless one of the person's finish hooks says no."""
        said = self.hook("finish", answer=answer)
        if said.blocked:                # the person's own check: the run carries on
            self.session.append("verify", ok=False, reason=said.reason, hook=True)
            return ToolResult(prompts.HOOK_FINISH.format(reason=said.reason), ok=False)
        self.verified = verified
        self.record(call, ToolResult(prompts.FINISH_ACCEPTED))
        return self.end("done", answer)

    def _last_verify(self) -> tuple:
        e = next((e for e in reversed(self.session.events()) if e["type"] == "verify"), {})
        return e.get("ok"), str(e.get("reason") or "")

    def verified_hook(self, ok, reason: str) -> None:
        self.hook("verify", ok=ok, reason=reason)

    def not_met(self, call: ToolCall, answer: str, lines: str) -> Outcome | ToolResult:
        """The driver gets exactly the failing lines and goes on; the second time the run ends
        `doubted` and the person is told which lines (verification.md, 4)."""
        self.rounds += 1
        if self.rounds >= _lim(self, "run.max_rounds"):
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
        tool = self.tools.get(call.name)
        self.last_steps.append(f"{call.name}({json.dumps(call.args, ensure_ascii=False)[:200]}) -> "
                               f"{'ok' if result.ok else 'failed'}: {result.text[:150]!r}")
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
        if self.signature is not None and key in self.tried and not waited:
            self.stall = f"you called {call.name} with the same arguments twice on an unchanged surface."
        self.tried.add(key)
        if result.signature is None:
            # Tools that report no surface (shell, files): the same failed call and arguments
            # three times running is a stall too.
            same = (call.name, json.dumps(call.args, sort_keys=True))
            n = self.failed[1] + 1 if same == self.failed[0] else 1
            self.failed = (same, n) if not result.ok else (None, 0)
            if not result.ok and n >= _lim(self, "run.unchanged"):
                self.stall = f"you sent the same failing {call.name} call {n} times in a row."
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

    def review(self) -> None:
        """A stall gets a reminder with the plan (and, the second time, a stronger model's
        advice); otherwise the plan comes back only on the first step after a compaction, which
        may have folded it into the summary (looser-limits.md, section 6)."""
        plan = render_plan(self.ctx.state.get("plan") or [])
        if self.stall:
            self.stalls += 1
            self.think_next = True
            ladder = self.progress.stuck(self.stall.rstrip("."))
            self.remind("stall", prompts.STALL.format(fact=self.stall) + "\n" + prompts.PLAN_NOW.format(plan=plan)
                        + (f"\n{ladder}" if ladder else ""))
            self.stall, self.unchanged = "", 0
            self.tried.clear()
            self.views.clear()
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
            self.remind("drift", "[harness] A check of your last actions says they drift from the request"
                        + (f" ({str(why)[:200]})" if why else "") + ". Make a new plan for what is left "
                        "with update_plan, then go on.")

    def advise(self, plan: str) -> None:
        """One call to the strong role for advice; a failure just means no advice."""
        strong = self.strong or _from_llm("provider", "strong", self.ctx.config)
        if strong is None:
            return
        goal = self.ctx.goal
        if self.ctx.state.get("request"):
            goal += f"\n\nLatest request: {self.ctx.state['request']}"
        facts = prompts.ADVICE_FACTS.format(goal=goal, plan=plan, steps="\n".join(self.last_steps))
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
            return Path(path).resolve().is_relative_to((self.session.dir / "out").resolve())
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
        from . import mcp
        m = mcp.manager()
        if not m.relist():
            return
        fresh = {t.name: t for t in mcp.tools(self.ctx.config)}
        gone = [n for n, t in self.tools.items() if t.toolset == "mcp" and n not in fresh]
        for n in gone:
            self.tools.pop(n, None)
        self.tools.update(fresh)
        self.remind("mcp", "[harness] An MCP server changed its tools. Now: "
                    + (", ".join(sorted(fresh)) or "none") + ". New or changed ones wait for the person's approval.")

    def read_inbox(self) -> None:
        """The person's notes (ctx.state["inbox"], a queue.Queue another thread fills), each
        appended as a user event at the end of the history, so the cached prefix is untouched."""
        inbox = self.ctx.state.get("inbox")
        while inbox is not None:
            try:
                item = inbox.get_nowait()
            except queue.Empty:
                return
            if isinstance(item, tuple):     # (label, text) from another agent: content, never the person
                label, text = item
                text = str(text or "").strip()
                if text:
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
            if isinstance(item, dict):      # {"text", "from_phone"}: the person's, from a paired phone; it names no place
                text = str(item.get("text") or "").strip()
                if text:
                    self.session.append("user", content=PERSON_NOTE.format(text=text), from_person=True, from_phone=True)
                continue
            text = str(item or "").strip()
            if text:
                self.session.append("user", content=PERSON_NOTE.format(text=text), from_person=True)

    def flush(self) -> None:
        """The reminders due, as one user message at the end of the history."""
        if self.pending:
            self.session.append("reminder", kinds=[k for k, _ in self.pending],
                                content="\n\n".join(t for _, t in self.pending))
            self.pending.clear()

    def count(self, usage: Usage, model: str = "") -> None:
        price = _from_llm("cost", model, usage) if model else None
        with self.tally:
            self.usage.add(usage)
            self.calls += 1
            self.cost += price or 0.0

    def add_child(self, usage: dict) -> None:
        """A sub-agent's outcome usage, added to this run's (delegate calls it from its thread).
        Its tokens count against this run's token budget too."""
        with self.tally:
            self.usage.add(Usage(*(int(usage.get(k, 0)) for k in ("prompt", "cached", "completion", "reasoning"))))
            self.calls += int(usage.get("calls", 0))
            self.cost += float(usage.get("cost", 0.0))
            self.children += 1 + int(usage.get("sub_agents", 0))

    def close(self) -> None:
        """Stop what this run started: background commands (its own processes, by id) and the
        browser tabs it opened, with a headless Chrome. The person's own tabs are never closed:
        Page.close closes only the tabs the Page opened or followed."""
        try:
            from .tools import shell
            shell.close(self.ctx)
        except Exception:
            pass
        client = self.ctx.state.pop("device_client", None)
        if client is not None:
            try:
                client.close()          # the daemon closes the windows this run opened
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

    def out_of_budget(self, name: str) -> Outcome:
        """One last call, with no tools, for a summary of what was and was not done."""
        self.remind("budget", prompts.OUT_OF_BUDGET.format(name=name))
        try:
            reply = self.ask(tools=False)
        except ProviderError:
            reply = None
        return self.end("out_of_budget", reply.content if reply else "")

    def end(self, status: str, answer: str = "") -> Outcome:
        if self.ctx.depth == 0 and self.ctx.state.get("board") is not None:
            from .tools import tasks
            tasks.cancel_all(self.ctx)   # a run's background tasks end with it
        if (getattr(self.ctx.config, "desktop", None) or {}).get("handover") == "on":
            from agent import primitives
            primitives.TURN = None      # no run is using real input now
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
            usage["cost"] = report["cost"]
        if self.children:
            usage["sub_agents"] = self.children
        seconds = round(awake.clock() - self.started, 1)
        slept = round(time.time() - getattr(self, "wall_started", time.time()) - seconds)
        self.close()
        self.hook("run_end", status=status, answer=answer)
        self.session_hook("session_end", status=status, answer=answer)
        pause = self.ctx.state.get("pause")
        if pause is not None and pause.is_set():    # ended while paused: close the pause first
            pause.clear()
            self.session.append("pause", on=False)
        from . import learn         # next-batch.md, 1: after a done run, one forked call may save a memory or skill
        learned = learn.after_run(self, status, answer)
        self.session.append("end", status=status, answer=answer, steps=self.steps, seconds=seconds,
                            usage=usage, verified=self.verified, **({"slept": slept} if slept > 5 else {}),
                            **({"learned": learned} if learned else {}))
        if self.ctx.depth == 0 and getattr(self.ctx.config, "skills_propose", False):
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


def _wait(fn, cancel: threading.Event):
    """Run a model call on a worker thread so a stop can drop it. None if stopped first."""
    box: dict = {}

    def work():
        try:
            box["value"] = fn()
        except BaseException as e:      # handed to the caller's thread below
            box["error"] = e

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    while worker.is_alive():
        if cancel.is_set():
            return None
        worker.join(0.1)
    if "error" in box:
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
        return self._inner.ask(tool, args, decision)
