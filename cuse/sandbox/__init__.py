"""The shell sandbox (docs/designs/sandbox.md): the platform's own walls around shell commands.

    ok, why = available()
    b = box(ctx); b.grant(cwd, "M"); b.grant(tmp, "M")          # the run's own container
    proc = b.run(command_line, cwd, tmp=tmp, network=False)    # a Popen-like Process
    b.revoke(tmp); b.revoke(cwd)                               # the last one removes the container

Windows: an AppContainer in a job (windows.py). Linux: bubblewrap (linux.py).
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

_lock = threading.Lock()
_sandbox = None
_code = None                    # run_code's own container (code_box): never the shell's grants
CODE_NAME = "cuse.code"         # used with the home's own ending (windows.home_name)
_available: tuple[bool, str] | None = None
SITE = Path(__file__).resolve().parent / "site"      # sitecustomize.py and cuse_tools.py; granted RX


def harness_refusal(path, config=None) -> str:
    """Why `path` may not be given to a container: it holds, or could be made to hold, one of
    cuse's own files, which a run may read but never change (gate.harness_files: the policy, the
    config, a hook's script, the organization's; docs/designs/sandbox.md). Docker's mount check
    and the native grants share this, so such a folder is never opened for writing (9 Dec).

    A file the config names (the policy path, CUSE_CONFIG, a hook's script, the org policy) counts
    even when it does not exist yet: the container could create it, and the host reads it next.
    Only a default name under the home is optional while it is missing, so an ordinary working
    folder is not refused for a `cuse.toml` it does not hold."""
    from ..gate import HARNESS_NAMES, _home, _in_overrides, _key, harness_files
    if _in_overrides(path, config):             # CUSE_CONFIG / CUSE_POLICY files live there (run-job.md)
        return f"{path} is in cuse's overrides folder, which only the person writes"
    folder = _key(Path(path).resolve())
    home = Path(_key(_home(config)))
    # Only names directly in the home. The session index counts even while missing, or
    # runs/sessions could be granted before index.db exists (9 Dec review).
    optional = {_key(home / n) for n in HARNESS_NAMES}
    for key, p in harness_files(config).items():
        if not (key == folder or key.startswith(folder + os.sep)):
            continue
        if key in optional and not p.exists():
            continue
        return f"{path} holds {p.name}, one of cuse's own files"
    return ""


def mode(config) -> str:
    """Which shell sandbox runs commands: "docker", "native" or "" (off). `[sandbox] shell =
    "docker"` with Docker missing or stopped quietly means the native one (sandbox.md, Docker).
    The gate, the review, the shell tools and the terminal all ask this."""
    shell = str((getattr(config, "sandbox", None) or {}).get("shell") or "off").lower()
    if shell == "on":
        return "native"
    if shell == "docker":
        from . import docker
        return "docker" if docker.available()[0] else "native"
    return ""


def mode_for(ctx) -> str:
    """mode() fixed for the run once known, so the gate's verdict and the run agree even when
    Docker's kept answer runs out between them. A changed `[sandbox] shell` is asked again;
    Docker started during a run is used from the next run."""
    config = getattr(ctx, "config", None)
    state = getattr(ctx, "state", None)
    if not isinstance(state, dict):
        return mode(config)
    want = str((getattr(config, "sandbox", None) or {}).get("shell") or "off").lower()
    kept = state.get("sandbox_mode")
    if not kept or kept[0] != want:
        kept = (want, mode(config))
        state["sandbox_mode"] = kept
    return kept[1]


def holds_network(config, m: str | None = None) -> bool:
    """The sandbox keeps commands off the network (Docker with sandbox.docker_network on does not).
    `m`: the mode already worked out for this run (mode_for)."""
    m = mode(config) if m is None else m
    if m == "docker":
        from . import docker
        return not docker.network(config)
    return m == "native"


def get():
    """The one Sandbox of this process (its stale grants swept on first use): the tool folders and
    the record of grants. Commands run in a Box, never in this one."""
    global _sandbox
    with _lock:
        if _sandbox is None:
            if sys.platform == "win32":
                from .windows import Sandbox
            elif sys.platform.startswith("linux"):
                from .linux import Sandbox
            else:
                raise OSError("the sandbox is not built for this system yet")
            sb = Sandbox()
            if hasattr(sb, "probe"):        # Linux: a kernel that refuses user namespaces says so now
                sb.probe()
            sb.sweep()
            _sandbox = sb
        return _sandbox


def code_box():
    """The AppContainer run_code programs run in (docs/designs/run-code.md, section 3). A profile
    and SID of its own, with its own record of grants, so the shell's write grant on the working
    folder (same folder, shell's SID) never reaches a program: a program may only read it."""
    global _code
    with _lock:
        if _code is None:
            if sys.platform != "win32":
                raise OSError("the sandbox is not built for this system yet")
            from ..config import ROOT
            from .windows import Sandbox, home_name
            sb = Sandbox(home_name(CODE_NAME, ROOT), state=Path(ROOT) / "sandbox-code.json")
            sb.sweep()
            _code = sb
        return _code


def available() -> tuple[bool, str]:
    """(True, "") when commands can be sandboxed here, else (False, why)."""
    global _available
    if _available is None:
        if sys.platform != "win32" and not sys.platform.startswith("linux"):
            _available = (False, "the sandbox is not built for this system yet")
        elif sys.platform == "win32" and sys.getwindowsversion().major < 10:
            _available = (False, "the sandbox needs Windows 10 or later")
        else:
            try:
                get()
                _available = (True, "")
            except Exception as e:
                _available = (False, f"the sandbox could not be set up: {e}")
    return _available


class Box:
    """One run's container and the folders granted to it (open issue 60). The system keeps two
    boxes apart: folders, temp files and processes. Made at the first grant, removed with the last."""

    def __init__(self):
        self._sb = None
        self._held: list[Path] = []     # one for each grant; a folder may be granted twice (a hook)
        self._lock = threading.RLock()

    def grant(self, path, rights: str, config=None) -> None:
        base = get()
        with self._lock:
            if self._sb is None:
                self._sb = base.fresh()
            try:
                self._sb.grant(Path(path), rights, config)
                self._held.append(Path(path))
            finally:
                self._drop_if_empty()

    def revoke(self, path) -> None:
        with self._lock:
            if Path(path) in self._held:
                self._held.remove(Path(path))
                try:
                    self._sb.revoke(Path(path))
                finally:
                    self._drop_if_empty()

    def _drop_if_empty(self) -> None:
        if not self._held:
            self._sb.drop()
            self._sb = None

    def run(self, command_line: str, cwd, *, tmp: Path, network: bool = False, stdin: bytes | None = None,
            live: bool = False):
        """Start `command_line` in the container in `cwd`, with TEMP and HOME at `tmp`, both granted before."""
        sb, base = self._sb, get()
        if sb is None:
            raise OSError("no folder is granted to this run's sandbox")
        env = {**base.env(Path(tmp)), **package_env(Path(cwd), Path(tmp))}
        return sb.start(command_line, cwd, env=env, network=network, stdin=stdin, live=live)


def box(ctx) -> Box:
    """The run's own Box. A sub-agent working in its parent's folder is given the parent's
    (tools/agents.py): a file moved out of one container's temp folder keeps that folder's access
    list, so two containers sharing a folder could not read all of each other's files."""
    state = getattr(ctx, "state", None)
    return state.setdefault("sandbox_box", Box()) if isinstance(state, dict) else Box()


def package_env(cwd: Path, tmp: Path) -> dict:
    """pip and npm install into <cwd>/.cuse-packages, never into the person's Python or Node."""
    py, node = cwd / ".cuse-packages" / "python", cwd / ".cuse-packages" / "node"
    if sys.platform != "win32":     # the mkdtemp fix in SITE is for Windows only
        return {"PIP_TARGET": str(py), "PYTHONPATH": str(py), "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                "PIP_NO_CACHE_DIR": "1", "npm_config_prefix": str(node),
                "npm_config_cache": str(tmp / "npm-cache"), "NODE_PATH": str(node / "node_modules")}
    # SITE first: its sitecustomize lets mkdtemp folders inherit the container's access (site/).
    return {"PIP_TARGET": str(py), "PYTHONPATH": f"{SITE};{py}","PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_CACHE_DIR": "1", "npm_config_prefix": str(node),
            "npm_config_cache": str(tmp / "npm-cache"), "NODE_PATH": str(node / "node_modules")}
