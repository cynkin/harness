"""The administrator helper (docs/designs/bridge.md, section 4, tick B).

    The owner read this file and switched it on (21 Nov 2026). shell_run(admin=true) calls it.

When the owner has ticked "Allow administrator commands in this session" and a step first needs
administrator rights, cuse starts this helper. Windows shows its own prompt once; the owner
clicks Yes; nothing here clicks, hides or avoids that prompt. The helper then runs commands for
that session only.

What keeps it narrow:
  * it is started from the installed program's own files, never from the working folder;
  * it listens on a pipe with a random name, takes one client, checks that client is the cuse
    process that started it (its process id), and speaks only after a shared-key handshake;
  * every command is checked again here against the gate's never-allowed table, so a parent
    that was fooled still cannot format a disk or reach the credential stores;
  * it writes each command, before running it, to a log only an administrator can change
    (%ProgramData%\\cuse\\admin-log.jsonl), each line carrying the hash of the one before;
  * it ends when the parent goes, after IDLE seconds without a command, or at LIFETIME.

What it cannot protect against, said plainly: a program already running as the owner that can
drive the cuse process can drive this helper through it. That is true of every "approve once"
scheme. It is why the tick is separate, off by default, and per session.

Built by the designing model on 17 Nov 2026. Never run, never tested: it needs the owner's
click on the Windows prompt. Opus: read it line by line, test the pure parts (`refusal`,
`chain`), then ask the owner before the first real start.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

ENABLED = True              # the owner read this file and turned it on (21 Nov 2026); the tick is still needed per session
IDLE = 600                  # seconds without a command before the helper ends
LIFETIME = 1800             # seconds, whatever happens
OUTPUT_CHARS = 20000
TIMEOUT = 300
LOG_NAME = "admin-log.jsonl"


# ---------------------------------------------------------------- pure parts (testable without elevation)

def refusal(command: str, cwd: str) -> str:
    """"" when the command may run as administrator, else why not. The gate's never-allowed
    table decides; if the gate cannot be asked, the answer is no."""
    if not command or not command.strip():
        return "there is no command"
    if len(command) > 8000:
        return "the command is too long to be read by a person in the log"
    try:
        from . import gate
        call = gate.Call()
        gate._shell(call, command, cwd, None)
        if call.hard:
            return call.hard
        if "synthetic_input" in call.kinds or gate.SYNTHETIC_INPUT.search(command):
            return "a command that sends keys or moves the pointer is never run as administrator"
        if gate.cred_store(command):
            return "it reaches a credential store"
    except Exception as e:                          # fail closed
        return f"the command could not be checked ({type(e).__name__}), so it is not run"
    return ""


def chain(previous_line: str, entry: dict) -> str:
    """A log line: the entry with the SHA-256 of the line before it."""
    prev = hashlib.sha256(previous_line.encode("utf-8")).hexdigest() if previous_line else ""
    return json.dumps({**entry, "prev": prev}, ensure_ascii=False, sort_keys=True)


def verify_log(text: str) -> int:
    """How many lines of a log hold together; -1 when a line was changed or removed."""
    previous, n = "", 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            return -1
        want = hashlib.sha256(previous.encode("utf-8")).hexdigest() if previous else ""
        if entry.get("prev", "") != want:
            return -1
        previous, n = line, n + 1
    return n


def log_path() -> Path:
    return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "cuse" / LOG_NAME


def may_start(state: dict, depth: int = 0, locks: dict | None = None, frozen_home: Path | None = None) -> str:
    """"" when tick B applies to this run, else why not. The same shape as vault.may_use."""
    if not ENABLED:
        return "the administrator helper is switched off until the owner has reviewed it"
    if (locks or {}).get("admin_helper") is False:
        return "your organization does not allow administrator commands"
    if not state.get("admin_auto"):
        return 'the person has not ticked "Allow administrator commands in this session"'
    if depth:
        return "only the main agent may use the administrator helper"
    for key, said in (("scheduled", "a scheduled run"), ("remote", "a session driven from another device")):
        if state.get(key):
            return f"{said} never runs administrator commands"
    if not state.get("visible"):
        return "administrator commands are only run in a visible session at the PC"
    return ""


# ---------------------------------------------------------------- the helper process (elevated)

def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _client_pid(conn) -> int:
    pid = ctypes.c_ulong(0)
    ok = ctypes.windll.kernel32.GetNamedPipeClientProcessId(ctypes.c_void_p(conn.fileno()), ctypes.byref(pid))
    return pid.value if ok else 0


def _alive(pid: int) -> bool:
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)        # QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong(0)
    ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return code.value == 259                        # STILL_ACTIVE


def serve(pipe: str, key_file: str, parent: int) -> int:
    """The helper's whole life. Started elevated by `Helper.start`; never by anything else."""
    from multiprocessing.connection import Listener
    if not _is_admin():
        return 2
    try:
        key = Path(key_file).read_bytes()
        Path(key_file).unlink()                     # read once, then gone
    except OSError:
        return 3
    if len(key) < 32:
        return 3
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    last = ""
    if log.exists():
        lines = [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.strip()]
        last = lines[-1] if lines else ""

    def write(entry: dict) -> None:
        nonlocal last
        line = chain(last, {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "parent": parent, **entry})
        with log.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        last = line

    started = time.monotonic()
    write({"event": "start"})
    try:
        with Listener(address=pipe, family="AF_PIPE", authkey=key) as listener:
            conn = listener.accept()                # one client, after the key handshake
            if _client_pid(conn) != parent:
                write({"event": "refused", "why": "the caller is not the process that started the helper"})
                conn.close()
                return 4
            with conn:
                while time.monotonic() - started < LIFETIME and _alive(parent):
                    if not conn.poll(min(5.0, IDLE)):
                        if time.monotonic() - started >= IDLE and not conn.poll(0):
                            idle_for = time.monotonic() - getattr(serve, "_last", started)
                            if idle_for >= IDLE:
                                break
                        continue
                    serve._last = time.monotonic()
                    try:
                        msg = conn.recv()
                    except (EOFError, OSError):
                        break
                    if not isinstance(msg, dict) or msg.get("do") == "stop":
                        break
                    command, cwd = str(msg.get("command") or ""), str(msg.get("cwd") or os.environ.get("SystemRoot", "C:\\"))
                    why = refusal(command, cwd)
                    if why:
                        write({"event": "refused", "command": command[:2000], "why": why[:300]})
                        conn.send({"ok": False, "refused": True, "text": why})
                        continue
                    write({"event": "run", "command": command[:8000], "cwd": cwd})      # before it runs
                    try:
                        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                              cwd=cwd, capture_output=True, timeout=min(int(msg.get("timeout") or TIMEOUT), TIMEOUT),
                                              creationflags=0x08000000)
                        out = (done.stdout + done.stderr).decode("utf-8", errors="replace")[-OUTPUT_CHARS:]
                        write({"event": "done", "exit": done.returncode})
                        conn.send({"ok": done.returncode == 0, "exit": done.returncode, "text": out})
                    except subprocess.TimeoutExpired:
                        write({"event": "done", "exit": None, "why": "timed out"})
                        conn.send({"ok": False, "exit": None, "text": "the command ran out of time and was ended"})
    finally:
        write({"event": "end"})
    return 0


# ---------------------------------------------------------------- the parent's side

class Helper:
    """The session's handle on its helper. One per session; `run` is called by the shell tool
    only after the gate has decided, with the request's own words, that the command may run."""

    def __init__(self, session_dir):
        self.dir = Path(session_dir)
        self.conn = None
        self.pipe = ""

    def start(self, state: dict, depth: int = 0, locks: dict | None = None) -> str:
        """Start the helper: Windows shows its prompt and the owner answers it. "" on success,
        else why not (the owner said no, the tick is off, ...). Never retried without asking."""
        why = may_start(state, depth, locks)
        if why:
            return why
        if self.conn is not None:
            return ""
        from multiprocessing.connection import Client
        self.pipe = rf"\\.\pipe\cuse-helper-{secrets.token_hex(12)}"
        key = secrets.token_bytes(48)
        key_file = self.dir / f"helper-{secrets.token_hex(6)}.key"
        key_file.write_bytes(key)
        exe = sys.executable                        # the installed program, or the venv's python
        args = (f'-m cuse.elevated --serve "{self.pipe}" "{key_file}" {os.getpid()}' if not getattr(sys, "frozen", False)
                else f'--elevated-helper "{self.pipe}" "{key_file}" {os.getpid()}')
        # ShellExecute "runas": this is what makes Windows ask the owner. Nothing else is done to it.
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, None, 0)
        if rc <= 32:
            try:
                key_file.unlink()
            except OSError:
                pass
            return "the administrator prompt was declined, so no administrator command is run"
        for _ in range(100):                        # the owner may take a moment to answer
            try:
                self.conn = Client(address=self.pipe, family="AF_PIPE", authkey=key)
                return ""
            except (OSError, FileNotFoundError):
                time.sleep(0.3)
        return "the administrator helper did not start"

    def run(self, command: str, cwd: str, timeout: int = TIMEOUT) -> dict:
        if self.conn is None:
            return {"ok": False, "text": "the administrator helper is not running"}
        try:
            self.conn.send({"command": command, "cwd": cwd, "timeout": timeout})
            if not self.conn.poll(timeout + 15):
                return {"ok": False, "text": "the administrator helper did not answer"}
            return self.conn.recv()
        except (EOFError, OSError):
            self.conn = None
            return {"ok": False, "text": "the administrator helper has ended; it is started again only on a new prompt"}

    def stop(self) -> None:
        if self.conn is not None:
            try:
                self.conn.send({"do": "stop"})
                self.conn.close()
            except (EOFError, OSError):
                pass
            self.conn = None


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--serve" and ENABLED:
        sys.exit(serve(sys.argv[2], sys.argv[3], int(sys.argv[4])))
    print("The administrator helper is started by cuse itself, after the owner's tick and review.")
    sys.exit(1)
