"""remember, memory_rewrite, skill_view, skill_save: the toolset `memory`.

docs/designs/harness.md, "Memory and skills". The files live under the repo root
(config.root): memory/MEMORY.md and skills/<name>/SKILL.md; cuse/skills.py does the
reading, writing and caps. Memory and skills are read once at the start of a run, so what
a run writes here is for later runs, not for this one.

The writing tools name their file to the gate (facts {"path", "exists"}), so a write is
judged and backed up like any other file write. A sub-agent has none of the writing tools.
"""
from __future__ import annotations

from .. import skills
from ..types import Context, Tool, ToolResult
from .registry import params, register


def _root(ctx: Context):
    return ctx.config.root


def _remember(args: dict, ctx: Context) -> ToolResult:
    ok, text = skills.remember(_root(ctx), args.get("text", ""))
    return ToolResult(text, ok=ok)


def _rewrite(args: dict, ctx: Context) -> ToolResult:
    ok, text = skills.rewrite_memory(_root(ctx), args.get("content", ""))
    return ToolResult(text, ok=ok)


def _view(args: dict, ctx: Context) -> ToolResult:
    text = skills.view(_root(ctx), args.get("name", ""))
    if text is None:
        names = ", ".join(n for n, _ in skills.skills(_root(ctx))) or "none yet"
        return ToolResult(f"There is no skill {args.get('name', '')!r}. The skills: {names}.", ok=False)
    return ToolResult(text)


def _save(args: dict, ctx: Context) -> ToolResult:
    ok, text = skills.save(_root(ctx), args.get("name", ""), args.get("description", ""), args.get("body", ""))
    return ToolResult(text, ok=ok)


def _memory_facts(args: dict, ctx: Context) -> dict:
    path = skills.memory_file(_root(ctx))
    return {"path": str(path.resolve()), "exists": path.exists()}


def _skill_facts(args: dict, ctx: Context) -> dict:
    name = str(args.get("name", "")).strip()
    if not skills.NAME.match(name):                  # the tool refuses it; nothing is written
        name = "_"
    path = skills.skill_path(_root(ctx), name)
    return {"path": str(path.resolve()), "exists": path.exists()}


register(Tool(
    name="remember",
    description=("Keep one short fact for later runs (a preference, where something is, a route "
                 "that works). Not for this run's values: use note for those."),
    parameters=params({"text": {"type": "string"}}),
    run=_remember, toolset="memory", effect="write", facts=_memory_facts))

register(Tool(
    name="memory_rewrite",
    description=("Replace the whole memory with a shorter version, when remember says it is full: "
                 "merge lines and drop stale ones."),
    parameters=params({"content": {"type": "string"}}),
    run=_rewrite, toolset="memory", effect="write", facts=_memory_facts))

register(Tool(
    name="skill_view",
    description="Read a skill from the index in the first message, before a task it fits.",
    parameters=params({"name": {"type": "string"}}),
    run=_view, toolset="memory", parallel_safe=True))

register(Tool(
    name="skill_save",
    description=("Save how you did a task that took a wrong turn or a non-obvious route, for later "
                 "runs. body: markdown with the headings When to use, Procedure, Pitfalls, "
                 "Verification; short. name: lowercase-with-hyphens."),
    parameters=params({"name": {"type": "string"}, "description": {"type": "string"},
                       "body": {"type": "string"}}),
    run=_save, toolset="memory", effect="write", facts=_skill_facts))
