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

Its second job (docs/designs/computer-use-next.md, section 4, 24 Nov 2026): the elevated device
worker. UIPI keeps a normal process from reading or pressing anything in a window that runs as
administrator. With the same tick, app_* calls aimed at such a window come here, as {"do": "device"}
messages, after the gate has allowed them in the parent:
  * the helper checks each one again (`device_refusal`, `target_refusal`): only read, click, fill,
    select and key; text typed must pass the same never-allowed table as an administrator command
    (a window run as administrator may be a terminal); the target must be a window that runs as
    administrator; never a UAC prompt, never while the secure desktop is up, never a Windows
    security prompt (consent, credential and sign-in UI);
  * it logs the call to the same chained log before passing it on;
  * the UI Automation work runs in a child, the device worker, which the helper starts with its own
    executable, gives a fresh key on its stdin (never a file), and talks to over a second random
    pipe; the worker accepts only the helper's process id and checks every message again;
  * the worker ends with the helper (parent gone, IDLE, LIFETIME), and the helper ends it by its
    handle, never by name;
  * with [desktop] reads (and acts) = "control" when the helper starts, the worker reads (and
    presses) through `control-worker` (cuse/control_worker.py): a child of its own, reached over
    its two pipes only, asked after every check above. Without it the worker does it itself.
Nothing here reads, clicks or accepts a UAC prompt, or touches the secure desktop setting.

What it cannot protect against, said plainly: a program already running as the owner that can
drive the cuse process can drive this helper through it. That is true of every "approve once"
scheme. It is why the tick is separate, off by default, and per session.

Built by the designing model on 17 Nov 2026. Never run, never tested: it needs the owner's
click on the Windows prompt. Opus: read it line by line, test the pure parts (`refusal`,
`chain`), then ask the owner before the first real start.
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

ENABLED = True              # the owner read this file and turned it on (21 Nov 2026); the tick is still needed per session
IDLE = 600                  # seconds without a command before the helper ends ([limits] elevated.idle)
LIFETIME = 1800             # seconds, whatever happens ([limits] elevated.lifetime)
OUTPUT_CHARS = 20000        # [limits] elevated.output_chars
TIMEOUT = 300               # [limits] elevated.timeout
LOG_NAME = "admin-log.jsonl"
KEY_BYTES = 48


# ---------------------------------------------------------------- limits, fixed at start
#
# The numbers in this file are the defaults of [limits] elevated.* and gate.typed_chars
# (cuse/limits.py). The helper and its worker never read a settings file: a normal-integrity
# process could change one while they run. The parent reads the limits through the catalogue when
# it starts the helper and writes them into the key file, after the key; the helper reads that
# file once, before it serves anything, and removes it, as it always did for the key. The helper
# hands its values to the worker on the worker's stdin, after the worker's key (never a file).
# Each side holds every value to the catalogue's floor and ceiling (limits.get), so a value
# passed in cannot loosen what the catalogue allows; a missing or bad one is the default.

_fixed = None               # in the helper and its worker: the limits of their whole life


def passed_keys() -> tuple:
    """The limits a helper is started with: its own, and the gate's caps its refusals read."""
    from . import limits
    return tuple(k for k in limits.CATALOG if k.startswith(("elevated.", "gate."))
                 and k not in ("elevated.ask_seconds", "elevated.program_yes"))   # the parent's question only


def passed_limits(config=None) -> dict:
    """What the parent (or the helper, for its worker) hands on at start: each key's value, held
    to the catalogue, 0 for a limit that is off. With them, when it is on, who reads and presses
    ([desktop] reads and acts), fixed at start for the same reason."""
    from . import limits
    out = {k: limits.value(config, k) for k in passed_keys()}
    by_control = _by_control(getattr(config if config is not None else limits.current(), "desktop", None))
    return {**out, "desktop": by_control} if by_control else out


def _by_control(desktop) -> dict:
    """{} unless control reads; the only two values that count, whatever else the table holds."""
    if not isinstance(desktop, dict) or desktop.get("reads") != "control":
        return {}
    return {"reads": "control", "acts": "control" if desktop.get("acts") == "control" else "python"}


def fix_limits(passed) -> object:
    """Fix this process's limits for its life from what its starter passed. Only known keys are
    kept; each is clamped on every read by limits.get. The gate's own reads in `refusal` see the
    same values (limits.set_current), so nothing in the helper reads a file for a limit."""
    global _fixed
    from types import SimpleNamespace
    from . import limits
    keys = passed_keys()
    table = {k: v for k, v in passed.items() if k in keys} if isinstance(passed, dict) else {}
    _fixed = SimpleNamespace(limits=table, desktop=_by_control(passed.get("desktop") if isinstance(passed, dict) else None))
    limits.set_current(_fixed)
    return _fixed


def key_file_bytes(key: bytes, passed: dict) -> bytes:
    """The key file the parent writes for the helper: the key, then the limits as JSON."""
    return key + json.dumps(passed, sort_keys=True).encode("utf-8")


def _lim(key: str, config=None):
    """A limit: the fixed one in the helper or worker, else the parent's through the catalogue."""
    from . import limits
    if _fixed is not None:
        return limits.get(_fixed, key)
    return limits.get(config, key)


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
    from .session import log_lines
    previous, n = "", 0
    for line in log_lines(text):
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


# may_start's answer when only the person's one yes for this session is missing: the caller asks
# (ask_once), it is not a refusal. The owner's rule of 8 Dec 2026 (bridge.md section 4).
NEEDS_YES = "the person has not yet allowed administrator commands in this session"


def may_start(state: dict, depth: int = 0, locks: dict | None = None, frozen_home: Path | None = None,
              mode: str = "") -> str:
    """"" when this run may start the helper, NEEDS_YES when only the person's one yes for the
    session is missing, else why not. The same shape as vault.may_use.

    Full auto (mode `goal`): allowed in every run, sub-agents, scheduled, remote and hidden runs
    included. Other modes (owner, 8 Dec 2026): the main agent of any run, scheduled, remote and
    hidden included, once the person said yes (the start tick, or the one question ask_once
    puts: in the app, and on the phone too when remote control is on)."""
    if not ENABLED:
        return "the administrator helper is switched off until the owner has reviewed it"
    if (locks or {}).get("admin_helper") is False:
        return "your organization does not allow administrator commands"
    if state.get("no_admin"):           # another harness (mcp_device) or the device daemon: never
        return "administrator commands are never run for another harness or the device daemon"
    if mode == "goal":
        return ""
    if depth:
        return "only the main agent may use the administrator helper"
    if not (state.get("admin_auto") or state.get("admin_yes")):
        return NEEDS_YES
    return ""


def ask_once(ctx, state: dict, depth: int, locks: dict | None, mode: str) -> str:
    """may_start, and when only the session's yes is missing, the one question to the person
    (through the run's approver: the app, or the phone when nobody is at the PC). A yes is kept
    for the session; a no, or nobody answering, is said plainly to the model, never silent."""
    why = may_start(state, depth, locks, mode=mode)
    if why != NEEDS_YES:
        return why
    if state.get("admin_said_no"):
        return "the person said no to administrator commands in this session"
    approver = getattr(ctx, "approver", None)
    if approver is None or not getattr(approver, "attended", True):
        return NEEDS_YES + ", and nobody can be asked"
    from . import limits
    # A program (SDK callback, RPC client) answers the question itself: only when the owner's
    # switch [limits] elevated.program_yes is on (read through the hooks wrapper).
    if getattr(approver, "answers_itself", False) and \
            not limits.value(getattr(ctx, "config", None), "elevated.program_yes"):
        why = NEEDS_YES + ", and a program cannot give it (Settings: elevated.program_yes is off)"
        session = getattr(ctx, "session", None)
        if session is not None:         # in the approval log like any other answer
            try:
                session.append("approval", tool="admin_helper", kind="admin", verdict="ask",
                               reason=why, answer="no", saved="", note="elevated.program_yes off")
            except Exception:           # noqa: BLE001
                pass
        return why
    from .types import Decision
    from .tools import registry
    tool = registry.get("shell_run")
    decision = Decision("ask", "system", "allow administrator commands for the rest of this session "
                        "(Windows then shows its own prompt once)")
    # [limits] elevated.ask_seconds: the owner's own wait for this question (off: the run's usual).
    wait = limits.value(getattr(ctx, "config", None), "elevated.ask_seconds") or 0
    real = approver                     # the loop wraps the approver (hooks): set the wait on the real one
    while "_inner" in getattr(real, "__dict__", {}):
        real = real.__dict__["_inner"]
    usual = getattr(real, "seconds", None)
    if wait and usual is not None:
        real.seconds = float(wait)
    started = time.monotonic()
    try:
        answer = approver.ask(tool, {"admin": True}, decision)
    except Exception:                   # noqa: BLE001  (an approver that fails is a no)
        answer = "no"
    finally:
        if wait and usual is not None:
            real.seconds = usual
    limit = float(wait or usual or 0)
    timed_out = str(answer) not in ("once", "session", "always") and limit and         time.monotonic() - started >= limit - 0.5
    session = getattr(ctx, "session", None)
    if session is not None:             # the yes or no goes in the approval log like any other
        try:
            session.append("approval", tool="admin_helper", kind="admin", verdict="ask",
                           reason=decision.reason, answer=str(answer), saved="session", note="")
        except Exception:               # noqa: BLE001
            pass
    if str(answer) in ("once", "session", "always"):
        state["admin_yes"] = True
        return ""
    if timed_out:                       # nobody answered in time: a no for now, asked again later
        return "nobody answered the question about administrator commands in time, so not now"
    state["admin_said_no"] = True
    return "the person said no to administrator commands in this session"


# ---------------------------------------------------------------- the device worker: pure checks

DEVICE_OPS = ("read", "click", "fill", "select", "key")
DEVICE_TEXT = 4000                  # characters typed in one call at most ([limits] elevated.device_text)
# Windows' own security prompts and screens: the person's alone (UAC consent, credential prompts,
# the sign-in screen). A safety rule about the OS, not a rule about any task's app.
SECURITY_PROMPTS = {"consent.exe", "credentialuibroker.exe", "logonui.exe", "lockapp.exe"}
DEVICE_WAIT = 90                    # seconds the helper waits on the worker for one call ([limits] elevated.device_wait)


def device_refusal(msg) -> str:
    """"" when a device call is of a shape the worker may carry out, else why not. Checks the
    message alone (no OS calls): the op, the window handle, the control, and every character
    that would be typed, against the never-allowed table of administrator commands."""
    if not isinstance(msg, dict):
        return "not a device call"
    op = msg.get("op")
    if op not in DEVICE_OPS:
        return f"{op!r} is not done in a window run as administrator (only {', '.join(DEVICE_OPS)})"
    hwnd = msg.get("hwnd")
    if not isinstance(hwnd, int) or isinstance(hwnd, bool) or hwnd <= 0:
        return "no window was named"
    if op in ("click", "fill", "select"):
        control = msg.get("control")
        if not isinstance(control, dict) or not str(control.get("id") or "").strip():
            return "no control was named"
        if control.get("secret"):
            return "a password or code is never typed or pressed for the person"
        if control.get("role") == "terminal" and op == "fill":
            return "commands are run with shell_run(admin=true), never typed into a terminal"
    typed = ""
    if op == "fill":
        typed = msg.get("text")
        if not isinstance(typed, str):
            return "no text was given"
    elif op == "select":
        if not isinstance(msg.get("option"), str) or not msg["option"].strip():
            return "no option was given"
        typed = msg["option"]
    elif op == "key":
        keys = msg.get("keys")
        if not isinstance(keys, str) or not keys.strip():
            return "no keys were given"
        parts = keys.replace(",", " ").split()
        if any("win" in [k.lower() for k in p.split("+")] for p in parts):
            return "keys with the Windows key go to Windows itself"
        if any({"ctrl", "alt", "delete"} <= {k.lower() for k in p.split("+")} for p in parts):
            return "ctrl+alt+delete is the person's"
        typed = "".join(p for p in parts if len(p) == 1)        # characters spell words too
    most = _lim("elevated.device_text")
    if len(typed) > most:
        return f"more than {most} characters at once"
    if typed.strip():
        # A window run as administrator may be a terminal or a Run box: what is typed there is
        # judged as an administrator command would be.
        why = refusal(typed, os.environ.get("SystemRoot", "C:\\"))
        if why:
            return f"what would be typed is never allowed as administrator: {why}"
    return ""


def target_refusal(hwnd: int, facts=None) -> str:
    """"" when window `hwnd` may be worked through the worker, else why not. `facts` stands in
    for the OS in tests: {"secure_desktop", "exists", "exe", "elevated", "prompts_up"}."""
    if facts is None:
        facts = _target_facts(hwnd)
    if facts.get("secure_desktop"):
        return "Windows' secure desktop is up (a UAC prompt or the sign-in screen): only the person answers it"
    if facts.get("prompts_up"):
        return "a Windows security prompt is open: only the person answers it, and nothing is done meanwhile"
    if not facts.get("exists"):
        return "that window has closed"
    if str(facts.get("exe") or "").lower() in SECURITY_PROMPTS:
        return "a Windows security prompt is the person's: it is never read, clicked or accepted"
    if facts.get("elevated") is not True:
        return "the window does not run as administrator, so it is worked without the helper"
    return ""


def _target_facts(hwnd: int) -> dict:
    from agent import primitives
    from agent.native.window import _pid, process_name
    user32 = ctypes.windll.user32
    exists = bool(user32.IsWindow(hwnd)) and bool(user32.IsWindowVisible(hwnd))
    pid = _pid(hwnd) if exists else 0
    prompts_up = False
    each = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def look(h, _):
        nonlocal prompts_up
        if user32.IsWindowVisible(h) and process_name(_pid(h)) in SECURITY_PROMPTS:
            prompts_up = True
        return True
    user32.EnumWindows(each(look), 0)
    return {"secure_desktop": bool(primitives.secure_desktop()), "exists": exists,
            "exe": process_name(pid) if pid else "", "elevated": primitives._elevated(pid) if pid else None,
            "prompts_up": prompts_up}


def device_entry(msg: dict) -> dict:
    """What the log keeps of a device call: the op, the window, the control's label, what is typed."""
    control = msg.get("control") or {}
    entry = {"event": "device", "op": msg.get("op"), "hwnd": msg.get("hwnd")}
    if control:
        entry["control"] = str(control.get("label") or "")[:200]
    for k in ("text", "option", "keys"):
        if isinstance(msg.get(k), str):
            entry[k] = msg[k][:500]
    return entry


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


def write_admin_marker(path=None, pid: int | None = None, now: float | None = None):
    """The marker the key service reads (key-broker.md question 7): present while this helper
    serves. Its path is `cuse_keys.service.marker_path()`. Content: this helper's pid and start
    time. Returns the path written, or None when cuse_keys is not part of this build (then no
    key service can exist either), or None when the service's data folder does not exist (no
    service installed: nothing to tell). The marker lives in that admin-only folder, so same-user
    code cannot forge one. Any file there is deleted first, then this one is created exclusively.
    An OSError (the folder exists but the write failed) is the caller's to treat as "do not serve"."""
    if path is None:
        try:
            from cuse_keys.service import marker_path
        except ImportError:
            return None
        path = marker_path()
        if not path.parent.is_dir():
            return None
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    body = json.dumps({"pid": os.getpid() if pid is None else pid,
                       "started": time.time() if now is None else now}).encode("utf-8")
    fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.write(fd, body)
    finally:
        os.close(fd)
    return path


def remove_admin_marker(path, pid: int | None = None) -> bool:
    """Remove the marker, but only the one this helper wrote (its pid inside). True when removed."""
    if path is None:
        return False
    path = Path(path)
    try:
        mine = json.loads(path.read_text(encoding="utf-8")).get("pid") == (os.getpid() if pid is None else pid)
    except (OSError, ValueError, AttributeError):
        return False
    if not mine:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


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
        data = Path(key_file).read_bytes()
        Path(key_file).unlink()                     # read once, then gone
    except OSError:
        return 3
    key, rest = data[:KEY_BYTES], data[KEY_BYTES:]
    if len(key) < 32:
        return 3
    try:                                            # the limits the parent passed, after the key
        passed = json.loads(rest.decode("utf-8")) if rest.strip() else {}
    except ValueError:
        passed = {}                                 # unreadable: the defaults
    fix_limits(passed)                              # fixed now, for the helper's whole life
    idle_max, lifetime = _lim("elevated.idle"), _lim("elevated.lifetime")
    output_chars, timeout_max = _lim("elevated.output_chars"), _lim("elevated.timeout")
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    last = ""
    if log.exists():
        from .session import log_lines
        lines = log_lines(log.read_text(encoding="utf-8"))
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
    try:                                            # key-broker.md question 7: the service refuses changes while this is here
        marker = write_admin_marker()
    except OSError:
        write({"event": "refused", "why": "the admin-session marker could not be written"})
        write({"event": "end"})
        return 6
    worker = None
    try:
        with user_pipe_security(), Listener(address=pipe, family="AF_PIPE", authkey=key) as listener:
            conn = accept_within(listener, _lim("elevated.accept_wait"))   # one client, after the key handshake
            if conn is None:
                write({"event": "refused", "why": "no client connected in time"})
                return 5
            if _client_pid(conn) != parent:
                write({"event": "refused", "why": "the caller is not the process that started the helper"})
                conn.close()
                return 4
            with conn:
                while time.monotonic() - started < lifetime and _alive(parent):
                    if not conn.poll(min(5.0, idle_max)):
                        if time.monotonic() - started >= idle_max and not conn.poll(0):
                            idle_for = time.monotonic() - getattr(serve, "_last", started)
                            if idle_for >= idle_max:
                                break
                        continue
                    serve._last = time.monotonic()
                    try:
                        msg = conn.recv()
                    except (EOFError, OSError):
                        break
                    if not isinstance(msg, dict) or msg.get("do") == "stop":
                        break
                    if msg.get("do") == "device":
                        why = device_refusal(msg) or target_refusal(msg.get("hwnd"))
                        if why:
                            write({**device_entry(msg), "event": "refused", "why": why[:300]})
                            conn.send({"ok": False, "refused": True, "text": why})
                            continue
                        write(device_entry(msg))                                # before it runs
                        if worker is None:
                            worker = Worker()
                        got = worker.call(msg)
                        if got.get("refused"):                                  # the line above says it was passed on
                            write({**device_entry(msg), "event": "refused", "why": str(got.get("text") or "")[:300]})
                        conn.send(got)
                        continue
                    command, cwd = str(msg.get("command") or ""), str(msg.get("cwd") or os.environ.get("SystemRoot", "C:\\"))
                    why = refusal(command, cwd)
                    if why:
                        write({"event": "refused", "command": command[:2000], "why": why[:300]})
                        conn.send({"ok": False, "refused": True, "text": why})
                        continue
                    write({"event": "run", "command": command[:8000], "cwd": cwd})      # before it runs
                    code, out, left = run_command(command, cwd, min(int(msg.get("timeout") or timeout_max), timeout_max))
                    out = out[max(0, len(out) - output_chars):]
                    if code is None:
                        write({"event": "done", "exit": None, "why": "timed out", **({"left_running": True} if left else {})})
                        conn.send({"ok": False, "exit": None, "text": "the command ran out of time and was ended"
                                   + (f". Output so far:\n{out}" if out.strip() else "") + (LEFT_RUNNING if left else "")})
                        continue
                    write({"event": "done", "exit": code, **({"left_running": True} if left else {})})
                    conn.send({"ok": code == 0, "exit": code, "text": out + (LEFT_RUNNING if left else "")})
    finally:
        if worker is not None:
            worker.stop()
        if marker is not None:
            remove_admin_marker(marker)
        write({"event": "end"})
    return 0


LEFT_RUNNING = "\n(the command has ended; a program it started is still running and may print more, which is not read)"


def run_command(command: str, cwd: str, timeout: float) -> tuple:
    """(exit code, what it printed, whether a program it started still holds its output). The code is None
    when the command itself ran out of time: then it is ended with all it started. What a command that has
    ended left running is let be, as shell_run does. Back within `timeout` and some seconds, always: the
    wait for the output's end that subprocess.run does after its timeout has no limit (issue 82)."""
    until = time.monotonic() + timeout
    proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], cwd=cwd, bufsize=0,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=0x08000000)
    job = _job_of(proc)
    parts, over = ([], []), threading.Event()

    def read(pipe, kept: list) -> None:
        with pipe:
            for piece in iter(lambda: pipe.read(65536), b""):
                if not over.is_set():               # after that only read, so that the program is not held up
                    kept.append(piece)
    readers = [threading.Thread(target=read, args=a, daemon=True) for a in zip((proc.stdout, proc.stderr), parts)]
    for r in readers:
        r.start()

    def wait_output(end: float) -> bool:
        for r in readers:
            r.join(max(0.0, end - time.monotonic()))
        return not any(r.is_alive() for r in readers)
    try:
        ended = wait_output(until)
        code = proc.wait(max(0.0, until - time.monotonic()))
    except subprocess.TimeoutExpired:
        if job:
            _job_calls().TerminateJobObject(job, 1)
        with contextlib.suppress(OSError):
            proc.kill()                             # by its handle, also without a job
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(2)
        ended, code = wait_output(time.monotonic() + 2), None
    finally:
        if job:
            _job_calls().CloseHandle(job)
    over.set()
    out = b"".join(b"".join(kept) for kept in parts).decode("utf-8", errors="replace")
    return code, out, not ended


def _job_of(proc) -> int | None:
    """A new job with `proc` in it, and so all that it starts from now on (PowerShell has started nothing yet
    this soon). It has no limits: closing it ends nothing. None when Windows gives none."""
    k32 = _job_calls()
    job = k32.CreateJobObjectW(None, None)
    if job and not k32.AssignProcessToJobObject(job, int(proc._handle)):
        k32.CloseHandle(job)
        job = None
    return job or None


def _job_calls():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = ctypes.c_void_p
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    return k32


LATE = 15                   # seconds: what the parent waits longer than the helper does, and the most a call waits for the answer before its own


class _Answers:
    """One end of a pipe where every message gets one answer, in order. An answer that comes after its
    call stopped waiting is dropped before the next message goes out, never taken for that one's; until
    it has come nothing more is sent, so that calls cannot pile up and be done long after (issue 80)."""

    conn = None
    owed = False                # an answer that nobody waits for any more is still to come

    def _ask(self, msg: dict, wait: float, who: str, ended: str, in_all: bool = False) -> dict:
        """`msg`'s own answer, at most `wait` seconds after it was sent; `in_all`: after now, for an end
        that is itself waited for."""
        until = time.monotonic() + wait
        try:
            if self.owed:
                if not self.conn.poll(min(LATE, wait / 2)):
                    return {"ok": False, "refused": True, "refusal": "timeout",
                            "text": f"{who} is still busy with an earlier call, so this one was not done"}
                self.conn.recv()
                self.owed = False
            if not in_all:
                until = time.monotonic() + wait
            self.conn.send(msg)
            self.owed = True
            if not self.conn.poll(max(0.0, until - time.monotonic())):
                return {"ok": False, "refusal": "timeout",
                        "text": f"{who} did not answer in time; it may still be done, so look before repeating it"}
            got = self.conn.recv()
            self.owed = False
            return got
        except Exception:                           # it is gone, or what it said cannot be read: nothing after that is trusted
            conn, self.conn, self.owed = self.conn, None, False
            with contextlib.suppress(OSError):
                conn.close()
            return {"ok": False, "text": ended}


class Worker(_Answers):
    """The helper's handle on its device worker: a child it starts with its own executable, a
    fresh key passed on the child's stdin, a second random pipe. Ended by its handle."""

    def __init__(self):
        from multiprocessing.connection import Client
        self.conn, self.proc = None, None
        pipe = rf"\\.\pipe\cuse-device-{secrets.token_hex(12)}"
        key = secrets.token_bytes(48)
        args = ([sys.executable, "--elevated-device-worker", pipe, str(os.getpid())] if getattr(sys, "frozen", False)
                else [sys.executable, "-m", "cuse.elevated", "--device-worker", pipe, str(os.getpid())])
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, creationflags=0x08000000)
        self.proc.stdin.write(key.hex().encode("ascii") + b"\n")
        # The helper's own fixed limits, on the same pipe: the worker reads them once, at start.
        self.proc.stdin.write(json.dumps(passed_limits(_fixed)).encode("utf-8") + b"\n")
        self.proc.stdin.close()
        for _ in range(100):
            try:
                self.conn = Client(address=pipe, family="AF_PIPE", authkey=key)
                return
            except (OSError, FileNotFoundError):
                if self.proc.poll() is not None:
                    break
                time.sleep(0.1)

    def call(self, msg: dict) -> dict:
        if self.conn is None:
            return {"ok": False, "refused": True, "text": "the device worker is not running"}
        return self._ask(msg, _lim("elevated.device_wait"), "the device worker", "the device worker has ended", in_all=True)

    def stop(self) -> None:
        try:
            if self.conn is not None:
                self.conn.send({"do": "stop"})
                self.conn.close()
        except (EOFError, OSError):
            pass
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.terminate()               # this child, by its handle
        self.conn, self.owed = None, False


ACCEPT_WAIT = 60            # seconds the helper waits for its parent to connect, then it ends ([limits] elevated.accept_wait)


def accept_within(listener, seconds: float):
    """listener.accept(), or None when no client came within `seconds`. accept() cannot time out,
    so a timer ends the wait by connecting once itself, without the key: that connection fails
    the handshake and is dropped. A helper never waits forever for a parent that is gone."""
    from multiprocessing.connection import Client
    done = threading.Event()

    def poke():
        if not done.wait(seconds):
            try:
                Client(address=listener.address, family="AF_PIPE", authkey=b"\0" * 48)
            except Exception:
                pass
    threading.Thread(target=poke, daemon=True).start()
    try:
        conn = listener.accept()
    except Exception:
        return None             # the timer's keyless connection (or any bad client): no parent came
    finally:
        done.set()
    return conn


class user_pipe_security:
    """While active, named pipes made by multiprocessing (Listener) get a DACL that lets only this
    user's account and SYSTEM in, with a medium mandatory label: the elevated helper's pipe can
    then be opened by the same user's normal-integrity cuse process. Without it Windows gives an
    elevated process's pipe a DACL and a high label that refuse a medium-integrity client (live
    check, 24 Nov). The key handshake and the process-id check still decide who is served."""

    def __enter__(self):
        import ctypes
        import _winapi
        from ctypes import wintypes
        self._winapi, self._orig = _winapi, _winapi.CreateNamedPipe
        sid = _user_sid()
        sddl = f"D:P(A;;GA;;;{sid})(A;;GA;;;SY)S:(ML;;NW;;;ME)"
        sd = ctypes.c_void_p()
        if not ctypes.windll.advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                ctypes.c_wchar_p(sddl), 1, ctypes.byref(sd), None):
            raise OSError("the pipe's security could not be made")

        class SA(ctypes.Structure):
            _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                        ("bInheritHandle", wintypes.BOOL)]
        self._sa = SA(ctypes.sizeof(SA), sd, False)
        self._sd = sd
        address = ctypes.addressof(self._sa)
        orig = self._orig

        def create(name, openmode, pipemode, maxinst, outsize, insize, timeout, _sa):
            return orig(name, openmode, pipemode, maxinst, outsize, insize, timeout, address)
        _winapi.CreateNamedPipe = create
        return self

    def __exit__(self, *exc):
        # Kept on while the listener lives (it makes a new pipe instance per accept): restored
        # only when the with-block ends, together with the listener.
        self._winapi.CreateNamedPipe = self._orig
        return False


def _user_sid() -> str:
    """The SID of the user this process runs as (the same user, elevated or not)."""
    import ctypes
    from ctypes import wintypes
    advapi32, kernel32 = ctypes.windll.advapi32, ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    token = wintypes.HANDLE()
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise OSError("no process token")
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))      # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise OSError("no token user")
        psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        text = ctypes.c_wchar_p()
        if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(psid), ctypes.byref(text)):
            raise OSError("the SID could not be read")
        return text.value
    finally:
        kernel32.CloseHandle(token)


def accept_from(listener, expected_pid: int, client_pid=None):
    """The one connection `listener` accepts after the key handshake, or None when the client is
    not process `expected_pid` (it is closed). `client_pid` stands in for the OS in tests."""
    conn = listener.accept()
    who = (client_pid or _client_pid)(conn)
    if who != expected_pid:
        conn.close()
        return None
    return conn


def device_worker(pipe: str, parent: int, key_hex: str | None = None, passed: dict | None = None) -> int:
    """The device worker's whole life: UI Automation reads and input for windows that run as
    administrator, for the helper that started it and no one else. Its key and its limits come
    on its stdin from the helper (`key_hex`, `passed` stand in for them in tests)."""
    from multiprocessing.connection import Listener
    if not _is_admin():
        return 2
    try:
        key = bytes.fromhex((key_hex if key_hex is not None else sys.stdin.readline()).strip())
    except ValueError:
        return 3
    if len(key) < 32:
        return 3
    if passed is None and key_hex is None:
        try:
            line = sys.stdin.readline().strip()
            passed = json.loads(line) if line else {}
        except ValueError:
            passed = {}                             # unreadable: the defaults
    fix_limits(passed or {})                        # fixed now, for the worker's whole life
    idle_max, lifetime = _lim("elevated.idle"), _lim("elevated.lifetime")
    started, last = time.monotonic(), time.monotonic()
    windows: dict = {}
    with user_pipe_security(), Listener(address=pipe, family="AF_PIPE", authkey=key) as listener:
        conn = accept_from(listener, parent)
        if conn is None:
            return 4
        with _control_ended(windows), conn:
            while time.monotonic() - started < lifetime and _alive(parent):
                if not conn.poll(5.0):
                    if time.monotonic() - last >= idle_max:
                        break
                    continue
                last = time.monotonic()
                try:
                    msg = conn.recv()
                except (EOFError, OSError):
                    break
                if not isinstance(msg, dict) or msg.get("do") == "stop":
                    break
                why = device_refusal(msg) or target_refusal(msg.get("hwnd"))     # checked again here
                if why:
                    conn.send({"ok": False, "refused": True, "text": why})
                    continue
                try:
                    conn.send(device_do(windows, msg))
                except Exception as e:
                    conn.send({"ok": False, "text": f"{type(e).__name__}: {str(e)[:300]}"})
    return 0


def _plain(state: dict) -> dict:
    """A read without anything that cannot cross a pipe."""
    return json.loads(json.dumps(state, default=str))


TYPED_KEPT = 2000           # characters of what was typed in a window, judged together ([limits] gate.typed_chars)


def typed_refusal(typed: dict, msg: dict) -> str:
    """Judge what has been typed into a window since its last fill, with this call's characters
    added, so a command cannot be spelled one call at a time. Updates `typed` when allowed."""
    hwnd, op = msg.get("hwnd"), msg.get("op")
    if op == "fill":
        now = msg.get("text") or ""
    elif op == "key":
        parts = str(msg.get("keys") or "").replace(",", " ").split()
        now = typed.get(hwnd, "")
        for p in parts:
            if len(p) == 1:
                now += p
            elif p.lower() in ("space",):
                now += " "
        kept = _lim("gate.typed_chars")             # only ever more than the default; None: all of it
        if kept is not None:
            now = now[-kept:]
    else:
        return ""
    if now.strip():
        why = refusal(now, os.environ.get("SystemRoot", "C:\\"))
        if why:
            return f"what has been typed in this window would be never allowed as administrator: {why}"
    typed[hwnd] = now
    return ""


@contextlib.contextmanager
def _control_ended(windows: dict):
    """The program `_hands` started ends with the worker."""
    try:
        yield
    finally:
        if windows.get("_control") is not None:
            windows["_control"].end()


def _hands(windows: dict) -> tuple:
    """(who reads, who presses) in this worker: control only when the helper was started so and its
    program is there. Started once, with the first window."""
    want = _by_control(getattr(_fixed, "desktop", None))
    if not want:
        return "python", "python"
    if "_control" not in windows:
        from agent.native import control_tree
        from . import control_worker
        windows["_control"] = control_worker.start()
        if windows["_control"] is not None:
            control_tree.use(windows["_control"])       # else it would ask the person's control
    return (want["reads"], want["acts"]) if windows["_control"] is not None else ("python", "python")


def device_do(windows: dict, msg: dict) -> dict:
    """One read or action in an elevated window, then a fresh read. Runs in the worker."""
    from agent.native import stop
    from agent.native.window import Window, _pid
    from . import control_worker
    hwnd = msg["hwnd"]
    if control_worker.stopped():        # the person's stop of Control holds for what cuse does itself too, whoever reads and acts
        return {"ok": False, "refused": True, "text": control_worker.IS_STOPPED}
    why = typed_refusal(windows.setdefault("_typed", {}), msg)      # after the stop: it keeps what is about to be typed
    if why:
        return {"ok": False, "refused": True, "text": why}
    win = windows.get(hwnd)
    if win is None:
        win = windows[hwnd] = Window(_pid(hwnd), bring_to_front=False, anchor=hwnd, only_anchor=True,
                                     quiet_read=True, patterns_first=True)
        win.reads, win.acts = _hands(windows)
    op, out = msg["op"], {"ok": True}
    if op == "read":
        return {"ok": True, "state": _plain(win.observe())}
    if op == "key":
        from agent.native.control_act import Stopped
        from cuse.tools import app
        rungs, combos = [], app._keys(msg["keys"])
        for combo in combos:
            sent = f"{len(rungs)} of {len(combos)} keys were sent"
            if control_worker.stopped():
                return {"ok": False, "text": f"only {sent}, so look before sending any again: {control_worker.IS_STOPPED}"}
            try:
                rungs.append(app._press_combo(win, hwnd, combo))
            except (Stopped, stop.ControlStopped) as e:
                return {"ok": False, "text": f"{sent} and the next one may have been, so look before sending any again: {e}"}
        out["detail"] = {"rung": rungs[-1] if rungs else "none"}
    else:
        control = dict(msg["control"])
        option = {"label": msg["option"]} if op == "select" else None
        try:
            if win.reads == "control":
                ok, detail = control_worker.act(win, control, msg.get("text"), option, asked=win.acts == "control" and windows["_control"].running())
            else:
                ok, detail = win.act(control, text=msg.get("text"), option=option)
        except stop.ControlStopped as e:
            return {"ok": False, "text": f"the {op} ended part way and may have been sent, so look before repeating it: {e}"}
        out.update(ok=bool(ok), detail=_plain(detail or {}))
    time.sleep(0.3)
    try:
        stop.refuse()
        out["state"] = _plain(win.observe())
    except stop.ControlStopped as e:
        return {"ok": False, "text": f"the {op} was {'sent' if out['ok'] else 'not done'}, and the window was not read after it: {e}"}
    return out


# ---------------------------------------------------------------- the parent's side

class Helper(_Answers):
    """The session's handle on its helper. One per session; `run` is called by the shell tool
    only after the gate has decided, with the request's own words, that the command may run."""

    ENDED = "the administrator helper has ended; it is started again only on a new prompt"

    def __init__(self, session_dir, config=None):
        self.dir = Path(session_dir)
        self.conn = None
        self.pipe = ""
        self.config = config                # None: the run's current config (limits.set_current)
        self.passed = None                  # the limits the running helper was started with

    def start(self, state: dict, depth: int = 0, locks: dict | None = None, mode: str = "", ctx=None) -> str:
        """Start the helper: Windows shows its prompt and the owner answers it. "" on success,
        else why not (the owner said no, ...). With `ctx`, a missing yes for the session is asked
        once (ask_once). Never retried without asking."""
        why = ask_once(ctx, state, depth, locks, mode) if ctx is not None else may_start(state, depth, locks, mode=mode)
        if why:
            return why
        if self.conn is not None:
            return ""
        from multiprocessing.connection import Client
        self.pipe = rf"\\.\pipe\cuse-helper-{secrets.token_hex(12)}"
        key = secrets.token_bytes(KEY_BYTES)
        key_file = self.dir / f"helper-{secrets.token_hex(6)}.key"
        passed = passed_limits(self.config)
        key_file.write_bytes(key_file_bytes(key, passed))     # the key, then the limits, read once at start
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
                self.conn, self.owed = Client(address=self.pipe, family="AF_PIPE", authkey=key), False
                self.passed = passed
                return ""
            except (OSError, FileNotFoundError):
                time.sleep(0.3)
        return "the administrator helper did not start"

    def _limit(self, key: str):
        """A limit as the running helper has it (fixed at its start), else the config's."""
        from types import SimpleNamespace
        from . import limits
        return limits.get(SimpleNamespace(limits=self.passed) if self.passed is not None else self.config, key)

    def run(self, command: str, cwd: str, timeout: int | None = None) -> dict:
        if self.conn is None:
            return {"ok": False, "text": "the administrator helper is not running"}
        most = self._limit("elevated.timeout")      # the helper holds a command to this anyway
        timeout = min(int(timeout or most), most)
        return self._ask({"command": command, "cwd": cwd, "timeout": timeout}, timeout + LATE, "the administrator helper", self.ENDED)

    def device(self, msg: dict, timeout: int | None = None) -> dict:
        """One app_* call in a window run as administrator, through the helper (and its worker).
        The gate has allowed it in this process; the helper checks it again."""
        if self.conn is None:
            return {"ok": False, "text": "the administrator helper is not running"}
        if timeout is None:
            timeout = self._limit("elevated.device_wait")
        return self._ask({**msg, "do": "device"}, timeout + LATE, "the administrator helper", self.ENDED)

    def stop(self) -> None:
        if self.conn is not None:
            try:
                self.conn.send({"do": "stop"})
                self.conn.close()
            except (EOFError, OSError):
                pass
            self.conn, self.owed = None, False


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--serve" and ENABLED:
        sys.exit(serve(sys.argv[2], sys.argv[3], int(sys.argv[4])))
    if len(sys.argv) == 4 and sys.argv[1] == "--device-worker" and ENABLED:
        sys.exit(device_worker(sys.argv[2], int(sys.argv[3])))
    print("The administrator helper is started by cuse itself, after the owner's tick and review.")
    sys.exit(1)
