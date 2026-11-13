"""Every tool the harness can offer, by name.

A tool module calls register() at import. load() imports the modules that exist,
so a missing optional module hides its tools instead of breaking the run.
"""
from __future__ import annotations

import importlib
from typing import Iterable

from ..types import Tool

MODULES = ("core", "browser", "app", "shell", "files", "web", "system", "agents", "memory")
_tools: dict[str, Tool] = {}
_loaded = False


def register(tool: Tool) -> Tool:
    _tools[tool.name] = tool
    return tool


def load() -> None:
    """Import every tool module once. A module that is not there yet is skipped."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    for name in MODULES:
        try:
            importlib.import_module(f"{__package__}.{name}")
        except ModuleNotFoundError as e:
            if e.name != f"{__package__}.{name}":
                raise


def get(name: str) -> Tool | None:
    load()
    return _tools.get(name)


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


def params(required: dict[str, dict]) -> dict:
    """A flat schema in which every property is required."""
    return {"type": "object", "properties": required, "required": list(required),
            "additionalProperties": False}
