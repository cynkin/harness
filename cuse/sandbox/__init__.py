"""The shell sandbox (docs/designs/sandbox.md): the platform's own walls around shell commands.

    ok, why = available()
    proc = run(command_line, cwd, tmp=tmp, network=False)     # a Popen-like Process
    cleanup()                                                  # this process's grants, and stale ones

Windows: an AppContainer in a job (windows.py). Linux: not built yet.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

_lock = threading.Lock()
_sandbox = None
_code = None                    # run_code's own container (code_box): never the shell's grants
CODE_NAME = "cuse.code"
_available: tuple[bool, str] | None = None
SITE = Path(__file__).resolve().parent / "site"      # only sitecustomize.py; granted RX (windows.py)


def get():
    """The one Sandbox of this process (its stale grants swept on first use)."""
    global _sandbox
    with _lock:
        if _sandbox is None:
            if sys.platform != "win32":
                raise OSError("the sandbox is not built for this system yet")
            from .windows import Sandbox
            sb = Sandbox()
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
            from .windows import Sandbox
            sb = Sandbox(CODE_NAME, state=Path(ROOT) / "sandbox-code.json")
            sb.sweep()
            _code = sb
        return _code


def available() -> tuple[bool, str]:
    """(True, "") when commands can be sandboxed here, else (False, why)."""
    global _available
    if _available is None:
        if sys.platform != "win32":
            _available = (False, "the sandbox is not built for Linux yet")
        elif sys.getwindowsversion().major < 10:
            _available = (False, "the sandbox needs Windows 10 or later")
        else:
            try:
                get()
                _available = (True, "")
            except Exception as e:
                _available = (False, f"the sandbox could not be set up: {e}")
    return _available


def run(command_line: str, cwd, *, tmp: Path, network: bool = False, stdin: bytes | None = None,
        live: bool = False):
    """Start `command_line` in the sandbox in `cwd`, with TEMP and HOME at `tmp`. The caller has
    granted `cwd` and `tmp` (grant/revoke below)."""
    sb = get()
    env = {**sb.env(Path(tmp)), **package_env(Path(cwd), Path(tmp))}
    return sb.start(command_line, cwd, env=env, network=network, stdin=stdin, live=live)


def package_env(cwd: Path, tmp: Path) -> dict:
    """pip and npm install into <cwd>/.cuse-packages, never into the person's Python or Node."""
    py, node = cwd / ".cuse-packages" / "python", cwd / ".cuse-packages" / "node"
    # SITE first: its sitecustomize lets mkdtemp folders inherit the container's access (site/).
    return {"PIP_TARGET": str(py), "PYTHONPATH": f"{SITE};{py}","PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_CACHE_DIR": "1", "npm_config_prefix": str(node),
            "npm_config_cache": str(tmp / "npm-cache"), "NODE_PATH": str(node / "node_modules")}


def grant(path, rights: str) -> None:
    get().grant(Path(path), rights)


def revoke(path) -> None:
    get().revoke(Path(path))


def cleanup() -> None:
    """Revoke every grant this process still holds, and the stale ones of ended processes."""
    for sb in (_sandbox, _code):
        if sb is None:
            continue
        for p in sb.mine():
            try:
                sb.revoke(Path(p))
            except Exception:
                pass
        sb._tools = None                    # granted again on the next start
        sb.sweep()
