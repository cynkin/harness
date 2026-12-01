"""The folders the gate protects, per platform (docs/designs/linux.md, section 2).

One place answers "is this a system folder, a root of the person's files, or the Windows
drive seen from WSL?", so the gate and the risk judge do not each test `sys.platform`.
Nothing here names a distro, a desktop or an app: Linux folders are the Filesystem Hierarchy
Standard's, the person's are the XDG user folders.

Every function takes plain paths and only compares them (pure path logic), so the Linux and
WSL rules are tested on Windows too (`posix=True`).
"""
from __future__ import annotations

import os
import posixpath
import re
import sys
from functools import lru_cache
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

WINDOWS = sys.platform == "win32"

# Linux: changing anything inside these is a change to the system (asked as "system"); the
# folder itself is never deleted. /var/tmp and /tmp are scratch, not system.
LINUX_SYSTEM = ("/boot", "/efi", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64",
                "/libx32", "/opt", "/var", "/srv", "/root", "/proc", "/sys", "/dev", "/snap", "/run")
LINUX_SCRATCH = ("/var/tmp", "/tmp", "/dev/shm", "/run/user", "/usr/local", "/opt/homebrew")
# Deleting anything inside these is never a run's to do (the system would not boot or run).
LINUX_SEALED = ("/boot", "/efi", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64",
                "/libx32", "/proc", "/sys", "/dev")
# Mount folders: the folder and each disk mounted directly under it are roots.
LINUX_MOUNTS = ("/mnt", "/media", "/run/media")
XDG_DEFAULTS = {"DESKTOP": "Desktop", "DOCUMENTS": "Documents", "DOWNLOAD": "Downloads",
                "MUSIC": "Music", "PICTURES": "Pictures", "VIDEOS": "Videos",
                "PUBLICSHARE": "Public", "TEMPLATES": "Templates"}

# The Windows side, as seen from WSL (/mnt/<letter>/...): the same folders the Windows rules name.
WIN_SYSTEM = ("Windows", "Program Files", "Program Files (x86)", "ProgramData")
WIN_PERSON = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "OneDrive")


def _pure(p, posix: bool) -> PurePath:
    """A comparable path: on Linux `..` folded and `//etc` read as `/etc` (POSIX keeps a double
    leading slash, which would otherwise slip past every comparison)."""
    if not posix:
        return PureWindowsPath(str(p))
    text = posixpath.normpath(str(p).replace("\\", "/"))
    return PurePosixPath(re.sub(r"^/+", "/", text))


def _inside(p: PurePath, root: str, posix: bool) -> bool:
    r = _pure(root, posix)
    if posix:
        return p == r or r in p.parents
    low = PureWindowsPath(str(p).lower())
    rl = PureWindowsPath(str(r).lower())
    return low == rl or rl in low.parents


@lru_cache(maxsize=1)
def is_wsl() -> bool:
    """Running inside WSL: the kernel says Microsoft, or WSL set its own variables."""
    if WINDOWS:
        return False
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    try:
        return "microsoft" in Path("/proc/sys/kernel/osrelease").read_text().lower()
    except OSError:
        return False


# ---------------------------------------------------------------- the person's folders

def xdg_user_dirs(home, text: str | None = None) -> list[PurePosixPath]:
    """The XDG user folders (Desktop, Documents ...), from ~/.config/user-dirs.dirs when there,
    so a translated name ("Schreibtisch") is protected like the English one."""
    home = PurePosixPath(str(home))
    found = dict(XDG_DEFAULTS)
    if text is None:
        try:
            text = (Path(str(home)) / ".config" / "user-dirs.dirs").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = ""
    for m in re.finditer(r'^\s*XDG_(\w+)_DIR\s*=\s*"([^"\n]*)"', text, re.M):
        found[m.group(1)] = m.group(2)
    out = []
    for value in found.values():
        value = value.replace("$HOME", str(home)).replace("${HOME}", str(home))
        p = PurePosixPath(value)
        if not p.is_absolute():
            p = home / p
        if p != home:
            out.append(p)
    return out


# ---------------------------------------------------------------- the Windows drives from WSL

def windows_view(p, posix: bool | None = None) -> PureWindowsPath | None:
    """`/mnt/c/Users/x` -> `C:\\Users\\x`: the Windows path a WSL path stands for, or None.
    Only on Linux (posix); the drive is one letter, as WSL mounts it."""
    posix = (not WINDOWS) if posix is None else posix
    if not posix:
        return None
    m = re.match(r"^/mnt/([a-zA-Z])(?:/(.*))?$", str(_pure(p, True)))
    if not m:
        return None
    rest = (m.group(2) or "").replace("/", "\\")
    return PureWindowsPath(f"{m.group(1).upper()}:\\{rest}")


def _win_root(w: PureWindowsPath) -> str:
    """Why the Windows path `w` is a root of the system or the person, or ""."""
    parts = [s.lower() for s in w.parts[1:]]       # without the drive
    if not parts:
        return "a drive root"
    if len(parts) == 1 and parts[0] in {s.lower() for s in WIN_SYSTEM + ("Users",)}:
        return "a root folder of Windows"
    if parts[0] == "users" and (len(parts) == 2 or (len(parts) == 3 and parts[2] in
                                                    {s.lower() for s in WIN_PERSON})):
        return "a root folder of the person's Windows files"
    return ""


def _win_system(w: PureWindowsPath) -> bool:
    parts = [s.lower() for s in w.parts[1:]]
    return bool(parts) and parts[0] in {s.lower() for s in WIN_SYSTEM}


# ---------------------------------------------------------------- what the gate asks

def system_dirs(posix: bool | None = None) -> list[PurePath]:
    """Folders where a write is a change to the system or an installed program."""
    posix = (not WINDOWS) if posix is None else posix
    if not posix:
        return [Path(os.environ.get(v, d)) for v, d in
                (("SystemRoot", r"C:\Windows"), ("ProgramFiles", r"C:\Program Files"),
                 ("ProgramFiles(x86)", r"C:\Program Files (x86)"), ("ProgramData", r"C:\ProgramData"))]
    return [PurePosixPath(d) for d in LINUX_SYSTEM]


def in_system(p, posix: bool | None = None) -> str:
    """Why writing `p` changes the system ("" when it does not). Linux system folders, less the
    scratch ones; under WSL, the Windows system folders on /mnt/<letter> as well."""
    posix = (not WINDOWS) if posix is None else posix
    if not posix:
        q = _pure(p, False)
        return "a Windows or program folder" if any(_inside(q, str(d), False) for d in system_dirs(False)) else ""
    q = _pure(p, True)
    if (w := windows_view(q, True)) is not None:
        return "a Windows or program folder (on the Windows drive)" if _win_system(w) else ""
    if any(_inside(q, s, True) for s in LINUX_SCRATCH):
        return ""
    return "a system or program folder" if any(_inside(q, d, True) for d in LINUX_SYSTEM) else ""


def protected_root(p, home=None, posix: bool | None = None, user_dirs=None) -> str:
    """Why deleting `p` is never allowed on Linux and WSL, or "". (The Windows rules stay in the
    gate.) A root of the file system, a system folder or anything inside a sealed one, a mount
    folder or a disk mounted under it, the home and its XDG folders; under WSL, the Windows
    drive's roots, Windows' folders and the person's Windows folders."""
    posix = (not WINDOWS) if posix is None else posix
    if not posix:
        return ""
    q = _pure(p, True)
    if str(q) in ("/", "//", "."):
        return "the root of the file system"
    if (w := windows_view(q, True)) is not None:
        if why := _win_root(w):
            return f"{why}, seen from WSL"
        if w.parts[1:2] and w.parts[1].lower() == "windows":
            return "inside Windows' own folder, seen from WSL"
        return ""
    if any(str(q) == d for d in LINUX_SYSTEM + LINUX_SCRATCH + LINUX_MOUNTS):
        return "a root folder of the system"
    if any(_inside(q, d, True) and str(q) != d for d in LINUX_SEALED) \
            and not any(_inside(q, s, True) for s in LINUX_SCRATCH):
        return "inside a folder the system needs to run"
    if any(str(q.parent) == m for m in LINUX_MOUNTS) or str(q.parent.parent) in ("/media", "/run/media"):
        return "a mounted disk"
    home = PurePosixPath(str(home if home is not None else Path.home()))
    if q == home or q == home.parent:
        return "a root folder of the person's files"
    dirs = user_dirs if user_dirs is not None else xdg_user_dirs(home)
    if any(q == PurePosixPath(str(d)) for d in dirs):
        return "a root folder of the person's files"
    return ""
