"""The Windows sandbox: an AppContainer in a job object (docs/designs/sandbox.md).

    sb = Sandbox()                       # makes or finds the "cuse.sandbox" profile
    sb.grant(workdir, "M"); p = sb.start('cmd.exe /d /c echo hi', workdir, env=clean_env(tmp, []),
                                         network=False)
    out, _ = p.communicate(timeout=60); sb.revoke(workdir)

Grants change folder access lists: only ever an entry for the container's own SID
(S-1-15-2-...) is added or removed, never on a drive root, the profile, %APPDATA%,
%LOCALAPPDATA% or a folder holding cuse.toml or keys.dat. Each grant is recorded in
<home>/sandbox.json with the pid that made it, so a crash's grants are removed by sweep().
"""
from __future__ import annotations

import atexit
import ctypes
import json
import msvcrt
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

NAME = "cuse.sandbox"
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_NO_WINDOW = 0x08000000
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
STARTF_USESTDHANDLES = 0x00000100
HANDLE_FLAG_INHERIT = 0x1
INTERNET_CLIENT = "S-1-15-3-1"
SE_GROUP_ENABLED = 0x4
WAIT_TIMEOUT = 0x102
INFINITE = 0xFFFFFFFF
STILL_ACTIVE = 259

JobObjectBasicUIRestrictions = 4
JobObjectExtendedLimitInformation = 9
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
ACTIVE_PROCESSES = 64                   # [limits] sandbox.processes
JOB_MEMORY = 2 * 1024 ** 3              # [limits] sandbox.memory_bytes


def job_limits(processes: int | None = None, memory: int | None = None) -> tuple[int, int]:
    """The job's (processes, memory): what the caller asks (run_code: its own code.* limits), else
    [limits] sandbox.processes and sandbox.memory_bytes, read now through the catalogue."""
    from .. import limits
    if processes is None:
        processes = limits.get(None, "sandbox.processes")
    if memory is None:
        memory = limits.get(None, "sandbox.memory_bytes")
    return int(processes), int(memory)
UI_LIMITS = {"HANDLES": 0x1, "READCLIPBOARD": 0x2, "WRITECLIPBOARD": 0x4, "SYSTEMPARAMETERS": 0x8,
             "DISPLAYSETTINGS": 0x10, "GLOBALATOMS": 0x20, "DESKTOP": 0x40, "EXITWINDOWS": 0x80}
# Checked on this PC (16 Nov): PowerShell 5.1 and Python start with every one of these set.
DROPPED_UI_LIMITS: set[str] = set()

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
adv = ctypes.WinDLL("advapi32", use_last_error=True)
userenv = ctypes.WinDLL("userenv", use_last_error=True)


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", w.DWORD)]


class SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.POINTER(SID_AND_ATTRIBUTES)),
                ("CapabilityCount", w.DWORD), ("Reserved", w.DWORD)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                ("hStdError", w.HANDLE)]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", w.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", w.BOOL)]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


userenv.CreateAppContainerProfile.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD,
                                              ctypes.POINTER(ctypes.c_void_p)]
userenv.CreateAppContainerProfile.restype = ctypes.c_long
userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
userenv.DeleteAppContainerProfile.argtypes = [w.LPCWSTR]
userenv.DeleteAppContainerProfile.restype = ctypes.c_long
adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
adv.ConvertStringSidToSidW.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)]
k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                          ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
k32.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD,
                               ctypes.c_void_p, w.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(PROCESS_INFORMATION)]
k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
k32.WaitForSingleObject.restype = w.DWORD
k32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
k32.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
k32.CloseHandle.argtypes = [w.HANDLE]
k32.CreatePipe.argtypes = [ctypes.POINTER(w.HANDLE), ctypes.POINTER(w.HANDLE), ctypes.c_void_p, w.DWORD]
k32.SetHandleInformation.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
k32.CreateJobObjectW.restype = w.HANDLE
k32.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
k32.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
k32.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
k32.ResumeThread.argtypes = [w.HANDLE]
k32.ResumeThread.restype = w.DWORD


# ------------------------------------------------------------------ pieces the spike shares

def container_sid(name: str = NAME) -> tuple[ctypes.c_void_p, str]:
    """The container's SID (its profile made on first use), as a pointer and as text."""
    sid = ctypes.c_void_p()
    hr = userenv.CreateAppContainerProfile(name, name, "cuse sandbox", None, 0, ctypes.byref(sid))
    if hr != 0:                                 # it exists already
        hr = userenv.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid))
        if hr != 0:
            raise OSError(f"no AppContainer SID (HRESULT {hr & 0xFFFFFFFF:#x})")
    text = w.LPWSTR()
    if not adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error())
    return sid, text.value


def _container_only(sid: str) -> None:
    if not sid.startswith("S-1-15-2-"):         # only ever an AppContainer's own entry
        raise ValueError(f"not an AppContainer SID: {sid}")


def grant(path: Path, sid: str, rights: str) -> bool:
    """icacls grant to the container on a folder and what is in it. rights: M or RX."""
    _container_only(sid)
    if rights not in ("M", "RX"):
        raise ValueError(f"rights must be M or RX, not {rights!r}")
    r = subprocess.run(["icacls", str(path), "/grant", f"*{sid}:(OI)(CI)({rights})", "/Q"],
                       capture_output=True, text=True)
    return r.returncode == 0


def revoke(path: Path, sid: str) -> None:
    """icacls: remove the container's entry (and only it) from a folder."""
    _container_only(sid)
    subprocess.run(["icacls", str(path), "/remove", f"*{sid}", "/Q"], capture_output=True, text=True)


def clean_env(tmp: Path, extra_path: list[str]) -> dict:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    path = ";".join([*extra_path, rf"{root}\System32", root, rf"{root}\System32\WindowsPowerShell\v1.0"])
    return {"SystemRoot": root, "SystemDrive": os.environ.get("SystemDrive", "C:"), "PATH": path,
            "PATHEXT": ".COM;.EXE;.BAT;.CMD", "ComSpec": rf"{root}\System32\cmd.exe",
            "TEMP": str(tmp), "TMP": str(tmp), "USERPROFILE": str(tmp), "HOME": str(tmp),
            # CreateProcess refuses an AppContainer start without LOCALAPPDATA (error 203), and
            # rewrites it to the container's own folder under ...\Packages\<name>\AC.
            "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", str(tmp)),
            "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8"}


# ------------------------------------------------------------------ which folders may be granted

def _key(p: Path | str) -> str:
    # realpath, not abspath: a junction or symlink that points at the profile must be judged as
    # the profile, or a working folder made of a link would get it granted.
    return os.path.normcase(os.path.realpath(str(p))).rstrip("\\/")


def _inside(child: str, parent: str) -> bool:
    return child == parent or child.startswith(parent + os.sep)


def refused(path: Path, root: Path | None = None) -> str:
    """Why `path` may never be granted, or "". The protected places, and any folder holding one."""
    p = _key(path)
    if Path(p).parent == Path(p) or len(p) <= 3:
        return f"{path} is a drive root"
    protected = {"the user profile": Path.home(), "%APPDATA%": os.environ.get("APPDATA"),
                 "%LOCALAPPDATA%": os.environ.get("LOCALAPPDATA")}
    if root is not None:
        protected["cuse's home"] = root
    for label, place in protected.items():
        if place and _inside(_key(place), p):
            return f"{path} is or holds {label}"
    for name in ("cuse.toml", "keys.dat"):
        if (Path(p) / name).exists():
            return f"{path} holds {name}"
    return ""


def tool_folders() -> tuple[list[str], list[str]]:
    """(folders for PATH, folders to grant RX): those of python, git, node, npm, pwsh and this
    Python's prefixes. Folders under Windows and Program Files are readable already."""
    on_path: list[str] = []
    for exe in ("python", "git", "node", "npm", "pwsh"):
        found = shutil.which(exe)
        if found:
            on_path.append(str(Path(found).resolve().parent))
    for prefix in (sys.prefix, sys.base_prefix):
        on_path += [prefix, str(Path(prefix) / "Scripts")]
    on_path = [p for p in dict.fromkeys(on_path) if Path(p).is_dir()]
    system = [_key(p) for p in (os.environ.get("SystemRoot", r"C:\Windows"), os.environ.get("ProgramFiles"),
                                os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramW6432")) if p]
    grants = [p for p in on_path if not any(_inside(_key(p), s) for s in system)]
    # Scripts folders sit inside their prefix, which is granted with what it holds.
    grants = [p for p in grants if not any(q != p and _inside(_key(p), _key(q)) for q in grants)]
    return on_path, grants


# ------------------------------------------------------------------ a started process

class Process:
    """What shell.py used of subprocess.Popen: stdout (read1), pid, returncode, poll, wait,
    communicate, kill. kill and every end stop the whole job: the command and all it started."""

    sandboxed = True

    def __init__(self, pi: PROCESS_INFORMATION, job, stdout_fd: int):
        self._process, self._thread, self._job = pi.hProcess, pi.hThread, job
        self.pid = pi.dwProcessId
        self.returncode: int | None = None
        self.stdout = os.fdopen(stdout_fd, "rb")
        self._chunks: list[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._lock = threading.Lock()

    def poll(self) -> int | None:
        if self.returncode is None and self._process:
            if k32.WaitForSingleObject(self._process, 0) == 0:
                self._finish()
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            ms = INFINITE if timeout is None else int(max(timeout, 0) * 1000)
            if k32.WaitForSingleObject(self._process, ms) == WAIT_TIMEOUT:
                raise subprocess.TimeoutExpired("sandboxed command", timeout)
            self._finish()
        return self.returncode

    def _finish(self) -> None:
        with self._lock:
            if self.returncode is not None:
                return
            code = w.DWORD()
            k32.GetExitCodeProcess(self._process, ctypes.byref(code))
            # The command has ended: what it left running ends with it, so the pipe closes.
            k32.TerminateJobObject(self._job, 1)
            self.returncode = code.value
            self._close_handles()

    def kill(self) -> None:
        """TerminateJobObject: the command and everything it started."""
        with self._lock:
            if self._job:
                k32.TerminateJobObject(self._job, 1)
        try:
            self.wait(10)
        except subprocess.TimeoutExpired:
            pass

    terminate = kill

    def _close_handles(self) -> None:
        for h in (self._thread, self._process, self._job):
            if h:
                k32.CloseHandle(h)
        self._thread = self._process = self._job = None

    def _read_all(self) -> None:
        for raw in iter(lambda: self.stdout.read1(65536), b""):
            self._chunks.append(raw)

    def communicate(self, input=None, timeout: float | None = None) -> tuple[bytes, None]:
        """Popen.communicate for stdout only (stderr comes in it). On timeout: TimeoutExpired;
        call kill() and communicate() again for what was printed."""
        if self._reader is None:
            self._chunks = []
            self._reader = threading.Thread(target=self._read_all, daemon=True)
            self._reader.start()
        self.wait(timeout)
        self._reader.join(10)
        return b"".join(self._chunks), None


# ------------------------------------------------------------------ the sandbox

class _StateLock:
    """A lock in this process and, through a locked byte of a file, in every other process."""

    def __init__(self, path: Path):
        self.path = path
        self._thread = threading.RLock()
        self._f = None
        self._depth = 0

    def __enter__(self):
        self._thread.acquire()
        try:
            if self._depth == 0:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                f = open(self.path, "a+b")
                for _ in range(60):                 # LK_LOCK itself tries for 10 s; up to 10 min in all
                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                        break
                    except OSError:
                        continue
                else:
                    f.close()
                    raise OSError(f"the sandbox's record of grants is locked by another process ({self.path})")
                self._f = f
            self._depth += 1
            return self
        except BaseException:
            self._thread.release()
            raise

    def __exit__(self, *exc):
        try:
            self._depth -= 1
            if self._depth == 0 and self._f is not None:
                try:
                    self._f.seek(0)
                    msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                self._f.close()
                self._f = None
        finally:
            self._thread.release()


class Sandbox:
    def __init__(self, name: str = NAME, state: Path | None = None, root: Path | None = None):
        if sys.platform != "win32":
            raise OSError("the Windows sandbox needs Windows")
        if sys.getwindowsversion().major < 10:
            raise OSError("the sandbox needs Windows 10 or later")
        self.name = name
        self.sid, self.sid_text = container_sid(name)
        _container_only(self.sid_text)
        if root is None:
            from ..config import ROOT as root
        self.root = Path(root)
        self.state = Path(state) if state else self.root / "sandbox.json"
        # Across processes too (the app and a bench run at once): the records are read, changed
        # and written whole, and a lost record lets another process's revoke take away a folder a
        # live process still uses (24 Nov: its Python then failed to start, 0xC0000142).
        self._lock = _StateLock(self.state.with_name(self.state.name + ".lock"))
        self._tools: tuple[list[str], list[str]] | None = None

    # ---------------------------------------------------------------- the record of grants

    def _records(self) -> list[dict]:
        try:
            data = json.loads(self.state.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, records: list[dict]) -> None:
        if records:
            self.state.parent.mkdir(parents=True, exist_ok=True)
            self.state.write_text(json.dumps(records, indent=1), encoding="utf-8")
        else:
            self.state.unlink(missing_ok=True)

    def grant(self, path: Path, rights: str) -> None:
        """Give the container `rights` (M or RX) on a folder and what is in it, and record it."""
        why = refused(path, self.root)
        if why:
            raise PermissionError(f"the sandbox may not be given {why}")
        path = Path(os.path.abspath(str(path)))
        with self._lock:
            if not grant(path, self.sid_text, rights):
                raise OSError(f"could not grant the sandbox {rights} on {path}")
            records = self._records()
            records.append({"path": str(path), "rights": rights, "pid": os.getpid(), "started": time.time()})
            self._save(records)

    def revoke(self, path: Path) -> None:
        """Take back this process's grant on `path`. The entry goes once no live grant holds it."""
        key = _key(path)
        with self._lock:
            records = self._records()
            mine = next((r for r in records if _key(r["path"]) == key and r.get("pid") == os.getpid()), None)
            if mine is not None:
                records.remove(mine)
            if not any(_key(r["path"]) == key for r in records):
                revoke(Path(key), self.sid_text)
            self._save(records)

    def sweep(self) -> list[str]:
        """Revoke the recorded grants whose process has ended (a crash). The paths revoked."""
        import psutil

        def alive(r: dict) -> bool:
            try:
                return psutil.Process(int(r["pid"])).create_time() <= float(r["started"]) + 1
            except (psutil.Error, KeyError, ValueError, TypeError):
                return False
        with self._lock:
            records = self._records()
            live = [r for r in records if alive(r)]
            gone = [r["path"] for r in records if r not in live]
            for p in dict.fromkeys(gone):
                if not any(_key(r["path"]) == _key(p) for r in live) and not refused(Path(p), self.root):
                    revoke(Path(p), self.sid_text)
            self._save(live)
        return gone

    def mine(self) -> list[str]:
        return [r["path"] for r in self._records() if r.get("pid") == os.getpid()]

    def delete_profile(self) -> None:
        """Remove the AppContainer profile (uninstall, and test-only names)."""
        userenv.DeleteAppContainerProfile(self.name)

    # ---------------------------------------------------------------- tool folders

    def tools(self) -> list[str]:
        """The tool folders for PATH; the ones outside Windows and Program Files are granted RX
        once per process and revoked at exit."""
        if self._tools is None:
            on_path, grants = tool_folders()
            # The sandbox's own site folder (sitecustomize.py only, on PYTHONPATH), RX on it alone.
            grants = [*grants, str(Path(__file__).resolve().parent / "site")]
            granted = []
            for p in grants:
                try:
                    self.grant(Path(p), "RX")
                    granted.append(p)
                except (PermissionError, OSError):
                    pass                    # a refused or ungrantable folder stays unreadable
            atexit.register(self._revoke_tools, granted)
            self._tools = (on_path, granted)
        return self._tools[0]

    def _revoke_tools(self, granted: list[str]) -> None:
        for p in granted:
            try:
                self.revoke(Path(p))
            except Exception:
                pass

    def env(self, tmp: Path) -> dict:
        return clean_env(tmp, self.tools())

    # ---------------------------------------------------------------- starting a process

    def start(self, command_line: str, cwd, *, env: dict, network: bool = False,
              stdin: bytes | None = None, live: bool = False, keep_stderr: bool = False,
              processes: int | None = None, memory: int | None = None) -> Process:
        """Start `command_line` in the container, in a job, its output (stdout and stderr) on one pipe.
        live=True: a two-way pipe for a long-lived program (an MCP server): `proc.stdin` stays
        open for writing, and stderr has a pipe of its own, read and dropped; with keep_stderr it
        is `proc.stderr` instead, for the caller to read (run_code). processes and memory: the
        job's limits (run_code: 1 process, 512 MB); None: [limits] sandbox.processes and
        sandbox.memory_bytes."""
        processes, memory = job_limits(processes, memory)
        if processes < 1 or memory < 64 * 1024 ** 2:
            raise ValueError("a job needs at least one process and 64 MB")
        sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
        out_r, out_w, in_r, in_w = w.HANDLE(), w.HANDLE(), w.HANDLE(), w.HANDLE()
        err_r, err_w = w.HANDLE(), w.HANDLE()
        if live:
            if not k32.CreatePipe(ctypes.byref(err_r), ctypes.byref(err_w), ctypes.byref(sa), 0):
                raise ctypes.WinError(ctypes.get_last_error())
            k32.SetHandleInformation(err_r, HANDLE_FLAG_INHERIT, 0)
        if not k32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), ctypes.byref(sa), 0):
            raise ctypes.WinError(ctypes.get_last_error())
        if not k32.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), ctypes.byref(sa), 0):
            raise ctypes.WinError(ctypes.get_last_error())
        k32.SetHandleInformation(out_r, HANDLE_FLAG_INHERIT, 0)     # our ends stay ours
        k32.SetHandleInformation(in_w, HANDLE_FLAG_INHERIT, 0)

        caps, count = None, 0
        if network:
            cap_sid = ctypes.c_void_p()
            adv.ConvertStringSidToSidW(INTERNET_CLIENT, ctypes.byref(cap_sid))
            caps = (SID_AND_ATTRIBUTES * 1)(SID_AND_ATTRIBUTES(cap_sid, SE_GROUP_ENABLED))
            count = 1
        sc = SECURITY_CAPABILITIES(self.sid, caps, count, 0)
        inherit = ((w.HANDLE * 3)(in_r.value, out_w.value, err_w.value) if live
                   else (w.HANDLE * 2)(in_r.value, out_w.value))
        size = ctypes.c_size_t()
        k32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
        attrs = ctypes.create_string_buffer(size.value)
        if not k32.InitializeProcThreadAttributeList(attrs, 2, 0, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        job = None
        pi = PROCESS_INFORMATION()
        try:
            for attr, value, n in ((PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, ctypes.byref(sc), ctypes.sizeof(sc)),
                                   (PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherit, ctypes.sizeof(inherit))):
                if not k32.UpdateProcThreadAttribute(attrs, 0, attr, value, n, None, None):
                    raise ctypes.WinError(ctypes.get_last_error())
            si = STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(si)
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = \
                in_r, out_w, (err_w if live else out_w)
            si.lpAttributeList = ctypes.cast(attrs, ctypes.c_void_p)
            block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in env.items()) + "\0")
            line = ctypes.create_unicode_buffer(command_line)
            flags = (EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW | CREATE_SUSPENDED
                     | CREATE_UNICODE_ENVIRONMENT)
            if not k32.CreateProcessW(None, line, None, None, True, flags, block, str(cwd), ctypes.byref(si),
                                      ctypes.byref(pi)):
                err = ctypes.get_last_error()
                raise OSError(f"the sandbox could not start the command: {ctypes.FormatError(err)} ({err})")
            try:
                job = self._job(processes, memory)
                if not k32.AssignProcessToJobObject(job, pi.hProcess):
                    raise ctypes.WinError(ctypes.get_last_error())
            except Exception:
                k32.TerminateProcess(pi.hProcess, 1)        # never let it run outside a job
                for h in (pi.hThread, pi.hProcess, job):
                    if h:
                        k32.CloseHandle(h)
                raise
            k32.ResumeThread(pi.hThread)
        except Exception:
            for h in (out_r, in_w):
                k32.CloseHandle(h)
            raise
        finally:
            k32.DeleteProcThreadAttributeList(attrs)
            k32.CloseHandle(out_w)                  # the child holds its own copies now
            k32.CloseHandle(in_r)
            if live:
                k32.CloseHandle(err_w)

        stdin_fd = msvcrt.open_osfhandle(in_w.value, 0)
        feed = os.fdopen(stdin_fd, "wb")
        if live:
            err = os.fdopen(msvcrt.open_osfhandle(err_r.value, os.O_RDONLY), "rb")
            if not keep_stderr:
                threading.Thread(target=lambda: [None for _ in iter(lambda: err.read1(65536), b"")],
                                 daemon=True).start()          # drained, never shown: a server's log
            proc = Process(pi, job, msvcrt.open_osfhandle(out_r.value, os.O_RDONLY))
            proc.stdin = feed
            proc.stderr = err if keep_stderr else None
            return proc

        def write_stdin():
            try:
                if stdin:
                    feed.write(stdin)
            except OSError:
                pass
            finally:
                try:
                    feed.close()
                except OSError:
                    pass
        threading.Thread(target=write_stdin, daemon=True).start()
        return Process(pi, job, msvcrt.open_osfhandle(out_r.value, os.O_RDONLY))

    @staticmethod
    def _job(processes: int | None = None, memory: int | None = None):
        processes, memory = job_limits(processes, memory)
        job = k32.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                                                 | JOB_OBJECT_LIMIT_JOB_MEMORY)
        info.BasicLimitInformation.ActiveProcessLimit = processes
        info.JobMemoryLimit = memory
        ui = w.DWORD(sum(v for k, v in UI_LIMITS.items() if k not in DROPPED_UI_LIMITS))
        if not (k32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info),
                                            ctypes.sizeof(info))
                and k32.SetInformationJobObject(job, JobObjectBasicUIRestrictions, ctypes.byref(ui),
                                                ctypes.sizeof(ui))):
            err = ctypes.get_last_error()
            k32.CloseHandle(job)
            raise ctypes.WinError(err)
        return job
