"""The Docker shell sandbox (docs/designs/sandbox.md, "Docker"): one throwaway container per
command, only the working folder mounted at /work, the network off unless the Settings switch
`sandbox.docker_network` is on. Stopping is `docker kill <the container's id>`, never by name."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

DEFAULT_IMAGE = "python:3.12-slim"
WORK = "/work"
CHECK_EVERY = 300.0             # seconds a "docker is there or not" answer is kept
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
# An image reference: never a flag ("--privileged"), never a space or a quote.
IMAGE_NAME = re.compile(r"[a-z0-9][a-z0-9._/:@-]{0,254}")

_lock = threading.Lock()
_checked: tuple[float, bool, str] | None = None


def docker_exe() -> str | None:
    return shutil.which("docker")


def _probe() -> tuple[bool, str]:
    exe = docker_exe()
    if not exe:
        return False, "Docker is not installed"
    try:
        r = subprocess.run([exe, "version", "--format", "{{.Server.Version}}"], capture_output=True,
                           timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"Docker did not answer ({type(e).__name__})"
    if r.returncode != 0 or not r.stdout.strip():
        return False, "Docker's engine is not running"
    return True, ""


def available(fresh: bool = False) -> tuple[bool, str]:
    """(True, "") when a container can be started now; kept for CHECK_EVERY seconds."""
    global _checked
    with _lock:
        now = time.monotonic()
        if fresh or _checked is None or now - _checked[0] > CHECK_EVERY:
            ok, why = _probe()
            _checked = (now, ok, why)
        return _checked[1], _checked[2]


def forget() -> None:
    """Drop the kept answer (tests, or after the person starts Docker)."""
    global _checked
    with _lock:
        _checked = None


def image(config) -> str:
    return str((getattr(config, "sandbox", None) or {}).get("docker_image") or DEFAULT_IMAGE)


def image_refused(name: str) -> str:
    """Why `[sandbox] docker_image` cannot be used, or "" (a flag would change `docker run`)."""
    return "" if IMAGE_NAME.fullmatch(name) else f"[sandbox] docker_image {name[:60]!r} is not an image name"


def mount_refused(workdir, config) -> str:
    """Why the working folder may not be mounted read-write, or "". The same places the native
    sandbox never grants: a drive root, the user profile, %APPDATA%, cuse's home, any folder
    holding one of them, one holding cuse.toml or keys.dat, or one holding any of cuse's own files
    (the policy, CUSE_CONFIG, a hook's script, the organization's policy): the container could
    rewrite it under any spelling, and the host would read or run it next (review, 8 Dec)."""
    if os.name == "nt":
        from .windows import refused
    else:
        from .linux import refused
    root = getattr(config, "root", None)
    if root is None:
        from ..config import ROOT as root
    if why := refused(Path(workdir), Path(root), config):
        return why
    # A hook that runs in the working folder has its script there (open issue 68). Asked here, not
    # in gate.harness_files' other callers: only this one knows that the folder is the run's.
    from ..gate import hook_scripts
    folder = Path(workdir).resolve()
    for p in hook_scripts(config, folder):
        if p.is_file() and folder in p.resolve().parents:
            return f"{workdir} holds {p.name}, which a hook runs outside the sandbox"
    return ""


def network(config) -> bool:
    from .. import limits
    return bool(limits.get(config, "sandbox.docker_network"))


def mount_source(path: Path) -> str:
    """The host folder as `docker -v` takes it (Docker Desktop takes a Windows path as it is)."""
    return str(Path(path).resolve())


def user() -> list[str]:
    """Run as the owner's own ids on Linux and macOS, so files made in /work stay theirs and
    the container has no root. Docker Desktop on Windows mounts the folder with no owners, so
    there the image's default user stays (no capabilities: --cap-drop ALL)."""
    if hasattr(os, "getuid"):
        return ["--user", f"{os.getuid()}:{os.getgid()}"]
    return []


def argv(workdir: Path, *, image_name: str, network_on: bool, cidfile: Path, pids: int = 512,
         exe: str = "docker") -> list[str]:
    # --quiet: a first use downloads the image; its progress must not land in the command's output.
    a = [exe, "run", "--rm", "-i", "--quiet", "--cidfile", str(cidfile), *user(),
         "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", str(pids),
         "-v", f"{mount_source(workdir)}:{WORK}", "-w", WORK,
         "-e", "HOME=/tmp", "-e", "TMPDIR=/tmp", "-e", "PYTHONIOENCODING=utf-8", "-e", "TERM=dumb"]
    if not network_on:
        a += ["--network", "none"]
    return a + [image_name, "bash", "-s"]


_live: dict[int, "Process"] = {}        # docker client pid -> its Process, while it runs
_live_lock = threading.Lock()


class Process:
    """`docker run` in front; kill() stops the container by the id read once from its cidfile
    (a full 64-hex id only), then the docker client by its handle. Never by name."""
    sandboxed = True

    def __init__(self, popen: subprocess.Popen, cidfile: Path, exe: str):
        self._p, self._cidfile, self._exe = popen, cidfile, exe
        self._cid = ""
        self.pid = popen.pid
        self.stdout, self.stdin, self.stderr = popen.stdout, popen.stdin, popen.stderr
        with _live_lock:
            _live[self.pid] = self

    @property
    def returncode(self):
        return self._p.returncode

    def poll(self):
        code = self._p.poll()
        if code is not None:
            self._tidy()
        return code

    def wait(self, timeout: float | None = None) -> int:
        code = self._p.wait(timeout)
        self._tidy()
        return code

    def container(self) -> str:
        """The container's id, recorded the first time the cidfile holds a whole one."""
        if not self._cid:
            try:
                text = self._cidfile.read_text(encoding="utf-8").strip()
            except OSError:
                text = ""
            if CONTAINER_ID.fullmatch(text):
                self._cid = text
        return self._cid

    def kill(self) -> None:
        cid = self.container()
        if cid:
            try:
                subprocess.run([self._exe, "kill", cid], capture_output=True, timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self._p.poll() is None:
            self._p.kill()                  # the docker client this script started, by its handle

    def communicate(self, input=None, timeout: float | None = None):
        out, _ = self._p.communicate(input, timeout)
        self._tidy()
        return out, None

    def _tidy(self) -> None:
        with _live_lock:
            _live.pop(self.pid, None)
        try:
            self._cidfile.unlink()
        except OSError:
            pass


def kill_by_client(pid: int) -> bool:
    """Stop the container behind a docker client this process started (processes.stop_entry:
    killing the client alone leaves a `docker run -i` container running). False when `pid`
    is not one of ours."""
    with _live_lock:
        proc = _live.get(int(pid))
    if proc is None:
        return False
    proc.kill()
    return True


def start(command: str, workdir, config, *, stdin_text: bytes | None = None, tmp: Path | None = None,
          network_on: bool | None = None) -> Process:
    """Start `command` (bash text) in a new container. OSError when Docker cannot."""
    exe = docker_exe()
    if not exe:
        raise OSError("Docker is not installed")
    why = mount_refused(workdir, config) or image_refused(image(config))
    if why:
        raise OSError(why)
    folder = Path(tmp or tempfile.gettempdir())
    folder.mkdir(parents=True, exist_ok=True)
    cidfile = folder / f"cuse-docker-{os.getpid()}-{time.monotonic_ns()}.cid"   # must not exist yet
    from .. import limits
    a = argv(Path(workdir), image_name=image(config),
             network_on=network(config) if network_on is None else network_on,
             cidfile=cidfile, pids=int(limits.get(config, "sandbox.docker_pids")), exe=exe)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    p = subprocess.Popen(a, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         creationflags=flags if os.name == "nt" else 0, start_new_session=os.name != "nt")
    data = (stdin_text if stdin_text is not None else command.encode("utf-8"))

    def feed():
        try:
            p.stdin.write(data)
            p.stdin.close()
        except OSError:
            pass
    threading.Thread(target=feed, daemon=True).start()
    proc = Process(p, cidfile, exe)

    def record():                       # read the id once, as soon as docker writes it
        while not proc.container() and p.poll() is None:
            time.sleep(0.1)
        proc.container()
    threading.Thread(target=record, daemon=True).start()
    return proc
