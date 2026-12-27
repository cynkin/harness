"""Control's stop holds for cuse's own code too (issue 81).

While the person has Control stopped, cuse does nothing in any window: it reads none, takes no picture and sends no input, whatever
[desktop] reads and acts say, also on its own desktop. `refuse` is asked right before each of these, in the code that does it, so a
fallback after a failed control call meets it as well. Letting go of what is held, giving the person's window and pointer back and
closing the run's own windows at its end do not ask: they still work.

One way on, the person's alone: in the app they may let one run go on with cuse's own hands (`Hands`; cuse/app/runs.py,
internal notes). Then nothing is refused to that run here, and control is not asked for it either (`without_control`).
"""
from __future__ import annotations

import functools
import threading
import time
from contextlib import contextmanager

WHY = ("the person has stopped Control, so cuse does nothing in any window. Call ask_user to have them start Control again; "
       "do not try another way")
OFTEN = 0.05            # seconds between two looks in a long loop
_asked = 0.0
HELD = None             # set by primitives: raises Interrupted while the person has the PC (docs/designs/island.md)


class ControlStopped(RuntimeError):
    """Nothing was read or sent, and nothing may be until the person starts Control again."""

    def __init__(self):
        super().__init__(WHY)


def _stopped() -> bool:
    from cuse import control_worker     # not at the top: cuse imports agent
    return control_worker.stopped()


class Hands:
    """One run's leave to go on with cuse's own code while the person has Control stopped. It is theirs to give, by a press in the app
    (Runs.go_on), is kept in memory only, and is over once Control is not stopped any more or the run has ended."""

    def __init__(self, on_refused=lambda: None):
        self.on = False
        self._on_refused, self._said = on_refused, False
        self._lock = threading.Lock()

    def go_on(self) -> bool:
        """The person's press. False when Control is not stopped: there is nothing to go on from."""
        with self._lock:
            self.on = _stopped()
            return self.on

    def over(self) -> None:
        with self._lock:
            self.on = self._said = False

    def begun(self) -> bool:
        """Did a stop of Control hold this run, or did the person let it go on, since `over`?"""
        return self.on or self._said

    def refused(self) -> None:
        """The run was refused something: said once for each stop."""
        with self._lock:
            if self._said:
                return
            self._said = True
        self._on_refused()


_run = threading.local()        # .hands: those of the run this thread works for; a thread nobody named has none and is refused


def _hands() -> Hands | None:
    return getattr(_run, "hands", None)


@contextmanager
def working_for(hands: Hands | None):
    """What this thread does meanwhile is done for the run with these hands."""
    before, _run.hands = _hands(), hands
    try:
        yield
    finally:
        _run.hands = before


def carried(fn):
    """`fn`, to be called on another thread for the run this one works for."""
    hands = _hands()

    @functools.wraps(fn)
    def there(*a, **k):
        with working_for(hands):
            return fn(*a, **k)
    return there


def without_control() -> bool:
    """Does this run go on while Control is stopped? Then control is asked for nothing."""
    hands = _hands()
    return hands is not None and hands.on and _stopped()


def now() -> bool:
    """Is this run held by the person's stop of Control?"""
    hands = _hands()
    if not _stopped():
        if hands is not None and hands.begun():
            hands.over()                # so that the next stop holds it again
        return False
    if hands is None:
        return True
    if hands.on:
        return False
    hands.refused()
    return True


def refuse() -> None:
    """Raise ControlStopped while the person has Control stopped, Interrupted while they have the PC. About 2 us."""
    if now():
        raise ControlStopped()
    if HELD is not None:
        HELD()


def often() -> None:
    """refuse(), for each turn of a long loop: it looks every OFTEN seconds and costs 0.1 us between."""
    global _asked
    at = time.monotonic()
    if at - _asked >= OFTEN:
        _asked = at
        refuse()
