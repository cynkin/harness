"""Admission across independent Runs, including children and background commands.

Acquire a complete set under one short condition lock. No device calls, approval,
or waiting for child work while holding the condition. Coordinators reserve nothing
on behalf of children. Each leaf declares its own resources.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import platform_paths

# These coordinators only invoke separately journalled steps. A known stop between
# steps leaves a precise prefix, distinct from losing an individual step's reply.
STEP_LISTS = {"do_steps", "run_plan", "run_code", "replay", "plan_words"}
COORDINATORS = STEP_LISTS | {"delegate", "workflow", "task_start"}
PATH_ARGS = {"path", "src", "dst", "source", "dest", "destination", "from", "to", "target",
             "output", "input", "file", "directory", "cwd", "local_path"}
SURFACES = {"app", "screen", "system"}
_CV = threading.Condition()
_ACTIVE = {}


@dataclass(frozen=True)
class Demand:
    names: frozenset = frozenset()
    paths: frozenset = frozenset()
    exclusive: bool = False

    def conflicts(self, other):
        if not (self.exclusive or other.exclusive):
            return False
        if "*" in self.names or "*" in other.names or self.names & other.names:
            return True
        return any(a.is_relative_to(b) or b.is_relative_to(a) for a in self.paths for b in other.paths)


def mutates(tool):
    name = getattr(tool, "name", "")
    return (tool.effect != "read" or name in COORDINATORS or name == "report" or
            name.startswith("team_") and name != "team_list")


def demand(tool, args, ctx):
    if getattr(tool, "name", "") in COORDINATORS:
        return Demand()
    group, name = getattr(tool, "toolset", ""), getattr(tool, "name", "")
    names, paths = set(), set()
    exclusive = mutates(tool)
    try:
        from .gate import args_network_path
        if args_network_path(args, ctx):        # FF-064: a path on another machine is never looked at
            return Demand(frozenset({"*"}), exclusive=True)
        if getattr(tool, "resources", None):
            names.update(tool.resources(args, ctx))
        if group in SURFACES:
            names.add("desktop")  # UIA can fall back to focus, pointer and clipboard
        elif group == "browser":
            names.add("browser")  # shared CDP stream, selected tab and cookie store
            exclusive = True
            if name == "browser_upload":
                paths.update(args.get("paths") or ())
        elif group == "mcp":
            server = (tool.facts(args, ctx) if tool.facts else args).get("server")
            names.add("mcp:" + server if server else "*")
            exclusive = True
        elif group == "remote":
            names.add("remote:" + str(args.get("host") or args.get("device") or "default"))
        elif group == "terminal" or tool.effect == "exec":
            names.add("commands")
            if group == "terminal":
                term = ctx.state.get("terminals", {}).get(str(args.get("id", "")).strip())
                if term:
                    paths.add(term.cwd)
            paths.add(ctx.workdir)
        elif group in {"settings", "memory", "artifacts", "agents", "core"}:
            if not names:
                names.add(group + ":" + str(getattr(ctx.config, "root", "")))
            if name.startswith("schedule_"):
                names.add("schedules")
        elif group == "media" and name == "speak":
            names.add("speaker")
        if group in {"files", "documents", "media", "remote", "artifacts"} or name == "download":
            if tool.facts:
                facts = tool.facts(args, ctx) or {}
                for fact in [facts, *(part[1] for part in facts.get("parts") or ())]:
                    if p := fact.get("path") or fact.get("local_path"):
                        paths.add(p)
            if not paths and group in {"files", "documents"}:
                paths.add(ctx.workdir)
        for k, v in args.items():
            if k in PATH_ARGS and isinstance(v, str) and v and (group not in SURFACES or k == "path"):
                paths.add(v)
        resolved = set()
        for path in paths:
            p = Path(ctx.workdir) / path
            if platform_paths.unseen(p):
                return Demand(frozenset({"*"}), exclusive=True)
            p = platform_paths.resolved(p)
            resolved.add(p)
            if p.is_file() and (st := p.stat()).st_nlink > 1:
                names.add(f"inode:{st.st_dev}:{st.st_ino}")
        if not names and not resolved and exclusive:
            names.add("tool:" + group)
        return Demand(frozenset(names), frozenset(resolved), exclusive)
    except Exception:
        return Demand(frozenset({"*"}), exclusive=True)


class Busy(RuntimeError):
    pass


def occupied(tool, args, ctx):
    """Advisory only. Do not run facts callbacks or probe unapproved paths."""
    group = tool.toolset
    name = ("desktop" if group in SURFACES else "commands" if tool.effect == "exec"
            else "remote:" + str(args.get("host") or args.get("device") or "default")
            if group == "remote" else group)
    paths = frozenset({Path(ctx.workdir)}) if group in {"files", "documents"} else frozenset()
    want = Demand(frozenset({name}), paths, mutates(tool) or group in {"mcp", "browser"})
    with _CV:
        return any(want.conflicts(other.demand) for other in _ACTIVE)


class Lease:
    def __init__(self, demand):
        self.owner = threading.current_thread()
        self.demand = demand
        self.job = None

    def background(self, job):
        # Leave the lease with the real process, even after the launching call returns.
        self.job = job
        job.when_done(self.release)

    def release(self):
        with _CV:
            _ACTIVE.pop(self, None)
            _CV.notify_all()


@contextmanager
def acquire(want, stopped, continuing=None):
    lease = Lease(want)
    if not want.names and not want.paths:
        yield lease
        return
    with _CV:
        while True:
            if stopped():
                raise InterruptedError
            # An extension may synchronously enter another Run. An exclusive owner
            # may re-enter its own resource, but cannot wait on another owner while
            # holding a lease (a potential AB/BA cycle).
            owned = {other for other in _ACTIVE if other.owner is lease.owner
                     and other.demand.exclusive and other.job is None}
            conflicts = [other for other in _ACTIVE if other not in owned and want.conflicts(other.demand)
                         and not (continuing is not None and other.job is continuing)]
            if not conflicts:
                _ACTIVE[lease] = True
                break
            if any(other.job is not None for other in conflicts):
                raise Busy("A background command still uses this resource. Check shell_output or terminal_read first.")
            if owned:
                raise Busy("Nested call conflicts with another active operation.")
            _CV.wait(.05)
    try:
        yield lease
    finally:
        if lease.job is None:
            lease.release()
