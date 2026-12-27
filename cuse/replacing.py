"""Put a finished file in the place of another, whole or not at all.

On Windows this is refused while any other program has the old file open, and a virus scanner, a
search index or a backup opens a file for a moment after each write. So it is tried again a few
times. When it stays refused the error is the caller's: the old file is still there, whole.
"""
from __future__ import annotations

import hashlib
import os
import stat
import shutil
import tempfile
import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from pathlib import Path

WAITS = (0.01, 0.03, 0.08, 0.15, 0.25)              # seconds before each new try: half a second in all


def stamp(path: Path) -> dict | None:
    """Cheap observation. Absence is a precondition, not permission to overwrite."""
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(s.st_mode):
        raise ValueError(f"Refusing to replace a link: {path}")
    return {"dev": s.st_dev, "ino": s.st_ino, "size": s.st_size, "mtime": s.st_mtime_ns,
            "mode": s.st_mode, "links": s.st_nlink}


def fingerprint(path: Path, data: bytes | None = None) -> dict | None:
    """Include a streaming content digest for files. Reject changes during observation."""
    seen = stamp(path)
    if not seen or not stat.S_ISREG(seen["mode"]):
        return seen
    digest = hashlib.sha256()
    if data is None:
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(256 * 1024), b""):
                digest.update(chunk)
    else:
        digest.update(data)
    if seen != stamp(path):
        raise ValueError(f"{path} changed during observation")
    return dict(seen, sha256=digest.hexdigest())


def check(path, expected):
    """Revalidate a path, including its parents, just before publication."""
    actual = fingerprint(path) if expected and "sha256" in expected else stamp(path)
    if actual != expected or path.resolve() != path:
        if expected is None and actual:
            raise FileExistsError(f"{path} changed: a new file arrived")
        raise ValueError(f"{path} changed since observation")
    if actual:
        if not stat.S_ISREG(actual["mode"]) or actual["links"] != 1:
            raise ValueError(f"Refusing to replace a non-file or multiply linked file: {path}")
        if not actual["mode"] & 0o222 or not os.access(path, os.W_OK):
            raise PermissionError(f"Read-only file: {path}")


# An internal store may replace its own previous version. User-facing file publication
# additionally has a compare step on every retry and create-only semantics for new paths.
_guard = ContextVar("publication_guard", default=None)


@contextmanager
def guarding(path, expected):
    token = _guard.set((path, expected))
    try:
        yield
    finally:
        _guard.reset(token)


def _publish(src, dst):
    guard = _guard.get()
    if guard is not None and guard[0] == dst:
        check(dst, guard[1])
        if guard[1] is None:
            if os.name == "nt":
                return os.rename(src, dst)       # Windows refuses an existing destination
            os.link(src, dst)
            return src.unlink()
        if os.name == "nt":
            # Preserve the destination's DACL and alternate streams on Windows.
            import ctypes
            api = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
            if not api(str(dst), str(src), None, 0, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
            return
    os.replace(src, dst)


def replace(src, dst, waits=WAITS) -> None:
    """Publish, retrying briefly while a Windows reader has the old version open."""
    for wait in waits:
        try:
            return _publish(src, dst)
        except PermissionError:
            if os.name != "nt":
                raise
            time.sleep(wait)
    _publish(src, dst)


@contextmanager
def temporary(path: Path):
    """A complete sibling file can be published atomically, even across volumes."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".cuse-", suffix=".tmp")
    os.close(fd)
    tmp = Path(name)
    try:
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def staged(destination, *, guarded=False):
    path = Path(destination)
    with guarding(path, stamp(path)) if guarded else nullcontext():
        with temporary(path) as tmp:
            yield tmp
            replace(tmp, path)


def write_bytes(path: Path, data: bytes) -> dict | None:
    with staged(path) as tmp:
        with tmp.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            if _guard.get() and os.name != "nt":
                # copystat includes extended attributes where supported. Keep a new mtime.
                old, new = path.stat(), tmp.stat()
                if (old.st_uid, old.st_gid) != (new.st_uid, new.st_gid):
                    os.chown(tmp, old.st_uid, old.st_gid)
                shutil.copystat(path, tmp)
                os.utime(tmp, ns=(old.st_atime_ns, new.st_mtime_ns))
            else:
                shutil.copymode(path, tmp)
        # Capture the exact identity before switching the directory entry.
        return stamp(tmp) if _guard.get() else None


def restore(source: Path, destination: Path) -> None:
    with staged(destination, guarded=True) as tmp:
        shutil.copy2(source, tmp)
