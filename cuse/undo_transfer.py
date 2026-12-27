"""Preflight and recover a multi-file undo or redo under the session history lock."""
from __future__ import annotations

import os
import shutil
import time
from contextlib import ExitStack
from pathlib import Path

from . import replacing


def _translate(records, path, value, source="version", dest="physical"):
    """A previous restore may have given this exact saved version a new file ID."""
    most_recent = max((r for r in records if path in r.get("restored_state", {})),
                      key=lambda r: r["revision"], default=None)
    if most_recent:
        state = most_recent["restored_state"][path]
        if state[source] == value:
            return state[dest]
    return value


def _copy(source, dest, version):
    shutil.copy2(source, dest)
    observed = replacing.fingerprint(dest)
    if version and version.get("sha256") != observed.get("sha256"):
        raise ValueError(f"Saved copy of {source.name} changed")
    return observed


def _start(folder, record, records, direction, biggest):
    """Validate all paths, then save the rollback images before touching any of them."""
    redo = folder / "redo"
    originals = record["kept"]
    if record.get("tool") == "move_file" and record.get("not_kept"):
        raise ValueError("Cannot restore a move with an incomplete backup")
    undoing = direction == "undo"
    if undoing:
        copies = dict(originals)
        deleted = record.get("created", [])
        expected = record.get("after", {})
        desired = record.setdefault("before", {})
    else:
        copies = {**record.get("redo", {}), **record.get("redo_created", {})}
        deleted = record.get("redo_deleted", [])
        expected = record.setdefault("before", {})
        desired = record.setdefault("after", {})
    left, start = [], {}
    for name in [*copies, *deleted]:
        path = Path(name)
        if undoing and name in deleted:
            # A legacy record has no proof that a creation actually happened.
            if not expected.get(name) or not path.is_file() or (biggest is not None and path.stat().st_size > biggest):
                if not expected.get(name) and not os.path.lexists(path):
                    continue
                if name in expected and expected[name] != replacing.fingerprint(path):
                    raise ValueError(f"{name} changed since the operation")
                left.append(name)
                continue
        if name in expected:
            seen = _translate(records, name, expected[name])
        elif undoing:
            # Historical records have only a before image. Preserve today's state for redo.
            seen = replacing.fingerprint(path)
        elif name in originals:
            seen = replacing.fingerprint(path)
            if not seen or seen["sha256"] != replacing.fingerprint(folder / originals[name])["sha256"]:
                raise ValueError(f"{name} changed since undo")
        else:
            seen = None
        try:
            replacing.check(path, seen)
        except FileExistsError as error:
            raise ValueError(f"{name} changed since the operation") from error
        start[name] = seen
    if undoing:
        record["redo"], record["redo_created"], record["redo_deleted"] = {}, {}, []
        record["undo_order"] = 1 + max((r.get("undo_order", 0) for r in records), default=0)
        record["undo_head"] = records[-1]["n"]
        for i, (name, state) in enumerate(start.items()):
            if state is None:
                record["redo_deleted"].append(name)
            else:
                redo.mkdir(exist_ok=True)
                copy = f"{i}_{Path(name).name}"
                _copy(Path(name), redo / copy, state)
                record["redo" if name in originals else "redo_created"][name] = copy
            record.setdefault("after", {}).setdefault(name, _translate(records, name, state, "physical", "version"))
    # Old records do not contain fingerprints. Bind their before image now.
    for name in start:
        if name not in desired:
            desired[name] = replacing.fingerprint((folder if undoing else redo) / copies[name]) if name in copies else None
    return {"direction": direction, "start": start, "target": {}, "copies": copies, "left": left}


def transfer(folder, record, records, direction, biggest, save):
    """Persist the exact identities of staged siblings before any publication.

    On retry every member must be in either its original or its intended state.
    A user replacement between attempts therefore stops even a partial restore.
    """
    tx = record.get("transaction") or _start(folder, record, records, direction, biggest)
    undoing = direction == "undo"
    source = folder if undoing else folder / "redo"
    versions = record["before" if undoing else "after"]
    target, start, copies = tx["target"], tx["start"], tx["copies"]
    todo = []
    for name in start:
        now = replacing.fingerprint(Path(name))
        if name in target and now == target[name]:
            continue
        if now != start[name]:
            raise ValueError(f"{name} changed during {direction}")
        todo.append(name)
    with ExitStack() as stack:
        staged = {}
        for name in todo:
            path = Path(name)
            if name in copies:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = staged[name] = stack.enter_context(replacing.temporary(path))
                target[name] = _copy(source / copies[name], tmp, versions[name])
                with tmp.open("r+b") as f:
                    os.fsync(f.fileno())
            else:
                target[name] = None
        record["transaction"] = tx
        save(folder, record)
        # Restore destinations first. A failed move cannot lose its last copy.
        for name, tmp in staged.items():
            path = Path(name)
            with replacing.guarding(path, start[name]):
                replacing.replace(tmp, path)
        for name in todo:
            if name not in staged and start[name] is not None:
                path = Path(name)
                replacing.check(path, start[name])
                path.unlink()
    for name, expected in target.items():
        if replacing.fingerprint(Path(name)) != expected:
            raise ValueError(f"{name} changed during {direction}")
    record["revision"] = 1 + max((r.get("revision", 0) for r in records), default=0)
    record["restored_state"] = {name: {"version": versions[name], "physical": actual}
                                for name, actual in target.items()}
    record["undone" if undoing else "redone"] = time.strftime("%Y-%m-%d %H:%M:%S")
    record.pop("redone" if undoing else "undone", None)
    record["left"] = tx["left"]
    del record["transaction"]
    save(folder, record)
    return {"restored": list(copies), "removed": [name for name in start if name not in copies],
            "left": tx["left"]}
