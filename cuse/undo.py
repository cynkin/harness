"""File history for a session.

An approval saves pending.json. A successful tool call publishes change.json with
the observations undo must match. Historical snapshots taken explicitly with
back_up still work, but an unverified creation is never removed.

    python -m cuse.undo <session dir or id> [n | --redo [n] | --restore-version n]
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .locking import file_lock
from .replacing import check, fingerprint, restore, stamp, write_bytes

from . import platform_paths

BIGGEST = 50 * 1024 * 1024          # the default of files.undo_bytes; set another value here to override it


def _biggest():
    """Bytes of the biggest file copied before a change (files.undo_bytes; None: any size)."""
    from . import limits
    return BIGGEST if BIGGEST != limits.get_default("files.undo_bytes") else limits.get(None, "files.undo_bytes")


def _folder(session_dir) -> Path:
    return Path(session_dir) / "backup"


_preparing = ContextVar("preparing_backup", default=None)
_direct = ContextVar("direct_backup", default=None)


@contextmanager
def preparing(ctx, call_id):
    """Bind the approval's backup to the call, including calls run on another worker."""
    token = _preparing.set((ctx, call_id))
    try:
        yield
    finally:
        _preparing.reset(token)


def _bind(ctx, call_id, record):
    ctx.state.setdefault("_undo_pending", {})[call_id] = record


def discard(ctx, call_id):
    """Release the call. Its pending copies cannot be selected for undo."""
    return ctx.state.get("_undo_pending", {}).pop(call_id, None)


def direct(ctx, name, args):
    """approve.decide can also be followed directly by a file tool, without Run."""
    backup = _direct.get()
    if backup and getattr(ctx.session, "dir", None) == backup[0]:
        record = backup[1]
        if record["tool"] == name and record["args"] == args:
            _direct.set(None)
            call_id = object()
            _bind(ctx, call_id, record)
            validate(ctx, call_id)
            return call_id


def _paths(ctx, name, args):
    from .tools.files import move_facts, resolve
    if name == "move_file" and args.get("source") and args.get("destination"):
        return [parts["path"] for _, parts in move_facts(args, ctx)["parts"]]
    if name in ("write_file", "edit_file") and args.get("path"):
        return [str(resolve(args["path"], ctx))]
    return []


def validate(ctx, call_id, tool=None, args=None):
    """Check every prepared input again inside the execution resource lock."""
    pending = ctx.state.get("_undo_pending", {})
    if tool and tool.name in ("write_file", "edit_file", "move_file") and args:
        if hasattr(ctx.gate, "backup_paths") and getattr(ctx.session, "dir", None):
            # The gate excludes files this run created from later approval questions.
            # They still need a revision of their own when edited again.
            paths = _paths(ctx, tool.name, args)
            if paths and call_id not in pending:
                with preparing(ctx, call_id):
                    back_up(ctx.session.dir, paths, tool=tool.name, args=args)
                pending = ctx.state.get("_undo_pending", {})
            if call_id in pending and not set(paths) <= set(pending[call_id]["before"]):
                raise ValueError("File targets changed since approval")
    record = pending.get(call_id)
    if record:
        for name, before in record["before"].items():
            path = Path(name)
            observed = fingerprint(path) if before and "sha256" in before else stamp(path)
            if observed != before or path.resolve() != path:
                raise ValueError(f"{path} changed since approval")


def check_target(ctx, path, actual):
    """Bind file-tool observations to the approved state, even after waiting for a worker."""
    for record in list(ctx.state.get("_undo_pending", {}).values()):
        if str(path) in record["before"]:
            expected = record["before"][str(path)]
            if _metadata(expected) != _metadata(actual):
                raise ValueError(f"{path} changed since approval")


def settle(ctx, call_id, result):
    """Commit only successful effects. Partial/unknown calls retain recovery copies."""
    finish_backup(ctx, discard(ctx, call_id), result)


def finish_backup(ctx, record, result):
    if not record or not result.ok:
        return
    try:
        commit(ctx.session.dir, record["n"], evidence=result.data.get("file_evidence"))
    except (OSError, ValueError, KeyError) as error:
        result.mark_uncertain(f"Could not confirm the change for undo: {error}.")


def back_up(session_dir, paths: list[str], *, tool: str, args: dict, kind: str = "",
            reason: str = "", answer: str = "", pending: bool = False) -> int | None:
    """Take a historical snapshot, or prepare one for a specific approved call."""
    call = _preparing.get()
    if call:
        paths = [*paths, *_paths(call[0], tool, args)]
    if not paths:
        return None
    root = _folder(session_dir)
    with file_lock(root / "history.lock"):
        n = max((int(d.name) for d in root.iterdir() if d.name.isdigit()), default=0) + 1
        folder = root / str(n)
        folder.mkdir()
    kept, skipped, created, before = {}, [], [], {}
    biggest = _biggest()
    for i, path in enumerate(dict.fromkeys(Path(p).resolve() for p in paths)):
        name = str(path)
        seen = before[name] = stamp(path)
        if seen is None:
            created.append(name)
        elif path.is_file() and (biggest is None or seen["size"] <= biggest):
            copy = folder / f"{i}_{path.name}"
            shutil.copy2(path, copy)
            if stamp(path) != seen:
                raise ValueError(f"{path} changed during backup")
            before[name] = dict(seen, sha256=fingerprint(copy)["sha256"])
            kept[name] = copy.name
        else:
            skipped.append(name)
    record = {"n": n, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool, "args": args,
              "kind": kind, "reason": reason, "answer": answer, "kept": kept, "not_kept": skipped,
              "created": created, "before": before}
    if call or answer or pending:
        _save(folder, record, "pending.json")
        if call:
            _bind(*call, record)
        elif answer:
            _direct.set((session_dir, record))
    else:
        _save(folder, record)
    return n


def commit(session_dir, n, *, evidence=None):
    """Publish the observed post-state. Explicit callers attest the effect is theirs."""
    root = _folder(session_dir)
    folder = root / str(n)
    with file_lock(root / "history.lock"):
        prepared = folder / "pending.json"
        path = prepared if prepared.exists() else folder / "change.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        if "after" in record:
            raise ValueError(f"change {n} is already committed")
        after = {}
        for name in record["before"]:
            p = Path(name)
            current = stamp(p)
            if p.resolve() != p:
                raise ValueError(f"{p} changed since approval")
            if evidence is not None:
                expected = evidence[name]
                if current != _metadata(expected):
                    raise ValueError(f"{p} changed since verification")
                current = expected
            elif current and name not in record["not_kept"]:
                current = fingerprint(p)
            after[name] = current
        record["after"] = after
        _save(folder, record)
        prepared.unlink(missing_ok=True)


def _metadata(value):
    return {k: v for k, v in value.items() if k != "sha256"} if value else None


def _records(session_dir, filename):
    root = _folder(session_dir)
    if not root.is_dir():
        return []
    found = []
    for d in sorted((d for d in root.iterdir() if d.name.isdigit()), key=lambda d: int(d.name)):
        if filename == "pending.json" and (d / "change.json").exists():
            continue
        try:
            found.append(json.loads((d / filename).read_text(encoding="utf-8")))
        except FileNotFoundError:
            continue
    return found


def pending(session_dir) -> list[dict]:
    """Recovery sources, never selected automatically for undo."""
    return _records(session_dir, "pending.json")


def changes(session_dir) -> list[dict]:
    """Committed changes, oldest first."""
    return _records(session_dir, "change.json")


def _find(session_dir, n):
    """(record, all records); record is None when `n` is None."""
    records = changes(session_dir)
    if n is None:
        return None, records
    record = next((r for r in records if r.get("n") == n), None)
    if record is None:
        raise ValueError(f"no change {n} in {session_dir}")
    return record, records


def _save(folder: Path, record: dict, filename="change.json") -> None:
    data = json.dumps(record, indent=1, ensure_ascii=False, default=str)
    write_bytes(folder / filename, data.encode("utf-8"))


def _transition(session_dir, n, direction):
    from .undo_transfer import transfer
    root = _folder(session_dir)
    with file_lock(root / "history.lock"):
        record, records = _find(session_dir, n)
        in_progress = next((r for r in records if "transaction" in r), None)
        if in_progress:
            if (record and record != in_progress) or in_progress["transaction"]["direction"] != direction:
                raise ValueError(f"Finish interrupted {in_progress['transaction']['direction']} "
                                 f"of change {in_progress['n']} first")
            record = in_progress
        elif direction == "undo":
            if not record:
                record = next((r for r in reversed(records) if not r.get("undone")), None)
            if not record:
                return {"restored": [], "removed": [], "left": []}
            if record.get("undone"):
                raise ValueError(f"change {n} is already undone; use --restore-version for history")
        else:
            head = records[-1]["n"] if records else 0
            if not record:
                candidates = [r for r in records if r.get("undone") and r.get("undo_head", head) == head]
                if not candidates:
                    raise ValueError("nothing to redo")
                record = max(candidates, key=lambda r: (r.get("undo_order", 0), r["n"]))
            if record.get("undo_head", head) != head:
                raise ValueError("A new change superseded this redo")
            if not record.get("undone"):
                raise ValueError(f"change {record['n']} was not undone")
        folder = root / str(record["n"])
        return transfer(folder, record, records, direction, _biggest(), _save)


def undo_detail(session_dir, n: int | None = None) -> dict:
    """Return restored, removed and left paths. Repeat after interruption to resume."""
    return _transition(session_dir, n, "undo")


def undo(session_dir, n: int | None = None) -> list[str]:
    detail = undo_detail(session_dir, n)
    return detail["restored"] + detail["removed"]


def redo(session_dir, n: int | None = None) -> list[str]:
    """Put an undone change forward again, checking every member first."""
    detail = _transition(session_dir, n, "redo")
    return detail["restored"] + detail["removed"]


def restore_version(session_dir, n: int) -> list[str]:
    """Explicit historical restoration is a new change with its own fresh backup."""
    source = next((r for r in changes(session_dir) + pending(session_dir) if r["n"] == n), None)
    if source is None:
        raise ValueError(f"no version {n} in {session_dir}")
    originals = list(source["kept"])
    if not originals:
        raise ValueError("no saved files in this version")
    change = back_up(session_dir, originals, tool="restore_version", args={"version": n}, pending=True)
    snapshot = next(r for r in pending(session_dir) if r["n"] == change)
    if snapshot["not_kept"]:
        raise ValueError("Cannot safely back up the current version")
    for name in originals:
        check(Path(name), snapshot["before"][name])
    for name, copy in source["kept"].items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        restore(_folder(session_dir) / str(n) / copy, path)
    commit(session_dir, change)
    return originals


def mark(session_dir) -> int:
    """The number of the latest change so far (0 when none): what a checkpoint remembers."""
    return max((int(r.get("n", 0)) for r in changes(session_dir)), default=0)


def restore_after(session_dir, n: int) -> list[str]:
    """Put back every change numbered above `n` that is not undone yet, newest first, so each
    file ends as it was at mark `n`. Returns the paths put back."""
    restored = []
    for record in sorted(changes(session_dir), key=lambda r: -int(r.get("n", 0))):
        if int(record.get("n", 0)) > n and not record.get("undone"):
            restored += [p for p in undo(session_dir, record["n"]) if p not in restored]
    return restored


def checkpoint(session, label: str = "") -> dict:
    """A named point in `session`'s log with the file backups made so far. Shared by the app's
    checkpoint button, the automatic checkpoint of a follow-up and the terminal."""
    label = " ".join(str(label or "").split())[:80] or "Checkpoint"
    return session.append("checkpoint", label=label, backup=mark(session.dir))


def checkpoints(session) -> list[dict]:
    """The checkpoint events of `session`, oldest first."""
    return [e for e in session.events() if e.get("type") == "checkpoint"]


def rewind(session, seq: int):
    """Put back every file backup made after checkpoint `seq`, then fork `session` up to it (the
    old one is kept). Returns (fork, restored paths). ValueError when `seq` is no checkpoint.
    The caller makes sure the run is stopped."""
    found = next((e for e in session.events() if e["seq"] == seq and e["type"] == "checkpoint"), None)
    if found is None:
        raise ValueError("No such checkpoint in this run.")
    restored = restore_after(session.dir, int(found.get("backup") or 0))
    return session.fork(seq), restored


def auto_checkpoint(session, config, text: str = "") -> dict | None:
    """The checkpoint at the start of a follow-up turn, unless run.auto_checkpoint is off."""
    from . import limits
    if not limits.get(config, "run.auto_checkpoint"):
        return None
    return checkpoint(session, "Before: " + " ".join(str(text or "").split())[:60])


def _session_dir(name: str) -> Path:
    p = Path(name)
    if p.is_dir():
        return p
    from .config import ROOT
    return ROOT / "runs" / "sessions" / name


def main(argv=None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        sys.exit("usage: python -m cuse.undo <session dir or id> [n | --redo [n]]")
    where = _session_dir(argv[0])
    if len(argv) == 2 and argv[1] == "--redo":
        argv = argv[:1] + ["--redo"]
    if len(argv) < 2:
        for r in reversed(changes(where)):
            what = r["args"].get("command") or r["args"].get("path") or ""
            print(f"{r['n']:>3}  {r['kind'] or '-':10} {r['tool']}: {str(what)[:70]}  "
                  f"({len(r['kept'])} kept){'  undone' if r.get('undone') else ''}")
        return
    if argv[1] == "--restore-version":
        if len(argv) != 3:
            sys.exit("--restore-version needs a change number")
        for path in restore_version(where, int(argv[2])):
            print(f"restored version of {path}")
        return
    if argv[1] == "--redo":
        try:
            done = redo(where, int(argv[2]) if len(argv) > 2 else None)
        except ValueError as e:
            sys.exit(str(e))
        for path in done:
            print(f"redone {path}")
        return
    d = undo_detail(where, int(argv[1]))
    for path in d["restored"]:
        print(f"put back {path}")
    for path in d["removed"]:
        print(f"removed {path}")
    for path in d["left"]:
        print(f"left {path}")


if __name__ == "__main__":
    main()


def diff(session_dir, path: str, *, max_bytes: int = 2_000_000, context: int = 3) -> dict:
    """The file at `path` against its earliest copy in this session's changes: {"path", "from"
    (the change number), "lines" (unified diff, without the two header lines), "binary", "same"}.
    The app's diff view uses it where an edit's own lines were not kept (a command or a whole-file
    write changed it; part-rows.md, the in-app diff). Raises ValueError when no copy is kept."""
    import difflib
    target = str(platform_paths.resolved(path))
    for record in changes(session_dir):
        copy = record.get("kept", {}).get(target)
        if not copy:
            continue
        before_file = _folder(session_dir) / str(record["n"]) / copy
        now = Path(target)
        before = before_file.read_bytes() if before_file.is_file() else b""
        after = now.read_bytes() if now.is_file() else b""
        out = {"path": target, "from": record["n"], "lines": [], "binary": False, "same": before == after,
               "gone": not now.is_file()}
        if len(before) > max_bytes or len(after) > max_bytes or b"\0" in before[:8192] + after[:8192]:
            out["binary"] = True
            return out
        a = before.decode("utf-8", "replace").splitlines()
        b = after.decode("utf-8", "replace").splitlines()
        out["lines"] = list(difflib.unified_diff(a, b, lineterm="", n=context))[2:]
        return out
    raise ValueError("no copy of this file was kept before it changed")
