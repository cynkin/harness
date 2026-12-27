"""Stage one incoming file without exposing a partial result or adopting another writer's file."""
import os
import tempfile
from pathlib import Path

from .. import replacing, undo
from ..types import ToolResult


def receive(path, ctx, transfer):
    """transfer(stage) returns a ToolResult. Only the final guarded rename affects path."""
    previous = replacing.stamp(path)
    undo.check_target(ctx, path, previous)
    replacing.check(path, previous)
    if ctx.cancel.is_set():
        return ToolResult("Stopped before transfer.", cancelled=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".cuse-") as stage:
        into = Path(stage) / path.name
        result = transfer(into)
        if not result.ok:
            return result
        if ctx.cancel.is_set():
            return ToolResult("Stopped before publishing download.", cancelled=True)
        version = replacing.fingerprint(into)
        if not version or "sha256" not in version or version["links"] != 1:
            return ToolResult("The transfer produced no regular file.", ok=False)
        replacing.check(path, previous)
        with into.open("r+b") as stream:
            os.fsync(stream.fileno())
        try:
            with replacing.guarding(path, previous):
                replacing.replace(into, path)
            if replacing.stamp(path) != undo._metadata(version):
                return ToolResult("Downloaded file changed during publication.", uncertain=True)
        except (OSError, ValueError):
            return ToolResult("Could not establish whether the download was published.", uncertain=True)
    result.changed = True
    result.data.update(path=str(path), bytes=version["size"], replaced=bool(previous),
                       file_evidence={str(path): version})
    result.evidence = "published file identity and byte count"
    result.confidence = "verified"
    return result
