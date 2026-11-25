"""Sharing the PC with the person (docs/designs/core-next.md, C1).

Two things live here:

  * `hands()`: has the person used the mouse or keyboard just now? The device layer calls
    `sent()` whenever it sends input of its own, so its own input is not taken for theirs.
  * `Handover`: one key (default Alt+X) that takes the PC from the agent and hands it
    back. Paused, every real input waits in `wait_turn()`; the key, or `resume()`, lets it go on.

Not wired yet: the device layer (agent/primitives.py and the screen tools) must call
`handover.wait_turn()` and `hands()` before each real input and `sent()` after, and must look
again after a hand-back. Built by the designing model on 17 Nov and only lightly checked, by
the owner's choice. Windows only; elsewhere everything here says "nobody is using the PC".
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time

WINDOWS = sys.platform == "win32"


def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)
MOD = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
KEYS = {**{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"}, "pause": 0x13, "scrolllock": 0x91, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B, "esc": 0x1B}
_last_sent = 0.0
_lock = threading.Lock()


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def sent() -> None:
    """The agent just sent input of its own."""
    global _last_sent
    with _lock:
        _last_sent = time.monotonic()


def idle_seconds() -> float:
    """Seconds since any input reached this session (the person's or the agent's)."""
    if not WINDOWS:
        return 1e9
    info = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 1e9
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def hands(quiet: float | None = None) -> bool:
    """True when the person used the mouse or keyboard within `quiet` seconds and that input was
    not the agent's own."""
    quiet = _limit("apps.handover_quiet") if quiet is None else quiet
    idle = idle_seconds()
    if idle >= quiet:
        return False
    with _lock:
        since_ours = time.monotonic() - _last_sent
    return not (since_ours - idle <= _limit("apps.own_input") and since_ours >= idle - 0.05)   # the last input was ours


def parse_key(text: str) -> tuple[int, int]:
    """("alt+x") -> (modifiers, virtual key). ValueError when it is not a key we take."""
    parts = [p.strip().lower() for p in str(text).split("+") if p.strip()]
    mods = 0
    for p in parts[:-1]:
        if p not in MOD:
            raise ValueError(f"unknown modifier {p!r}; use ctrl, alt, shift, win")
        mods |= MOD[p]
    if not parts or parts[-1] not in KEYS or not mods:
        raise ValueError("the key is one or more of ctrl, alt, shift, win and then one of: " + ", ".join(KEYS))
    return mods, KEYS[parts[-1]]


class Handover:
    """The one key. `paused` is who has the PC: True, the person; False, the agent."""

    def __init__(self, key: str = "alt+x", on_change=None):
        self.key, self.on_change = key, on_change
        self._go = threading.Event()
        self._go.set()
        self.why = ""                               # "key" | "hands" | ""
        self.changed = 0.0                          # when the PC last came back to the agent
        self._thread = None
        self._tid = 0
        self.registered = False

    @property
    def paused(self) -> bool:
        return not self._go.is_set()

    def pause(self, why: str = "key") -> None:
        if not self.paused:
            self.why = why
            self._go.clear()
            self._tell()

    def resume(self) -> None:
        if self.paused:
            self.why = ""
            self.changed = time.monotonic()
            self._go.set()
            self._tell()

    def toggle(self) -> None:
        self.resume() if self.paused else self.pause("key")

    def _tell(self) -> None:
        if self.on_change:
            try:
                self.on_change(self.paused, self.why)
            except Exception:
                pass

    def wait_turn(self, cancelled=lambda: False, poll: float = 0.1) -> bool:
        """Block while the person has the PC. Before returning, also yield to hands on the mouse
        or keyboard: that pauses, and only the key or resume() ends it. False when cancelled.
        After a True return the caller must look again if `handed_back_since(t)` says so."""
        while True:
            if cancelled():
                return False
            if self.paused:
                self._go.wait(poll)
                continue
            if hands():
                self.pause("hands")
                continue
            return True

    def handed_back_since(self, t: float) -> bool:
        """Did the PC come back from the person after monotonic time `t`? Then nothing known
        before `t` about the screen may be trusted."""
        return self.changed > t

    # -- the key itself

    def start(self) -> bool:
        """Register the key and listen for it on a thread of its own. False when another program
        owns the key (the caller must then refuse to work by sight, or offer another key)."""
        if not WINDOWS or self._thread:
            return self.registered
        ready = threading.Event()

        def listen():
            user32 = ctypes.windll.user32
            self._tid = ctypes.windll.kernel32.GetCurrentThreadId()
            try:
                mods, vk = parse_key(self.key)
            except ValueError:
                ready.set()
                return
            self.registered = bool(user32.RegisterHotKey(None, 1, mods | 0x4000, vk))    # MOD_NOREPEAT
            ready.set()
            if not self.registered:
                return
            msg = ctypes.wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:           # WM_HOTKEY
                    self.toggle()
            user32.UnregisterHotKey(None, 1)

        import ctypes.wintypes                      # noqa: F401  (MSG)
        self._thread = threading.Thread(target=listen, daemon=True, name="cuse-handover-key")
        self._thread.start()
        ready.wait(2)
        return self.registered

    def stop(self) -> None:
        """Release the key (no run uses real input any more)."""
        if WINDOWS and self._thread and self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)    # WM_QUIT
        self._thread, self._tid, self.registered = None, 0, False
        self.resume()


def label(handover: Handover) -> str:
    """The pill's words."""
    key = "+".join(p.capitalize() for p in handover.key.split("+"))
    return f"Paused for you - {key} to hand back" if handover.paused else f"cuse is working - {key} to take over"


_shared: Handover | None = None


def shared(key: str = "alt+x") -> Handover:
    """The one Handover of this process, its key registered on first use."""
    global _shared
    if _shared is None:
        _shared = Handover(key)
        _shared.start()
    return _shared
