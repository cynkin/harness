"""cuse's own desktop (docs/designs/core-next.md, C2; internal notes).

With `[desktop] own = "on"` the app tools work on a second Windows desktop that cuse makes
for the run, so the person keeps their screen, pointer and keyboard. What the spikes showed
decides the rules here:

- Programs start on that desktop (CreateProcess with lpDesktop). Store (UWP) apps cannot run
  there and are refused.
- Every call that reads or acts on windows runs on one thread attached to that desktop
  (SetThreadDesktop): finding windows, UI Automation, PrintWindow.
- Acting is by UI Automation patterns and posted messages only. Real input (SendInput, the
  pointer) goes to the person's desktop, so a window action that would need it is refused
  with `NoRealInput` instead (controls a toolkit draws itself, canvas apps).
- The desktop and what was started on it are closed at the end of the run, by handle.
"""
from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import threading
from ctypes import wintypes as w

GENERIC_ALL = 0x10000000
CREATE_NO_WINDOW = 0x08000000


class NoRealInput(RuntimeError):
    """The action needs the real mouse or keyboard, which only reach the person's desktop."""


class STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                ("hStdError", w.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


class Worker:
    """One thread on the agent's desktop; `call(fn, ...)` runs fn there and returns its result."""

    def __init__(self, desk):
        self.q: queue.Queue = queue.Queue()
        ready, self.error = threading.Event(), ""

        def loop():
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            if not user32.SetThreadDesktop(desk):
                self.error = ctypes.FormatError(ctypes.get_last_error())
                ready.set()
                return
            try:
                import comtypes
                comtypes.CoInitialize()
            except Exception:  # noqa: BLE001  (UI Automation then fails per call, with its reason)
                pass
            ready.set()
            while True:
                item = self.q.get()
                if item is None:
                    return
                fn, args, kw, box, done = item
                try:
                    box["value"] = fn(*args, **kw)
                except BaseException as e:  # noqa: BLE001  (raised again on the caller's thread)
                    box["error"] = e
                done.set()

        self.thread = threading.Thread(target=loop, daemon=True, name="cuse-own-desktop")
        self.thread.start()
        ready.wait(10)
        if self.error:
            raise OSError(f"cannot attach to cuse's own desktop: {self.error}")

    def call(self, fn, *args, **kw):
        if threading.current_thread() is self.thread:
            return fn(*args, **kw)
        box, done = {}, threading.Event()
        from agent.native import stop
        self.q.put((stop.carried(fn), args, kw, box, done))      # Control's stop is asked about there too
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def stop(self):
        self.q.put(None)


class OnWorker:
    """Every method of `obj` runs on the worker; a Window it returns is wrapped the same way."""

    def __init__(self, obj, worker: Worker):
        object.__setattr__(self, "_obj", obj)
        object.__setattr__(self, "_worker", worker)

    def __getattr__(self, name):
        value = getattr(self._obj, name)
        if not callable(value):
            return value

        def run(*args, **kw):
            out = self._worker.call(value, *args, **kw)
            return OnWorker(out, self._worker) if _is_window(out) else out
        return run

    def __setattr__(self, name, value):
        setattr(self._obj, name, value)


def _is_window(x) -> bool:
    return type(x).__name__ == "Window" and type(x).__module__.endswith("native.window")


def make(base_cls):
    """The OwnDesktop class over the app tools' own Desktop (passed in: no import cycle)."""

    class OwnDesktop(base_cls):
        def __init__(self, name: str | None = None):
            super().__init__()
            self.u = ctypes.WinDLL("user32", use_last_error=True)
            self.k = ctypes.WinDLL("kernel32", use_last_error=True)
            self.u.CreateDesktopW.restype = w.HANDLE
            self.u.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
            self.u.CloseDesktop.argtypes = [w.HANDLE]
            self.u.EnumDesktopWindows.argtypes = [w.HANDLE, ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM), w.LPARAM]
            self.name = name or f"cuse-agent-{os.getpid()}"
            self.desk = self.u.CreateDesktopW(self.name, None, None, 0, GENERIC_ALL, None)
            if not self.desk:
                raise OSError("cannot make cuse's own desktop: " + ctypes.FormatError(ctypes.get_last_error()))
            self.started: list = []                 # process handles this desktop started

        # windows: only those on cuse's desktop
        def top_windows(self) -> list[int]:
            found = []
            each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

            def collect(h, _):
                if self.u.IsWindowVisible(h) and not self.u.GetWindow(h, 4):     # GW_OWNER: none
                    found.append(int(h))
                return True
            self.u.EnumDesktopWindows(self.desk, each(collect), 0)
            return found

        def foreground(self) -> int:
            wins = self.top_windows()
            return wins[0] if wins else 0

        def locked(self) -> bool:
            return False            # the person's lock screen does not stop work out of sight

        def launch(self, spec: dict) -> None:
            how = spec["how"]
            if how not in ("file", "exe", "name"):
                raise NoRealInput("a Store app cannot open on cuse's own desktop; turn [desktop] own off for it")
            path = str(spec["path"])
            if how == "exe":
                line = subprocess.list2cmdline([path, *[str(a) for a in spec.get("args") or []]])
                cwd = os.path.dirname(path) if os.path.isabs(path) else None
            else:                   # a file in its default app, or an App Paths name: as `start` does
                comspec = os.environ.get("ComSpec", r"C:\Windows\System32\cmd.exe")
                line = subprocess.list2cmdline([comspec, "/d", "/c", "start", "", path])
                cwd = None
            si = STARTUPINFO()
            si.cb = ctypes.sizeof(si)
            si.lpDesktop = self.name
            pi = PROCESS_INFORMATION()
            buf = ctypes.create_unicode_buffer(line)
            flags = CREATE_NO_WINDOW if how != "exe" else 0
            if not self.k.CreateProcessW(None, buf, None, None, False, flags, None, cwd, ctypes.byref(si), ctypes.byref(pi)):
                raise OSError("could not start it on cuse's own desktop: " + ctypes.FormatError(ctypes.get_last_error()))
            self.k.CloseHandle(pi.hThread)
            self.started.append(pi.hProcess)

        def window(self, hwnd):
            win = super().window(hwnd)
            win.own_desktop = True  # agent/native/window.py: real input refused, patterns and posts only
            return win

        def survey(self, hwnd, reads="python"):
            return super().survey(hwnd, reads if has_control() else "python")

        def close(self) -> None:
            """End what this desktop started (by handle), then close the desktop itself."""
            for h in self.started:
                self.k.TerminateProcess(h, 0)
                self.k.CloseHandle(h)
            self.started.clear()
            for h in self.top_windows():            # what those started in turn: asked to close
                self.post_close(h)
            if self.desk:
                self.u.CloseDesktop(self.desk)
                self.desk = None

    return OwnDesktop


_active = None
_control = None         # (the control started there, what control_tree used before)


def start(base_cls, control: bool = False):
    """Make the desktop and its worker; returns (proxy for the tools, the real object). `control`: also start the control
    program there (own_control.py). Without it, or when it does not start, cuse's own code reads and acts there."""
    global _active
    if sys.platform != "win32":
        raise OSError("cuse's own desktop is Windows only")
    real = make(base_cls)()
    worker = Worker(real.desk)
    _active = (real, worker)
    if control:
        _start_control(real, worker)
    return OnWorker(real, worker), real


def _start_control(real, worker) -> None:
    global _control
    from agent.native import control_tree

    from . import own_control
    line = own_control.command()
    if line is None:
        return
    try:
        there = own_control.OwnControl(real.name, line)
    except OSError:
        return
    _control = (there, control_tree.use(there, worker.call))


def _end_control() -> None:
    global _control
    if _control is None:
        return
    from agent.native import control_tree
    there, before = _control
    _control = None
    control_tree.use(before)
    there.end()


def has_control() -> bool:
    """Was a control program started on cuse's own desktop?"""
    return _control is not None


def stop() -> None:
    global _active
    if _active is None:
        return
    real, worker = _active
    _active = None
    try:
        _end_control()                  # before the desktop: a program on it keeps it open
        worker.call(real.close)
    finally:
        worker.stop()


def active() -> bool:
    """Is a run working on cuse's own desktop now?"""
    return _active is not None


def on(fn, *args, **kw):
    """`fn` run on the own desktop's thread when one is active, else here (the person's desktop)."""
    if _active is None:
        return fn(*args, **kw)
    return _active[1].call(fn, *args, **kw)
