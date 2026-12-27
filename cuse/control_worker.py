"""control for windows that run as administrator (internal notes, phase 7).

The person's control has normal rights, so Windows keeps it out of such a window. With [desktop] reads = "control" cuse's device worker
(cuse/elevated.py), which has administrator rights already, starts `control-worker` (control's C-242) and asks it instead. That is a
program of its own with no server in it: it is reached only over the two pipes held here, and does seven background actions, no more.
What the helper and the device worker check, they check before anything comes here.

Not installed, not starting or gone: "not running", and cuse's own code does the work, as before.
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from . import control_program
from .control_client import Control, ControlError

STARTS = 15.0           # seconds it may take to say that it is ready
TIMEOUT = 30.0          # and to answer one call: by default less than the helper waits for the device worker ([limits] elevated.device_wait)
ENDS = 5.0              # and to end by itself, before it is ended by its handle
CREATE_NO_WINDOW = 0x08000000
STOPPED_EVENT = r"Local\ControlDaemon.Stopped"      # set while the person has Control stopped (control's StopSignal)
IS_STOPPED = "the person has stopped Control, so nothing more is done in this window until they start it again"
# Settings of the person's account that make .NET load other code: not into a process with administrator rights.
NOT_PASSED = ("DOTNET", "CORECLR", "COMPLUS", "COREHOST")


def command() -> list[str] | None:
    """The installed program, None when there is none. Never `controld`: one that does not know what it is asked for starts as the
    whole daemon, with its ports, and here that would be with administrator rights."""
    exe = control_program.program("control-worker.exe", administrator=True)
    return [exe] if exe else None


_kernel32 = None


def _kernel():
    """kernel32, loaded once: loading it is most of what a look at the event cost (21 us, 2 without)."""
    global _kernel32
    if _kernel32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenEventW.restype = ctypes.c_void_p
        k.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        _kernel32 = k
    return _kernel32


def stopped() -> bool:
    """Whether the person has Control stopped. Control looks too; this is for what cuse would do itself, in any window
    (agent/native/stop.py). Only opened, never made: made with administrator rights the event would keep Control from starting. No
    handle is kept, else the event would outlive Control. One that is there but cannot be read counts as stopped, as in Control's
    own FollowsStop: a wrong yes costs a question, a wrong no goes round the person's stop."""
    if sys.platform != "win32":
        return False
    k = _kernel()
    event = k.OpenEventW(0x00100000, False, STOPPED_EVENT)          # SYNCHRONIZE
    if not event:
        return ctypes.get_last_error() != 2     # 2: there is none, Control does not run. Anything else: it cannot be told
    try:
        return k.WaitForSingleObject(event, 0) != 258               # 258: not set
    finally:
        k.CloseHandle(event)


def start() -> "WorkerControl | None":
    line = command()
    return WorkerControl(line) if line else None


def act(win, control: dict, text, option, asked: bool) -> tuple:
    """Window.act in the device worker, with a fill asked of control first: Window.act itself does not. Whatever control leaves to cuse
    goes through all of Window.act's checks. `asked`: control-worker
    looks at the element before it is pressed; when it does not, the app is asked here."""
    from agent.native import window
    from agent.native.control_tree import Node
    element, read_as = win._element(control)
    fell_back = False
    if control.get("kind") == "fill" and read_as is not None and not control.get("covered_by") and \
            control.get("role") != "terminal" and control.get("where") != "off screen" and win._by_control(element) and \
            not window._in_browser(element):         # a page may not know of a text set from outside
        done = win.control_fill(element, text)
        if done is not None:
            return done
        fell_back = True
    if (fell_back or not asked) and isinstance(element, Node):
        try:                            # its own IsEnabled is as it was read
            enabled = element.live.IsEnabled
        except Exception:               # noqa: BLE001  (gone, or the app does not answer)
            enabled = False
        if not enabled:
            return False, {"why": "it is no longer there or not enabled"}
    return win.act(control, text=text, option=option)


class WorkerControl(Control):
    """The same calls as `Control`, over the program's pipes. Once it is gone it stays gone: the device worker lives half an hour at most."""

    def __init__(self, line: list[str]):
        super().__init__(port=0, token="")
        self._said: queue.Queue = queue.Queue()
        self._ending = threading.Lock()
        self._ready = False
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(NOT_PASSED)}
        try:
            self._process = subprocess.Popen(line, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                             cwd=str(Path(line[0]).parent), creationflags=CREATE_NO_WINDOW)
        except OSError:
            self._process = None
            return
        threading.Thread(target=self._listen, args=(self._process.stdout,), daemon=True, name="cuse-control-worker").start()

    def _listen(self, output) -> None:
        with output:
            for line in output:
                self._said.put(line)
        self._said.put(None)            # it has ended

    def _next(self, seconds: float):
        """The next line it says, read; None when it says none in time, has ended or says something else."""
        try:
            line = self._said.get(timeout=seconds)
            return None if line is None else json.loads(line)
        except (queue.Empty, ValueError):
            return None

    def call(self, action: str, **args) -> dict:
        try:
            return self._called(action, args)
        except ControlError as e:
            if e.code != "killed" and stopped():        # cuse does some of what fails here itself, but never round a stop
                raise ControlError("killed", IS_STOPPED, e.delivered) from None
            raise

    def _called(self, action: str, args: dict) -> dict:
        with self._lock:
            if not self._ready and self._process is not None:
                hello = self._next(STARTS)
                self._ready = isinstance(hello, dict) and hello.get("worker") == 1
                if not self._ready:
                    self.end()          # another program: it must not stay
            if self._process is None:
                raise ControlError("not_running", "control did not start with administrator rights", False)
            self._id += 1
            try:
                self._process.stdin.write(json.dumps({"id": self._id, "action": action, "args": args}).encode("ascii") + b"\n")
                self._process.stdin.flush()
                said = self._next(TIMEOUT)
            except (OSError, ValueError):       # its input is closed
                said = None
            if not isinstance(said, dict) or said.get("id") != self._id or not isinstance(said.get("result"), dict):
                self.end()              # so that a late answer is never taken for the next call's
                raise ControlError("connection_lost", f"control did not answer {action}; it may have been done, "
                                   "so look before repeating it")
            return self._checked(said["result"])

    def running(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

    def end(self) -> None:
        with self._ending:
            process, self._process = self._process, None
            if process is None:
                return
            try:
                process.stdin.close()   # it ends when its input does
            except OSError:
                pass                    # it is gone already
            try:
                process.wait(ENDS)
            except subprocess.TimeoutExpired:
                process.kill()          # this child, by its handle

    close = hang_up = end

    # What `Control` does over HTTP, with the person's token: never from here.
    def _connect(self):
        raise ControlError("not_running", "control-worker is not reached over a port", False)

    def another(self):
        raise ControlError("not_running", "control-worker has one connection", False)
