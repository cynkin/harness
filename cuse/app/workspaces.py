"""Workspaces: a named working folder (internal notes, "Workspaces"). Every task starts
in one; the task list groups by them. Kept in <home>/workspaces.json as [{name, folder}].

Adding a folder that is already a workspace returns that one (the name is not changed), so the
same folder never shows twice under two names."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from ..replacing import replace

FILE = "workspaces.json"
_lock = threading.Lock()


def key(folder) -> str:
    """The folder as one comparable text: links followed, case folded on Windows."""
    return os.path.normcase(os.path.realpath(str(folder)))


def _path(root) -> Path:
    return Path(root) / FILE


def listing(root) -> list[dict]:
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [{"name": str(w["name"]), "folder": str(w["folder"])} for w in data
            if isinstance(w, dict) and w.get("name") and w.get("folder")]


def _write(root, items: list[dict]) -> None:
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    replace(tmp, path)


def add(root, name: str, folder: str, create: bool = False) -> tuple[dict, bool]:
    """(the workspace, True when it was new). ValueError for a missing name or folder."""
    name, folder = " ".join(str(name or "").split())[:80], str(folder or "").strip()
    if not folder:
        raise ValueError("A workspace needs a folder.")
    p = Path(folder).expanduser()
    if not p.is_dir():
        if not create:
            raise ValueError(f"There is no folder {folder}.")
        p.mkdir(parents=True, exist_ok=True)
    with _lock:
        items = listing(root)
        for w in items:
            if key(w["folder"]) == key(p):
                return w, False
        w = {"name": name or p.name or str(p), "folder": str(p.resolve())}
        _write(root, items + [w])
    return w, True


def remove(root, folder: str) -> bool:
    """Forget a workspace (its folder and tasks stay)."""
    with _lock:
        items = listing(root)
        kept = [w for w in items if key(w["folder"]) != key(folder)]
        if len(kept) != len(items):
            _write(root, kept)
    return len(kept) != len(items)
