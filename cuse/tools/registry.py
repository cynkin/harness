"""Every tool the harness can offer, by name.

A tool module calls register() at import. load() imports the modules that exist,
so a missing optional module hides its tools instead of breaking the run.
"""
from __future__ import annotations

import importlib
from typing import Iterable

from ..types import Tool

MODULES = ("core", "browser", "browser_sight", "browser_devtools", "app", "shell", "files", "web", "crawl", "system", "agents", "workflow", "tasks", "team", "memory", "screen", "artifacts", "remote", "media", "documents", "terminal", "settings")
_tools: dict[str, Tool] = {}
_loaded = False
failed: dict[str, str] = {}   # module -> why it could not load (cuse doctor prints it)


def register(tool: Tool) -> Tool:
    from ..postconditions import CHECKS
    if tool.postcondition is None and tool.toolset != "test":
        tool.postcondition = CHECKS.get(tool.name)
    _tools[tool.name] = tool
    return tool


def load() -> None:
    """Import every tool module once. A module that is not there yet is skipped; one that needs a
    library this system lacks (winreg, uiautomation off Windows) is skipped and its reason kept."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    for name in MODULES:
        module = f"{__package__}.{name}"
        try:
            importlib.import_module(module)
        except ModuleNotFoundError as e:
            if e.name != module:
                failed[module] = f"{type(e).__name__}: {e}"
        except ImportError as e:
            failed[module] = f"{type(e).__name__}: {e}"


def get(name: str) -> Tool | None:
    load()
    return _tools.get(name)


def all_tools() -> list[Tool]:
    """Every registered tool, those that cannot run here included, in name order."""
    load()
    return sorted(_tools.values(), key=lambda t: t.name)


def tools_for(toolsets: Iterable[str]) -> list[Tool]:
    """The registered tools of these sets that can run here, in name order."""
    load()
    wanted = set(toolsets)
    return sorted((t for t in _tools.values() if t.toolset in wanted and t.available()),
                  key=lambda t: t.name)


def schemas(tools: list[Tool]) -> list[dict]:
    """The OpenAI "tools" list. The order is stable so the prompt prefix caches."""
    return [{"type": "function",
             "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
            for t in sorted(tools, key=lambda t: t.name)]


# Lazy tool loading (docs/designs/local-harness.md section 3): the sets the model can open with
# use_tools, one line each, in this order.
SET_LINES = {
    "browser": "drive web pages",
    "app": "Windows programs",
    "shell": "run commands",
    "files": "read and write files",
    "web": "search, fetch, crawl and scrape",
    "system": "clipboard, screenshot",
    "agents": "delegate",
    "memory": "notes and skills",
    "mcp": "tools from connected servers",
    "screen": "work a window by looking at it",
    "artifacts": "publish a page the person opens in the app",
}
LOADERS = ("use_tools", "tool_search")     # offered only while loading is lazy
LAZY_TOKENS_HOSTED = 40000   # a profile without max_tools: a big list is cheap at the cache-hit price, one fixed list never breaks the cache
LAZY_TOKENS = 12000     # the shipped list is ~6000: well above it, so a few added words or one MCP server never flips hosted runs to lazy by accident


def schema_tokens(tools: list[Tool]) -> int:
    """The estimated size of these tools' schemas (context.estimate on the serialized list)."""
    import json
    from .. import context
    return context.estimate([{"content": json.dumps(schemas(tools))}])


def lazy_wanted(tools: list[Tool], profile: dict, mode: str, config=None) -> bool:
    """Whether a run starts with only the core tools: [limits] tool_loading "lazy" forces it,
    "all" forbids it; "auto" turns it on for a profile with max_tools, or a full list over
    LAZY_TOKENS_HOSTED (a profile without max_tools)."""
    if mode in ("lazy", "all"):
        return mode == "lazy"
    if profile.get("max_tools"):
        return True
    from .. import limits
    return schema_tokens(tools) > limits.get(config, "model.lazy_tokens_hosted")


def stub_schemas(tools: list[Tool]) -> list[dict]:
    """Stubs for tools not yet opened (cache-forks.md B3): name, the first sentence of the
    description, no parameters. The list they sit in is fixed for the run."""
    out = []
    for t in sorted(tools, key=lambda t: t.name):
        first = t.description.split(". ")[0].strip().rstrip(".")
        out.append({"type": "function", "function": {
            "name": t.name, "description": f"{first}. Open its set with use_tools for its parameters.",
            "parameters": {"type": "object"}}})
    return out


def search(tools: list[Tool], words: str, limit: int = 5) -> list[Tool]:
    """Up to `limit` tools whose name or description holds the words: a word in the name
    counts 2, in the description 1; ties by name."""
    terms = [w for w in words.lower().replace("_", " ").split() if w]
    scored = []
    for t in tools:
        name, text = t.name.lower().replace("_", " "), t.description.lower()
        score = sum(2 * (w in name) + (w in text) for w in terms)
        if score:
            scored.append((-score, t.name, t))
    return [t for _, _, t in sorted(scored, key=lambda x: x[:2])[:limit]]


def params(required: dict[str, dict], optional: tuple[str, ...] = ()) -> dict:
    """A flat schema in which every property is required, except those named in `optional`."""
    return {"type": "object", "properties": required, "required": [k for k in required if k not in optional],
            "additionalProperties": False}
