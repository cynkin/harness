"""A Cloudflare tunnel to the remote listener on 127.0.0.1 (docs/designs/reach.md, section 1b).

cuse starts cloudflared as its own child and stops only that process (by its Popen object).
Quick: `tunnel --url`, address read from cloudflared's output. Named: `tunnel run` with the token in
the environment (TUNNEL_TOKEN), never on the command line; the address is the hostname the owner set.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

KINDS = ("quick", "named")
QUICK_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
HOST = re.compile(r"^(?=.{1,200}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
TOKEN = re.compile(r"^[A-Za-z0-9+/=_-]{40,4096}$")
WAIT_SECONDS = 30.0
INSTALL = "winget install Cloudflare.cloudflared"


class TunnelError(ValueError):
    pass


def _tie_to_us(proc):
    """Windows: put the child in a kill-on-close job held by this process, so cloudflared ends
    with cuse even when cuse is killed. Returns the job handle (keep it), or None."""
    if os.name != "nt" or not hasattr(proc, "_handle"):
        return None
    import ctypes
    from ctypes import wintypes as w

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = w.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = 0x00002000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = k32.SetInformationJobObject(w.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)) and \
        k32.AssignProcessToJobObject(w.HANDLE(job), w.HANDLE(int(proc._handle)))
    if not ok:
        k32.CloseHandle(w.HANDLE(job))
        return None
    return job


def find() -> str | None:
    """cloudflared.exe on PATH or in WinGet's links folder; never downloaded."""
    found = shutil.which("cloudflared")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    for p in ([Path(local) / "Microsoft" / "WinGet" / "Links" / "cloudflared.exe"] if local else []) + \
             [Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "cloudflared" / "cloudflared.exe",
              Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "cloudflared" / "cloudflared.exe"]:
        if p.is_file():
            return str(p)
    return None


def check_host(host: str) -> str:
    text = str(host or "").strip().lower().removeprefix("https://").rstrip("/")
    if not HOST.match(text):
        raise TunnelError("The tunnel's address is the hostname you set in Cloudflare, for example cuse.example.com.")
    return text


def check_token(token: str) -> str:
    text = str(token or "").strip()
    if not TOKEN.match(text):
        raise TunnelError("That does not look like a Cloudflare tunnel token (Zero Trust › Networks › Tunnels › your tunnel › install command).")
    return text


class Tunnel:
    """One cloudflared child. start() returns the https address the phone opens."""

    def __init__(self, popen=subprocess.Popen, exe: str | None = None, wait_seconds: float = WAIT_SECONDS):
        self._popen, self._exe, self.wait_seconds = popen, exe, wait_seconds
        self.proc = None
        self.url = ""
        self.error = ""
        self.tail: deque[str] = deque(maxlen=40)
        self._found = threading.Event()
        self._lock = threading.Lock()
        self._job = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, kind: str, port: int, host: str = "", token: str = "") -> str:
        with self._lock:
            self._stop()
            if kind not in KINDS:
                raise TunnelError("The tunnel is quick or named.")
            exe = self._exe or find()
            if not exe:
                self.error = f"cloudflared is not installed. Install it with: {INSTALL}"
                raise TunnelError(self.error)
            env = {k: v for k, v in os.environ.items() if k != "TUNNEL_TOKEN"}
            args = [exe, "tunnel", "--no-autoupdate"]
            if kind == "quick":
                args += ["--url", f"http://127.0.0.1:{int(port)}"]
                want = ""
            else:
                want = "https://" + check_host(host)
                env["TUNNEL_TOKEN"] = check_token(token)
                args += ["run"]
            self.url, self.error = "", ""
            self.tail.clear()
            self._found.clear()
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self.proc = self._popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, env=env, creationflags=flags,
                                        text=True, encoding="utf-8", errors="replace")
            except OSError as e:
                self.proc = None
                self.error = f"cloudflared did not start ({e.strerror or type(e).__name__})."
                raise TunnelError(self.error) from None
            self._job = _tie_to_us(self.proc)
            threading.Thread(target=self._read, args=(self.proc, kind), daemon=True, name="cuse-tunnel").start()
            if not self._found.wait(self.wait_seconds) or not self.running:
                last = next((l for l in reversed(self.tail) if "ERR" in l), "")
                self._stop()
                self.error = "The tunnel did not come up" + (f": {last[-200:]}" if last else " within 30 seconds.")
                raise TunnelError(self.error)
            if want:
                self.url = want
            return self.url

    def _read(self, proc, kind: str) -> None:
        for line in proc.stdout:
            line = line.rstrip()
            self.tail.append(line)
            if not self._found.is_set():
                if kind == "quick":
                    m = QUICK_URL.search(line)
                    if m:
                        self.url = m.group(0)
                        self._found.set()
                elif "Registered tunnel connection" in line:
                    self._found.set()
        if proc is self.proc and not self.error:
            self.error = "cloudflared stopped."
        self._found.set()

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        proc, self.proc = self.proc, None
        self.url = ""
        if proc is not None and proc.poll() is None:
            proc.terminate()                    # this child only, by its own handle
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        job, self._job = self._job, None
        if job:
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(job))   # ends anything left in it
