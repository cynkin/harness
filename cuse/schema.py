"""What cuse.toml may hold, and a check of a file against it (docs/designs/platform.md, W16).

`check(text)` returns one plain sentence per problem: a setting cuse does not read (a typo is the
usual cause, and it would be silently ignored), a value of the wrong type, or a value outside its
choices. `describe()` is the schema as text, for `cuse config schema`.
"""
from __future__ import annotations

import tomllib

from .config import DEFAULT_LIMITS, DEFAULT_TOOLSETS, EFFORTS, MODES

EXTRA_LIMITS = {"tool_loading": str, "review": int}
LIMIT_CHOICES = {"tool_loading": ("auto", "lazy", "all")}

# table -> {key: (type or types, choices or None, what it is)}
TABLES = {
    "sandbox": {"shell": (str, ("on", "off"), "run shell commands in the sandbox")},
    "screen": {"send": (str, ("window", "never"), "whether a window picture may go to a model"),
               "grid": (int, None, "the grounding model's answer grid, e.g. 1000")},
    "desktop": {"handover": (str, ("on", "off"), "pause while the person uses the PC"),
                "own": (str, ("on", "off"), "work in apps on cuse's own desktop, off the person's screen"),
                "handover_key": (str, None, "the key that takes and hands back the PC")},
    "skills": {"propose": (bool, None, "offer to save a skill after a run")},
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
    limits = data.get("limits") if isinstance(data.get("limits"), dict) else {}
    for key, value in limits.items():
        kind = int if key in DEFAULT_LIMITS else EXTRA_LIMITS.get(key)
        if kind is None:
            out.append(f"[limits] `{key}` is not a limit cuse knows (it is ignored)")
        elif not _type_ok(value, kind):
            out.append(f"[limits] `{key}` must be {NAMES[kind]}")
        elif key in LIMIT_CHOICES and value not in LIMIT_CHOICES[key]:
            out.append(f"[limits] `{key}` must be one of {', '.join(LIMIT_CHOICES[key])}")
    if isinstance(data.get("toolsets"), list):
        for t in data["toolsets"]:
            if t not in DEFAULT_TOOLSETS:
                out.append(f"toolsets: `{t}` is not a tool set (they are {', '.join(DEFAULT_TOOLSETS)})")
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
    if isinstance(desk.get("handover_key"), str):
        from agent.presence import parse_key
        try:
            parse_key(desk["handover_key"])
        except ValueError as e:
            out.append(f"[desktop] `handover_key`: {e}")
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
    for k in [*DEFAULT_LIMITS, *EXTRA_LIMITS]:
        kind = int if k in DEFAULT_LIMITS else EXTRA_LIMITS[k]
        lines.append(f"  {k}: {NAMES[kind]}" + (f" ({' | '.join(LIMIT_CHOICES[k])})" if k in LIMIT_CHOICES else ""))
    lines.append("[models.<role>]\n  chain: a list of \"provider:model\"\n  effort: " + " | ".join(EFFORTS))
    return "\n".join(lines)
