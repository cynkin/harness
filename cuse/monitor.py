"""watch-mon, the program that records what happens on this PC, as tools of a run (internal notes).

It is a program of its own with its own installer; cuse carries no part of it and speaks to it only over MCP, as any other client
does. `[monitor] use = "on"` in the home cuse.toml stands for the [mcp.monitor] entry a person would else write by hand. Off by
default: what its tools answer goes to the model's provider. It is private at every access: sent anywhere else, the gate asks.
"""
from __future__ import annotations

import dataclasses
import os
import socket
from pathlib import Path

NAME = "monitor"
PORT = 5432                                     # its store; the MCP server starts without it, and then every call fails
ACCESS = ("full", "activity", "metrics")        # widest first (watch-mon's docs/API.md, "What an agent may read")
DOWN = "watch-mon is not running (its store does not answer): open it, then start a new run"


def entry(table) -> dict | None:
    """The [mcp.monitor] entry that [monitor] stands for; None: not turned on."""
    if not isinstance(table, dict) or table.get("use") != "on":
        return None
    program = table.get("program") or str(Path(os.environ.get("ProgramFiles") or "C:/Program Files") / "Monitor" / "mcp" / "Monitor.Mcp.exe")
    return {"command": str(program),
            "args": ["--access", level(table)],
            "env": {"MONITOR_PG": f"Host=127.0.0.1;Port={PORT};Database=monitor;Username=monitor_mcp"},     # it finds the password itself
            "effect": "read",
            "private": True}        # also at metrics: its timeline says which programs were used and when


def level(table) -> str:
    """The most a run may read by [monitor], also while it is off. A typo never gives more."""
    access = table.get("access", "activity") if isinstance(table, dict) else "activity"
    return access if access in ACCESS else "metrics"


def _own(config) -> bool:
    """Has the person an [mcp.monitor] of their own? It wins, and it works whatever [monitor] says."""
    given = (getattr(config, "mcp", None) or {}).get(NAME)
    return given is not None and given != entry(getattr(config, "monitor", None))


def state(config) -> dict:
    """What Settings says beside the switch. Only looks: watch-mon is neither started nor installed from here."""
    table = getattr(config, "monitor", None) or {}
    return {"installed": Path(entry({**table, "use": "on"})["command"]).is_file(), "open": _answers(), "own": _own(config)}


def _answers() -> bool:
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.25).close()
        return True
    except OSError:
        return False


def offered(config) -> tuple:
    """(the config whose servers a run gets, why watch-mon is not among them or ""). A person's own [mcp.monitor] is not judged."""
    servers = getattr(config, "mcp", None) or {}
    ours = entry(getattr(config, "monitor", None))
    if ours is None or servers.get(NAME, {}).get("args") != ours["args"] or servers[NAME].get("command") != ours["command"] or _answers():
        return config, ""
    return dataclasses.replace(config, mcp={k: v for k, v in servers.items() if k != NAME}), DOWN
