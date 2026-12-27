"""The control program, and starting the one an installer may carry (internal notes, phase 8).

cuse works without it. Once it is on this PC, installed by its own installer or carried by a cuse built with `-Control`, cuse uses it
where it is faster, until the person says `[control] use = "off"` in the home cuse.toml. What follows is about the one that is carried.

It lies in `control` beside cuse's own program. control_pin.py, compiled into cuse, has the hash of its list, and the list the hash
of every file. A folder that differs in anything, also by one file more (Windows would load a planted DLL first), is not started,
and then no other one is either: cuse's own code does the work, as without control.

From source, or in a build that carries none, the one the person installed (%LOCALAPPDATA%\\Control\\bin) is used if it is running,
and never started by cuse. The person's other programs can write that folder, so an installed cuse gives nothing in it
administrator rights.

One control serves every program of the person. It ends by itself when nobody has used it for a while: its files are cuse's, and
could not be replaced by an update while it ran.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import socket
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

from . import control_pin

MANIFEST = "control-bundle.json"
STARTS = 15.0               # seconds it may take to answer on its port
IDLE_ENDS = 300             # seconds without a call before it ends
FAILED_FOR = 30.0           # and before one that did not come up is tried again
DETACHED = 0x00000008 | 0x00000200 | 0x08000000         # DETACHED_PROCESS, NEW_PROCESS_GROUP, NO_WINDOW

_checked: set[str] = set()
_failed_until = 0.0
_lock = threading.Lock()


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _there(folder: Path) -> tuple[set[str], set[str]]:
    """The files and the folders in `folder`. OSError for a link of any kind, `folder` itself too: what it leads to can be another
    thing by the time the program starts."""
    files, folders = set(), set()

    def look(at: Path, name: str) -> None:
        if os.lstat(at).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError(f"{at} is a link")
        with os.scandir(at) as entries:
            for e in entries:
                if e.is_dir(follow_symlinks=False) or e.is_junction():
                    folders.add(name + e.name)
                    look(Path(e.path), name + e.name + "/")
                elif e.is_symlink():
                    raise OSError(f"{e.path} is a link")
                else:
                    files.add(name + e.name)
    look(folder, "")
    return files, folders


def files_of(folder: Path, pin: str) -> dict[str, str] | None:
    """The list of the control in `folder` when it is exactly the one `pin` names, else None."""
    try:
        text = (folder / MANIFEST).read_bytes()
        if not pin or hashlib.sha256(text).hexdigest() != pin:
            return None
        files = json.loads(text)["files"]
        there, folders = _there(folder)
        if there != {*files, MANIFEST} or folders != {p.as_posix() for name in files for p in PurePosixPath(name).parents} - {"."}:
            return None
        with ThreadPoolExecutor(8) as pool:         # most of a first look is waiting for the disk and the virus scanner
            same = all(pool.map(lambda f: _sha256(folder / f[0]) == f[1], files.items()))
        return files if same else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _carried() -> Path | None:
    """Where the control this build carries is; None: it carries none."""
    folder = Path(sys.executable).parent / "control"
    return folder if _frozen() and control_pin.MANIFEST_SHA256 and folder.is_dir() else None


def _added(name: str) -> Path:
    """Where control's own installer puts its program `name`."""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Control" / "bin" / name


def installed() -> bool:
    """Is there a control on this PC? Asked at every load of the settings, so the files of a carried one are not checked here:
    program() does that before one is started."""
    return sys.platform == "win32" and (_carried() is not None or _added("controld.exe").is_file())


def use(table) -> str:
    """[control] use, "on" or "off". Not said: on when control is installed. Said wrongly: off."""
    if table is None or (isinstance(table, dict) and "use" not in table):
        return "on" if installed() else "off"
    return "on" if isinstance(table, dict) and table["use"] == "on" else "off"


def chosen(table) -> dict[str, str]:
    """What [control] use = "on" stands for in [desktop]: control reads, acts and looks. Its clicks, typing and drags were the faster
    ones; in the browser neither was (phase 8), so [browser] drives stays as it is. {}: control is not to be used."""
    on = sys.platform == "win32" and use(table) == "on"
    return {"reads": "control", "acts": "control", "looks": "control"} if on else {}


def state(config) -> dict:
    """What Settings says beside the switch. `own`: [desktop] says something else itself, and that wins. Only looks: nothing is started."""
    from .control_client import PORT
    want, desktop = chosen(getattr(config, "control", None)), getattr(config, "desktop", None) or {}
    return {"installed": installed(), "open": _answers(PORT), "carried": _carried() is not None,
            "own": any(desktop.get(k) != v for k, v in want.items())}


def closed(config) -> bool:
    """Is control to be used and installed, but not open, so that cuse does its work? Not one the person has stopped: that one is there
    and holds cuse too. Not one cuse carries, which starts itself. Only looks, and at the port last: up to a quarter of a second."""
    from . import control_worker
    from .control_client import PORT
    if use(getattr(config, "control", None)) != "on" or _carried() is not None or not installed() or control_worker.stopped():
        return False
    want, desktop = chosen(getattr(config, "control", None)), getattr(config, "desktop", None) or {}
    return not any(desktop.get(k) != v for k, v in want.items()) and not _answers(PORT)


def program(name: str, administrator: bool = False) -> str | None:
    """The full path of control's program `name`, or None. `administrator`: it is going to get those rights, so it is
    checked anew each time."""
    folder = _carried()
    if folder is not None:
        key = str(folder / name)
        if (administrator or key not in _checked) and name not in (files_of(folder, control_pin.MANIFEST_SHA256) or {}):
            return None                     # not remembered: a file may only be held by another program just now
        _checked.add(key)
        return key
    if administrator and _frozen():
        return None
    exe = _added(name)
    return str(exe) if exe.is_file() else None


def _as_administrator() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return True


def _answers(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.25).close()       # one that listens answers at once
        return True
    except OSError:
        return False


def up(port: int) -> bool:
    """Is control running, started now if need be? Only the one cuse carries is started, and never with administrator rights:
    it would act with them for every program that has its token."""
    global _failed_until
    if _carried() is None or _as_administrator():
        return False
    with _lock:                             # the others wait for the one that starts it
        if time.monotonic() < _failed_until:
            return False
        if _answers(port):
            return True
        exe = program("controld.exe")
        if exe is not None and _start(exe, port):
            return True
        _failed_until = time.monotonic() + FAILED_FOR
        return False


def _start(exe: str, port: int) -> bool:
    try:
        started = subprocess.Popen([exe, "--idle-end", str(IDLE_ENDS)], cwd=str(Path(exe).parent), creationflags=DETACHED,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    end = time.monotonic() + STARTS
    while time.monotonic() < end:
        if _answers(port):
            return True
        if started.poll():                  # it failed; 0 means that another one was just starting
            return False
        time.sleep(0.05)
    return False


def warm(config) -> None:
    """Start it beside a run that is going to use it, so that the first call finds it."""
    desktop, browser = getattr(config, "desktop", None) or {}, getattr(config, "browser", None) or {}
    if desktop.get("reads") == "control" or browser.get("drives") == "control":
        from .control_client import PORT
        threading.Thread(target=up, args=(PORT,), daemon=True, name="cuse-control-start").start()
