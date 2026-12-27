"""/reload: take in changes to cuse.toml, plugins, hooks, MCP servers, skills and commands
without restarting (docs/designs/reload.md).

    cfg, base, lines = reload.apply(cfg, base, workdir)

`base` is the configuration as last read from disk. A setting the person changed in this
session (it differs from `base`) is kept; every other one takes the value on disk now. MCP
servers are stopped so the next request starts them from the new settings. Hooks, skills,
commands and plugins are read from disk at each request already, so the next request uses them.
"""
from __future__ import annotations

import copy
import dataclasses
from pathlib import Path


def snapshot(cfg):
    return copy.deepcopy(cfg)


def apply(cfg, base, workdir: Path | None = None):
    from . import config as config_module
    fresh = config_module.load(workdir=workdir) if workdir else config_module.load()
    kept, changed = [], []
    for f in dataclasses.fields(cfg):
        name = f.name
        mine, before, now = getattr(cfg, name, None), getattr(base, name, None), getattr(fresh, name, None)
        if mine != before:                       # the person's change in this session wins
            kept.append(name)
            continue
        if now != mine:
            changed.append(name)
            setattr(cfg, name, copy.deepcopy(now))
    lines = []
    lines.append("Settings changed: " + ", ".join(changed) if changed else "No settings changed on disk.")
    if kept:
        lines.append("Kept this session's own: " + ", ".join(kept))
    lines += _reload_mcp()
    lines += _counts(cfg, workdir)
    lines.append("The next request uses all of it; a run going now keeps what it started with.")
    return cfg, snapshot(fresh), lines


def _reload_mcp() -> list[str]:
    try:
        from . import mcp
        m = mcp.manager()
        running = len(m.servers)
        m.stop()                                  # each server's own processes, by id
        m.failed.clear()                          # a server that failed may start now
        return [f"MCP: {running} server(s) stopped; they start again from the new settings."] if running else []
    except Exception as e:  # noqa: BLE001
        return [f"MCP not reloaded: {type(e).__name__}: {e}"]


def _counts(cfg, workdir) -> list[str]:
    out = []
    try:
        from . import hooks
        out.append(f"Hooks: {len(hooks.load(cfg))}.")
    except Exception as e:  # noqa: BLE001
        out.append(f"Hooks have an error: {e}")
    try:
        from . import commands
        out.append(f"Commands: {len(commands.load_all(cfg.root, workdir))}.")
    except Exception as e:  # noqa: BLE001
        out.append(f"Commands not read: {e}")
    try:
        from . import skills
        out.append(f"Skills: {len(list(skills.skills_dir(cfg.root).glob('*/SKILL.md')))} in the home folder.")
    except Exception:  # noqa: BLE001
        pass
    return out
