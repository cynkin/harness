"""What cuse.toml may hold, and a check of a file against it (docs/designs/platform.md, W16).

`check(text)` returns one plain sentence per problem: a setting cuse does not read (a typo is the
usual cause, and it would be silently ignored), a value of the wrong type, or a value outside its
choices. `describe()` is the schema as text, for `cuse config schema`.
"""
from __future__ import annotations

from cuse.compat import tomllib

from . import limits as limits_module
from .config import DEFAULT_LIMITS, KNOWN_TOOLSETS, EFFORTS, MODES
from .limits import CATALOG

# Kept for callers that read them; the catalogue (cuse/limits.py) is what is checked.
EXTRA_LIMITS = {k: CATALOG[k].kind for k in CATALOG if k not in DEFAULT_LIMITS}
LIMIT_CHOICES = {k: CATALOG[k].choices for k in CATALOG if CATALOG[k].choices}

# table -> {key: (type or types, choices or None, what it is)}
TABLES = {
    "sandbox": {"shell": (str, ("on", "off", "docker"), "run shell commands in the sandbox (docker: in a container)"),
                "docker_image": (str, None, "the image of the Docker sandbox, e.g. python:3.12-slim")},
    "screen": {"send": (str, ("window", "never"), "whether a window picture may go to a model"),
               "passwords": (str, ("censored", "uncensored"), "black out password fields in every picture of a window (a search before each), or leave them as they are (faster)"),
               "grid": (int, None, "the grounding model's answer grid, e.g. 1000")},
    "desktop": {"handover": (str, ("on", "off"), "pause while the person uses the PC"),
                "own": (str, ("on", "off"), "work in apps on cuse's own desktop, off the person's screen"),
                "handover_key": (str, None, "the key that interrupts cuse and hands the PC back, on the island too"),
                "browser_takeover": (str, None, "the key that takes over the run's browser in the app and hands it back"),
                "reads": (str, ("python", "control"), "what reads app windows: cuse's own code (the default), or the control program"),
                "acts": (str, ("python", "control"), "what presses, fills and chooses in app windows (default as reads); control only with reads = \"control\""),
                "looks": (str, ("python", "control"), "what takes and reads the picture of a window for screen_* (default as reads); control only with reads = \"control\"")},
    "island": {"use": (str, ("on", "off"), "the island at the top of the screen while a task runs; [desktop] handover_key (Alt+X) interrupts cuse and takes a change")},
    "driver": {"jev": (str, ("off", "exec", "co"), "Jev as part of the driver: exec runs steps in words, co does plan steps")},
    "control": {"use": (str, ("on", "off"), "let the control program read, act and look in apps, where it is faster (reads, acts and looks of [desktop]); on by default when it is installed")},
    "monitor": {"use": (str, ("on", "off"), "give runs the tools of watch-mon, installed apart: what was done on this PC (goes to the model)"),
                "access": (str, ("full", "activity", "metrics"), "the most they may read: full (also recorded text), activity (default), metrics"),
                "program": (str, None, "where Monitor.Mcp.exe is, if not in Program Files")},
    "skills": {"propose": (bool, None, "offer to save a skill after a run"),
               "hubs": (list, None, "git (https) repositories or folders of skills to search and import from")},
}
TOP = {
    "mode": (str, MODES, "the permission mode"),
    "toolsets": (list, None, "the tool sets offered"),
    "memory": (bool, None, "read memory/MEMORY.md at run start"),
    "models": (dict, None, "[models.<role>] chain = [\"provider:model\", ...], effort"),
    "providers": (dict, None, "[providers.<name>] url, key_env, kind, ..."),
    "limits": (dict, None, "run limits"),
    "browser": (dict, None, "how the browser is reached"),
    "hooks": (list, None, "[[hooks]]"),
    "mcp": (dict, None, "[mcp.<name>]"),
    "profiles": (dict, None, "[profiles.\"pattern\"] for model profiles"),
    "pricing": (dict, None, "[pricing.\"model\"] prices, peak hours and free days (price-calendar.md)"),
    **{t: (dict, None, f"[{t}]") for t in TABLES},
}
NAMES = {int: "a whole number", str: "text", bool: "true or false", list: "a list", dict: "a table"}


def _type_ok(value, kind) -> bool:
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, kind)


def check(text: str) -> list[str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return [f"the file is not valid TOML: {e}"]
    out: list[str] = []
    for key, value in data.items():
        if key not in TOP:
            out.append(f"`{key}` is not a setting cuse reads (it is ignored)")
            continue
        kind, choices, _ = TOP[key]
        if not _type_ok(value, kind):
            out.append(f"`{key}` must be {NAMES[kind]}")
        elif choices and value not in choices:
            out.append(f"`{key}` must be one of {', '.join(choices)}")
    for table, keys in TABLES.items():
        for key, value in (data.get(table) or {}).items() if isinstance(data.get(table), dict) else ():
            if key not in keys:
                out.append(f"[{table}] `{key}` is not a setting cuse reads (it is ignored)")
                continue
            kind, choices, _ = keys[key]
            if not _type_ok(value, kind):
                out.append(f"[{table}] `{key}` must be {NAMES[kind]}")
            elif choices and value not in choices:
                out.append(f"[{table}] `{key}` must be one of {', '.join(choices)}")
    servers = data.get("mcp") if isinstance(data.get("mcp"), dict) else {}
    for name, entry in servers.items():
        if isinstance(entry, dict) and not isinstance(entry.get("private", False), bool):
            out.append(f"[mcp.{name}] `private` must be {NAMES[bool]}")
    limits = limits_module.flatten(data.get("limits")) if isinstance(data.get("limits"), dict) else {}
    for key, value in limits.items():
        lim = CATALOG.get(key)
        if lim is None:
            out.append(f"[limits] `{key}` is not a limit cuse knows (it is ignored)")
            continue
        try:
            limits_module.check(key, value)
        except ValueError as e:
            out.append(f"[limits] `{key}` {str(e).split(' ', 1)[1]}")
    if isinstance(data.get("toolsets"), list):
        for t in data["toolsets"]:
            if t not in KNOWN_TOOLSETS:
                out.append(f"toolsets: `{t}` is not a tool set (they are {', '.join(KNOWN_TOOLSETS)})")
    providers = data.get("providers") if isinstance(data.get("providers"), dict) else {}
    for role, spec in (data.get("models") or {}).items() if isinstance(data.get("models"), dict) else ():
        if not isinstance(spec, dict):
            out.append(f"[models.{role}] must be a table")
            continue
        for key in spec:
            if key not in ("chain", "effort"):
                out.append(f"[models.{role}] `{key}` is not a setting cuse reads (it is ignored)")
        chain = spec.get("chain", [])
        if not isinstance(chain, list) or not all(isinstance(s, str) for s in chain):
            out.append(f"[models.{role}] `chain` must be a list of \"provider:model\"")
        else:
            for s in chain:
                name, _, model = s.partition(":")
                if not model:
                    out.append(f"[models.{role}] `{s}` is not \"provider:model\"")
                elif providers and name not in providers and name not in ("jev", "ollama", "deepseek"):
                    out.append(f"[models.{role}] `{s}`: no [providers.{name}] in this file")
        if "effort" in spec and str(spec["effort"]).lower() not in EFFORTS + ("default",):
            out.append(f"[models.{role}] `effort` must be one of {', '.join(EFFORTS)} or default")
    desk = data.get("desktop") if isinstance(data.get("desktop"), dict) else {}
    for name in ("handover_key", "browser_takeover"):
        if isinstance(desk.get(name), str):
            from agent.presence import parse_key
            try:
                parse_key(desk[name])
            except ValueError as e:
                out.append(f"[desktop] `{name}`: {e}")
    return out


def describe() -> str:
    lines = ["Top level:"]
    for k, (kind, choices, what) in TOP.items():
        lines.append(f"  {k}: {NAMES[kind]}" + (f" ({' | '.join(choices)})" if choices else "") + f" - {what}")
    for table, keys in TABLES.items():
        lines.append(f"[{table}]")
        for k, (kind, choices, what) in keys.items():
            lines.append(f"  {k}: {NAMES[kind]}" + (f" ({' | '.join(choices)})" if choices else "") + f" - {what}")
    lines.append("[limits]")
    for k, lim in CATALOG.items():
        kind = "a number" if lim.kind is float else NAMES[lim.kind]
        bits = [f"{' | '.join(lim.choices)}" if lim.choices else f"default {lim.default}"]
        if lim.off:
            bits.append("0 = no limit")
        if lim.zero_max:
            bits.append("0 = the built-in maximum")
        if lim.floor is not None:
            bits.append(f"at least {lim.floor}")
        if lim.ceiling is not None:
            bits.append(f"at most {lim.ceiling}")
        lines.append(f"  {k}: {kind} ({', '.join(bits)}) - {lim.text}")
    lines.append("[models.<role>]\n  chain: a list of \"provider:model\"\n  effort: " + " | ".join(EFFORTS))
    return "\n".join(lines)
