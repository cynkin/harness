"""The shell sandbox on Linux: bubblewrap (docs/designs/sandbox.md, "Linux: bubblewrap").

The same shape as windows.py, so cuse/sandbox/__init__.py and cuse/tools/shell.py need no second
path: grant/revoke record which folders the run's next command may see (M = read and write, RX = read),
and start() builds one `bwrap` call from them. Nothing is changed on disk: a grant is a bind
mount that lives only as long as the command.

What the command sees: the system read-only, a fresh /dev, /proc and /tmp; the person's home,
/mnt, /media and /run/user hidden behind empty tmpfs (WSL puts the Windows drives under /mnt);
then the granted folders bound back in, the tool folders read-only. All namespaces are
unshared, the network too unless the gate judged the call a fetch or a registry install.
"""
from __future__ import annotations

import copy
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

NAME = "cuse.sandbox"
# Hidden behind an empty tmpfs: the person's files (home), the Windows drives under WSL (/mnt),
# removable media, and all of /run: its sockets (the session and system bus, Wayland, Docker)
# and, under WSL, /run/WSL, whose interop socket would let a copied Windows .exe run on the
# Windows side unconfined (found by the review of 7 Dec). A read-only bind would not stop a
# socket connect, so it must be hidden. The resolver file is bound back when it lives there.
# The home folder and cuse's home are always added (Sandbox.argv), wherever they are.
HIDDEN = ("/home", "/root", "/mnt", "/media", "/run")


def bwrap_exe() -> str | None:
    """`bwrap` on PATH, else one unpacked into ~/.local (`apt-get download bubblewrap` without sudo)."""
    found = shutil.which("bwrap")
    if found:
        return found
    p = Path.home() / ".local" / "bin" / "bwrap"
    return str(p) if p.is_file() and os.access(p, os.X_OK) else None


def _key(p: Path | str) -> str:
    return os.path.realpath(str(p)).rstrip("/") or "/"


def _inside(child: str, parent: str) -> bool:
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def refused(path: Path, root: Path | None = None, config=None) -> str:
    """Why `path` may never be granted, or "": the root, the home folder itself, cuse's home, and
    any folder holding one of those or holding cuse.toml, keys.dat or one of cuse's own files."""
    p = _key(path)
    if p == "/":
        return f"{path} is the root"
    protected = {"the home folder": Path.home(), "the config folder": Path.home() / ".config"}
    if root is not None:
        protected["cuse's home"] = root
    for label, place in protected.items():
        if _inside(_key(place), p):
            return f"{path} is or holds {label}"
    if p in {"/etc", "/usr", "/var", "/boot", "/proc", "/sys", "/dev"}:
        return f"{path} is a system folder"
    for name in ("cuse.toml", "keys.dat"):
        if (Path(p) / name).exists():
            return f"{path} holds {name}"
    from . import harness_refusal       # cuse's own files: the policy, a hook's script, the org's
    return harness_refusal(path, config)


def tool_folders(root: Path | None = None) -> tuple[list[str], list[str]]:
    """(folders for PATH, folders to bind read-only): those of python, git, node, npm and this
    Python's prefixes. Only folders a hidden place would cover need binding back, and never one
    refused() names (a Python whose prefix is the home folder must not bind the home back)."""
    on_path: list[str] = []
    for exe in ("python3", "python", "git", "node", "npm"):
        found = shutil.which(exe)
        if found:
            on_path.append(str(Path(found).parent))
            on_path.append(str(Path(found).resolve().parent))
    for prefix in (sys.prefix, sys.base_prefix):
        on_path.append(str(Path(prefix) / "bin"))
    on_path = [p for p in dict.fromkeys(on_path) if Path(p).is_dir()]
    binds: list[str] = []
    for p in [*on_path, sys.prefix, sys.base_prefix]:
        p = _key(p)
        hidden = [*HIDDEN, _key(Path.home())] + ([_key(root)] if root else [])
        if any(_inside(p, h) for h in hidden) and Path(p).is_dir() and not refused(Path(p), root):
            binds.append(p)
    binds = [p for p in dict.fromkeys(binds) if not any(q != p and _inside(p, q) for q in binds)]
    return on_path, binds


class Process:
    """bwrap started in its own session: kill() ends the session, and bwrap's pid namespace takes
    everything the command started with it."""
    sandboxed = True

    def __init__(self, popen: subprocess.Popen):
        self._p = popen
        self.pid = popen.pid
        self.stdout = popen.stdout
        self.stdin = popen.stdin
        self.stderr = popen.stderr

    @property
    def returncode(self):
        return self._p.returncode

    def poll(self):
        return self._p.poll()

    def wait(self, timeout: float | None = None) -> int:
        return self._p.wait(timeout)

    def kill(self) -> None:
        try:
            os.killpg(self._p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def communicate(self, input=None, timeout: float | None = None):
        out, _ = self._p.communicate(input, timeout)
        return out, None


class Sandbox:
    def __init__(self, name: str = NAME, state: Path | None = None, root: Path | None = None):
        if sys.platform == "win32":
            raise OSError("linux.py is for Linux")
        self.name = name
        self.exe = bwrap_exe()
        if not self.exe:
            raise OSError("bubblewrap is not installed: `sudo apt install bubblewrap` (or your "
                          "distribution's package), then start cuse again")
        if root is None:
            from ..config import ROOT
            root = Path(ROOT)
        self.root = Path(root)
        self._grants: list[tuple[str, str]] = []    # (path, "M" | "RX"), this run only (fresh)
        self._lock = threading.Lock()
        self._tools = None
        self.sid_text = name                    # windows.py's field, for callers that log it

    def probe(self) -> None:
        """One empty run, so a kernel that refuses user namespaces says so before any command."""
        r = subprocess.run([self.exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                            "--unshare-all", "--die-with-parent", "true"],
                           capture_output=True, timeout=20)
        if r.returncode != 0:
            raise OSError("bubblewrap cannot make a sandbox here: "
                          + (r.stderr.decode(errors="replace").strip() or f"exit {r.returncode}"))

    def fresh(self) -> Sandbox:
        """One run's own set of grants: its commands see these folders and no other run's."""
        sb = copy.copy(self)
        sb._grants, sb._lock = [], threading.Lock()
        return sb

    def drop(self) -> None:
        pass                                    # nothing was made

    # ---------------------------------------------------------------- grants (bind mounts)

    def grant(self, path: Path, rights: str, config=None) -> None:
        if rights not in ("M", "RX"):
            raise ValueError(f"rights must be M or RX, not {rights!r}")
        why = refused(path, self.root, config)
        if why:
            raise PermissionError(f"not granted: {why}")
        with self._lock:
            self._grants.append((_key(path), rights))

    def revoke(self, path: Path) -> None:
        """Take back one grant on `path`; it stays visible while another (a hook's, a sub-agent's) holds it."""
        with self._lock:
            mine = next((g for g in self._grants if g[0] == _key(path)), None)
            if mine:
                self._grants.remove(mine)

    def sweep(self) -> list[str]:
        return []                               # nothing outlives a command: no stale grants

    def mine(self) -> list[str]:
        with self._lock:
            return list(dict.fromkeys(p for p, _ in self._grants))

    def tools(self) -> list[str]:
        if self._tools is None:
            self._tools = tool_folders(self.root)
        return self._tools[0]

    def env(self, tmp: Path) -> dict:
        path = ":".join([*self.tools(), "/usr/local/bin", "/usr/bin", "/bin"])
        return {"PATH": path, "HOME": str(tmp), "TMPDIR": str(tmp), "TEMP": str(tmp), "TMP": str(tmp),
                "LANG": os.environ.get("LANG", "C.UTF-8"), "PYTHONNOUSERSITE": "1",
                "PYTHONIOENCODING": "utf-8", "TERM": "dumb"}

    # ---------------------------------------------------------------- starting a process

    def argv(self, command: list[str], cwd, *, env: dict, network: bool = False) -> list[str]:
        """The whole bwrap call. Order matters: the hidden places first, then the binds back."""
        a = [self.exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
        # By real path (/var/run is a link to /run); the home folder and cuse's home always, even
        # where they lie outside /home; a place inside one already hidden is covered by it.
        places = [_key(h) for h in HIDDEN if Path(h).is_dir()] + [_key(Path.home()), _key(self.root)]
        hidden: list[str] = []
        for h in sorted(dict.fromkeys(places), key=len):
            if h != "/" and Path(h).is_dir() and not any(_inside(h, q) for q in hidden):
                hidden.append(h)
                a += ["--tmpfs", h]
        resolv = _key("/etc/resolv.conf")       # the resolver file may live under the hidden /run
        if Path(resolv).is_file() and any(_inside(resolv, q) for q in hidden):
            a += ["--ro-bind", resolv, resolv]
        _, ro = self._tools if self._tools else tool_folders(self.root)
        with self._lock:
            grants = dict(sorted(self._grants, key=lambda g: g[1] == "M"))      # M covers RX
        for p in ro:
            if p not in grants:
                a += ["--ro-bind", p, p]
        for p, rights in sorted(grants.items(), key=lambda kv: len(kv[0])):
            a += ["--bind" if rights == "M" else "--ro-bind", p, p]
        a += ["--unshare-all"] + (["--share-net"] if network else [])
        a += ["--die-with-parent", "--new-session", "--clearenv"]
        for k, v in env.items():
            a += ["--setenv", k, str(v)]
        a += ["--chdir", _key(cwd), "--"]
        return a + list(command)

    def start(self, command, cwd, *, env: dict, network: bool = False, stdin: bytes | None = None,
              live: bool = False, keep_stderr: bool = False, **_limits) -> Process:
        """Start `command` (an argv list) in the sandbox, stdout and stderr on one pipe.
        live: stdin stays open for writing (an MCP server)."""
        if isinstance(command, str):
            command = ["bash", "-c", command]
        self.tools()
        p = subprocess.Popen(self.argv(command, cwd, env=env, network=network),
                             stdin=subprocess.PIPE if (stdin is not None or live) else subprocess.DEVNULL,
                             stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE if keep_stderr else subprocess.STDOUT,
                             start_new_session=True)
        proc = Process(p)
        if stdin is not None and not live:
            def write_stdin():
                try:
                    p.stdin.write(stdin)
                    p.stdin.close()
                except OSError:
                    pass
            threading.Thread(target=write_stdin, daemon=True).start()
        return proc
