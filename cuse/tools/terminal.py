"""Terminals that stay open: one long-lived shell the agent writes to (docs/designs/terminals.md).

Each command is sent as one line that runs it in the shell's own scope, then prints a marker
with this terminal's random word, the status and the folder; that is how the end of a command
is seen. A command still running at the end of the wait leaves the terminal busy, and the next
send is typed into that program. A pipe, not a pseudo-terminal. Every process is stopped by its
own process id; close_all(ctx) ends a run's terminals.
"""
from __future__ import annotations

import base64
import codecs
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path

from .. import limits, platform_paths
from ..types import Context, Tool, ToolResult
from .registry import params, register
from .shell import SHELLS, WINDOWS, _detached, _kill_tree, clean, cut

UNKNOWN_FOLDER = "cuse-unknown-folder"     # where a busy terminal's text is judged (terminals.md)
PS_START = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'; "
            "$ErrorView = 'CategoryView'")


def _argv(shell: str) -> list[str]:
    if shell == "powershell":
        # Not -NonInteractive: Read-Host and confirmation prompts read the next send.
        return ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"]
    from agent.shell import bash_exe
    exe = bash_exe() if WINDOWS else "bash"
    if exe is None:
        raise RuntimeError("bash is not installed (Git for Windows); use powershell")
    return [exe, "-s"]


def command_line(shell: str, command: str, nonce: str, cwd: str = "") -> str:
    """One line that goes to `cwd`, runs `command` (any number of lines) in the shell's own scope,
    then prints the marker: `<nonce> <status> <folder>` on a line of its own. `cwd` is the folder
    the gate judged the command in, so a folder the shell only claims to be in (a command can
    print a fake marker) never decides where a command runs; when it cannot be entered, the
    command does not run."""
    b64 = base64.b64encode(command.encode("utf-8")).decode("ascii")
    if shell == "powershell":
        go = f"Set-Location -LiteralPath '{cwd.replace(chr(39), chr(39) * 2)}' -ErrorAction Stop; " if cwd else ""
        # try {} is no new scope, so the command's variables stay. $? after the dot-source misses
        # a non-terminating error, so the error count and the native exit code are compared too.
        return (f"$__cuse_e = $Error.Count; $global:LASTEXITCODE = 0; $__cuse_ok = $false; try {{ {go}"
                f". ([ScriptBlock]::Create([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}'))))"
                f"; $__cuse_ok = $? -and $Error.Count -eq $__cuse_e -and $LASTEXITCODE -eq 0 }} "
                f"catch {{ [Console]::Out.WriteLine($_.ToString()) }}; "
                f"[Console]::Out.WriteLine(''); "
                f"[Console]::Out.WriteLine('{nonce} ' + [int](-not $__cuse_ok) + ' ' + (Get-Location).Path)\n")
    go = ""
    if cwd:
        quoted = cwd.replace("\\", "/").replace("'", "'\\''")
        go = f"cd -- '{quoted}' && "
    return (f"{go}eval \"$(printf %s '{b64}' | base64 -d)\"; "
            f"printf '\\n%s %s %s\\n' '{nonce}' \"$?\" \"$PWD\"\n")


def windows_path(path: str) -> str:
    """Git bash's /d/x as D:\\x; anything else as it is."""
    m = re.match(r"^/([a-zA-Z])(?:/(.*))?$", path)
    if WINDOWS and m:
        return f"{m.group(1).upper()}:\\" + (m.group(2) or "").replace("/", "\\")
    return path


class Changed(Exception):
    """The terminal's state moved between the gate's check and the send."""


class Terminal:
    def __init__(self, id: str, shell: str, cwd: str, argv: list[str] | None = None):
        self.id, self.shell, self.cwd = id, shell, str(cwd)
        self.nonce = "__cuse_" + secrets.token_hex(8)
        self.proc = subprocess.Popen(argv or _argv(shell), cwd=self.cwd, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **_detached())
        self.done_text, self.partial, self.read_upto = "", "", 0
        self.busy, self.status, self.closed = False, None, False
        self.judged: set = set()            # (busy, folder) the gate saw since the last send
        self.cond = threading.Condition()
        self.callbacks = []
        threading.Thread(target=self._pump, daemon=True).start()

    # -- output
    def _pump(self) -> None:
        decode = codecs.getincrementaldecoder("utf-8")(errors="replace")
        try:
            for raw in iter(lambda: self.proc.stdout.read1(4096), b""):
                self._take(decode.decode(raw))
        finally:
            with self.cond:
                self._complete()

    def when_done(self, callback):
        with self.cond:
            if self.busy:
                self.callbacks.append(callback)
            else:
                callback()

    def _complete(self):
        self.busy = False
        callbacks, self.callbacks = self.callbacks, []
        for callback in callbacks:
            try:
                callback()
            except Exception:
                # A lost receipt must not prevent the remaining lease releases.
                continue
        self.cond.notify_all()

    def _take(self, text: str) -> None:
        with self.cond:
            self.partial += text.replace("\r\n", "\n")
            while "\n" in self.partial:
                line, self.partial = self.partial.split("\n", 1)
                if line.startswith(self.nonce + " "):
                    _, status, folder = (line.rstrip("\r").split(" ", 2) + ["", ""])[:3]
                    self.status = int(status) if status.lstrip("-").isdigit() else None
                    if folder:
                        self.cwd = windows_path(folder.strip())
                    self._complete()
                else:
                    self.done_text += line + "\n"
            self.cond.notify_all()

    def text(self) -> str:
        with self.cond:
            partial = self.partial.split(self.nonce, 1)[0]
            return self.done_text + partial

    def new_output(self) -> str:
        all_text = self.text()
        new, self.read_upto = all_text[self.read_upto:], len(all_text)
        return new

    # -- input
    def send(self, text: str, judged: set | None = None) -> str:
        """"command" when it went to the prompt, "input" when typed into a running program.
        `judged`: the (busy, folder) states the gate saw for this call; Changed when the terminal
        is no longer in exactly that one (a marker came in between)."""
        if self.proc.poll() is not None:
            raise RuntimeError(f"the terminal's shell has ended (exit {self.proc.returncode})")
        with self.cond:
            if judged is not None and judged != {(self.busy, self.cwd)}:
                raise Changed()
            to_program = self.busy
            line = (text.rstrip("\n") + "\n" if to_program
                    else command_line(self.shell, text, self.nonce, self.cwd))
            self.busy = True
            if not to_program:
                self.status = None
        self.proc.stdin.write(line.encode("utf-8"))
        self.proc.stdin.flush()
        return "input" if to_program else "command"

    def wait(self, seconds: float, cancel=None) -> bool:
        """True when the command finished (or the shell ended) within `seconds`."""
        deadline = time.monotonic() + seconds
        with self.cond:
            while self.busy and self.proc.poll() is None:
                left = deadline - time.monotonic()
                if left <= 0 or cancel and cancel.is_set():
                    return False
                self.cond.wait(min(.1, left) if cancel else left)
            return True

    def close(self, ctx=None) -> None:
        self.closed = True
        if ctx is not None:                 # the run's list of processes it started says so too
            for e in ctx.state.get("started_pids") or []:
                if isinstance(e, dict) and e.get("pid") == self.proc.pid and e.get("state") == "running":
                    e["state"] = "stopped"
        if self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            _kill_tree(self.proc.pid)


# ---------------------------------------------------------------- the tools

def _terminals(ctx: Context) -> dict:
    return ctx.state.setdefault("terminals", {})


def _find(args: dict, ctx: Context):
    id = str(args.get("id") or "").strip()
    term = _terminals(ctx).get(id)
    if term is None or term.closed:
        open_ids = ", ".join(k for k, t in _terminals(ctx).items() if not t.closed) or "none"
        return None, ToolResult(f"no open terminal {id!r} in this run (open: {open_ids}); terminal_open makes one.",
                                ok=False)
    return term, None


def _wait_seconds(args: dict, ctx: Context) -> float:
    asked = args.get("wait")
    most = float(limits.get(ctx.config, "terminal.max_wait"))
    if isinstance(asked, (int, float)) and not isinstance(asked, bool) and asked >= 0:
        return min(float(asked), most)
    return min(float(limits.get(ctx.config, "terminal.wait_seconds")), most)


def _report(term: Terminal, finished: bool, ctx: Context) -> ToolResult:
    out = cut(clean(term.new_output()), ctx) or "(printed nothing)"
    if term.proc.poll() is not None:
        return ToolResult(f"{term.id}: the shell ended (exit {term.proc.returncode}).\n{out}", ok=False,
                          data={"id": term.id, "ended": term.proc.returncode})
    if finished:
        status = "ok" if term.status == 0 else f"exit {term.status}" if term.status is not None else "done"
        return ToolResult(f"{term.id} [{status}] in {term.cwd}\n{out}", ok=term.status in (0, None),
                          data={"id": term.id, "exit": term.status, "cwd": term.cwd})
    return ToolResult(f"{term.id} is still running (a server, or a program waiting for input). Output so far:\n"
                      f"{out}\nThe next terminal_send is typed into that program; terminal_read waits for more; "
                      f"terminal_close stops it.", data={"id": term.id, "busy": True, "cwd": term.cwd})


def terminal_open(args: dict, ctx: Context) -> ToolResult:
    shell = str(args.get("shell") or ("powershell" if WINDOWS else "bash")).strip().lower()
    if shell not in SHELLS:
        return ToolResult(f"shell is {shell!r}: use {' or '.join(SHELLS)}.", ok=False)
    terms = _terminals(ctx)
    live = [t for t in terms.values() if not t.closed and t.proc.poll() is None]
    most = int(limits.get(ctx.config, "terminal.most"))
    if most and len(live) >= most:
        return ToolResult(f"{len(live)} terminals are open (the limit is {most}); close one with terminal_close.",
                          ok=False)
    id = f"t{len(terms) + 1}"
    if ctx.cancel.is_set():
        return ToolResult("Stopped before launch.", cancelled=True)
    try:
        term = Terminal(id, shell, str(Path(ctx.workdir).resolve()))
    except (OSError, RuntimeError) as e:
        return ToolResult(f"the terminal could not start: {e}", ok=False)
    terms[id] = term
    from .. import processes
    processes.register(ctx, term.proc.pid, f"terminal {id} ({shell})", "shell")
    if shell == "powershell":
        term.send(PS_START)
        if not term.wait(15, ctx.cancel):
            term.close(ctx)
            return ToolResult("Terminal initialization did not finish.", ok=False)
        term.new_output()
    return ToolResult(f"opened {id} ({shell}) in {term.cwd}. Send commands with terminal_send; state such as the "
                      f"folder and variables stays between them.", data={"id": id, "pid": term.proc.pid})


def terminal_send(args: dict, ctx: Context) -> ToolResult:
    term, fail = _find(args, ctx)
    if fail:
        return fail
    text = str(args.get("text") or "")
    if not text.strip() and not term.busy:
        return ToolResult("text is empty.", ok=False)
    term.new_output()                       # what came before this send was the last read's
    judged, term.judged = term.judged or None, set()    # None: no gate looked (a direct call)
    if ctx.cancel.is_set():
        return ToolResult("Stopped before terminal input.", cancelled=True)
    try:
        term.send(text, judged)
    except Changed:
        return ToolResult(f"{term.id} changed while this was being checked (a command finished or the folder "
                          f"changed), so nothing was sent. Read it with terminal_read and send again.", ok=False)
    except (OSError, RuntimeError) as e:
        return ToolResult(f"{term.id}: {e}", ok=False, uncertain=isinstance(e, OSError))
    return _report(term, term.wait(_wait_seconds(args, ctx), ctx.cancel), ctx)


def terminal_read(args: dict, ctx: Context) -> ToolResult:
    term, fail = _find(args, ctx)
    if fail:
        return fail
    finished = term.wait(_wait_seconds(args, ctx), ctx.cancel) if term.busy else True
    return _report(term, finished, ctx)


def terminal_close(args: dict, ctx: Context) -> ToolResult:
    term, fail = _find(args, ctx)
    if fail:
        return fail
    last = clean(term.new_output())
    term.close(ctx)
    return ToolResult(f"closed {term.id}." + (f" Last output:\n{cut(last, ctx)}" if last else ""))


def close_all(ctx: Context) -> None:
    for term in list((ctx.state.get("terminals") or {}).values()):
        try:
            term.close(ctx)
        except Exception:
            pass


def send_facts(args: dict, ctx: Context) -> dict:
    """terminals.md, the gate: the text as a command, in the folder the shell is in now."""
    term = (ctx.state.get("terminals") or {}).get(str(args.get("id") or "").strip())
    shell = term.shell if term else ("powershell" if WINDOWS else "bash")
    cwd = term.cwd if term else str(ctx.workdir)
    if term is not None and term.busy:
        # A program is running: the text may be its input, or a line the shell runs later in a
        # folder that program left it in. The folder is unknown, so relative paths are judged as
        # outside the working folder (review, 8 Dec).
        cwd = str(Path(platform_paths.resolved(ctx.workdir).anchor) / UNKNOWN_FOLDER)
    facts = {"command": str(args.get("text") or ""), "shell": shell, "cwd": cwd}
    if term is not None:                    # what the gate saw; terminal_send sends only into the same
        term.judged.add((term.busy, term.cwd))
    if term is not None and term.busy and limits.get(ctx.config, "terminal.ask_program_input"):
        facts.update(kind="program_input", why=f"it types into the program running in terminal {term.id}")
    from .. import sandbox
    if sandbox.mode_for(ctx):
        facts["unsandboxed"] = True
    return facts


register(Tool(
    name="terminal_open",
    description="Open a terminal that stays open (PowerShell, or bash) in the working folder: the folder, "
                "variables and an activated environment stay between commands, and a program that asks "
                "for input can be answered. Returns an id.",
    parameters=params({"shell": {"type": "string", "enum": list(SHELLS),
                                 "description": "powershell (default on Windows) or bash."}}, optional=("shell",)),
    run=terminal_open, toolset="terminal", effect="act"))

register(Tool(
    name="terminal_send",
    description="Send a command to an open terminal and get its output, status and folder. When a command "
                "is still running there (a program waiting for input), the text is typed into it instead.",
    parameters=params({"id": {"type": "string", "description": "The terminal's id, e.g. t1."},
                       "text": {"type": "string", "description": "The command (several lines are one script), "
                                                                 "or the input line for a running program."},
                       "wait": {"type": "number", "description": "Seconds to wait for it to finish "
                                                                 "(default 10)."}},
                      optional=("wait",)),
    run=terminal_send, toolset="terminal", effect="exec", facts=send_facts))

register(Tool(
    name="terminal_read",
    description="The new output of an open terminal; waits up to `wait` seconds for a running command.",
    parameters=params({"id": {"type": "string", "description": "The terminal's id."},
                       "wait": {"type": "number", "description": "Seconds to wait (default 10)."}},
                      optional=("wait",)),
    run=terminal_read, toolset="terminal", effect="read"))

register(Tool(
    name="terminal_close",
    description="Close an open terminal and stop everything running in it.",
    parameters=params({"id": {"type": "string", "description": "The terminal's id."}}),
    run=terminal_close, toolset="terminal", effect="act"))
