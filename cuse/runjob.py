"""Runs live in a Windows Job object, so a nested cuse knows it was started by a run (run-job.md).

`enter()` puts this cuse process in the named job `Local\\cuse-runs`. The job allows no breakaway,
so every process a run starts, and their children, stay in it. A cuse that was already in the job
when it started is a nested one: `trusted_env` then gives None for the variables that would point
it at settings a run wrote. The answer is fixed at the first question, before this process joins.
The job sets no limits and kills nothing: it only tags. Off Windows every check says "not nested"
(Linux: internal notes)."""
from __future__ import annotations

import os
import sys

JOB_NAME = "Local\\cuse-runs"
# The variables a nested cuse ignores: each one swaps settings the run could have written.
NESTED_IGNORED = ("CUSE_HOME", "CUSE_CONFIG", "CUSE_POLICY")
ENABLED = True              # tests' conftest.py sets False, so pytest itself never joins the job

_started_nested: bool | None = None
_said: set[str] = set()
_job = None                 # the handle, kept open for the process's life
_untrusted = ""             # why enter() could not join a job it trusts; runs then refuse to start
_nested_why = ""            # why this cuse counts as nested when it is not simply inside the job


QUERY, ASSIGN, SET_ATTRIBUTES = 0x0004, 0x0001, 0x0010
WRITE_DAC, WRITE_OWNER = 0x00040000, 0x00080000
ALREADY_EXISTS = 183
BREAKAWAY = 0x00000800 | 0x00001000      # JOB_OBJECT_LIMIT_BREAKAWAY_OK | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK
# Everyone may only query the job and put a process in it. The OWNER RIGHTS entry takes away the
# owner's implicit WRITE_DAC and READ_CONTROL, so no process, the creator's children included, can
# give itself the right to change the job's limits (Opus review of 8 Dec).
JOB_SDDL = "D:P(A;;0x5;;;OW)(A;;0x5;;;WD)"


def _k32():
    import ctypes
    from ctypes import wintypes as w
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenJobObjectW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
    k32.OpenJobObjectW.restype = w.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k32.CreateJobObjectW.restype = w.HANDLE
    k32.IsProcessInJob.argtypes = [w.HANDLE, w.HANDLE, ctypes.POINTER(w.BOOL)]
    k32.IsProcessInJob.restype = w.BOOL
    k32.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k32.AssignProcessToJobObject.restype = w.BOOL
    k32.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
    k32.QueryInformationJobObject.restype = w.BOOL
    k32.GetCurrentProcess.restype = w.HANDLE
    k32.CloseHandle.argtypes = [w.HANDLE]
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    return k32


def _limit_flags(k32, job) -> int | None:
    """The job's basic limit flags, or None when they cannot be read."""
    import ctypes
    from ctypes import wintypes as w

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]
    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class EXTENDED(ctypes.Structure):          # the breakaway flags live in the extended limits
        _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]
    info = EXTENDED()
    if not k32.QueryInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info), None):
        return None
    return int(info.Basic.LimitFlags)


SPARES = 32                 # Local\cuse-runs-1 .. -32: see _names


def _names() -> list[str]:
    """The run job's name, then its spares (issue 69). A job is nested under the job its creator
    was in: when cuse is first started from a shell that is itself in a job (an IDE's terminal, a
    sandbox), `Local\\cuse-runs` belongs under that job, and Windows refuses every process outside
    it (error 5). And a job someone else made may have a handle with every right kept by its maker.
    So enter() joins only a job this process is inside or has just made fresh, trying each name in
    turn (the owner's choice (a), 9 Dec): every cuse after the first gets a spare of its own. Every
    name counts as the run job: a process in any of them was started by a run."""
    return [JOB_NAME] + [f"{JOB_NAME}-{i}" for i in range(1, SPARES + 1)]


def problem(name: str | None = None) -> str:
    """Why the named job cannot be trusted to tag a run's processes, or "": it lets processes leave
    it, or anyone may change its limits (someone else made it, not cuse)."""
    if os.name != "nt":
        return ""
    name = name or JOB_NAME
    k32 = _k32()
    # SET_ATTRIBUTES: anyone may change its limits. WRITE_DAC / WRITE_OWNER: anyone may give
    # themselves that right later (a DACL without the OWNER RIGHTS entry; Opus review of e4b39a9, 2).
    for right in (SET_ATTRIBUTES, WRITE_DAC, WRITE_OWNER):
        probe = k32.OpenJobObjectW(right, False, name)
        if probe:
            k32.CloseHandle(probe)
            return "any process may change its limits, so cuse did not make it"
    job = k32.OpenJobObjectW(QUERY, False, name)
    if not job:
        return ""
    try:
        flags = _limit_flags(k32, job)
    finally:
        k32.CloseHandle(job)
    if flags is None:
        return "its limits cannot be read"
    if flags & BREAKAWAY:
        return "it lets processes leave it"
    return ""


def _in_job() -> bool:
    """This process is in the named job now, or the job cannot be trusted (then every cuse counts
    as one a run may have started: the safe side). False when the job does not exist."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes as w
    global _nested_why
    k32 = _k32()
    for i, name in enumerate(_names()):
        job = k32.OpenJobObjectW(QUERY, False, name)
        if not job:
            continue
        try:
            got = w.BOOL(False)
            inside = bool(k32.IsProcessInJob(k32.GetCurrentProcess(), job, ctypes.byref(got))) and bool(got.value)
        finally:
            k32.CloseHandle(job)
        if inside:
            _nested_why = ""
            return True
        # Only the main name's trust matters to a cuse outside it: a spare someone planted must not
        # make the owner's own cuse count as run-started (Opus review of e4b39a9, 4).
        if i == 0 and (why := problem(name)):
            _nested_why = f"an untrusted job named {name} exists ({why})"
            return True
    return False


def _token_reduced() -> str:
    """Why this process's token may not see the named job by its name, or "": an AppContainer
    (`Local\\` resolves inside the container), below medium integrity, or a restricted token. Such
    a cuse is counted as nested (Opus review of e4b39a9, 3)."""
    import ctypes
    from ctypes import wintypes as w
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = w.HANDLE
    adv.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    adv.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    adv.IsTokenRestricted.argtypes = [w.HANDLE]
    adv.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    adv.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    adv.GetSidSubAuthority.argtypes = [ctypes.c_void_p, w.DWORD]
    adv.GetSidSubAuthority.restype = ctypes.POINTER(w.DWORD)
    token = w.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):     # TOKEN_QUERY
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    try:
        app = w.DWORD(0)
        size = w.DWORD(0)
        if not adv.GetTokenInformation(token, 29, ctypes.byref(app), ctypes.sizeof(app), ctypes.byref(size)):
            raise OSError(ctypes.get_last_error(), "TokenIsAppContainer")
        if app.value:
            return "an AppContainer"
        ctypes.set_last_error(0)
        if adv.IsTokenRestricted(token):
            return "a restricted token"
        if ctypes.get_last_error():
            raise OSError(ctypes.get_last_error(), "IsTokenRestricted")
        buf = ctypes.create_string_buffer(64)
        if not adv.GetTokenInformation(token, 25, buf, len(buf), ctypes.byref(size)):      # TokenIntegrityLevel
            raise OSError(ctypes.get_last_error(), "TokenIntegrityLevel")
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        rid = adv.GetSidSubAuthority(sid, adv.GetSidSubAuthorityCount(sid)[0] - 1)[0]
        if rid < 0x2000:                                    # SECURITY_MANDATORY_MEDIUM_RID
            return "below medium integrity"
        return ""
    finally:
        k32.CloseHandle(token)


def started_in_run_job() -> bool:
    """This cuse was started by a run: it was in the job before it could join it itself. A token
    that may not see the job by name, or a check that fails, counts as nested (fail closed)."""
    global _started_nested, _nested_why
    if _started_nested is None:
        try:
            reduced = _token_reduced() if os.name == "nt" else ""
            if reduced:
                _nested_why = f"this process runs as {reduced}"
                _started_nested = True
            else:
                _started_nested = _in_job()
        except OSError:
            _nested_why = "the run-job check failed"
            _started_nested = True
    return _started_nested


def _warn(why: str) -> None:
    print(f"cuse: WARNING: the run job {JOB_NAME} {why}. Processes this cuse starts would not be tagged "
          "as a run's, so this cuse starts no run (run-job.md).", file=sys.stderr)


def _create(k32, name: str | None = None):
    """Make the job with JOB_SDDL. The handle has every right: the caller closes it once it joined."""
    import ctypes
    from ctypes import wintypes as w

    class SA(ctypes.Structure):
        _fields_ = [("nLength", w.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", w.BOOL)]
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = w.BOOL
    sd = ctypes.c_void_p()
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(JOB_SDDL, 1, ctypes.byref(sd), None):
        return None, ctypes.get_last_error()
    try:
        sa = SA(ctypes.sizeof(SA), sd, False)               # never inherited by a child
        ctypes.set_last_error(0)                            # 183 after: the job was already there
        job = k32.CreateJobObjectW(ctypes.byref(sa), name or JOB_NAME)
        return job, ctypes.get_last_error()
    finally:
        k32.LocalFree(sd)


def enter() -> bool:
    """Join the job, made with JOB_SDDL when it does not exist yet. True when this process is in it
    after. Keeps only a QUERY and ASSIGN handle: no child can borrow a handle that changes limits.
    An untrusted main job, or all 33 names taken, is said loudly, and no run starts
    (run_refusal: fail closed, coordinator's review of 8 Dec)."""
    global _job, _untrusted
    if os.name != "nt" or not ENABLED:
        return False
    started_in_run_job()                    # decided before joining, never after
    if _job is not None:
        return True
    import ctypes
    from ctypes import wintypes as w
    k32 = _k32()

    def keep(job, name) -> bool:
        global _job, _untrusted
        _job = job
        if _untrusted:
            return True
        if why := problem(name):
            _untrusted = why
            _warn(why)
        return True

    # Every name, the main one included, by one rule (the owner's choice (a), 9 Dec): join a job
    # this process is already inside (a nested cuse), or one it has just made fresh (error 0).
    # Never one that already existed: whoever made it may still hold a handle with every right
    # (Opus reviews of e4b39a9). A taken name, of any kind, is skipped; all taken fails closed.
    if why := problem(JOB_NAME):                # a main job cuse cannot trust: no run, as before
        _untrusted = why
        _warn(why)
    for name in _names():
        job = k32.OpenJobObjectW(QUERY | ASSIGN, False, name)
        if job:
            got = w.BOOL(False)
            if k32.IsProcessInJob(k32.GetCurrentProcess(), job, ctypes.byref(got)) and got.value:
                return keep(job, name)
            k32.CloseHandle(job)
        full, err = _create(k32, name)
        if not full:
            continue                            # another kind of object, or a DACL that refuses
        if err != 0:                            # 183 (already there) or anything else: not made fresh
            k32.CloseHandle(full)
            continue
        try:
            job = k32.OpenJobObjectW(QUERY | ASSIGN, False, name)
            joined = bool(job) and bool(k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()))
        finally:
            k32.CloseHandle(full)               # the handle with every right goes at once
        if joined:
            return keep(job, name)
        if job:
            k32.CloseHandle(job)
    _untrusted = "could not be joined"
    _warn(_untrusted)
    return _in_job()


def run_refusal() -> str:
    """Why no run may start in this process, or "". When the run job is not one cuse trusts, a run's
    processes are not tagged, and a cuse one of them starts would honour CUSE_HOME: a home, and so
    a policy, the run chose. So runs fail closed; commands that start no run still work."""
    if not _untrusted:
        return ""
    return (f"cuse will not start a run: the run job {JOB_NAME} {_untrusted}. Another program holds "
            "that name. Close it, or sign out of Windows and back in, then try again. Settings, "
            "keys, /share and other commands that start no run still work (run-job.md).")


def trusted_env(name: str) -> str | None:
    """os.environ[name], or None when this is a nested cuse and `name` is one it ignores."""
    value = os.environ.get(name)
    if value and name in NESTED_IGNORED and started_in_run_job():
        if name not in _said:
            _said.add(name)
            why = (f"{_nested_why}, so it counts as started by a run" if _nested_why
                   else "this cuse was started by a run")
            print(f"cuse: {name} is ignored: {why}, so it uses the home's settings (run-job.md)",
                  file=sys.stderr)
        return None
    return value
