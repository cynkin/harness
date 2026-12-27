"""Plugins: versioned packages (docs/designs/platform.md, section 6).

A plugin is a folder with `plugin.toml`. `add` copies it (a folder or a .zip) to
`<home>/plugins/<name>/<version>/` and records the SHA-256 of every file in
`<home>/plugins.lock`. Nothing in it is run or imported during install, and no plugin code is
ever imported into the harness process.

- Prompt-only parts (agents, profiles) are on once installed, and are read like a project's:
  agents are "project agents" (no memory, no provider), profiles may only narrow.
- `hooks`, `mcp` and `tools` are each off until the person enables them; each is a trust
  entry `plugin:<name>@<version>:<capability>` over exactly the content shown.
- At load the hashes are checked: a changed, missing or added file disables the plugin.
- A plugin cannot ship policy, locks, allow rules or providers.

A plugin may also be dropped straight into `<home>/plugins/<name>/` (plugin.toml right there, not
installed by `add`; Claude Code's way). Such a folder is off, every part of it, skills included,
until the person trusts the whole folder: a trust entry `plugin:<name>@<version>:folder` over the
SHA-256 of every file in it. One changed, added or removed file turns it off again. Its
`plugin.toml` may name its servers and hooks inline (`[mcp.<server>]`, `[[hooks]]`) or by file in
`[contents]`. An untrusted one is listed with the reason (`installed`, `apply`).
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from cuse.compat import tomllib
import zipfile
from pathlib import Path

from .replacing import replace

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
KEYS = {"name", "version", "description", "cuse", "contents", "mcp", "hooks"}   # mcp, hooks: inline
CONTENTS = {"skills", "agents", "commands", "profiles", "hooks", "mcp", "tools"}
FORBIDDEN = {"policy", "locks", "allow", "rules", "providers", "models"}
CAPABILITIES = ("hooks", "mcp", "tools")
LOCK = "plugins.lock"
MAX_FILES, MAX_BYTES = 2000, 50_000_000


class PluginError(ValueError):
    """The plugin cannot be installed or used; the message says why."""


def manifest(folder: Path) -> dict:
    f = Path(folder) / "plugin.toml"
    if not f.is_file():
        raise PluginError(f"{folder}: no plugin.toml")
    try:
        data = tomllib.loads(f.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise PluginError(f"plugin.toml is not valid TOML: {e}") from None
    bad = set(data) & FORBIDDEN or set(data.get("contents") or {}) & FORBIDDEN
    if bad:
        raise PluginError(f"a plugin cannot ship {sorted(bad)[0]} (policy, rules and providers are the person's)")
    unknown = set(data) - KEYS
    if unknown:
        raise PluginError(f"plugin.toml: unknown key {sorted(unknown)[0]!r}")
    if not NAME.match(str(data.get("name") or "")):
        raise PluginError("plugin.toml: name is lower-case letters, digits, - and _")
    if not SEMVER.match(str(data.get("version") or "")):
        raise PluginError("plugin.toml: version is semver, like 1.2.0")
    if "mcp" in data and not (isinstance(data["mcp"], dict) and all(isinstance(v, dict) for v in data["mcp"].values())):
        raise PluginError("plugin.toml: [mcp.<server>] tables, one per server")
    if "hooks" in data and not (isinstance(data["hooks"], list) and all(isinstance(h, dict) for h in data["hooks"])):
        raise PluginError("plugin.toml: [[hooks]] entries")
    contents = data.get("contents") or {}
    if not isinstance(contents, dict) or set(contents) - CONTENTS:
        raise PluginError(f"plugin.toml: [contents] keys are {', '.join(sorted(CONTENTS))}")
    for k, v in contents.items():
        for p in (v if isinstance(v, list) else [v]):
            if not isinstance(p, str) or Path(p).is_absolute() or ".." in Path(p).parts:
                raise PluginError(f"plugin.toml: contents.{k} names paths inside the plugin")
    return data


def _files(folder: Path) -> dict[str, str]:
    out, size = {}, 0
    for f in sorted(Path(folder).rglob("*")):
        if f.is_symlink():
            raise PluginError(f"{f.name}: a plugin may not contain links")
        if f.is_file():
            size += f.stat().st_size
            if len(out) >= MAX_FILES or size > MAX_BYTES:
                raise PluginError("the plugin is too large")
            out[f.relative_to(folder).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def read_lock(root: Path) -> dict:
    try:
        return json.loads((Path(root) / LOCK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_lock(root: Path, lock: dict) -> None:
    path = Path(root) / LOCK
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(lock, indent=1, sort_keys=True), encoding="utf-8")
    replace(tmp, path)


def home(root: Path, name: str, version: str) -> Path:
    return Path(root) / "plugins" / name / version


def add(root: Path, source: str | Path) -> dict:
    """Install from a folder or a .zip. Copies only; runs nothing. Returns the lock entry."""
    src = Path(source)
    if _is_git(source):
        with tempfile.TemporaryDirectory() as tmp:
            folder, commit = clone(str(source), Path(tmp))
            entry = add(root, folder)
        lock = read_lock(root)
        lock[entry["name"]].update(source=str(source), commit=commit)
        _write_lock(root, lock)
        return {**entry, "source": str(source), "commit": commit}
    with tempfile.TemporaryDirectory() as tmp:
        if src.is_file() and src.suffix.lower() == ".zip":
            with zipfile.ZipFile(src) as z:
                for info in z.infolist():
                    p = Path(info.filename)
                    if p.is_absolute() or ".." in p.parts or (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise PluginError(f"{info.filename}: a path outside the plugin or a link")
                z.extractall(tmp)
            inner = [d for d in Path(tmp).iterdir()]
            src = inner[0] if len(inner) == 1 and inner[0].is_dir() and not (Path(tmp) / "plugin.toml").exists() else Path(tmp)
        elif not src.is_dir():
            raise PluginError(f"{source}: not a folder or a .zip")
        data = manifest(src)
        files = _files(src)
        dest = home(root, data["name"], data["version"])
        if dest.exists():
            raise PluginError(f"{data['name']} {data['version']} is already installed")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest, symlinks=True)
    lock = read_lock(root)
    old = lock.get(data["name"])
    entry = {"version": data["version"], "path": str(dest), "files": files,
             "description": str(data.get("description") or "")}
    lock[data["name"]] = entry
    _write_lock(root, lock)
    return {**entry, "name": data["name"], "replaced": old["version"] if old else ""}


def _is_git(source) -> bool:
    s = str(source)
    return s.startswith(("https://", "http://", "git@", "ssh://")) or s.endswith(".git")


def clone(url: str, into: Path) -> tuple[Path, str]:
    """A shallow clone over https only, with git's hooks and its own commands for the repo off.
    Nothing in the repo is run. Returns (folder without .git, the commit)."""
    import subprocess
    if not url.startswith("https://"):
        raise PluginError("only https:// git URLs are fetched")
    folder = into / "repo"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = {**__import__("os").environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        done = subprocess.run(["git", "-c", "core.hooksPath=NUL", "-c", "protocol.file.allow=never",
                               "clone", "--depth", "1", "--no-recurse-submodules", url, str(folder)],
                              capture_output=True, text=True, timeout=180, creationflags=flags, env=env)
        if done.returncode != 0:
            raise PluginError(f"git clone failed: {(done.stderr or done.stdout).strip()[:300]}")
        commit = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], capture_output=True, text=True,
                                timeout=30, creationflags=flags).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        raise PluginError(f"git could not be run: {e}") from None
    shutil.rmtree(folder / ".git", ignore_errors=True)
    return folder, commit


def changes(root: Path, folder: Path) -> dict:
    """What installing `folder` over the installed plugin of the same name would change: the
    version, and for each capability whether it is new, changed, removed or the same (an
    update never carries a yes over: every capability is off again until enabled)."""
    new = manifest(folder)
    entry = read_lock(root).get(new["name"])
    out = {"name": new["name"], "from": entry["version"] if entry else "", "to": new["version"], "caps": {}}
    fresh = {"path": str(folder), "version": new["version"]}
    for cap in CAPABILITIES:
        before = capability(entry, cap) if entry else None
        after = capability(fresh, cap)
        if cap == "tools" and after is not None and before is not None:
            same = Path(str(before["args"][0])).read_bytes() == Path(str(after["args"][0])).read_bytes()
        else:
            same = before == after
        out["caps"][cap] = ("" if before is None and after is None else "new" if before is None
                            else "removed" if after is None else "same" if same else "changed")
        if after is not None:
            out.setdefault("values", {})[cap] = after
    return out


def update(root: Path, source) -> dict:
    """Install a newer version in place of the installed one (the old version's folder goes)."""
    old = None
    with tempfile.TemporaryDirectory() as tmp:
        folder = clone(str(source), Path(tmp))[0] if _is_git(source) else Path(source)
        name = manifest(folder)["name"]
        old = read_lock(root).get(name)
        entry = add(root, source)
    if old and old["version"] != entry["version"]:
        from . import trust
        trust.revoke(root, old["path"])
        shutil.rmtree(old["path"], ignore_errors=True)
    return entry


def remove(root: Path, name: str) -> bool:
    lock = read_lock(root)
    entry = lock.pop(name, None)
    if entry is None:
        return False
    _write_lock(root, lock)
    shutil.rmtree(Path(root) / "plugins" / name, ignore_errors=True)
    from . import trust
    trust.revoke(root, entry["path"])
    return True


def check(entry: dict) -> str:
    """"" when every file is as installed; else what differs (the plugin is then off)."""
    try:
        now = _files(Path(entry["path"]))
    except (OSError, PluginError) as e:
        return f"cannot be read: {e}"
    was = entry.get("files") or {}
    for rel in sorted(set(was) | set(now)):
        if rel not in now:
            return f"{rel} is missing"
        if rel not in was:
            return f"{rel} was added"
        if now[rel] != was[rel]:
            return f"{rel} changed"
    return ""


def capability(entry: dict, cap: str):
    """The exact content enabling `cap` trusts: hooks and mcp as their parsed files, tools as
    the server's command line. None when the plugin has no such part."""
    folder = Path(entry["path"])
    data = manifest(folder)
    contents = data.get("contents") or {}
    part = contents.get(cap)
    if not part and cap in ("hooks", "mcp") and data.get(cap):
        return [dict(h) for h in data["hooks"]] if cap == "hooks" else {k: dict(v) for k, v in data["mcp"].items()}
    if not part:
        return None
    if cap == "tools":
        return {"command": "python", "args": [str(folder / part)], "sandbox": "on"}
    data = tomllib.loads((folder / part).read_text(encoding="utf-8"))
    return data.get("hooks", []) if cap == "hooks" else data.get("mcp", data)


def _kind(name: str, entry: dict, cap: str) -> str:
    return f"plugin:{name}@{entry['version']}:{cap}"


def _locks():
    from . import policy
    try:
        return policy.read_org()[1]
    except policy.PolicyError:
        return {"plugins_allowed": []}          # a broken organization file allows no plugin


def enable(root: Path, name: str, cap: str) -> dict:
    """The person's own yes to one capability, as it is now. Call only from their prompt."""
    from . import trust
    entry = read_lock(root).get(name)
    if entry is None and any(r["name"] == name for r in loose(root)):
        raise PluginError(f"{name} is a folder plugin: it is trusted whole with `cuse plugin trust {name}`")
    if entry is None:
        raise PluginError(f"no plugin {name!r} installed")
    if cap not in CAPABILITIES:
        raise PluginError(f"capability is one of {', '.join(CAPABILITIES)}")
    why = check(entry)
    if why:
        raise PluginError(f"{name} is off: {why}. Remove it and add it again.")
    value = capability(entry, cap)
    if value is None:
        raise PluginError(f"{name} has no {cap}")
    return trust.grant(root, entry["path"], _kind(name, entry, cap), value, _locks())


def disable(root: Path, name: str, cap: str) -> int:
    from . import trust
    entry = read_lock(root).get(name)
    return trust.revoke(root, entry["path"], _kind(name, entry, cap)) if entry else 0


def installed(root: Path) -> list[dict]:
    """Every plugin with its state: problem ("" when intact) and each capability's trust."""
    from . import trust
    locks = _locks()
    out = []
    for name, entry in sorted(read_lock(root).items()):
        row = {"name": name, "version": entry["version"], "description": entry.get("description", ""),
               "path": entry["path"], "problem": check(entry), "caps": {}}
        allowed = locks.get("plugins_allowed")
        if allowed is not None and name not in allowed:
            row["problem"] = row["problem"] or "your organization does not allow it"
        if not row["problem"]:
            for cap in CAPABILITIES:
                try:
                    value = capability(entry, cap)
                except (OSError, ValueError, PluginError) as e:
                    row["caps"][cap] = f"broken: {e}"
                    continue
                if value is not None:
                    row["caps"][cap] = trust.status(root, entry["path"], _kind(name, entry, cap), value, locks)
                    row.setdefault("values", {})[cap] = value
        out.append(row)
    return out + loose(root, locks)


# ------------------------------------------------------------------ folder plugins (trusted whole)

SAID = {"new": "not trusted yet: `cuse plugin trust {name}` shows it and asks",
        "changed": "changed since you trusted it: `cuse plugin trust {name}` shows it again",
        "locked": "your organization does not allow it"}


def folder_value(folder: Path) -> dict:
    """What trusting a folder plugin covers: the SHA-256 of every file in it."""
    return {"files": _files(Path(folder))}


def _folder_kind(data: dict) -> str:
    return f"plugin:{data['name']}@{data['version']}:folder"


def loose(root: Path, locks: dict | None = None) -> list[dict]:
    """Plugins dropped into <home>/plugins/<name>/ (plugin.toml right there). Each row is like
    installed()'s, with loose = True; problem holds why it is off (not trusted yet, changed,
    not allowed, unreadable). Only a trusted one has caps, all on."""
    from . import trust
    base = Path(root) / "plugins"
    if not base.is_dir():
        return []
    locks = _locks() if locks is None else locks
    lock = read_lock(root)
    out = []
    for folder in sorted(base.iterdir()):
        if not folder.is_dir() or folder.is_symlink() or not (folder / "plugin.toml").is_file():
            continue
        row = {"name": folder.name, "version": "", "description": "", "path": str(folder),
               "problem": "", "caps": {}, "loose": True}
        try:
            data = manifest(folder)
            row.update(version=data["version"], description=str(data.get("description") or ""))
            if data["name"] != folder.name:
                row["problem"] = f"plugin.toml names it {data['name']!r}, but its folder is {folder.name!r}"
            elif folder.name in lock:
                row["problem"] = "a plugin of that name is installed with `cuse plugin add`"
            else:
                state = trust.status(root, folder, _folder_kind(data), folder_value(folder), locks)
                row["trust"] = state
                if state != "trusted":
                    row["problem"] = SAID.get(state, state).format(name=folder.name)
                else:
                    for cap in CAPABILITIES:
                        value = capability(row, cap)
                        if value is not None:
                            row["caps"][cap] = "trusted"
                            row.setdefault("values", {})[cap] = value
        except (OSError, ValueError, PluginError) as e:
            row["problem"] = f"cannot be read: {e}"
        out.append(row)
    return out


def describe(root: Path, name: str) -> dict:
    """What trusting the folder plugin `name` would turn on, for the person's prompt: its files,
    the hook commands, the servers (command line or address) and the skill folders."""
    from . import trust
    folder = Path(root) / "plugins" / name
    data = manifest(folder)
    if data["name"] != name:
        raise PluginError(f"plugin.toml names it {data['name']!r}, but its folder is {name!r}")
    if name in read_lock(root):
        raise PluginError("a plugin of that name is installed with `cuse plugin add`")
    entry = {"path": str(folder)}
    hooks, servers = capability(entry, "hooks"), capability(entry, "mcp")
    return {"name": name, "version": data["version"], "path": str(folder),
            "files": sorted(folder_value(folder)["files"]),
            "hooks": trust.commands("plugin-hooks", hooks or []),
            "mcp": trust.commands("plugin-mcp", servers or {}),
            "tools": bool(capability(entry, "tools")),
            "skills": list((data.get("contents") or {}).get("skills") or [])}


def trust_folder(root: Path, name: str) -> dict:
    """The person's yes to the folder plugin `name`, every file as it is now. Call only from
    their own prompt (`cuse plugin trust`); never a run, a hook or --yes."""
    from . import trust
    folder = Path(root) / "plugins" / name
    data = manifest(folder)
    if data["name"] != name or name in read_lock(root):
        raise PluginError(f"{name} is not a folder plugin that can be trusted")
    return trust.grant(root, folder, _folder_kind(data), folder_value(folder), _locks())


def untrust_folder(root: Path, name: str) -> int:
    from . import trust
    return trust.revoke(root, Path(root) / "plugins" / name)


def folders(root: Path, part: str) -> list[Path]:
    """The folders an intact plugin's prompt-only `part` (agents, profiles) lives in."""
    out = []
    for row in installed(root):
        if row["problem"]:
            continue
        contents = manifest(Path(row["path"])).get("contents") or {}
        for g in contents.get(part) or []:
            d = Path(row["path"]) / Path(g).parent
            if d.is_dir() and d not in out:
                out.append(d)
    return out


def apply(cfg) -> list[str]:
    """Put each intact plugin's enabled hooks and servers into cfg. Returns lines for the run
    start: plugins that are off and why."""
    notes = []
    for row in installed(cfg.root):
        if row["problem"]:
            notes.append(f"plugin {row['name']} is off: {row['problem']}")
            continue
        for cap, state in row["caps"].items():
            if state != "trusted":
                continue
            value = row["values"][cap]
            if cap == "hooks":
                cfg.hooks = list(cfg.hooks or []) + [dict(h) for h in value if isinstance(h, dict)]
            elif cap == "mcp":
                for server, spec in value.items():
                    if isinstance(spec, dict):
                        cfg.mcp[f"{row['name']}-{server}"] = dict(spec)
                        _trusted_server(cfg, f"{row['name']}-{server}", spec)
            else:
                cfg.mcp[f"{row['name']}-tools"] = dict(value)
                _trusted_server(cfg, f"{row['name']}-tools", value)
    return notes


def _trusted_server(cfg, name: str, spec: dict) -> None:
    """Note that the person trusted this server as part of its plugin (mcp.remote_state)."""
    from . import trust
    try:
        cfg.mcp_plugin = {**(getattr(cfg, "mcp_plugin", None) or {}), name: trust.canonical(dict(spec))}
    except ValueError:
        pass


# ------------------------------------------------------------------ making one (plugin_create)

SOURCES = "plugin-sources"      # <home>/plugin-sources/<name>: where a new plugin is written and edited
DEFAULTS = Path(__file__).resolve().parent.parent / "plugins" / "defaults"


def create(root: Path, name: str, description: str = "") -> dict:
    """Scaffold a plugin at <home>/plugin-sources/<name> (a skill and a command to fill in) and
    install it, which writes its lock entry. After editing the source, raise its version and
    `cuse plugin update <that folder>`: an installed plugin whose files change turns itself off."""
    if not NAME.match(str(name or "")):
        raise PluginError(f"{name!r} is not a plugin name (lower-case letters, digits, - and _)")
    if name in read_lock(root):
        raise PluginError(f"a plugin {name!r} is already installed")
    src = Path(root) / SOURCES / name
    if src.exists():
        raise PluginError(f"{src} exists already")
    desc = str(description or f"The {name} plugin.").replace('"', "'")[:300]
    (src / "skills" / name).mkdir(parents=True)
    (src / "commands").mkdir()
    (src / "plugin.toml").write_text(
        f'name = "{name}"\nversion = "0.1.0"\ndescription = "{desc}"\n[contents]\n'
        'skills = ["skills/*"]\ncommands = ["commands/*.md"]\n', encoding="utf-8")
    (src / "skills" / name / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {desc}\n---\n\n## When to use\n(the kind of goal this is for)\n\n"
        "## Procedure\n1. (the steps)\n", encoding="utf-8")
    (src / "commands" / f"{name}.md").write_text(
        f"---\ndescription: {desc}\nargument-hint: <what>\n---\n(the request this command makes, with $ARGUMENTS)\n",
        encoding="utf-8")
    try:
        entry = add(root, src)
    except PluginError:
        shutil.rmtree(src, ignore_errors=True)
        raise
    return {**entry, "source": str(src)}


def shipped(root: Path) -> list[dict]:
    """The plugins in the repo's plugins/defaults: name, version, description, installed."""
    lock, out = read_lock(root), []
    for folder in sorted(DEFAULTS.iterdir()) if DEFAULTS.is_dir() else ():
        if (folder / "plugin.toml").is_file():
            m = manifest(folder)
            out.append({"name": m["name"], "version": m.get("version", ""),
                        "description": m.get("description", ""), "installed": m["name"] in lock})
    return out


def install_defaults(root: Path, names=None) -> list[str]:
    """Install each plugin shipped in the repo's plugins/defaults that is not installed yet;
    with names, only those."""
    done, lock = [], read_lock(root)
    for folder in sorted(DEFAULTS.iterdir()) if DEFAULTS.is_dir() else ():
        if (folder / "plugin.toml").is_file():
            name = manifest(folder)["name"]
            if name not in lock and (names is None or name in names):
                done.append(add(root, folder)["name"])
    return done
