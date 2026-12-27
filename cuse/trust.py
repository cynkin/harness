"""The trust store (docs/designs/platform.md, section 0).

A project folder, a plugin or an MCP entry may carry something that runs a command. It stays
off until the person has looked at that exact content and said yes. The yes is kept here as a
hash; one changed character makes it stale and the thing is off again.

What is hashed is the parsed value in a canonical form, so spacing and comments do not matter
and nothing that changes what runs can hide. The folder is compared after realpath, so a
junction cannot borrow another folder's trust.

Only `grant` writes the file, and only the app's and the terminal's own prompts call it: never
a tool, a hook, a scheduled run or `--yes`. The gate lists trust.toml among the files no run
may change.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from cuse.compat import tomllib
from pathlib import Path

from .replacing import replace

FILE = "trust.toml"
KINDS = ("project-hooks", "project-mcp")            # and "plugin:<name>@<version>:<capability>"
CAPABILITIES = ("hooks", "mcp", "tools", "folder")  # folder: a plugin dropped into <home>/plugins, whole
REMOTE = "mcp-remote:"                              # "mcp-remote:<server>": an MCP server reached by URL
SKILL = "skill:"                                    # "skill:<name>": a skill from outside the guard held (skills.py)
_SERVER = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
TEXT_CHARS = 20000                                  # the content kept so a change can be shown
_lock = threading.Lock()


def valid_kind(kind: str) -> bool:
    if kind in KINDS:
        return True
    if str(kind).startswith(REMOTE):
        return bool(_SERVER.match(str(kind)[len(REMOTE):]))
    if str(kind).startswith(SKILL):
        return bool(_SERVER.match(str(kind)[len(SKILL):]))
    head, _, cap = str(kind).rpartition(":")
    return head.startswith("plugin:") and "@" in head and cap in CAPABILITIES


def canonical(value) -> str:
    """One text for one meaning: keys sorted, no spare spaces. Only TOML's own types pass."""
    def check(v):
        if isinstance(v, dict):
            if not all(isinstance(k, str) for k in v):
                raise ValueError("a table's keys must be text")
            for x in v.values():
                check(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                check(x)
        elif not isinstance(v, (str, int, float, bool)):
            raise ValueError(f"{type(v).__name__} cannot be trusted content")
    check(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(kind: str, value) -> str:
    return hashlib.sha256((kind + "\0" + canonical(value)).encode("utf-8")).hexdigest()


def place(folder) -> str:
    """The folder as one comparable text: links and junctions followed, case folded on Windows."""
    return os.path.normcase(os.path.realpath(str(folder)))


def _path(root) -> Path:
    return Path(root) / FILE


def entries(root) -> list[dict]:
    """Every entry as stored. A file that cannot be read gives none: nothing is trusted."""
    try:
        data = tomllib.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for e in data.get("trusted") or []:
        if isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("path", "kind", "sha256")):
            out.append(e)
    return out


def _find(root, folder, kind: str) -> dict | None:
    where = place(folder)
    for e in entries(root):
        if e["kind"] == kind and os.path.normcase(e["path"]) == where:
            return e
    return None


def status(root, folder, kind: str, value, locks: dict | None = None) -> str:
    """"trusted" | "new" | "changed" | "locked". Anything but "trusted" means: off.

    "locked": the organization does not let project content be trusted at all."""
    if (locks or {}).get("project_trust") is False and kind in KINDS:
        return "locked"
    if kind.startswith("plugin:") and (locks or {}).get("plugins_allowed") is not None:
        name = kind.split(":", 2)[1].split("@", 1)[0]
        if name not in locks["plugins_allowed"]:
            return "locked"
    e = _find(root, folder, kind)
    if e is None:
        return "new"
    try:
        return "trusted" if e["sha256"] == digest(kind, value) else "changed"
    except ValueError:
        return "changed"


def trusted(root, folder, kind: str, value, locks: dict | None = None) -> bool:
    return status(root, folder, kind, value, locks) == "trusted"


def before(root, folder, kind: str) -> str:
    """The content that was trusted last time (canonical text), to show beside the new one."""
    e = _find(root, folder, kind)
    return str(e.get("text") or "") if e else ""


def _write(root, items: list[dict]) -> None:
    lines = ["# What the person has trusted to run. Written by cuse; edit only to remove an entry.\n"]
    for e in items:
        lines.append("\n[[trusted]]\n")
        for k in ("path", "kind", "sha256", "date", "text"):
            if e.get(k):
                lines.append(f"{k} = {json.dumps(str(e[k]), ensure_ascii=False)}\n")
    text = "".join(lines)
    tomllib.loads(text)                             # never leave a file that cannot be read
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    replace(tmp, path)


def grant(root, folder, kind: str, value, locks: dict | None = None) -> dict:
    """Record the person's yes to exactly `value`. Call only from a prompt the person answered
    themself. Raises ValueError when the kind is unknown, the content is not plain data, or the
    organization does not allow it."""
    if not valid_kind(kind):
        raise ValueError(f"unknown kind of trust: {kind!r}")
    if status(root, folder, kind, value, locks) == "locked":
        raise ValueError("your organization does not allow this to be trusted")
    text = canonical(value)
    entry = {"path": place(folder), "kind": kind, "sha256": digest(kind, value),
             "date": time.strftime("%Y-%m-%d %H:%M"), "text": text if len(text) <= TEXT_CHARS else ""}
    with _lock:
        items = [e for e in entries(root)
                 if not (e["kind"] == kind and os.path.normcase(e["path"]) == entry["path"])]
        _write(root, items + [entry])
    return entry


def revoke(root, folder, kind: str | None = None) -> int:
    """Forget the trust in `folder` (one kind, or all). How many entries went."""
    where = place(folder)
    with _lock:
        items = entries(root)
        kept = [e for e in items
                if not (os.path.normcase(e["path"]) == where and (kind is None or e["kind"] == kind))]
        if len(kept) != len(items):
            _write(root, kept)
    return len(items) - len(kept)


def commands(kind: str, value) -> list[str]:
    """Every command line the content would run, in full, for the prompt the person reads."""
    out = []
    if kind.startswith(REMOTE) and isinstance(value, dict):
        how = value.get("transport") or "http, then sse"
        return [f"{kind[len(REMOTE):]}: connects to {value.get('url', '?')} ({how})"
                + (" and signs in with OAuth" if value.get("auth") == "oauth" else "")]
    if kind.endswith(":folder") and isinstance(value, dict):
        return [f"every file of the plugin, as it is now ({len(value.get('files') or {})} files)"]
    if kind.endswith("hooks") and isinstance(value, list):
        for h in value:
            if isinstance(h, dict) and h.get("run"):
                out.append(f"on {h.get('on', '?')}"
                           + (f" ({h['match']})" if h.get("match") else "") + f": {h['run']}")
    elif kind.endswith("mcp") and isinstance(value, dict):
        for name, s in value.items():
            if isinstance(s, dict):
                line = " ".join([str(s.get("command", ""))] + [str(a) for a in s.get("args") or []]).strip()
                env = ", ".join(f"{k}={v}" for k, v in (s.get("env") or {}).items())
                out.append(f"{name}: {line or s.get('url', '?')}" + (f"  [{env}]" if env else ""))
    return out
