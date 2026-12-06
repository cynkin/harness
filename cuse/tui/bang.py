"""`!command`: the person runs a shell command from the input line (docs/designs/cli-site-design.md,
"Shell lines").

It is the person's own command, typed by them, so it runs as they typed it, in the working folder:
in Git's bash when it is installed (on Windows; elsewhere the system's bash), else PowerShell. The
output is shown in the log and attached to the next message, so the agent reads it; during a run
it goes to the agent at once, as a note. Ctrl+C stops the command (its process tree, by id).
"""
from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

TIMEOUT = 600                    # seconds a command may run before it is stopped
MODEL_CHARS = 8000               # the output the agent gets: its end, which says the most
SHOWN_LINES = 20                 # the lines the log shows


@dataclass
class Result:
    command: str
    shell: str
    code: int | None             # None: stopped (Ctrl+C or the time limit)
    output: str
    seconds: float

    def for_model(self) -> str:
        out = self.output
        if len(out) > MODEL_CHARS:
            out = "[…cut…]\n" + out[-MODEL_CHARS:]
        ended = "stopped" if self.code is None else f"exit code {self.code}"
        return f"$ {self.command}\n{out}\n({self.shell}, {ended})"

    def tail(self, lines: int = SHOWN_LINES) -> tuple[list[str], int]:
        """The last lines to show, and how many were left out above them."""
        rows = self.output.splitlines()
        return rows[-lines:], max(0, len(rows) - lines)


def which_shell() -> str:
    try:
        from agent.shell import bash_exe
        if bash_exe() is not None:
            return "bash"
    except Exception:
        pass
    return "powershell" if os.name == "nt" else "bash"


def _wait(proc, stdin, timeout: float, stop) -> tuple:
    """proc.communicate, but given up when `stop` (a threading.Event) is set: the full-screen
    window runs the command off the main thread, where Ctrl+C does not reach."""
    if stop is None:
        return proc.communicate(stdin, timeout=timeout)
    deadline = time.monotonic() + timeout
    while True:
        try:
            return proc.communicate(stdin, timeout=0.2)
        except subprocess.TimeoutExpired:
            stdin = None                       # sent once; a second communicate may not send it
            if stop.is_set():
                raise KeyboardInterrupt
            if time.monotonic() > deadline:
                raise


def run(command: str, cwd: Path, timeout: float = TIMEOUT, stop=None) -> Result:
    from ..tools.shell import _argv, _kill_tree, clean
    shell = which_shell()
    start = time.monotonic()
    try:
        argv, stdin = _argv(shell, command)
    except RuntimeError as e:
        return Result(command, shell, 1, str(e), 0.0)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.Popen(argv, cwd=str(cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, creationflags=flags)
    except OSError as e:
        return Result(command, shell, 1, f"could not start {shell}: {e}", 0.0)
    try:
        out, _ = _wait(proc, stdin, timeout, stop)
        code = proc.returncode
    except (KeyboardInterrupt, subprocess.TimeoutExpired):
        _kill_tree(proc.pid)
        try:
            out, _ = proc.communicate(timeout=5)
        except Exception:
            out = b""
        code = None
    text = clean((out or b"").decode("utf-8", errors="replace"))
    return Result(command, shell, code, text, time.monotonic() - start)


def attach(text: str, results: list[Result]) -> str:
    """The message with the shell outputs the person ran before it, for the agent."""
    if not results:
        return text
    blocks = "\n\n".join(r.for_model() for r in results)
    return f"{text}\n\n[Shell output I ran before this message]\n{blocks}"
