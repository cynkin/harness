"""control on cuse's own desktop (internal notes, phase 4).

The control program on the person's desktop cannot see the windows of another one. So with [desktop] own = "on" and reads = "control"
cuse starts a second one there (`controld --private`, control's C-222): its own port, cuse's key given over its input (for any
other it gives no session without limits, C-246), no hotkey and so no real input. It stops when the person stops control, and ends when cuse closes that input or is gone.

It starts beside the run; the first call waits for it. One that does not come up counts as "not running", and cuse's own code
does the work, as before.
"""
from __future__ import annotations

import ctypes
import json
import msvcrt
import os
import subprocess
import threading
from ctypes import wintypes as w

from .. import control_program
from ..control_client import Control, ControlError, cuse_key
from .own_desktop import CREATE_NO_WINDOW, PROCESS_INFORMATION, STARTUPINFO

STARTS = 15.0               # seconds it may take to say its port
ENDS_MS = 3000              # and to end by itself, before it is ended by its handle
EXTENDED_STARTUPINFO_PRESENT, STARTF_USESTDHANDLES = 0x00080000, 0x100
HANDLE_LIST, HANDLE_FLAG_INHERIT = 0x00020002, 1


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [("info", STARTUPINFO), ("attributes", ctypes.c_void_p)]


def command() -> list[str] | None:
    """The installed control program, started for cuse alone; None when it is not installed."""
    exe = control_program.program("controld.exe")
    return [exe, "--private"] if exe else None


def _kernel():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p, w.LPCWSTR,
                                 ctypes.c_void_p, ctypes.c_void_p]
    k.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    k.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                                            ctypes.c_void_p, ctypes.c_void_p]
    k.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    k.SetHandleInformation.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    k.CloseHandle.argtypes = [w.HANDLE]
    return k


def _start(desktop: str | None, line: list[str]):
    """(process handle, its input, its output). subprocess cannot name a desktop, so this is CreateProcess itself; the program
    inherits its two pipe ends and no other handle of cuse's."""
    k = _kernel()
    child_in, to_child = os.pipe()
    from_child, child_out = os.pipe()
    try:
        ends = (w.HANDLE * 2)(msvcrt.get_osfhandle(child_in), msvcrt.get_osfhandle(child_out))
        for h in ends:
            k.SetHandleInformation(h, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
        size = ctypes.c_size_t()
        k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        room = ctypes.create_string_buffer(size.value)
        if not k.InitializeProcThreadAttributeList(room, 1, 0, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not k.UpdateProcThreadAttribute(room, 0, HANDLE_LIST, ends, ctypes.sizeof(ends), None, None):
                raise ctypes.WinError(ctypes.get_last_error())
            si, pi = _StartupInfoEx(), PROCESS_INFORMATION()
            si.info.cb, si.info.lpDesktop, si.info.dwFlags = ctypes.sizeof(si), desktop, STARTF_USESTDHANDLES
            si.info.hStdInput, si.info.hStdOutput, si.info.hStdError = ends[0], ends[1], ends[1]
            si.attributes = ctypes.addressof(room)
            if not k.CreateProcessW(None, ctypes.create_unicode_buffer(subprocess.list2cmdline(line)), None, None, True,
                                    CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT, None, None, ctypes.byref(si), ctypes.byref(pi)):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            k.DeleteProcThreadAttributeList(room)
    except OSError:
        os.close(to_child)
        os.close(from_child)
        raise
    finally:
        os.close(child_in)
        os.close(child_out)
    k.CloseHandle(pi.hThread)
    return pi.hProcess, os.fdopen(to_child, "w", encoding="utf-8"), os.fdopen(from_child, encoding="utf-8", errors="replace")


class OwnControl(Control):
    """The connection to a control started for this alone, on `desktop` (a name; None: this process's). OSError: not started."""

    def __init__(self, desktop: str | None, line: list[str]):
        key = cuse_key()
        if not key:
            raise OSError("control has made no key for cuse")
        super().__init__(port=0, token=key)
        self._ready, self._up = threading.Event(), False
        self._ending = threading.Lock()
        self._process, self._input, output = _start(desktop, line)
        threading.Thread(target=self._listen, args=(output,), daemon=True, name="cuse-own-control").start()

    def _listen(self, output) -> None:
        with output:
            try:
                self._input.write(self._token + "\n")
                self._input.flush()
                self.port = int(json.loads(output.readline())["mcp_port"])
                self._up = True
            except (OSError, ValueError, KeyError, TypeError):
                pass
            if not self._up:
                self._stop()                # another program, or an older controld: it must not stay
            self._ready.set()
            while self._up and output.readline():       # what it prints later must not fill the pipe
                pass

    def _wait(self) -> None:
        if not self._ready.wait(STARTS) or not self._up:
            raise ControlError("not_running", "control did not start on cuse's own desktop", False)

    def _connect(self):
        self._wait()
        return super()._connect()

    def another(self) -> Control:
        self._wait()
        return super().another()

    def running(self) -> bool:
        with self._ending:
            return self._process is not None and _kernel().WaitForSingleObject(self._process, 0) != 0

    def _stop(self) -> None:
        with self._ending:
            if self._process is None:
                return
            k = _kernel()
            try:
                self._input.close()         # it ends when its input does
            except OSError:
                pass                        # it is gone already
            if k.WaitForSingleObject(self._process, ENDS_MS) != 0:
                k.TerminateProcess(self._process, 1)
            k.CloseHandle(self._process)
            self._process = None

    def end(self) -> None:
        """Ends the program too; `close` ends only the session."""
        self._stop()                    # first: a call still waiting for its answer holds the lock, and fails now
        with self._lock:
            self._hang_up()
            self._session = ""
