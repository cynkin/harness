"""The folders the gate protects, per platform (docs/designs/linux.md, section 2).

One place answers "is this a system folder, a root of the person's files, or the Windows
drive seen from WSL?", so the gate and the risk judge do not each test `sys.platform`.
Nothing here names a distro, a desktop or an app: Linux folders are the Filesystem Hierarchy
Standard's, the person's are the XDG user folders.

Every function takes plain paths and only compares them (pure path logic), so the Linux and
WSL rules are tested on Windows too (`posix=True`). Only `away`, `resolved`, `exists`,
`is_file` and `is_dir` look at the disk, and never at a network path.
"""
from __future__ import annotations

import contextvars
import os
import posixpath
import re
import stat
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


# ---------------------------------------------------------------- network paths (open issue 114)

_WSL_HOSTS = ("wsl$", "wsl.localhost")


def unseen(p) -> bool:
    r"""Is `p` a network path by its text, so that nothing may look at it before the gate has decided? Looking makes
    Windows sign in to that PC, and ten failed sign-ins to this one lock the person out. `\\?\C:\...` is a local
    drive, and WSL's folders need no sign-in: those are looked at. Any other device form is not."""
    if os.name != "nt":
        return False
    text = _bare(p).replace("/", "\\")
    if text.startswith("\\??\\"):
        text = "\\\\?\\" + text[4:]
    if not text.startswith("\\\\"):
        return False
    if m := re.match(r"\\\\[?.]\\+(.*)", text, re.S):          # `..` in one can lead out of the drive it names
        rest = m.group(1)
        return ".." in rest.split("\\") or not re.match(r"(?:[a-z]:|volume\{[0-9a-f-]+\})(?:\\|$)", rest, re.I)
    host, share = [*text[2:].split("\\"), "", ""][:2]
    return host.lower() not in _WSL_HOSTS or share in (".", "..")


def _bare(p) -> str:
    return str(p).strip().strip("'\"")


def this_machine(host: str) -> bool:
    """Is `host` a spelling of this machine: a name, IPv6, or IPv4 also in short, hex, octal or one number?"""
    import ipaddress
    h = host.strip("[]").rstrip(".").lower()
    if h in ("localhost", "localhost.localdomain", "host.docker.internal", "kubernetes.docker.internal") or h.endswith(".localhost"):
        return True
    if h.endswith(".ipv6-literal.net"):             # `0--1.ipv6-literal.net`, as a network path writes ::1
        h = re.sub(r"s\w*$", "", h[:-len(".ipv6-literal.net")]).replace("-", ":")
    if ":" in h:
        try:
            ip = ipaddress.IPv6Address(h.split("%")[0])
        except ValueError:
            return False
        v4 = ip.ipv4_mapped
        return ip.is_loopback or ip.is_unspecified or bool(v4 and (v4.is_loopback or v4.is_unspecified))
    parts = h.split(".")
    if not 1 <= len(parts) <= 4 or not all(re.fullmatch(r"0x[0-9a-f]+|\d+", p) for p in parts):
        return False
    try:
        numbers = [int(p, 16) if p.startswith("0x") else int(p, 8) if len(p) > 1 and p[0] == "0" else int(p) for p in parts]
    except ValueError:
        return False
    value = numbers[-1]
    for i, n in enumerate(numbers[:-1]):
        value += n << (24 - 8 * i)
    return value == 0 or value >> 24 == 127


# A share of this PC's own drive (`\\localhost\C$`) in any text: either slash, also doubled, and `$` also escaped.
_OWN_SHARE = re.compile(
    r"(?<![\\/])(?<!http:)(?<!https:)(?<!file:)(?:\\\?\?[\\/]+(?=UNC|GLOBALROOT|Device)|[\\/]{2,}(?:[?.][\\/]+)?)"
    r"(?:(?:GLOBALROOT[\\/]+)?(?:Device[\\/]+(?:Mup|LanmanRedirector)|(?:\?\?[\\/]+)?UNC)[\\/]+)?"
    r"(?P<host>\$\{?env:computername\}?|%computername%|\$\(\s{0,3}(?:hostname|\$env:computername)\s{0,3}\)|[^\\/\s\"'$|;&<>()*?]{1,255})[\\/]+(?P<share>[a-z]|admin)[`\\]?\$"
    r"(?:(?P<rest>[\\/]+)|(?![\w$]))", re.I)


def _own_host(host: str) -> bool:
    if host[:1] in "$%":
        return True
    if "@" in host:                                 # `localhost@8080` is a web folder on that port, not the drive
        return False
    host, pc = host.rstrip(".").lower(), os.environ.get("COMPUTERNAME", "").lower()
    return this_machine(host) or bool(pc and host.split(".")[0] == pc)


def _root_of(share: str) -> str:
    return f"{share.upper()}:" if len(share) == 1 else os.environ.get("SystemRoot", r"C:\Windows")


def _below(rest: str) -> str:
    """What follows a share's name, `..` folded: it cannot climb above the share."""
    parts: list[str] = []
    for part in re.split(r"[\\/]+", rest):
        if part == "..":
            parts = parts[:-1]
        elif part not in ("", "."):
            parts.append(part)
    return "\\".join(parts)


def own_drives(text: str) -> str:
    r"""`text` (a command line, a script) with each share of this PC's own drive written as the drive it is:
    `\\localhost\C$\x` is `C:\x`, `\\localhost\ADMIN$` is Windows' folder (issue 112)."""
    if os.name != "nt" or "$" not in text:
        return text
    out, at = [], 0
    for m in _OWN_SHARE.finditer(text):
        if m.start() < at or not _own_host(m.group("host")):
            continue
        out += [text[at:m.start()], _root_of(m.group("share")), m.group("rest") or ("\\" if len(m.group("share")) == 1 else "")]
        at = m.end()
        if len(m.group("share")) > 1:               # a drive's own root stops `..` by itself
            quoted = text[m.start() - 1:m.start()] in ("'", '"')
            rest = re.compile(r"[^\"'|;&<>\n]*" if quoted else r"[^\"'|;&<>\s]*").match(text, at)
            if ".." in rest.group():
                out.append(_below(rest.group()))
                at = rest.end()
    return "".join(out) + text[at:]


# A device form of a drive: `\\?\C:\`, `\\?\GLOBALROOT\DosDevices\C:\`.
DEVICE_DRIVE = re.compile(r"[\\/]{2}[?.][\\/]+(?:GLOBALROOT[\\/]+(?:\?\?|GLOBAL\?\?|DosDevices)[\\/]+)?(?=[a-z]:[\\/])", re.I)


def own_drive(p) -> Path | None:
    r"""The drive path that a network path to one of this PC's own drives stands for: `\\localhost\C$\x` is `C:\x`,
    also as `\\?\UNC\localhost\C$\x`; None for any other path. By its text alone."""
    if os.name != "nt" or not unseen(p):
        return None
    text = _bare(p).replace("/", "\\")
    if (m := DEVICE_DRIVE.match(text)) and ".." not in text:
        return Path(os.path.normpath(text[m.end():]))
    if "$" not in text:
        return None
    if m := re.match(r"\\(?:\\[?.]|\?\?)\\+(.*)", text, re.S):       # `\\.\C:\..\UNC\localhost\C$` leads out of the drive
        text = "\\\\?\\" + _below(m.group(1))
    m = _OWN_SHARE.match(text)
    if m is None or not _own_host(m.group("host")):
        return None
    return Path(os.path.normpath(_root_of(m.group("share")) + "\\" + _below(text[m.end():])))


def as_text(p) -> Path:
    """An unseen path made plain by its text alone, as Windows reads it: `/` and `..` folded, the dots and spaces
    that end a name and its `:stream` dropped. No link is followed."""
    q = Path(os.path.normpath(_bare(p)))
    return Path(q.anchor, *(n.split(":")[0].rstrip(". ") or n for n in q.parts[1:])) if q.anchor else q


# What was found at each path on the way to another: "" no link, None not there, else where the link leads. One
# dict for each call that is judged (gate._paths_once); without one nothing is kept.
LINKS: contextvars.ContextVar = contextvars.ContextVar("links_seen", default=None)


def _link(path: str) -> str | None:
    """Neither call follows a link at `path` itself, so nothing is asked of where it leads."""
    try:
        if not os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return ""
        return os.readlink(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError):                   # closed to this account, or a mark that is no link (a cloud file)
        return ""


def led(p) -> tuple[Path, bool]:
    """(the path that `p` leads to, is that on the network). A network path is as its text says; a local one is `p`
    itself, or the drive path when `p` or a link on its way names a share of this PC's own drive, so that nobody goes
    through the share. Links are read one by one: following one to the network is already a look at it."""
    if os.name != "nt":
        return Path(p), False
    seen, path, out = LINKS.get(), str(p), Path(p)
    for n in range(64):                             # more links than Windows itself follows
        if unseen(path):
            if (local := own_drive(path)) is None:
                return as_text(path), True
            path, out = str(local), local
        path = os.path.abspath(path)
        if path.startswith("\\\\") and not path.startswith(("\\\\?\\", "\\\\.\\")):
            return out, False                       # WSL's
        drive, rest = os.path.splitdrive(path)
        root, rest = rest[:1], rest[1:]  # abspath above supplies the root separator
        at, names = drive + root, rest.split("\\") if rest else []
        for i, name in enumerate(names):
            at += name if at.endswith("\\") else "\\" + name
            to = seen.get(at, False) if seen is not None else False
            if to is False:
                to = _link(at)
                if seen is not None:
                    seen[at] = to
            if to is None:
                return out, False
            if to:
                path = os.path.normpath(os.path.join(os.path.dirname(at), to, *names[i + 1:]))
                if own_drive(path) is None and out != Path(p):
                    out = Path(DEVICE_DRIVE.sub("", path, count=1) if DEVICE_DRIVE.match(path) else path)      # past a share: from here on the walked path is the one to look at
                break
        else:
            return out, False
    return as_text(p), True                         # a ring of links: left as it is written


def away(p) -> Path | None:
    """The network path that `p` is, or that a link on its way leads to, as its text says; None for a local path."""
    path, network = led(p)
    return path if network else None


def resolved(p) -> Path:
    """`p` with its links followed: a share of this PC's own drive as that drive, any other network path, also one a
    link leads to, as its text says."""
    path, network = led(p)
    return path if network else path.resolve()


def exists(p) -> bool:
    """Is it there? A network path counts as there, the stricter reading, and is not looked at."""
    path, network = led(p)
    return network or path.exists()


def is_file(p) -> bool:
    """A file that may be opened now; never a network path."""
    path, network = led(p)
    return not network and path.is_file()


def is_dir(p) -> bool:
    path, network = led(p)
    return not network and path.is_dir()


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


# internal notes, FF-064. A path on another machine (\\server\share, //server/share,
# \\?\UNC\server\share, file://server/share) makes Windows sign in to that machine with the
# person's account the moment anything looks at it, even to ask whether it exists: their NTLM hash
# goes to whoever runs the host. A device path (\\.\PhysicalDrive0, \\?\GLOBALROOT) reaches a disk
# or a driver below the file system. Pure text: nothing here touches the path.
LOCAL_SHARES = {"wsl$", "wsl.localhost"}
_BEFORE = r"""(?:^|(?<=[\s"'=(,;|&>]))"""
_UNC = re.compile(_BEFORE + r"""(?P<lead>\\\\|//)(?P<host>[^\\/\s"'?*<>|:.][^\\/\s"'?*<>|:]*)[\\/]""")
_UNC_LONG = re.compile(r"""\\\\\?\\UNC\\(?P<host>[^\\/\s"']+)""", re.I)
_FILE_URL = re.compile(r"""\bfile://(?P<host>[^/\s"']+)/""", re.I)
_DEVICE = re.compile(_BEFORE + r"""\\\\[.?]\\(?!UNC\\|[A-Za-z]:\\)""", re.I)


def network_path(text: str, windows: bool | None = None) -> str:
    """The host a path or command line reaches over the network, "device" for a device path, else "".
    //host/share counts on Windows only (elsewhere // is the root); backslashes count everywhere,
    since the path may be handed to Windows (WSL, a remote, the device helper)."""
    windows = WINDOWS if windows is None else windows
    text = str(text or "")
    if "\\\\" not in text and "//" not in text:
        return ""
    if _DEVICE.search(text):
        return "device"
    for rx in (_UNC_LONG, _FILE_URL, _UNC):
        for m in rx.finditer(text):
            host = m.group("host").lower()
            if rx is _UNC and m.group("lead") == "//" and not windows:
                continue
            if host not in LOCAL_SHARES:
                return host
    return ""
