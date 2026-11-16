"""shell_run: one command in PowerShell or Git's bash, in the run's workdir.

A command runs to its end (or its timeout) and its output comes back. A server, a watcher or a
long build is started with background=true instead and read later with shell_output. Every
process a call started is stopped by its own PID tree, never by a program's name; close(ctx)
stops what is still running when the run ends.
"""
from __future__ import annotations

import base64
import re
import subprocess
import sys
import threading
import time

from ..types import Context, Tool, ToolResult
from .files import safe
from .registry import params, register

DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 600
OUTPUT_CHARS = 40_000           # kept from one call; the loop files anything past its own cap
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)|\x1b[@-_]")
WINDOWS = sys.platform == "win32"
SHELLS = ("powershell", "bash") if WINDOWS else ("bash",)   # off Windows: the system's /bin/bash


def clean(text: str) -> str:
    """Output without colour codes and carriage-return redraws."""
    text = ANSI.sub("", text)
    return "\n".join(line.rsplit("\r", 1)[-1] if "\r" in line.rstrip("\r") else line.rstrip("\r")
                     for line in text.split("\n")).strip()


def cut(text: str, n: int = OUTPUT_CHARS) -> str:
    if len(text) <= n:
        return text
    head, tail = text[:n * 2 // 3], text[-n // 3:]
    return f"{head}\n[... {len(text) - len(head) - len(tail)} characters cut ...]\n{tail}"


def shell_facts(args: dict, ctx: Context) -> dict:
    return {"command": args.get("command", ""), "shell": args.get("shell", ""), "cwd": str(ctx.workdir)}


def _kill_tree(pid: int) -> None:
    """The process and what it started, by PID."""
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        from agent.shell import kill_tree
        kill_tree(pid)


# ------------------------------------------------------------------ in the foreground

@safe("Check the command and the shell.")
def shell_run(args: dict, ctx: Context) -> ToolResult:
    command, shell = (args.get("command") or "").strip(), (args.get("shell") or "").strip().lower()
    if not WINDOWS and not shell:
        shell = "bash"
    if shell not in SHELLS:
        return ToolResult(f"shell is {shell!r}: use {' or '.join(SHELLS)}.", ok=False)
    if not command:
        return ToolResult("command is empty.", ok=False)
    timeout = min(int(args.get("timeout") or 0) or DEFAULT_TIMEOUT, MAX_TIMEOUT)
    if args.get("background"):
        return _start(command, shell, ctx)
    from agent.shell import execute
    started = time.perf_counter()
    code, output = execute(shell, command, str(ctx.workdir), timeout=timeout)
    seconds = time.perf_counter() - started
    output = cut(clean(output)) or "(printed nothing)"
    data = {"exit": code, "seconds": round(seconds, 1)}
    if code is None:
        return ToolResult(f"stopped after {timeout} s: the command was still running and was killed. "
                          f"Output so far:\n{output}\nFor a long or endless command use background=true "
                          f"and read it with shell_output, or give a larger timeout.", ok=False, data=data)
    return ToolResult(f"exit {code}\n{output}", ok=code == 0, changed=None, data=data)


# ------------------------------------------------------------------ in the background

def _argv(shell: str, command: str) -> tuple[list[str], bytes | None]:
    """The program and arguments for a command, as agent.shell.execute builds them."""
    if shell == "powershell":
        wrapped = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'\n"
                   + command)
        return (["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-EncodedCommand", base64.b64encode(wrapped.encode("utf-16-le")).decode()], None)
    from agent.shell import bash_exe
    exe = bash_exe()
    if exe is None:
        raise RuntimeError("bash is not installed (Git for Windows); use powershell" if WINDOWS
                           else "bash is not installed")
    return [exe, "-s"], command.encode("utf-8")


def _detached() -> dict:
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


class Background:
    """A detached command and the output it has printed, read by a thread as it comes."""

    def __init__(self, id: str, command: str, shell: str, cwd: str):
        self.id, self.command, self.shell = id, command, shell
        argv, stdin = _argv(shell, command)
        self.proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **_detached())
        if stdin:
            self.proc.stdin.write(stdin)
            self.proc.stdin.close()
        self.chunks: list[str] = []
        self.read_upto = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for raw in iter(lambda: self.proc.stdout.read1(4096), b""):
            with self.lock:
                self.chunks.append(raw.decode("utf-8", errors="replace"))

    def new_output(self) -> str:
        with self.lock:
            text = "".join(self.chunks)
        new, self.read_upto = text[self.read_upto:], len(text)
        return new

    def stop(self) -> None:
        if self.proc.poll() is None:
            _kill_tree(self.proc.pid)


def _start(command: str, shell: str, ctx: Context) -> ToolResult:
    shells = ctx.state.setdefault("shells", {})
    id = f"bg{len(shells) + 1}"
    job = Background(id, command, shell, str(ctx.workdir))
    shells[id] = job
    time.sleep(0.5)             # a command that fails at once says so now
    first = clean(job.new_output())
    state = "still running" if job.proc.poll() is None else f"already ended, exit {job.proc.returncode}"
    return ToolResult(f"started in the background as {id} ({state}). Read its output with "
                      f"shell_output(\"{id}\")." + (f"\nFirst output:\n{cut(first)}" if first else ""),
                      data={"id": id, "pid": job.proc.pid})


@safe("Check the id: shell_run with background=true gives it.")
def shell_output(args: dict, ctx: Context) -> ToolResult:
    id = (args.get("id") or "").strip()
    job = ctx.state.get("shells", {}).get(id)
    if job is None:
        known = ", ".join(ctx.state.get("shells", {})) or "none"
        return ToolResult(f"no background command {id!r} in this run (ids: {known}).", ok=False)
    code = job.proc.poll()
    if code is not None:
        job.proc.wait()
        time.sleep(0.1)         # let the reader thread take the last bytes
    new = cut(clean(job.new_output())) or "(nothing new)"
    state = "still running" if code is None else f"ended, exit {code}"
    return ToolResult(f"{id} {state}. New output:\n{new}", ok=code in (None, 0), data={"exit": code})


def close(ctx: Context) -> None:
    """Stop every background command this run started that is still running."""
    for job in ctx.state.get("shells", {}).values():
        try:
            job.stop()
        except Exception:
            pass


register(Tool(
    name="shell_run",
    description=("Run one command in PowerShell 5.1 or Git bash" if WINDOWS else "Run one command in bash")
                + " and get its exit code and output. "
                "Commands already start in the working folder: no cd needed. A server, a watcher or anything longer than the timeout: "
                "background=true, then read it with shell_output.",
    parameters=params({
        "command": {"type": "string", "description": "The command; a pipeline or a few joined with ; is one."},
        "shell": {"type": "string", "enum": list(SHELLS),
                  "description": "powershell or bash." if WINDOWS else "bash."},
        "timeout": {"type": "integer", "description": f"Seconds before it is killed; 0 = {DEFAULT_TIMEOUT}, "
                                                      f"at most {MAX_TIMEOUT}. Ignored in the background."},
        "background": {"type": "boolean", "description": "true: start it and return an id at once."}}),
    run=shell_run, toolset="shell", effect="exec", facts=shell_facts))

register(Tool(
    name="shell_output",
    description="The new output of a command started with shell_run background=true, and whether it "
                "is still running.",
    parameters=params({"id": {"type": "string", "description": "The id shell_run gave, e.g. bg1."}}),
    run=shell_output, toolset="shell", effect="read"))
