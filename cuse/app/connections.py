"""Hooks and MCP servers written from the app (docs/designs/profiles-app.md).

Settings › Hooks and MCP edits `[[hooks]]` and `[mcp.<name>]` in the person's cuse.toml. Every
write is checked first, with the same functions a run uses (hooks.load, mcp.check): nothing is
written when an entry is wrong. The rewritten entries lose comments inside them; the rest of the
file is kept as it was. A renamed hook or server is renamed in the person's profiles too.
"""
from __future__ import annotations

import re
from cuse.compat import tomllib
from pathlib import Path

from . import store

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,40}")      # used with fullmatch
HOOK_KEYS = ("name", "on", "kind", "match", "run", "path", "match_path", "timeout")


class ConnectionError_(ValueError):
    """The entry cannot be saved. The message says why, in plain words."""


def _path(root) -> Path:
    return Path(root) / "cuse.toml"


def _plain(name: str) -> str:
    """A table name without its quotes: [["hooks"]] is [[hooks]], [mcp."fs"] is [mcp.fs]."""
    return re.sub(r'\s*\.\s*', ".", name.replace('"', "").replace("'", ""))


def _strip(text: str, drop) -> str:
    """`text` without every table (or array-of-tables entry) whose name `drop(name)` says yes to.
    Comments and blank lines just above the next table stay: they are that table's."""
    lines = text.splitlines()
    keep = [True] * len(lines)
    for name, lo, hi in store._sections(lines):
        if name and drop(_plain(name)):
            end = hi
            while end > lo and hi < len(lines) and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
                end -= 1
            for i in range(max(lo - 1, 0), end):         # the header line, then its body
                keep[i] = False
    out = [line for line, k in zip(lines, keep) if k]
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out) + ("\n" if out else "")


def _table(header: str, entry: dict) -> str:
    """One TOML table: plain keys first, then each dict value as a sub-table."""
    plain = [f"{store._key(k)} = {store._value(v)}" for k, v in entry.items() if not isinstance(v, dict)]
    out = [header, *plain]
    base = header.strip("[]")
    for k, v in entry.items():
        if isinstance(v, dict):
            out += ["", f"[{base}.{store._key(k)}]", *(f"{store._key(a)} = {store._value(b)}" for a, b in v.items())]
    return "\n".join(out)


def _append(text: str, block: str) -> str:
    return (text.rstrip("\n") + "\n\n" if text.strip() else "") + block.rstrip("\n") + "\n"


def _read(root) -> str:
    try:
        text = _path(root).read_text(encoding="utf-8") if _path(root).exists() else ""
        tomllib.loads(text)
    except (OSError, ValueError) as e:
        raise ConnectionError_(f"cuse.toml cannot be read, so nothing was changed: {e}") from None
    return text


def own_hooks(root) -> list[dict]:
    """The [[hooks]] of <home>/cuse.toml itself, as written (no plugin's, no override's)."""
    try:
        found = tomllib.loads(_read(root)).get("hooks") or []
    except ConnectionError_:
        return []
    return [h for h in (found if isinstance(found, list) else [found]) if isinstance(h, dict)]


def _write(root, text: str) -> None:
    store._save_toml(_path(root), text)       # never writes a file that does not parse


def _rename_in_profiles(root, table: str, field: str, old: str, new: str) -> None:
    folder = Path(root) / "profiles"
    for f in sorted(folder.glob("*.toml")) if folder.is_dir() else ():
        try:
            text = f.read_text(encoding="utf-8")
            names = (tomllib.loads(text).get(table) or {}).get(field)
        except (OSError, ValueError):
            continue
        if isinstance(names, list) and old in names:
            store._save_toml(f, store.set_value(text, table, field, [new if n == old else n for n in names]))


# ---------------------------------------------------------------- hooks

def _hook(row, n: int) -> dict:
    if not isinstance(row, dict):
        raise ConnectionError_(f"hook {n} is not an object")
    unknown = set(row) - set(HOOK_KEYS)
    if unknown:
        raise ConnectionError_(f"hook {n}: unknown field {sorted(unknown)[0]!r}")
    out = {}
    for k in HOOK_KEYS:
        v = row.get(k)
        if v is None or v == "" or (k == "kind" and v == "command"):
            continue
        out[k] = v.strip() if isinstance(v, str) else v
    out.setdefault("name", f"hook-{n}")
    if not NAME.fullmatch(str(out["name"])):
        raise ConnectionError_(f"hook {n}: the name {out['name']!r} may use letters, digits, - and _ only")
    return out


def save_hooks(root, rows, renamed: dict | None = None) -> list[dict]:
    """Replace every `[[hooks]]` entry of cuse.toml with `rows`, in order. `renamed` {old: new}
    renames them in the profiles too."""
    from .. import hooks
    if not isinstance(rows, list):
        raise ConnectionError_("hooks is a list")
    entries = [_hook(r, n) for n, r in enumerate(rows, 1)]
    names = [e["name"] for e in entries]
    if len(set(names)) != len(names):
        dup = next(x for x in names if names.count(x) > 1)
        raise ConnectionError_(f"two hooks are named {dup!r}; each needs its own name")

    class _Cfg:                                 # hooks.load reads only these two
        hooks, project_hooks = entries, []
    try:
        hooks.load(_Cfg)
    except hooks.HookError as e:
        raise ConnectionError_(str(e).replace("cuse.toml [[hooks]] entry", "hook")) from None
    with store._lock:
        text = _read(root)
        lines = text.splitlines()
        top = next((lines[lo:hi] for name, lo, hi in store._sections(lines) if name == ""), [])
        if any(re.match(r"\s*hooks\s*=", line) for line in top):
            raise ConnectionError_("cuse.toml writes its hooks as hooks = [...]; edit them there by hand once")
        text = _strip(text, lambda name: name == "[[hooks")
        for e in entries:
            text = _append(text, _table("[[hooks]]", e))
        _write(root, text)
        for old, new in (renamed or {}).items():
            if isinstance(old, str) and isinstance(new, str) and old != new and new in names:
                _rename_in_profiles(root, "hooks", "enabled", old, new)
    return entries


# ---------------------------------------------------------------- MCP servers

def _mcp_table(name: str) -> str:
    return f"mcp.{store._key(name)}"


def _in_mcp(name: str):
    quoted = store._key(name)
    heads = {f"mcp.{name}", _plain(f"mcp.{quoted}")}
    return lambda section: section in heads or any(section.startswith(h + ".") for h in heads)


def save_mcp(root, name: str, entry, rename: str | None = None, new_one: bool = False) -> dict:
    """Write `[mcp.<name>]` (a new one, or in place of the old), checked by mcp.check first.
    `rename` gives it a new name, in the profiles too; `new_one` refuses a name already used."""
    from .. import mcp
    new = str(rename or name)
    for n in (name, new):
        if not NAME.fullmatch(str(n or "")):
            raise ConnectionError_(f"the name {n!r} may use letters, digits, - and _ only")
    if not isinstance(entry, dict):
        raise ConnectionError_("a server is an object")
    entry = {str(k): v for k, v in entry.items() if v not in (None, "", [], {})}
    try:
        _table("[x]", entry)                    # only values TOML can hold
    except ValueError as e:
        raise ConnectionError_(str(e)) from None
    problem = mcp.check(new, entry)
    if problem:
        raise ConnectionError_(problem)
    with store._lock:
        text = _read(root)
        have = tomllib.loads(text).get("mcp") or {}
        if new_one and name in have:
            raise ConnectionError_(f"a server named {name!r} exists already: edit that one, or pick another name")
        if new != name and new in have:
            raise ConnectionError_(f"a server named {new!r} exists already")
        text = _strip(text, _in_mcp(name))
        if name in (tomllib.loads(text).get("mcp") or {}):
            raise ConnectionError_(f"cuse.toml writes {name!r} inline under [mcp]; edit it there by hand once")
        text = _append(text, _table(f"[{_mcp_table(new)}]", entry))
        _write(root, text)
        if new != name:
            _rename_in_profiles(root, "mcp", "servers", name, new)
    return {"name": new, **entry}


def delete_mcp(root, name: str) -> bool:
    with store._lock:
        text = _read(root)
        if name not in (tomllib.loads(text).get("mcp") or {}):
            return False
        text = _strip(text, _in_mcp(name))
        if name in (tomllib.loads(text).get("mcp") or {}):
            raise ConnectionError_(f"cuse.toml writes {name!r} inline under [mcp]; remove it there by hand")
        _write(root, text)
    return True


def read_mcp(root, name: str) -> dict:
    """The entry as cuse.toml has it, for the editor."""
    data = tomllib.loads(_read(root))
    entry = (data.get("mcp") or {}).get(name)
    if not isinstance(entry, dict):
        raise ConnectionError_(f"no server {name!r} in cuse.toml")
    return entry
