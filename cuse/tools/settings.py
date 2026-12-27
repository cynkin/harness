"""The `settings` toolset (docs/designs/settings-mcp.md): cuse's own settings as typed tools.

settings_list reads. Every other tool changes a setting: its facts are {"settings": action}, which
the gate judges as `settings_change` (and `settings_from_content` when a piece of its arguments
came from a page or a private file). Both ask in every mode except full auto (the owner, 8 Dec).
"""
from __future__ import annotations

import json

from .. import settings_api as api
from ..types import Context, Tool, ToolResult
from .registry import params, register

STR = {"type": "string"}
BOOL = {"type": "boolean"}


def _ok(data) -> ToolResult:
    return ToolResult(json.dumps(data, ensure_ascii=False, default=str)[:20000])


def _cfg(ctx: Context):
    return ctx.config


def _facts(action: str):
    def facts(args: dict, ctx: Context) -> dict:
        return {"settings": action, "summary": api.describe(action, args, _cfg(ctx))}
    return facts


def _change(action: str, call):
    def run(args: dict, ctx: Context) -> ToolResult:
        try:
            receipt = call(_cfg(ctx), args)
            result = _ok(receipt)
            if action.startswith("schedule_"):
                result.data["schedule_id"] = receipt.get("id") or receipt.get("removed")
            return result
        except api.SettingsError as e:
            return ToolResult(f"Not changed: {e}", ok=False)
    return run


def _list(args: dict, ctx: Context) -> ToolResult:
    try:
        return _ok(api.listing(_cfg(ctx), str(args.get("what") or ""), str(args.get("word") or "")))
    except api.SettingsError as e:
        return ToolResult(str(e), ok=False)


register(Tool(
    name="settings_list",
    description=("List cuse's own settings: what is one of " + ", ".join(api.LISTS)
                 + ". word narrows providers and limits."),
    parameters=params({"what": {"type": "string", "enum": list(api.LISTS)}, "word": STR}, optional=("word",)),
    run=_list, toolset="settings", parallel_safe=True))



def _check(call):
    def run(args: dict, ctx: Context) -> ToolResult:
        return _ok(call(_cfg(ctx)))
    return run


register(Tool(
    name="config_check", description="Check cuse.toml (the home's and this folder's) against the settings schema.",
    parameters=params({}), run=_check(api.config_check), toolset="settings", parallel_safe=True))
register(Tool(
    name="hooks_verify_log", description="Check that each log hook's file is intact (no line changed or removed).",
    parameters=params({}), run=_check(api.hooks_verify_log), toolset="settings", parallel_safe=True))

# (name, description, parameters, optional, call)
CHANGES = [
    ("schedule_add", "Schedule a goal: every is once, hour, day, week or weekday; at is HH:MM; mode plan, ask or "
                     "edits; workdir where it runs.",
     {"goal": STR, "every": STR, "at": STR, "mode": STR, "workdir": STR}, ("every", "at", "mode", "workdir"),
     lambda c, a: api.schedule_add(c, a["goal"], a.get("every", ""), a.get("at", ""), a.get("mode", ""),
                                   a.get("workdir", ""))),
    ("schedule_remove", "Remove a schedule by its id (settings_list schedules).", {"id": STR}, (),
     lambda c, a: api.schedule_remove(c, a["id"])),
    ("schedule_enable", "Turn a schedule on or off.", {"id": STR, "on": BOOL}, (),
     lambda c, a: api.schedule_enable(c, a["id"], a["on"])),
    ("automation_add", "Run a goal when files appear or change in a folder: watch is the folder, pattern like "
                       "*.pdf, mode plan, ask or edits.",
     {"goal": STR, "watch": STR, "pattern": STR, "mode": STR, "workdir": STR}, ("pattern", "mode", "workdir"),
     lambda c, a: api.automation_add(c, a["goal"], a["watch"], a.get("pattern", ""), a.get("mode", ""),
                                     a.get("workdir", ""))),
    ("automation_remove", "Remove an automation by its id.", {"id": STR}, (),
     lambda c, a: api.automation_remove(c, a["id"])),
    ("automation_enable", "Turn an automation on or off.", {"id": STR, "on": BOOL}, (),
     lambda c, a: api.automation_enable(c, a["id"], a["on"])),
    ("trust_remove", "Stop trusting a project folder's files (kind: hooks, mcp or empty for all).",
     {"folder": STR, "kind": STR}, ("kind",), lambda c, a: api.trust_remove(c, a["folder"], a.get("kind", ""))),
    ("plugin_enable", "Turn on one capability of an installed plugin: cap is hooks, mcp or tools.",
     {"name": STR, "cap": STR}, (), lambda c, a: api.plugin_enable(c, a["name"], a["cap"])),
    ("plugin_disable", "Turn off one capability of an installed plugin.", {"name": STR, "cap": STR}, (),
     lambda c, a: api.plugin_disable(c, a["name"], a["cap"])),
    ("plugin_trust", "Trust a folder plugin in <home>/plugins/ whole.", {"name": STR}, (),
     lambda c, a: api.plugin_trust(c, a["name"])),
    ("mcp_approve", "Turn on an MCP server's held tools as they are now (settings_list mcp shows them).",
     {"server": STR}, (), lambda c, a: api.mcp_approve(c, a["server"])),
    ("skill_approve", "Offer a held skill to runs (settings_list skills_held shows why it is held).",
     {"name": STR}, (), lambda c, a: api.skill_approve(c, a["name"])),
    ("skills_tidy", "Archive skills unused for a long time and list near-duplicates; dry_run only reports.",
     {"dry_run": BOOL}, (), lambda c, a: api.skills_tidy(c, a["dry_run"])),
    ("skills_hub_add", "Trust one more skills hub: an https git URL or a local folder. Imports still pass the "
                       "skill guard.", {"source": STR}, (), lambda c, a: api.skills_hub_add(c, a["source"])),
    ("skills_hub_remove", "Stop using a skills hub.", {"source": STR}, (),
     lambda c, a: api.skills_hub_remove(c, a["source"])),
    ("providers_refresh", "Fetch the provider catalog from models.dev.", {}, (),
     lambda c, a: api.providers_refresh(c)),
    ("limit_set", "Set one [limits] key (settings_list limits shows them); switches stay the person's.",
     {"key": STR, "value": {"type": ["number", "string"]}}, (), lambda c, a: api.limit_set(c, a["key"], a["value"])),
]

for _name, _desc, _props, _opt, _call in CHANGES:
    register(Tool(name=_name, description=_desc, parameters=params(_props, optional=_opt),
                  run=_change(_name, _call), toolset="settings", effect="write", facts=_facts(_name)))
