"""Copies of the files a call is about to change, and putting them back.

Before an allowed call overwrites or deletes existing files, each one (up to 50 MB, as
agent/hands/hook.py does) is copied into <session dir>/backup/<n>/ with a change.json saying
what ran and what was kept. undo() puts the latest change back, or a given one.

    python -m cuse.undo <session dir or id>        # the changes
    python -m cuse.undo <session dir or id> 3      # put change 3 back
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

BIGGEST = 50 * 1024 * 1024          # the default of files.undo_bytes; set another value here to override it


def _biggest():
    """Bytes of the biggest file copied before a change (files.undo_bytes; None: any size)."""
    from . import limits
    return BIGGEST if BIGGEST != limits.get_default("files.undo_bytes") else limits.get(None, "files.undo_bytes")


def _folder(session_dir) -> Path:
    return Path(session_dir) / "backup"


def back_up(session_dir, paths: list[str], *, tool: str, args: dict, kind: str = "",
            reason: str = "", answer: str = "") -> int | None:
    """Copy the existing files in `paths` and write the change's record. Returns its number,
    or None when there was nothing to copy."""
    paths = [Path(p) for p in paths if Path(p).exists()]
    if not paths:
        return None
    root = _folder(session_dir)
    root.mkdir(parents=True, exist_ok=True)
    n = max((int(d.name) for d in root.iterdir() if d.name.isdigit()), default=0) + 1
    folder = root / str(n)
    folder.mkdir()
    kept, skipped = {}, []
    biggest = _biggest()
    for i, p in enumerate(paths):
        p = p.resolve()
        if p.is_file() and (biggest is None or p.stat().st_size <= biggest):
            copy = folder / f"{i}_{p.name}"
            shutil.copy2(p, copy)
            kept[str(p)] = copy.name
        else:
            skipped.append(str(p))                  # a folder, or too big
    record = {"n": n, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool, "args": args,
              "kind": kind, "reason": reason, "answer": answer, "kept": kept, "not_kept": skipped}
    (folder / "change.json").write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str),
                                        encoding="utf-8")
    return n


def changes(session_dir) -> list[dict]:
    """The session's change records, oldest first."""
    root = _folder(session_dir)
    if not root.is_dir():
        return []
    found = []
    for d in sorted((d for d in root.iterdir() if d.name.isdigit()), key=lambda d: int(d.name)):
        try:
            found.append(json.loads((d / "change.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return found


def undo(session_dir, n: int | None = None) -> list[str]:
    """Put back the files change `n` copied (the latest not yet undone, when None).
    Returns the paths put back."""
    records = changes(session_dir)
    if n is None:
        records = [r for r in records if not r.get("undone")]
        if not records:
            return []
        record = records[-1]
    else:
        record = next((r for r in records if r.get("n") == n), None)
        if record is None:
            raise ValueError(f"no change {n} in {session_dir}")
    folder = _folder(session_dir) / str(record["n"])
    restored = []
    for original, copy in record["kept"].items():
        Path(original).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(folder / copy, original)
        restored.append(original)
    record["undone"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (folder / "change.json").write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str),
                                        encoding="utf-8")
    return restored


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
        sys.exit("usage: python -m cuse.undo <session dir or id> [n]")
    where = _session_dir(argv[0])
    if len(argv) < 2:
        for r in reversed(changes(where)):
            what = r["args"].get("command") or r["args"].get("path") or ""
            print(f"{r['n']:>3}  {r['kind'] or '-':10} {r['tool']}: {str(what)[:70]}  "
                  f"({len(r['kept'])} kept){'  undone' if r.get('undone') else ''}")
        return
    for path in undo(where, int(argv[1])):
        print(f"put back {path}")


if __name__ == "__main__":
    main()
