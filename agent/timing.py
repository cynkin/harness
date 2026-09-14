"""Where a run's time goes, by kind. Cheap enough to leave on.

The step timings the engine prints only cover the planner deciding. A bench task
took 33s against about 5s of those, and the model calls, sleeps and screenshots
measured on their own explained less than half the rest. This totals each kind
of work as a run goes, so the remainder can be found from one live run instead
of guessed at.

Every category is a leaf — none of them contains another — so the totals add up
and "everything else" is honest. Whatever is not wrapped here, such as the pause
pyautogui adds after each of its own calls, lands in "everything else".
"""
import time
from collections import defaultdict
from contextlib import contextmanager

_seconds = defaultdict(float)
_count = defaultdict(int)
_waited = [0.0]      # time spent waiting on the person, kept out of the run


def reset():
    _seconds.clear()
    _count.clear()
    _waited[0] = 0.0


@contextmanager
def waiting():
    """Time spent waiting for the person to answer. Not counted as the run's."""
    t0 = time.perf_counter()
    try:
        yield
    finally:
        _waited[0] += time.perf_counter() - t0


def waited():
    """Seconds spent waiting on the person since the last reset."""
    return _waited[0]


@contextmanager
def timed(kind):
    t0 = time.perf_counter()
    try:
        yield
    finally:
        _seconds[kind] += time.perf_counter() - t0
        _count[kind] += 1


def add(kind, seconds, count=1):
    """Count time measured some other way, such as the model server's own report."""
    _seconds[kind] += seconds
    _count[kind] += count


def sleep(seconds, kind="waiting on purpose"):
    """time.sleep, counted."""
    if seconds > 0:
        with timed(kind):
            time.sleep(seconds)


def totals():
    """A copy of the running totals: {kind: (seconds, count)}."""
    return {kind: (_seconds[kind], _count[kind]) for kind in _seconds}


def report(total=None):
    """The breakdown as text, largest first.

    `total` is wall-clock time; time spent waiting on the person is taken out
    of it and shown on its own line, outside the run.
    """
    w = 34
    lines = [f"  {'where the time went':<{w}} {'seconds':>8} {'times':>6}"]
    for kind, secs in sorted(_seconds.items(), key=lambda kv: -kv[1]):
        lines.append(f"  {kind:<{w}} {secs:>8.1f} {_count[kind]:>6}")
    if total is not None:
        total = max(total - _waited[0], 0.0)
        accounted = sum(_seconds.values())
        lines.append(f"  {'everything else':<{w}} {max(total - accounted, 0.0):>8.1f}")
        lines.append(f"  {'the whole run':<{w}} {total:>8.1f}")
    if _waited[0] >= 0.05:          # an answer the bench gave itself is not waiting
        lines.append(f"  {'(waiting for you)':<{w}} {_waited[0]:>8.1f}   not counted")
    return "\n".join(lines)
