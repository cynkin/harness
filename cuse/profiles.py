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
from cuse.compat import tomllib
from pathlib import Path

from .config import DEFAULT_LIMITS, EFFORTS, MODES, PROJECT_FILE, Config, narrow

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}\Z")
KEYS = {"description", "brief", "mode", "toolsets", "effort", "models", "limits", "sandbox", "memory", "mcp",
        "browser", "hooks", "driver"}
LATER = {"agents"}                     # in the design; not applied yet, named when present
DEFAULT = "default"                    # always listed; with no file it is "the settings as they are"
BROWSERS = ("headless", "own", "everyday")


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
    """Every profile, the person's own first; `default` always, first. Each: name, level,
    description, browser ("" = as Settings says), editable (a home profile) and path."""
    seen, out = set(), []
    for folder, level in folders(root, workdir):
        for f in sorted(folder.glob("*.toml")) if folder.is_dir() else ():
            if f.stem in seen:
                continue
            seen.add(f.stem)
            try:
                data = tomllib.loads(f.read_text(encoding="utf-8"))
                desc, browser = str(data.get("description") or ""), str(data.get("browser") or "")
            except (OSError, ValueError):
                desc, browser = "(cannot be read)", ""
            out.append({"name": f.stem, "level": level, "description": desc, "browser": browser,
                        "editable": level == "home", "file": True, "path": str(f)})
    if DEFAULT not in seen:
        out.insert(0, {"name": DEFAULT, "level": "home", "description": "The settings as they are", "browser": "",
                       "editable": True, "file": False, "path": str(Path(root) / "profiles" / f"{DEFAULT}.toml")})
    else:
        out.sort(key=lambda p: p["name"] != DEFAULT)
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
    try:
        path, level = find(name, cfg.root, workdir)
    except ProfileError:
        if name != DEFAULT:
            raise
        cfg.profile = {"name": DEFAULT, "sha256": "", "level": "home", "path": "", "later": []}
        return cfg.profile                  # no file: the settings as they are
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
    if "browser" in data and data["browser"] not in BROWSERS:
        raise ProfileError(f"{path}: browser must be one of {', '.join(BROWSERS)}")
    hooks = data.get("hooks")
    if hooks is not None and not (isinstance(hooks, dict) and isinstance(hooks.get("enabled", []), list)
                                  and all(isinstance(n, str) for n in hooks.get("enabled", []))):
        raise ProfileError(f"{path}: hooks.enabled is a list of hook names")
    if level == "project":
        shaped = {k: v for k, v in data.items() if k in ("mode", "toolsets", "limits", "memory")}
        narrow(cfg, shaped)
        if data.get("browser") == "headless":           # the hidden browser is the narrower one
            cfg.browser = {**(cfg.browser or {}), "use": "headless"}
            shaped["browser"] = "headless"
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
        from . import limits as catalogue
        if k not in DEFAULT_LIMITS and k in catalogue.CATALOG:     # a tuning entry: its own type and range
            if isinstance(n, bool) or not isinstance(n, (int, float, str)):
                raise ProfileError(f"{path}: limits.{k} must be a number or a word")
            cfg.limits[k] = n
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
    if "driver" in data:                        # [driver] jev (speed-screen.md 13)
        drv = data["driver"]
        if not isinstance(drv, dict) or set(drv) - {"jev"} or drv.get("jev", "off") not in ("off", "exec", "co"):
            raise ProfileError(f"{path}: driver takes jev = \"off\", \"exec\" or \"co\"")
        cfg.driver = {**(getattr(cfg, "driver", None) or {}), **drv}
    if "browser" in data:
        cfg.browser = {**(cfg.browser or {}), "use": data["browser"]}
    enabled = (data.get("hooks") or {}).get("enabled")
    if enabled is not None:                     # only the named hooks run; an unnamed one is off
        off = [e for e in (cfg.hooks or []) if not (isinstance(e, dict) and e.get("name") in enabled)]
        cfg.hooks = [e for e in (cfg.hooks or []) if e not in off]
        if off:                                 # said in the run, never silent (profiles-app.md review)
            cfg.ignored.append(f"profile {path.stem}: hooks off: "
                               + ", ".join(str(e.get("name") or e.get("run") or "?") if isinstance(e, dict) else "?" for e in off))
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


# ---------------------------------------------------------------- the app's editor (profiles-app.md)

EDIT_KEYS = {"description", "browser", "toolsets", "mcp", "hooks", "rename", "copy"}


def _home_file(root: Path, name: str) -> Path:
    if not NAME.match(str(name or "")):
        raise ProfileError(f"{name!r} is not a profile name (lower-case letters, digits, - and _)")
    return Path(root) / "profiles" / f"{name}.toml"


def read(root: Path, name: str, workdir: Path | None = None) -> dict:
    """What the app's editor shows: description, browser, toolsets, mcp and hooks (None = as
    Settings says), level, editable, and the keys set by hand that the editor leaves alone."""
    try:
        path, level = find(name, root, workdir)
    except ProfileError:
        if name != DEFAULT:
            raise
        path, level = _home_file(root, name), "home"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError) as e:
        raise ProfileError(f"{path}: cannot be read: {e}") from None
    mcp = data.get("mcp") if isinstance(data.get("mcp"), dict) else {}
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    return {"name": name, "level": level, "editable": level == "home", "path": str(path),
            "description": str(data.get("description") or ""), "browser": data.get("browser") or None,
            "toolsets": data.get("toolsets"), "mcp": mcp.get("servers"), "hooks": hooks.get("enabled"),
            "other": sorted(set(data) - {"description", "browser", "toolsets", "mcp", "hooks"})}


def save(root: Path, name: str, body: dict) -> dict:
    """Write the editor's fields into <home>/profiles/<name>.toml, keeping every other key (mode,
    limits... set by hand). A field sent as null is removed (as Settings says). `rename` moves
    the file; `default` keeps its name; `copy` starts a new profile from all of another one of the
    person's. Checked by applying it first: nothing is written when
    any part is wrong."""
    from .app.store import _save_toml, remove_value, set_value
    if not isinstance(body, dict) or set(body) - EDIT_KEYS:
        raise ProfileError(f"a profile takes {', '.join(sorted(EDIT_KEYS))}")
    path = _home_file(root, name)
    new_name = str(body.get("rename") or name)
    target = _home_file(root, new_name)
    if new_name != name and name == DEFAULT:
        raise ProfileError("the default profile keeps its name; duplicate it instead")
    if new_name != name and target.exists():
        raise ProfileError(f"a profile {new_name!r} exists already")
    if "browser" in body and body["browser"] not in (None, *BROWSERS):
        raise ProfileError(f"browser must be one of {', '.join(BROWSERS)}")
    try:
        source = path
        if body.get("copy"):
            source, level = find(str(body["copy"]), root) if body["copy"] != DEFAULT else (_home_file(root, DEFAULT), "home")
            if level != "home":
                raise ProfileError(f"{body['copy']!r} is not a profile of yours to copy")
            if path.exists():
                raise ProfileError(f"a profile {name!r} exists already")
        text = source.read_text(encoding="utf-8") if source.exists() else ""
        tomllib.loads(text)
    except (OSError, ValueError) as e:
        raise ProfileError(f"{path} cannot be read, so nothing was changed: {e}") from None
    for key, table, field_ in (("description", "", "description"), ("browser", "", "browser"),
                               ("toolsets", "", "toolsets"), ("mcp", "mcp", "servers"),
                               ("hooks", "hooks", "enabled")):
        if key not in body:
            continue
        value = body[key]
        if key in ("toolsets", "mcp", "hooks") and value is not None and (
                not isinstance(value, list) or not all(isinstance(v, str) for v in value)):
            raise ProfileError(f"{key} is a list of names (or null: as Settings says)")
        if key == "description" and value is not None:
            value = " ".join(str(value).split())[:200] or None
        text = remove_value(text, table, field_) if value is None else set_value(text, table, field_, value)
    text = _drop_empty_tables(text)
    try:
        data = tomllib.loads(text)
    except ValueError:
        raise ProfileError(f"{path} writes these settings in a shape the app cannot edit (an inline table or "
                           "a dotted key): change them in the file") from None
    if set(data) - KEYS - LATER:
        raise ProfileError(f"{path}: unknown key {sorted(set(data) - KEYS - LATER)[0]!r}")
    _set(Config(root=Path(root)), data, target)
    target.parent.mkdir(parents=True, exist_ok=True)
    _save_toml(target, text)
    if target != path and path.exists():
        path.unlink()
    return read(root, new_name)


def _drop_empty_tables(text: str) -> str:
    """A `[mcp]` or `[hooks]` header left with nothing under it goes."""
    lines = text.splitlines()
    out = []
    for i, line in enumerate(lines):
        if line.strip() in ("[mcp]", "[hooks]"):
            rest = next((x for x in lines[i + 1:] if x.strip() and not x.strip().startswith("#")), "")
            if not rest or rest.lstrip().startswith("["):
                continue
        out.append(line)
    return "\n".join(out).strip("\n") + "\n" if any(x.strip() for x in out) else ""


def delete(root: Path, name: str) -> bool:
    """Remove a home profile's file. `default` with no file changes nothing (it is always listed)."""
    path = _home_file(root, name)
    if not path.exists():
        if name == DEFAULT:
            return False
        raise ProfileError(f"no profile {name!r} in {path.parent}")
    path.unlink()
    return True
