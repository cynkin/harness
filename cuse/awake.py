"""Keep the PC from idle-sleeping while a run works, and a clock that stops while it sleeps.

See docs/designs/keep-awake.md. hold() makes one Windows power request (system required) shared
by every run in the process; it never changes a power setting, and a closed lid or a chosen Sleep
still sleep. keep_display() adds the display to that request until the last run ends: a run that uses
app windows through control asks for it, because a display that goes off locks many PCs. clock() is
seconds that do not advance during standby, so a run's seconds budget is not spent by a night asleep. Off Windows, or when a call fails, both fall back quietly.
"""
from __future__ import annotations

import contextlib
import ctypes
import sys
import threading
import time

REASON = "cuse is running a task"
_lock = threading.Lock()
_holders = 0
_handle = None
_display = False


class _ReasonContext(ctypes.Structure):
    _fields_ = [("Version", ctypes.c_ulong), ("Flags", ctypes.c_ulong), ("SimpleReasonString", ctypes.c_wchar_p)]


POWER_REQUEST_CONTEXT_VERSION = 0
POWER_REQUEST_CONTEXT_SIMPLE_STRING = 0x1
POWER_REQUEST_DISPLAY_REQUIRED = 0
POWER_REQUEST_SYSTEM_REQUIRED = 1


def _kernel32():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.windll.kernel32
    except Exception:
        return None


def _make():
    """The power request's handle, set to system required; None when it cannot be made."""
    k = _kernel32()
    if k is None:
        return None
    try:
        k.PowerCreateRequest.restype = ctypes.c_void_p
        k.PowerCreateRequest.argtypes = [ctypes.POINTER(_ReasonContext)]
        k.PowerSetRequest.argtypes = [ctypes.c_void_p, ctypes.c_int]
        reason = _ReasonContext(POWER_REQUEST_CONTEXT_VERSION, POWER_REQUEST_CONTEXT_SIMPLE_STRING, REASON)
        handle = k.PowerCreateRequest(ctypes.byref(reason))
        if not handle or handle == ctypes.c_void_p(-1).value:
            return None
        if not k.PowerSetRequest(handle, POWER_REQUEST_SYSTEM_REQUIRED):
            k.CloseHandle(ctypes.c_void_p(handle))
            return None
        return handle
    except Exception:
        return None


def _display_on(handle) -> bool:
    k = _kernel32()
    try:
        return bool(k.PowerSetRequest(handle, POWER_REQUEST_DISPLAY_REQUIRED))
    except Exception:
        return False


def keep_display() -> bool:
    """The display stays on too, until the last hold ends. Nothing outside a hold, or with keep_awake = 0. True: it is asked for."""
    global _display
    with _lock:
        if _handle is not None and not _display:
            _display = _display_on(_handle)
        return _display


def _clear(handle) -> None:
    k = _kernel32()
    if k is None or not handle:
        return
    try:
        k.PowerClearRequest.argtypes = [ctypes.c_void_p, ctypes.c_int]
        k.PowerClearRequest(handle, POWER_REQUEST_DISPLAY_REQUIRED)     # nothing happens when it was not set
        k.PowerClearRequest(handle, POWER_REQUEST_SYSTEM_REQUIRED)
        k.CloseHandle(ctypes.c_void_p(handle))
    except Exception:
        pass


@contextlib.contextmanager
def hold(on: bool = True):
    """While inside, the PC does not idle-sleep. Counted: nested and parallel holds share one request."""
    global _holders, _handle, _display
    if not on:
        yield
        return
    with _lock:
        _holders += 1
        if _holders == 1:
            _handle = _make()
    try:
        yield
    finally:
        with _lock:
            _holders -= 1
            if _holders == 0:
                handle, _handle, _display = _handle, None, False
                _clear(handle)


def holding() -> bool:
    """Whether a power request is held now (for tests and the status line)."""
    with _lock:
        return _handle is not None


def clock() -> float:
    """Seconds that do not advance while the PC sleeps or hibernates (Windows'
    QueryUnbiasedInterruptTime); time.monotonic() elsewhere or if that call fails."""
    k = _kernel32()
    if k is not None:
        try:
            n = ctypes.c_ulonglong(0)
            if k.QueryUnbiasedInterruptTime(ctypes.byref(n)):
                return n.value / 10_000_000
        except Exception:
            pass
    return time.monotonic()
