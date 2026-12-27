"""shell_run: one command in PowerShell or Git's bash, in the run's workdir.

A command runs to its end (or its timeout) and its output comes back. A server, a watcher or a
long build is started with background=true instead and read later with shell_output. Every
process a call started is stopped by its own PID tree, never by a program's name; close(ctx)
stops what is still running when the run ends.
"""
from __future__ import annotations

import base64
import codecs
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from ..types import Context, Tool, ToolResult
from .files import safe
from .registry import params, register

DEFAULT_TIMEOUT = 60            # [limits] shell.default_timeout
MAX_TIMEOUT = 600               # [limits] shell.max_timeout
OUTPUT_CHARS = 40_000           # kept from one call; the loop files anything past its own cap ([limits] shell.output_chars)
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)|\x1b[@-_]")
WINDOWS = sys.platform == "win32"
SHELL_TOOLS = ("shell_run", "bash_run")
SHELLS = ("powershell", "bash") if WINDOWS else ("bash",)   # off Windows: the system's /bin/bash


def clean(text: str) -> str:
    """Output without colour codes and carriage-return redraws."""
    text = ANSI.sub("", text)
    return "\n".join(line.rsplit("\r", 1)[-1] if "\r" in line.rstrip("\r") else line.rstrip("\r")
                     for line in text.split("\n")).strip()


def _limit(ctx, key: str):
    """[limits] `key` through the catalogue, read at use time; none set: the constants above."""
    from .. import limits
    return limits.get(getattr(ctx, "config", None), key)


def cut(text: str, ctx=None) -> str:
    """`text` cut to [limits] shell.output_chars (0: not cut), its head and tail kept."""
    n = _limit(ctx, "shell.output_chars")
    if n is None or len(text) <= n:
        return text
    head, tail = text[:n * 2 // 3], text[-n // 3:]
    return f"{head}\n[... {len(text) - len(head) - len(tail)} characters cut ...]\n{tail}"


def shell_facts(args: dict, ctx: Context) -> dict:
    return {"command": args.get("command", ""), "shell": args.get("shell", ""), "cwd": str(ctx.workdir),
            **({"admin": True} if args.get("admin") is True else {})}


def _kill_tree(pid: int) -> None:
    """The process and what it started, by PID."""
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        from agent.shell import kill_tree
        kill_tree(pid)


# ------------------------------------------------------------------ followed as it prints (docs/designs/live-view.md, A)

STOPPED = "stopped by the person"


def _emitter(ctx: Context):
    """ctx.state["on_output"] bound to the current call: emit(text) for output, emit("", info) for
    the start ({"command"}) and the end ({"done", "code", "seconds", "stopped"}). None when nobody
    watches. Display only: a failing watcher never fails the command."""
    out, call = ctx.state.get("on_output"), ctx.state.get("call_id")
    if not out or not call:
        return None

    def emit(text: str, info: dict | None = None) -> None:
        try:
            out(call, text, info)
        except Exception:
            pass
    return emit


def _stoppable(ctx: Context, stop) -> str:
    """`stop` kept under the current call's id, so the person can end that command alone (the
    app's Stop command). The call id, or "" when the loop gave none."""
    call = ctx.state.get("call_id") or ""
    if call:
        ctx.state.setdefault("running", {})[call] = stop
    return call


def _unstoppable(ctx: Context, call: str) -> None:
    if call:
        (ctx.state.get("running") or {}).pop(call, None)


LOOK = 0.05             # seconds between two looks whether the person has taken the PC


class RunsOn(Exception):
    """The person took the PC (docs/designs/island.md): the command goes on, no longer waited for."""

    def __init__(self, chunks: list[bytes], reader: threading.Thread, started: float):
        self.chunks, self.reader, self.started = chunks, reader, started


def _ended(wait, timeout: float, taken) -> bool:
    """Whether it ended within `timeout`: `wait(seconds)` is True as soon as it has. False sooner when
    `taken()`, the person has the PC; with `taken` None that is not looked at."""
    end = time.monotonic() + timeout
    while True:
        left = max(0.0, end - time.monotonic())
        if wait(left if taken is None else min(left, LOOK)):
            return True
        if not left or taken and taken():
            return False


def _follow(proc, ctx: Context, command: str, timeout: int, kill, stdin: bytes | None = None,
            sandboxed: bool = False, runs_on: bool = False) -> tuple[int | None, bytes, bool]:
    """Wait for `proc` as communicate() would, reading its output as it comes: whole for the result
    and, when ctx.state["on_output"] is set, piece by piece for the person's view.
    (exit code or None on timeout, every byte printed, stopped by the person).
    `runs_on`: RunsOn is raised when the person takes the PC; the command is left as it is."""
    emit = _emitter(ctx)
    interrupt = ctx.state.get("interrupt") if runs_on else None
    hits = interrupt.hits if interrupt else 0
    def taken():
        if ctx.cancel.is_set():
            stop()
            raise subprocess.TimeoutExpired(command, timeout)
        return interrupt and (interrupt.held or interrupt.hits != hits)

    chunks: list[bytes] = []
    stopped = threading.Event()
    decode = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def pump() -> None:
        for raw in iter(lambda: proc.stdout.read1(65536), b""):
            chunks.append(raw)
            if emit:
                emit(decode.decode(raw))

    def stop() -> None:
        stopped.set()
        kill()

    if emit:
        emit("", {"command": command})
    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    call = _stoppable(ctx, stop)
    started = time.monotonic()
    try:
        if stdin:
            try:
                proc.stdin.write(stdin)
                proc.stdin.close()
            except OSError:
                pass
        if sandboxed:                   # the job ends what the command left running, so wait first
            if not _ended(lambda s: _gone(proc, s), timeout, taken):
                if taken and taken():
                    raise RunsOn(chunks, reader, started)
                raise subprocess.TimeoutExpired(command, timeout)
            reader.join(10)
        else:                           # communicate(): the output's end, then the process
            if not _ended(lambda s: reader.join(s) or not reader.is_alive(), timeout, taken):
                if taken and taken():
                    raise RunsOn(chunks, reader, started)
                raise subprocess.TimeoutExpired(command, timeout)
            if not _ended(lambda s: _gone(proc, s), max(0., timeout - (time.monotonic() - started)), taken):
                if taken():
                    raise RunsOn(chunks, reader, started)
                raise subprocess.TimeoutExpired(command, timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        if not stopped.is_set():
            kill()
        reader.join(10)
        code = None
    finally:
        _unstoppable(ctx, call)
    if emit:
        emit("", {"done": True, "code": None if stopped.is_set() else code,
                  "seconds": round(time.monotonic() - started, 1), "stopped": stopped.is_set()})
    return code, b"".join(chunks), stopped.is_set()


def _gone(proc, seconds: float) -> bool:
    try:
        proc.wait(seconds)
    except subprocess.TimeoutExpired:
        return False
    return True


def _stopped(output: str, data: dict) -> ToolResult:
    return ToolResult(f"{STOPPED}: the command was ended before it finished. Output so far:\n{output}",
                      uncertain=True, data={**data, "exit": None, "stopped": True})


# ------------------------------------------------------------------ in the foreground

def _admin_run(command: str, ctx: Context, timeout: int) -> ToolResult:
    """Through the administrator helper (cuse/elevated.py), after the gate's yes. The helper is
    started once a session; Windows asks the owner, who clicks; nothing here touches that prompt."""
    from .. import elevated, policy
    try:
        locks = policy.read_org()[1]
    except policy.PolicyError:
        locks = {"admin_helper": False}
    helper = ctx.state.get("admin_helper")
    if helper is None:
        helper = ctx.state["admin_helper"] = elevated.Helper(ctx.session.dir, getattr(ctx, "config", None))
    why = helper.start(ctx.state, ctx.depth, locks, mode=getattr(getattr(ctx, "config", None), "mode", ""), ctx=ctx)
    if why:
        return ToolResult(f"Not run as administrator: {why}.", ok=False)
    if ctx.cancel.is_set():
        return ToolResult("Stopped before launch.", cancelled=True)
    got = helper.run(command, str(ctx.workdir), timeout or _limit(ctx, "elevated.timeout"))
    text = str(got.get("text") or got.get("output") or "")
    code = got.get("exit")
    return ToolResult((f"exit {code} (as administrator)\n" if code is not None else "") + (text or "(printed nothing)"),
                      ok=bool(got.get("ok", code == 0)), data={"exit": code, "admin": True})


def _run(args: dict, ctx: Context, forced: str = "") -> ToolResult:
    """shell_run's body; bash_run is the same with the shell fixed to Git bash."""
    command, shell = (args.get("command") or "").strip(), forced or (args.get("shell") or "").strip().lower()
    if ctx.cancel.is_set():
        return ToolResult("Stopped before launch.", cancelled=True)
    if args.get("admin") is True:
        return _admin_run(command, ctx, int(args.get("timeout") or 0))
    if not WINDOWS and not shell:
        shell = "bash"
    if shell not in SHELLS:
        return ToolResult(f"shell is {shell!r}: use {' or '.join(SHELLS)}.", ok=False)
    if not command:
        return ToolResult("command is empty.", ok=False)
    timeout = min(int(args.get("timeout") or 0) or _limit(ctx, "shell.default_timeout"), _limit(ctx, "shell.max_timeout"))
    outside = _sandboxed(ctx) and _approved_outside(ctx)
    if _sandboxed(ctx) and not outside:
        why = _sandbox_refusal(shell, ctx)
        if why:
            return ToolResult(why, ok=False, data={"sandboxed": True})
        if args.get("background"):
            return _start(command, shell, ctx)
        return _run_sandboxed(command, shell, ctx, timeout)
    if args.get("background"):
        return _start(command, shell, ctx, outside=outside)
    from agent.shell import _clean
    started = time.perf_counter()
    try:
        argv, stdin = _argv(shell, command)
    except RuntimeError:                # as agent.shell.execute says it
        said = "bash is not installed (Git for Windows)" if WINDOWS else "bash is not installed"
        return ToolResult(f"exit 127\n{said}", ok=False, changed=None,
                          data={"exit": 127, "launch_failed": True, "seconds": 0.0, **({"sandboxed": False} if outside else {})})
    if ctx.cancel.is_set():
        return ToolResult("Stopped before launch.", cancelled=True)
    proc = subprocess.Popen(argv, cwd=str(ctx.workdir), stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **_detached())
    try:
        code, out, stopped = _follow(proc, ctx, command, timeout, lambda: _kill_tree(proc.pid), stdin=stdin, runs_on=True)
    except RunsOn as e:
        return _runs_on(e, proc, command, shell, ctx, {"sandboxed": False} if outside else {})
    seconds = time.perf_counter() - started
    output = cut(clean(_clean(out.decode("utf-8", errors="replace"))), ctx) or "(printed nothing)"
    data = {"exit": code, "seconds": round(seconds, 1), **({"sandboxed": False} if outside else {})}
    if stopped:
        return _stopped(output, data)
    if code is None:
        return ToolResult(f"stopped after {timeout} s: the command was still running and was killed. "
                          f"Output so far:\n{output}\nFor a long or endless command use background=true "
                          f"and read it with shell_output, or give a larger timeout.", uncertain=True, data=data)
    return ToolResult(f"exit {code}\n{output}", ok=code == 0, changed=None, data=data)


@safe("Check the command and the shell.")
def shell_run(args: dict, ctx: Context) -> ToolResult:
    return _run(args, ctx)


def bash_available() -> bool:
    """Git Bash (never WSL's bash) is installed; off Windows, the system's bash."""
    from agent.shell import bash_exe
    return bash_exe() is not None


@safe("Check the command; bash_run needs Git for Windows.")
def bash_run(args: dict, ctx: Context) -> ToolResult:
    return _run(args, ctx, "bash")


# ------------------------------------------------------------------ in the sandbox (docs/designs/sandbox.md)

SANDBOX_PRELUDE = ("$null = New-PSDrive -Name work -PSProvider FileSystem -Scope Global "
                   "-Root ([Environment]::CurrentDirectory); Set-Location work:\\\n")


def _sandboxed(ctx: Context) -> bool:
    from .. import sandbox
    return bool(sandbox.mode_for(ctx))


def _docker(ctx: Context) -> bool:
    from .. import sandbox
    return sandbox.mode_for(ctx) == "docker"


def _approved_outside(ctx: Context) -> bool:
    """The person said yes to `outside_sandbox` for this very call (the loop's gate_last)."""
    last = ctx.state.get("gate_last") or {}
    return last.get("tool") in SHELL_TOOLS and bool(last.get("outside_sandbox"))


def _network(ctx: Context) -> bool:
    """The gate judged this call a registry install or a fetch (the loop's gate_last)."""
    last = ctx.state.get("gate_last") or {}
    return last.get("tool") in SHELL_TOOLS and bool(last.get("network"))


def _sandbox_refusal(shell: str, ctx: Context) -> str:
    """Why a command may not run with the sandbox on, or "". Fails closed."""
    if _docker(ctx):                        # sandbox.md, Docker: a Linux container runs bash
        if shell != "bash":
            return "only bash runs in the Docker sandbox; use bash."
        from ..sandbox import docker
        why = docker.mount_refused(ctx.workdir, ctx.config) or docker.image_refused(docker.image(ctx.config))
        return f"the Docker sandbox cannot run here, so the command was not run: {why}" if why else ""
    if not WINDOWS and shell != "bash":     # the gate judged the text as this shell; never run it as another
        return f"only bash runs in the sandbox here, not {shell}; use bash."
    if shell == "bash" and WINDOWS:
        return ("bash cannot run in the sandbox yet; it runs only outside it, with the person's yes. "
                "Use powershell.")
    from .. import sandbox
    ok, why = sandbox.available()
    if not ok:
        return f"the sandbox is on but cannot run here, so the command was not run: {why}"
    try:
        _sandbox_folders(ctx)
    except Exception as e:
        return f"the sandbox could not be prepared, so the command was not run: {e}"
    return ""


def _sandbox_folders(ctx: Context) -> Path:
    """The run's sandbox temp folder; on first use it and the working folder are granted M,
    taken back in close()."""
    box = ctx.state.get("sandbox")
    if box is None:
        from .. import sandbox
        base = getattr(ctx.session, "dir", None)
        tmp = Path(base) / "sandbox-tmp" if base else Path(tempfile.mkdtemp(prefix="cuse-sbx-"))
        tmp.mkdir(parents=True, exist_ok=True)
        box = {"tmp": tmp, "granted": []}
        ctx.state["sandbox"] = box
        for folder in (Path(ctx.workdir), tmp):
            sandbox.box(ctx).grant(folder, "M", ctx.config)
            box["granted"].append(folder)
    return box["tmp"]


def _sandbox_start(command: str, shell: str, ctx: Context):
    from .. import sandbox
    if _docker(ctx):                        # one throwaway container; only the working folder mounted
        from ..sandbox import docker
        base = getattr(ctx.session, "dir", None)
        return docker.start(command, ctx.workdir, ctx.config, tmp=Path(base) / "sandbox-tmp" if base else None)
    if not WINDOWS:                     # Linux: bash inside bubblewrap, the command on stdin
        argv, stdin = ["bash", "-s"], command.encode("utf-8")
        tmp = _sandbox_folders(ctx)
        return sandbox.box(ctx).run(argv, str(ctx.workdir), tmp=tmp, network=_network(ctx), stdin=stdin)
    # PowerShell checks every folder above its location by listing it, which the container may
    # not, and falls back to C:\. A drive rooted at the working folder needs no listing above it.
    argv, stdin = _argv(shell, SANDBOX_PRELUDE + command)
    argv[0] = os.environ.get("SystemRoot", r"C:\Windows") + r"\System32\WindowsPowerShell\v1.0\powershell.exe"
    # The network is on only when the gate judged the call a registry install or a fetch.
    tmp = _sandbox_folders(ctx)
    return sandbox.box(ctx).run(subprocess.list2cmdline(argv), str(ctx.workdir), tmp=tmp,
                                network=_network(ctx), stdin=stdin)


def _run_sandboxed(command: str, shell: str, ctx: Context, timeout: int) -> ToolResult:
    from agent.shell import _clean
    started = time.perf_counter()
    if ctx.cancel.is_set():
        return ToolResult("Stopped before launch.", cancelled=True)
    try:
        proc = _sandbox_start(command, shell, ctx)
    except OSError as e:
        return ToolResult(f"the sandbox could not start the command: {e}", ok=False, data={"sandboxed": True})
    # proc.kill() ends the whole job: the command and all it started.
    try:
        code, out, stopped = _follow(proc, ctx, command, timeout, proc.kill, sandboxed=True, runs_on=True)
    except RunsOn as e:
        return _runs_on(e, proc, command, shell, ctx, {"sandboxed": True})
    seconds = time.perf_counter() - started
    output = cut(clean(_clean(out.decode("utf-8", errors="replace"))), ctx) or "(printed nothing)"
    from .. import sandbox as _sb
    data = {"exit": code, "seconds": round(seconds, 1), "sandboxed": True, "sandbox": _sb.mode_for(ctx)}
    if stopped:
        return _stopped(output, data)
    if code is None:
        return ToolResult(f"stopped after {timeout} s: the command was still running and was killed. "
                          f"Output so far:\n{output}\nFor a long or endless command use background=true "
                          f"and read it with shell_output, or give a larger timeout.", uncertain=True, data=data)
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

    def __init__(self, id: str, command: str, shell: str, cwd: str, proc=None, emit=None, on_end=None,
                 followed: RunsOn | None = None):
        self.id, self.command, self.shell = id, command, shell
        self.emit, self.on_end, self.stopped = emit, on_end, False
        self.started = followed.started if followed else time.monotonic()
        self.lock = threading.Lock()
        self.read_upto = 0
        self.finished = threading.Event()
        self.callbacks = []
        self.decode = codecs.getincrementaldecoder("utf-8")(errors="replace")
        if followed:                    # a command of the foreground: _follow's reader goes on filling its chunks
            self.proc, self.chunks = proc, followed.chunks
            threading.Thread(target=lambda: (followed.reader.join(), self._end()), daemon=True).start()
            return
        if proc is not None:            # started in the sandbox
            self.proc = proc
        else:
            argv, stdin = _argv(shell, command)
            self.proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **_detached())
            if stdin:
                self.proc.stdin.write(stdin)
                self.proc.stdin.close()
        self.chunks: list[bytes] = []
        if emit:                        # the person's view: one block for this command, kept open
            emit("", {"command": command, "background": True})
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        decode = codecs.getincrementaldecoder("utf-8")(errors="replace")
        for raw in iter(lambda: self.proc.stdout.read1(4096), b""):
            self.chunks.append(raw)
            if self.emit:
                self.emit(decode.decode(raw))
        self._end()

    def when_done(self, callback):
        with self.lock:
            if not self.finished.is_set():
                self.callbacks.append(callback)
                return
        callback()

    def _end(self) -> None:
        # EOF alone need not mean the process has exited.
        self.proc.wait()
        with self.lock:
            self.finished.set()
            callbacks, self.callbacks = self.callbacks, []
        for callback in callbacks:
            try:
                callback()
            except Exception:
                # A failed settlement remains reserved. Other callbacks must still release resources.
                continue
        if self.on_end:
            self.on_end()
        if self.emit:
            try:
                code = self.proc.wait(5)
            except Exception:
                code = self.proc.poll()
            self.emit("", {"done": True, "code": None if self.stopped else code,
                           "seconds": round(time.monotonic() - self.started, 1), "stopped": self.stopped})

    def stop_by_person(self) -> None:
        self.stopped = True
        self.stop()

    def new_output(self) -> str:
        with self.lock:                 # two reads at once: each piece goes to one of them
            new = self.chunks[self.read_upto:]
            self.read_upto += len(new)
            return self.decode.decode(b"".join(new))

    def stop(self) -> None:
        if self.proc.poll() is None:
            if getattr(self.proc, "sandboxed", False):
                self.proc.kill()        # its job: the command and all it started
            else:
                _kill_tree(self.proc.pid)


def _runs_on(followed: RunsOn, proc, command: str, shell: str, ctx: Context, data: dict) -> ToolResult:
    """The result of a foreground command the person took the PC from: a background command from here on."""
    from agent.shell import _clean
    from .. import processes
    shells = ctx.state.setdefault("shells", {})
    call = ctx.state.get("call_id") or ""
    id = f"bg{len(shells) + 1}"
    job = shells[id] = Background(id, command, shell, str(ctx.workdir), proc=proc, emit=_emitter(ctx),
                                  on_end=lambda: _unstoppable(ctx, call), followed=followed)
    processes.register(ctx, proc.pid, command, "shell")
    runs = proc.poll() is None
    if runs:
        _stoppable(ctx, job.stop_by_person)
        if not followed.reader.is_alive():
            _unstoppable(ctx, call)             # it ended just before: on_end has been called
    how = "it is still running" if runs else "it has ended, but something it started still holds its output, so it is kept"
    said = cut(clean(_clean(job.new_output())), ctx) or "(nothing yet)"
    return ToolResult(f"The person took the PC, so this command is no longer waited for: {how}, in the "
                      f"background as {id}. Read the rest with shell_output(\"{id}\"). Output so far:\n{said}",
                      data={"id": id, "pid": proc.pid, **data})


def _start(command: str, shell: str, ctx: Context, outside: bool = False) -> ToolResult:
    shells = ctx.state.setdefault("shells", {})
    id = f"bg{len(shells) + 1}"
    sandboxed = _sandboxed(ctx) and not outside
    call = ctx.state.get("call_id") or ""
    watch = {"emit": _emitter(ctx), "on_end": lambda: _unstoppable(ctx, call)}
    if ctx.cancel.is_set():
        return ToolResult("Stopped before launch.", cancelled=True)
    if sandboxed:
        try:
            job = Background(id, command, shell, str(ctx.workdir), proc=_sandbox_start(command, shell, ctx), **watch)
        except OSError as e:
            return ToolResult(f"the sandbox could not start the command: {e}", ok=False, data={"sandboxed": True})
    else:
        job = Background(id, command, shell, str(ctx.workdir), **watch)
    shells[id] = job
    from .. import processes
    processes.register(ctx, job.proc.pid, command, "shell")
    if job.proc.poll() is None:
        _stoppable(ctx, job.stop_by_person)
    if ctx.cancel.is_set():
        job.stop_by_person()
    job.finished.wait(.5)       # report early failures immediately
    first = clean(job.new_output())
    state = "still running" if job.proc.poll() is None else f"already ended, exit {job.proc.returncode}"
    return ToolResult(f"started in the background as {id} ({state}). Read its output with "
                      f"shell_output(\"{id}\")." + (f"\nFirst output:\n{cut(first, ctx)}" if first else ""),
                      data={"id": id, "pid": job.proc.pid, **({"sandboxed": True} if sandboxed else
                                                              {"sandboxed": False} if outside else {})})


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
    new = cut(clean(job.new_output()), ctx) or "(nothing new)"
    state = ("still running" if code is None else f"{STOPPED}, exit {code}" if getattr(job, "stopped", False)
             else f"ended, exit {code}")
    return ToolResult(f"{id} {state}. New output:\n{new}", ok=code in (None, 0), data={"exit": code})


def close(ctx: Context) -> None:
    """Stop every background command and terminal this run started that is still running."""
    from .terminal import close_all
    close_all(ctx)
    for job in ctx.state.get("shells", {}).values():
        try:
            job.stop()
        except Exception:
            pass
    box = ctx.state.pop("sandbox", None)
    if box:                             # take back the grants of this run, then its temp folder
        from .. import sandbox
        for folder in box["granted"]:
            try:
                sandbox.box(ctx).revoke(folder)
            except Exception:
                pass
        shutil.rmtree(box["tmp"], ignore_errors=True)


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
        "background": {"type": "boolean", "description": "true: start it and return an id at once."},
        "admin": {"type": "boolean", "description": "true: run as administrator through the helper, only when "
                  "the person allowed administrator commands for this task; otherwise leave it out."}},
        optional=("admin",)),
    run=shell_run, toolset="shell", effect="exec", facts=shell_facts))

register(Tool(
    name="bash_run",
    description="Run one command in Git bash (Git for Windows) and get its exit code and output. Same as "
                "shell_run with shell=bash: commands start in the working folder, and background=true "
                "with shell_output reads a long one. Paths are /c/Users/... style or C:/... .",
    parameters=params({
        "command": {"type": "string", "description": "The command; a pipeline or a few joined with ; is one."},
        "timeout": {"type": "integer", "description": f"Seconds before it is killed; 0 = {DEFAULT_TIMEOUT}, "
                                                      f"at most {MAX_TIMEOUT}. Ignored in the background."},
        "background": {"type": "boolean", "description": "true: start it and return an id at once."}}),
    run=bash_run, toolset="shell", effect="exec", available=bash_available,
    facts=lambda args, ctx: {**shell_facts({"command": args.get("command", "")}, ctx), "shell": "bash"}))

register(Tool(
    name="shell_output",
    description="The new output of a command started with shell_run background=true, and whether it "
                "is still running.",
    parameters=params({"id": {"type": "string", "description": "The id shell_run gave, e.g. bg1."}}),
    run=shell_output, toolset="shell", effect="read"))
