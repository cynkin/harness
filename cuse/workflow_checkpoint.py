"""Resume a named file graph without recording data or replaying writes.

Only the coordinator owns this file. A started mutation stays blocked across
a crash even when the outer workflow has no final tool event.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

from . import replacing
from .locking import file_lock
from .types import ToolResult


def _digest(value) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


class CheckpointError(ValueError):
    pass


@contextmanager
def checkpoint(ctx, args, stages):
    name = args.get("checkpoint")
    if not name:
        if args.get("resume"):
            raise CheckpointError("Resume needs the original checkpoint name.")
        yield None
        return
    if not hasattr(ctx, "session") or not getattr(ctx.session, "dir", None):
        raise CheckpointError("A checkpoint needs a session.")
    path = Path(ctx.session.dir) / f"workflow-{_digest(name)}.json"
    with file_lock(path.with_suffix(".lock"), timeout=0):
        yield Checkpoint(path, ctx, args, stages)


class Checkpoint:
    def __init__(self, path, ctx, args, stages):
        self.path = path
        graph = [{"name": s.name, "depends_on": sorted(s.deps), "tasks": len(s.tasks)} for s in stages]
        scope = _digest([ctx.session.id, str(Path(ctx.workdir).resolve()), ctx.config.mode,
                         ctx.config.remote, args["stages"]])
        self.rows = {}
        self.doc = {"version": 1, "scope": scope, "graph": graph, "nodes": self.rows}
        if args.get("resume"):
            try:
                saved = json.loads(path.read_bytes())
            except (ValueError, FileNotFoundError):
                raise CheckpointError("Missing or unreadable workflow checkpoint.") from None
            if (not isinstance(saved, dict) or not isinstance(saved.get("nodes"), dict)
                    or saved.get("checksum") != _digest(saved.get("nodes"))
                    or any(saved.get(k) != self.doc[k] for k in ("version", "scope", "graph"))):
                raise CheckpointError("Checkpoint changed or belongs to another graph, device or folder.")
            self.rows.update(saved["nodes"])
        elif path.exists():
            raise CheckpointError("Checkpoint already exists. Use resume with the original graph.")
        else:
            self._save()

    def _save(self):
        self.doc["checksum"] = _digest(self.rows)
        replacing.write_bytes(self.path, json.dumps(self.doc).encode())

    def begin(self, key, task):
        if task["tool"] != "read_file":
            self.rows[key] = "started"
            self._save()

    def end(self, key, task, result, version):
        mutation = task["tool"] != "read_file"
        if result.uncertain or (mutation and result.data.get("partial")):
            self.rows[key] = "uncertain"
        elif result.ok and version and version.get("sha256"):
            self.rows[key] = _digest(version)
        elif mutation and result.dispatched and (result.ok or result.changed is not False):
            self.rows[key] = "uncertain"
        else:
            self.rows.pop(key, None)
        self._save()

    def restore(self, key, task, call):
        """A fresh, gated read must give the original identity and bytes."""
        expected = self.rows[key]
        if not isinstance(expected, str) or len(expected) != 64:
            raise CheckpointError("A prior action has no confirmed receipt. Reconcile it before continuing.")
        args = task["args"]
        read = task["tool"] == "read_file"
        check = args if read else {"path": args.get("local_path", args.get("path")), "offset": 0,
                                   "limit": 1, "question": ""}
        result, version = call("read_file", check)
        if not result.ok or result.uncertain or not version or _digest(version) != expected:
            raise CheckpointError("A completed file could not be verified. No write was repeated.")
        return ToolResult(result.text if read else "Output already verified and unchanged.",
                          confidence="verified", evidence="File identity and digest match checkpoint.",
                          data={"restored": True})
