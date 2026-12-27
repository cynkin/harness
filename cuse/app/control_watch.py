"""What the app's windows hear about the control program (internal notes, "Control closed or stopped").

Closed: control is installed and to be used, but not open. Looked at when the app starts and every EVERY seconds while a window is open,
on a thread of its own; told once for each closing, over the event stream. control is never started from here.
Stopped: Runs tells the windows itself when a run is held. Here is only the end of that: while a run is held, or was let go on, the stop
is looked at every SOON seconds (one look at a named event, 2 us), and when Control runs again the offer and the leave are over.
"""
from __future__ import annotations

import sys
import threading
import time

from .. import control_program, control_worker

EVERY = 15.0            # seconds between two looks at whether control is open
AGAIN = 1.0             # one that did not answer is asked once more before anything is said: it may be starting, or the PC busy
SOON = 0.25             # shorter than a person needs to start Control and stop it again


class ControlWatch:
    def __init__(self, app, clock=time.monotonic):
        self.app, self.runs, self.clock = app, app.runs, clock
        self._look_at = 0.0             # when control is looked at next
        self._missed = False            # it did not answer the last time
        self._closings = 0
        self._began = int(time.time())
        self._wake, self._end = threading.Event(), threading.Event()

    def start(self) -> None:
        if sys.platform != "win32":
            return                      # there is no control
        self.runs.wake_watch = self._wake.set
        threading.Thread(target=self._loop, daemon=True, name="cuse-control-watch").start()

    def stop(self) -> None:
        self._end.set()
        self._wake.set()

    def _loop(self) -> None:
        while not self._end.is_set():
            try:
                wait = self.tick()
            except Exception as e:  # noqa: BLE001  (a log that cannot be written: the leave is over by then, the rest is tried again)
                sys.stderr.write(f"cuse.app: the look at Control's stop failed: {type(e).__name__}\n")
                wait = AGAIN
            self._wake.wait(wait)
            self._wake.clear()

    def tick(self) -> float:
        """One look; the seconds until the next."""
        held = self.runs.held_or_let()
        if held and not control_worker.stopped():
            for sid in held:
                self.runs.control_runs(sid)
            held = []
        now = self.clock()
        if now >= self._look_at:
            self._look_at = now + EVERY         # also when the look fails: a stop's end is not to wait for it
            try:
                self._look_at = now + self._closed()
            except Exception as e:  # noqa: BLE001  (a config that cannot be read just now)
                sys.stderr.write(f"cuse.app: the look at control failed: {type(e).__name__}\n")
        return SOON if held else max(0.0, self._look_at - now)

    def _closed(self) -> float:
        """Is control closed? Tells the windows when that changed; the seconds until it is worth asking again."""
        if not self.runs.hub.queues:
            return AGAIN                # no window to tell yet
        closed = control_program.closed(self.app.config())
        if closed and not self._missed:
            self._missed = True
            return AGAIN
        self._missed = closed
        if closed != (self.runs.control_closed is not None):
            self._closings += closed
            self.runs.control_closed = f"{self._began}-{self._closings}" if closed else None
            self.runs.hub.publish(self.runs.closed_message())
        return EVERY
