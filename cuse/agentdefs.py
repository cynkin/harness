"""Agent definitions (docs/designs/platform.md, section 4): named sub-agents with their own scope.

A definition is a markdown file with a small front matter and the agent's prompt:

    ---
    name: reviewer
    description: Reads a change and reports faults. Changes nothing.
    toolsets: [core, files]
    tools: [read_file, search_text, finish]
    mode: plan
    model: strong
    effort: high
    budget: {steps: 25, tokens: 200000, seconds: 300}
    memory: own
    ---
    The prompt, in plain words.

They live in `<home>/agents/` (the person's own) and `<workdir>/.cuse/agents/` (from the
working folder: marked "project agent", never given memory, never a provider:model). The scope
a child gets is always the intersection of its parent's and its definition's: `scope()` does that.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import EFFORTS, MODES, PROJECT_FILE

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
ROLES = ("helper", "driver", "strong")
MEMORY = ("none", "own", "read")
KEYS = {"name", "description", "toolsets", "tools", "mode", "model", "effort", "budget", "memory", "isolate", "mcp"}
BUDGET = ("steps", "tokens", "seconds")


class AgentError(ValueError):
    """A definition that cannot be used; the message names the file."""


@dataclass
class Agent:
    name: str
    description: str
    prompt: str
    level: str                                   # home | project
    path: str
    toolsets: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    mode: str = ""
    model: str = "driver"
    effort: str = ""
    budget: dict = field(default_factory=dict)
    memory: str = "read"
    mcp: list[str] | None = None                 # servers it may use; None: the parent's
    isolate: bool = False                        # works in its own git worktree of the working folder


def _value(text: str):
    """The values a front matter here may hold: [a, b], {k: n}, true/false, numbers, words."""
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        return [v.strip().strip("'\"") for v in text[1:-1].split(",") if v.strip()]
    if text.startswith("{") and text.endswith("}"):
        out = {}
        for part in text[1:-1].split(","):
            k, _, v = part.partition(":")
            if k.strip():
                out[k.strip()] = _value(v)
        return out
    if text in ("true", "false"):
        return text == "true"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text.strip("'\"")


def parse(text: str, path: str, level: str) -> Agent:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        raise AgentError(f"{path}: a definition starts with a --- front matter --- block")
    meta = {}
    for line in m.group(1).splitlines():
        line = line.split(" #", 1)[0].rstrip()
        if not line.strip():
            continue
        k, sep, v = line.partition(":")
        if not sep:
            raise AgentError(f"{path}: {line!r} is not `key: value`")
        meta[k.strip()] = _value(v)
    unknown = set(meta) - KEYS
    if unknown:
        raise AgentError(f"{path}: unknown key {sorted(unknown)[0]!r}")
    name = str(meta.get("name") or Path(path).stem)
    if not NAME.match(name):
        raise AgentError(f"{path}: {name!r} is not an agent name")
    a = Agent(name, str(meta.get("description") or ""), m.group(2).strip(), level, path)
    for key in ("toolsets", "tools"):
        v = meta.get(key, [])
        if not isinstance(v, list):
            raise AgentError(f"{path}: {key} is a list like [a, b]")
        setattr(a, key, [str(x) for x in v])
    if "mcp" in meta:
        if not isinstance(meta["mcp"], list):
            raise AgentError(f"{path}: mcp is a list of server names like [a, b]")
        a.mcp = [str(x) for x in meta["mcp"]]
    a.mode = str(meta.get("mode") or "")
    if a.mode and a.mode not in MODES:
        raise AgentError(f"{path}: mode must be one of {', '.join(MODES)}")
    a.model = str(meta.get("model") or "driver")
    if a.model not in ROLES and not (":" in a.model and level == "home"):
        raise AgentError(f"{path}: model is one of {', '.join(ROLES)}"
                         + ("" if level == "project" else ", or provider:model"))
    a.effort = str(meta.get("effort") or "").lower()
    if a.effort and a.effort not in EFFORTS:
        raise AgentError(f"{path}: effort must be one of {', '.join(EFFORTS)}")
    budget = meta.get("budget") or {}
    if not isinstance(budget, dict) or any(k not in BUDGET or not isinstance(v, int) or v <= 0
                                           for k, v in budget.items()):
        raise AgentError(f"{path}: budget is {{steps: n, tokens: n, seconds: n}} with whole numbers")
    a.budget = budget
    a.memory = "none" if level == "project" else str(meta.get("memory") or "read")
    if a.memory not in MEMORY:
        raise AgentError(f"{path}: memory must be one of {', '.join(MEMORY)}")
    a.isolate = bool(meta.get("isolate"))
    return a


def folders(root, workdir) -> list[tuple[Path, str]]:
    out = [(Path(root) / "agents", "home")]
    if workdir:
        out.append((Path(workdir) / PROJECT_FILE.parent / "agents", "project"))
    from . import plugins
    out += [(d, "project") for d in plugins.folders(root, "agents")]   # a plugin's: like a project's
    return out


def load_all(root, workdir=None) -> tuple[dict[str, Agent], list[str]]:
    """Every definition by name (the person's own win over a project's of the same name), and
    what could not be read."""
    found, problems = {}, []
    for folder, level in folders(root, workdir):
        for f in sorted(folder.glob("*.md")) if folder.is_dir() else ():
            try:
                a = parse(f.read_text(encoding="utf-8"), str(f), level)
            except (OSError, UnicodeDecodeError, AgentError) as e:
                problems.append(str(e))
                continue
            found.setdefault(a.name, a)
    return found, problems


def listing(agents: dict[str, Agent]) -> str:
    """For the model's first message: one line per agent."""
    if not agents:
        return ""
    lines = [f"- {a.name}: {a.description}" + (" (project agent)" if a.level == "project" else "")
             for a in agents.values()]
    return "Agents you can hand work to with delegate(agent=...):\n" + "\n".join(lines)


def scope(agent: Agent, parent_sets: set[str], parent_mode: str, parent_limits: dict) -> dict:
    """The child's scope: the parent's intersected with the definition. Never more."""
    sets = [s for s in (agent.toolsets or sorted(parent_sets)) if s in parent_sets]
    mode = parent_mode
    if agent.mode and agent.mode in MODES and parent_mode in MODES and MODES.index(agent.mode) < MODES.index(parent_mode):
        mode = agent.mode                       # stricter only
    limits = {}
    for k in BUDGET:
        mine = agent.budget.get(k)
        theirs = parent_limits.get(k)
        if mine and theirs:
            limits[k] = min(mine, theirs)
        elif mine:
            limits[k] = mine
    return {"toolsets": sets, "mode": mode, "limits": limits, "tools": list(agent.tools), "mcp": agent.mcp}
