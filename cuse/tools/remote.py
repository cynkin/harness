"""remote_run and remote_copy: a command or a file on another machine over SSH.

docs/designs/remote-machines.md. Only machines the person listed in the home cuse.toml
([[remote]]) are reached; the tools are offered only when one is listed. The system ssh and scp do
the work with BatchMode on, so ssh never asks for a password or a host-key yes and the agent never
types one. cuse never opens a key file: ssh reads the one named in the entry itself.
"""
from __future__ import annotations

import dataclasses
import shutil
import subprocess
import time
from pathlib import Path, PurePosixPath

from .. import platform_paths
from ..types import Context, Tool, ToolResult
from .files import resolve, safe
from .receive import receive
from .registry import params, register
from .shell import _detached, _follow, _kill_tree, _stopped, clean, cut

DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
CONNECT_SECONDS = 10
DIRECTIONS = ("get", "put")
SSH_FAILED = 255                    # ssh's own exit code when it could not connect or sign in
SIGN_IN_HELP = ("ssh could not connect or sign in without asking. The person sets this up once: "
                "`ssh {target}` in their own terminal (accept the host key, load the key into "
                "ssh-agent); cuse never types a password or accepts a host key.")


def hosts(ctx) -> dict[str, dict]:
    """The machines the person listed ({name: entry}); {} when none."""
    return dict(getattr(getattr(ctx, "config", None), "remote", None) or {})


def _entry(name: str, ctx) -> dict | None:
    return hosts(ctx).get(str(name or "").strip())


def target(entry: dict) -> str:
    return f"{entry['user']}@{entry['host']}" if entry.get("user") else entry["host"]


def options(entry: dict) -> list[str]:
    """The ssh/scp -o options every call carries: no prompts, no forwarding of any kind."""
    out = ["-o", "BatchMode=yes", "-o", f"ConnectTimeout={CONNECT_SECONDS}",
           "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "ClearAllForwardings=yes"]
    if entry.get("identity"):
        out += ["-o", "IdentitiesOnly=yes", "-i", str(Path(entry["identity"]).expanduser())]
    if entry.get("known_hosts"):
        out += ["-o", f"UserKnownHostsFile={Path(entry['known_hosts']).expanduser()}"]
    return out


def ssh_argv(entry: dict, command: str) -> list[str]:
    """ssh [options] [-p port] -T target command. The command is one argument: ssh hands it to the
    remote login shell as written."""
    argv = [shutil.which("ssh") or "ssh", *options(entry), "-T"]
    if entry.get("port"):
        argv += ["-p", str(entry["port"])]
    return argv + [target(entry), command]


def scp_argv(entry: dict, direction: str, remote_path: str, local_name: str) -> list[str]:
    """scp [options] [-P port] source dest. The local side is a name in scp's working folder (its
    parent), so a Windows drive letter is never read as a host."""
    argv = [shutil.which("scp") or "scp", *options(entry), "-q"]
    if entry.get("port"):
        argv += ["-P", str(entry["port"])]
    remote = f"{target(entry)}:{remote_path}"
    local = f"./{local_name}"
    return argv + ([remote, local] if direction == "get" else [local, remote])


def _unlisted(name: str, ctx) -> ToolResult:
    listed = ", ".join(sorted(hosts(ctx))) or "none"
    return ToolResult(f"{name!r} is not a machine the person listed in cuse.toml ([[remote]]). Listed: {listed}.",
                      ok=False)


def _timeout(args: dict) -> int:
    try:
        asked = int(args.get("timeout") or 0)
    except (TypeError, ValueError):
        asked = 0
    return min(asked or DEFAULT_TIMEOUT, MAX_TIMEOUT)


def _run(argv: list[str], ctx: Context, shown: str, timeout: int, cwd: str) -> tuple[int | None, str, bool, float]:
    started = time.perf_counter()
    proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, **_detached())
    code, out, stopped = _follow(proc, ctx, shown, timeout, lambda: _kill_tree(proc.pid))
    return code, clean(out.decode("utf-8", errors="replace")), stopped, round(time.perf_counter() - started, 1)


# ------------------------------------------------------------------ remote_run

def run_facts(args: dict, ctx: Context) -> dict:
    return {"remote": str(args.get("host") or "").strip(), "remote_command": str(args.get("command") or "")}


@safe("Check the host name and the command.")
def remote_run(args: dict, ctx: Context) -> ToolResult:
    name, command = str(args.get("host") or "").strip(), str(args.get("command") or "").strip()
    entry = _entry(name, ctx)
    if entry is None:
        return _unlisted(name, ctx)
    if not command:
        return ToolResult("command is empty.", ok=False)
    timeout = _timeout(args)
    if ctx.cancel.is_set():
        return ToolResult("Stopped before remote launch.", cancelled=True)
    code, output, stopped, seconds = _run(ssh_argv(entry, command), ctx, f"[{name}] {command}", timeout,
                                          str(ctx.workdir))
    output = cut(output, ctx) or "(printed nothing)"
    data = {"exit": code, "seconds": seconds, "remote": name}
    if stopped:
        return _stopped(output, data)
    if code is None:
        return ToolResult(f"stopped after {timeout} s: the command was still running on {name} and ssh was "
                          f"ended (the remote command may still run there). Output so far:\n{output}",
                          ok=False, data=data)
    if code == SSH_FAILED and _sign_in_failed(output):
        return ToolResult(f"exit {code} on {name}\n{output}\n{SIGN_IN_HELP.format(target=target(entry))}",
                          ok=False, data=data)
    return ToolResult(f"exit {code} on {name}\n{output}", ok=code == 0, data=data)


def _sign_in_failed(output: str) -> bool:
    low = output.lower()
    return any(w in low for w in ("permission denied", "host key verification failed", "could not resolve",
                                  "connection refused", "connection timed out", "no route to host"))


# ------------------------------------------------------------------ remote_copy

def local_target(args: dict, ctx: Context) -> Path:
    """The local file a copy reads or writes. A get into a folder writes <folder>/<the remote file's
    name>: the gate judges that file, never the folder (review, 7 Dec)."""
    local = resolve(str(args.get("local_path") or ""), ctx)
    if str(args.get("direction") or "").strip().lower() == "get" and local.is_dir():
        local = local / PurePosixPath(str(args.get("remote_path") or "").strip().rstrip("/")).name
    return local


def copy_facts(args: dict, ctx: Context) -> dict:
    local = resolve(str(args.get("local_path") or ""), ctx)
    if not platform_paths.unseen(local):
        return _copy_facts(args, local_target(args, ctx))
    out = _copy_facts(args, local)                  # not looked at: judged as the file and as its folder (issue 114)
    name = PurePosixPath(str(args.get("remote_path") or "").strip().rstrip("/")).name
    return dict(out, parts=[(args, out), (args, _copy_facts(args, local / name))]) if out["direction"] == "get" and name else out


def _copy_facts(args: dict, local: Path) -> dict:
    return {"remote": str(args.get("host") or "").strip(), "direction": str(args.get("direction") or "").strip().lower(),
            "remote_path": str(args.get("remote_path") or ""), "local_path": str(local), "exists": platform_paths.exists(local)}


@safe("Check the host name, the direction and both paths.")
def remote_copy(args: dict, ctx: Context) -> ToolResult:
    name = str(args.get("host") or "").strip()
    direction = str(args.get("direction") or "").strip().lower()
    remote_path = str(args.get("remote_path") or "").strip()
    entry = _entry(name, ctx)
    if entry is None:
        return _unlisted(name, ctx)
    if direction not in DIRECTIONS:
        return ToolResult("direction is 'get' (from the machine to this PC) or 'put' (from this PC to it).", ok=False)
    if not remote_path or not str(args.get("local_path") or "").strip():
        return ToolResult("remote_path and local_path are both needed.", ok=False)
    local = local_target(args, ctx)
    if direction == "put" and not local.is_file():
        return ToolResult(f"{local} is not a file on this PC.", ok=False)
    if direction == "get":
        if local.name in ("", ".", "..") or local.is_dir():
            return ToolResult("local_path needs a file name here: the remote path names no file.", ok=False)
        local.parent.mkdir(parents=True, exist_ok=True)
    timeout = _timeout(args)
    shown = f"[{name}] {'get' if direction == 'get' else 'put'} {remote_path} {'->' if direction == 'get' else '<-'} {local}"
    if ctx.cancel.is_set():
        return ToolResult("Stopped before transfer.", cancelled=True)

    def transfer(path):
        dest = path.relative_to(local.parent).as_posix()
        code, output, stopped, seconds = _run(scp_argv(entry, direction, remote_path, dest), ctx, shown, timeout,
                                              str(local.parent))
        data = {"exit": code, "seconds": seconds, "remote": name, "direction": direction}
        if stopped:
            return _stopped(output, data)
        if code is None:
            return ToolResult(f"stopped after {timeout} s: the copy was still running and was ended.", uncertain=True, data=data)
        if code != 0:
            help_ = f"\n{SIGN_IN_HELP.format(target=target(entry))}" if _sign_in_failed(output) else ""
            return ToolResult(f"exit {code}: the copy failed.\n{output or '(scp printed nothing)'}{help_}", uncertain=True, data=data)
        return ToolResult("copied", data=data, confidence="observed", evidence="scp exit zero")

    if direction == "get":
        result = receive(local, ctx, transfer)
        if result.ok:
            result.text = f"copied {name}:{remote_path} to {local} ({result.data['bytes']} bytes)."
        return result
    result = transfer(local)
    if result.ok:
        result.text = f"copied {local} to {name}:{remote_path}."
    return result


# ------------------------------------------------------------------ the tools

def _available() -> bool:
    return bool(shutil.which("ssh"))


RUN = register(Tool(
    name="remote_run",
    description="Run one command on another machine the person listed, over SSH, and get its exit code "
                "and output. The command runs in the remote login shell (usually bash) as written.",
    parameters=params({
        "host": {"type": "string", "description": "The machine's name as listed."},
        "command": {"type": "string", "description": "The command; a pipeline or a few joined with ; is one."},
        "timeout": {"type": "integer", "description": f"Seconds before ssh is ended; 0 = {DEFAULT_TIMEOUT}, "
                                                      f"at most {MAX_TIMEOUT}."}}),
    run=remote_run, toolset="remote", effect="exec", available=_available, facts=run_facts))

COPY = register(Tool(
    name="remote_copy",
    description="Copy one file between this PC and another machine the person listed, over SSH (scp). "
                "direction get: from the machine to local_path here; put: from local_path here to the machine.",
    parameters=params({
        "host": {"type": "string", "description": "The machine's name as listed."},
        "direction": {"type": "string", "enum": list(DIRECTIONS), "description": "get or put."},
        "remote_path": {"type": "string", "description": "The file's path on the machine (~/ is its home)."},
        "local_path": {"type": "string", "description": "The file here; relative to the working folder. For get, "
                                                         "a folder keeps the remote file's name."},
        "timeout": {"type": "integer", "description": f"Seconds before scp is ended; 0 = {DEFAULT_TIMEOUT}."}}),
    run=remote_copy, toolset="remote", effect="exec", available=_available, facts=copy_facts))


def offered(config, toolsets) -> list[Tool]:
    """The remote tools for a run: none unless the person listed a machine and the run has the
    shell. Their descriptions name the machines, so the model knows what it may reach."""
    listed = dict(getattr(config, "remote", None) or {})
    if not listed or "shell" not in set(toolsets or ()) or not _available():
        return []
    names = "; ".join(f"{n}" + (f" ({e['note']})" if e.get("note") else "") for n, e in sorted(listed.items()))
    return [dataclasses.replace(t, description=f"{t.description} Machines: {names}.") for t in (RUN, COPY)]
