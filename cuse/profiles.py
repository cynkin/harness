"""Run profiles (docs/designs/platform.md, section 7): a named set of run settings, chosen per run.

A profile is its own file, `<home>/profiles/<name>.toml` (the person's own: it may set anything
their cuse.toml could) or `<workdir>/.cuse/profiles/<name>.toml` (content from the working
folder: it may only narrow, through the same function as a project file). Policy sits above
both: the organization's locks and deny rules are applied after, by the gate, and win.

The run records the profile's name and SHA-256, so what a session ran under is one reviewed
unit; changing the file later does not change a session that has started.
"""
from __future__ import annotations

import hashlib
import re
import tomllib
from pathlib import Path

from .config import DEFAULT_LIMITS, EFFORTS, MODES, PROJECT_FILE, Config, narrow

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
KEYS = {"description", "brief", "mode", "toolsets", "effort", "models", "limits", "sandbox", "memory", "mcp"}
LATER = {"agents", "hooks"}            # in the design; not applied yet, named when present


class ProfileError(ValueError):
    """The profile cannot be used. The message names the file."""


def folders(root: Path, workdir: Path | None) -> list[tuple[Path, str]]:
    """Where profiles are looked for, the person's own first."""
    out = [(Path(root) / "profiles", "home")]
    if workdir:
        out.append((Path(workdir) / PROJECT_FILE.parent / "profiles", "project"))
    from . import plugins
    out += [(d, "project") for d in plugins.folders(root, "profiles")]  # may only narrow
    return out


def listing(root: Path, workdir: Path | None = None) -> list[dict]:
    seen, out = set(), []
    for folder, level in folders(root, workdir):
        for f in sorted(folder.glob("*.toml")) if folder.is_dir() else ():
            if f.stem in seen:
                continue
            seen.add(f.stem)
            try:
                desc = str(tomllib.loads(f.read_text(encoding="utf-8")).get("description") or "")
            except (OSError, ValueError):
                desc = "(cannot be read)"
            out.append({"name": f.stem, "level": level, "description": desc, "path": str(f)})
    return out


def find(name: str, root: Path, workdir: Path | None = None) -> tuple[Path, str]:
    if not NAME.match(str(name or "")):
        raise ProfileError(f"{name!r} is not a profile name (lower-case letters, digits, - and _)")
    for folder, level in folders(root, workdir):
        f = folder / f"{name}.toml"
        if f.is_file():
            return f, level
    raise ProfileError(f"no profile {name!r} in {Path(root) / 'profiles'}"
                       + (f" or {Path(workdir) / PROJECT_FILE.parent / 'profiles'}" if workdir else ""))


def apply(cfg: Config, name: str, workdir: Path | None = None) -> dict:
    """Apply profile `name` to `cfg`. Returns {"name", "sha256", "level", "path", "later"}, also
    kept as cfg.profile. Raises ProfileError for a missing or broken file."""
    path, level = find(name, cfg.root, workdir)
    raw = path.read_bytes()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ProfileError(f"{path}: not valid TOML: {e}") from None
    unknown = set(data) - KEYS - LATER
    if unknown:
        raise ProfileError(f"{path}: unknown key {sorted(unknown)[0]!r}")
    servers = (data.get("mcp") or {}).get("servers") if isinstance(data.get("mcp"), dict) else None
    if servers is not None:
        if not isinstance(servers, list) or not all(isinstance(s, str) for s in servers):
            raise ProfileError(f"{path}: mcp.servers is a list of server names")
        cfg.mcp = {k: v for k, v in (cfg.mcp or {}).items() if k in servers}   # only ever fewer
    if level == "project":
        shaped = {k: v for k, v in data.items() if k in ("mode", "toolsets", "limits", "memory")}
        narrow(cfg, shaped)
        for k in set(data) - set(shaped) - {"description", "mcp", "brief"}:
            cfg.ignored.append(f"profile {name}: {k} (a profile in the working folder may only narrow)")
    else:
        _set(cfg, data, path)
    info = {"name": name, "sha256": hashlib.sha256(raw).hexdigest(), "level": level, "path": str(path),
            "later": sorted(set(data) & LATER)}
    if level == "home" and isinstance(data.get("brief"), str) and data["brief"].strip():
        # A line for the first message: what this preset is for. {home} is the cuse home folder.
        info["brief"] = data["brief"].strip().replace("{home}", str(Path(cfg.root)))[:2000]
    cfg.profile = info
    return info


def _set(cfg: Config, data: dict, path: Path) -> None:
    """A home profile: the person's own, so it may set what their cuse.toml could."""
    if "mode" in data:
        if data["mode"] not in MODES:
            raise ProfileError(f"{path}: mode must be one of {', '.join(MODES)}")
        cfg.mode = data["mode"]
    if "toolsets" in data:
        if not isinstance(data["toolsets"], list) or not all(isinstance(t, str) for t in data["toolsets"]):
            raise ProfileError(f"{path}: toolsets must be a list of names")
        cfg.toolsets = list(dict.fromkeys(["core", *data["toolsets"]]))
    if "effort" in data:
        if str(data["effort"]).lower() not in EFFORTS:
            raise ProfileError(f"{path}: effort must be one of {', '.join(EFFORTS)}")
        cfg.effort["driver"] = str(data["effort"]).lower()
    for role, chain in (data.get("models") or {}).items():
        if not isinstance(chain, list) or not all(isinstance(s, str) and ":" in s for s in chain):
            raise ProfileError(f"{path}: models.{role} must be a list of \"provider:model\"")
        cfg.models[role] = list(chain)
    for k, n in (data.get("limits") or {}).items():
        if k == "limit_by" and n in ("tokens", "cost", "both"):
            cfg.limits[k] = n
            continue
        if k == "cost" and not isinstance(n, bool) and isinstance(n, (int, float)) and n > 0:
            cfg.limits[k] = float(n)
            continue
        if k not in DEFAULT_LIMITS or isinstance(n, bool) or not isinstance(n, int) or n <= 0:
            raise ProfileError(f"{path}: limits.{k} must be a known limit and a whole number above 0")
        cfg.limits[k] = n
    shell = (data.get("sandbox") or {}).get("shell")
    if shell is not None:
        if shell not in ("on", "off"):
            raise ProfileError(f"{path}: sandbox.shell must be on or off")
        cfg.sandbox = {**(cfg.sandbox or {}), "shell": shell}
    if "memory" in data:
        cfg.memory = bool(data["memory"])
    if "manifest" in data:                      # a preset may carry a capability ceiling (section 8)
        from .gate import manifest_from
        try:
            cfg.manifest = manifest_from(data["manifest"])
        except ValueError as e:
            raise ProfileError(f"{path}: manifest: {e}") from None


CREATE_KEYS = {"name", "description", "brief", "mode", "toolsets", "effort", "limits", "memory", "overwrite"}


def create(root: Path, body: dict) -> dict:
    """Write <home>/profiles/<name>.toml from a settings body (POST /api/presets). Checked by
    applying it to a fresh Config first: nothing is written when any part is wrong."""
    from .app.store import _value
    if not isinstance(body, dict) or set(body) - CREATE_KEYS:
        raise ProfileError(f"a preset takes {', '.join(sorted(CREATE_KEYS - {'overwrite'}))}")
    name = str(body.get("name") or "")
    if not NAME.match(name):
        raise ProfileError(f"{name!r} is not a preset name (lower-case letters, digits, - and _)")
    path = Path(root) / "profiles" / f"{name}.toml"
    if path.exists() and not body.get("overwrite"):
        raise ProfileError(f"a preset {name!r} exists; send overwrite=true to replace it")
    lines, tables = [], []
    for k in ("description", "brief", "mode", "toolsets", "effort", "memory"):
        if body.get(k) is not None:
            lines.append(f"{k} = {_value(body[k])}")
    limits = body.get("limits") or {}
    if not isinstance(limits, dict):
        raise ProfileError("limits is a table of limits")
    if limits:
        tables.append("[limits]\n" + "\n".join(f"{k} = {_value(v)}" for k, v in limits.items()))
    text = "\n".join(lines + tables) + "\n"
    data = tomllib.loads(text)
    _set(Config(root=Path(root)), data, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return {"name": name, "level": "home", "description": str(body.get("description") or ""), "path": str(path)}
