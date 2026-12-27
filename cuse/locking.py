"""Nonblocking process locks shared by scheduled jobs and automations."""
import os
import time
from contextlib import contextmanager
from pathlib import Path


def lock_byte(f, on: bool = True) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK if on else msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB if on else fcntl.LOCK_UN)
        return True
    except OSError:
        return False


@contextmanager
def file_lock(path, timeout=10):
    """Lock a stable sidecar shared by threads and processes, released on process exit."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        deadline = time.monotonic() + timeout
        while not lock_byte(handle):
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Busy: {path.name}")
            time.sleep(.01)
        try:
            yield
        finally:
            lock_byte(handle, False)
