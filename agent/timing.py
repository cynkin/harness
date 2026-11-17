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
import threading
import time
from collections import defaultdict
from contextlib import contextmanager

# Loads in one run that mean the models are taking turns rather than staying put.
SWAPPING_LOADS = 4
SWAPPING_SECONDS = 5.0

_seconds = defaultdict(float)
_count = defaultdict(int)
_waited = [0.0]      # time spent waiting on the person, kept out of the run
waited_in_all = [0.0]    # the same across a plan's engine runs (each resets _waited): the ledger's


def reset():
    _seconds.clear()
    _count.clear()
    _waited[0] = 0.0


# One tool call's split (bridge.md section 3, "measure first"): the harness opens it before a
# tool runs and takes it after, in the same thread, so calls run in parallel keep their own.
_local = threading.local()

# The kinds a split is summed into. Anything else a tool times stays under its own name.
WAIT_KINDS = ("settle", "waiting on purpose", "pause after a click", "bringing the window back")
OBSERVE_KINDS = ("observe", "reading controls (UIA)", "reading text (OCR)", "screenshots")


def split_begin():
    _local.split = defaultdict(float)


def split_take():
    """This thread's split since split_begin, as {"wait", "observe", other kinds: seconds}; closes it."""
    s, _local.split = getattr(_local, "split", None), None
    out = defaultdict(float)
    for kind, secs in (s or {}).items():
        out["wait" if kind in WAIT_KINDS else "observe" if kind in OBSERVE_KINDS else kind] += secs
    return {k: round(v, 3) for k, v in out.items() if v >= 0.0005}


def _into_split(kind, seconds):
    s = getattr(_local, "split", None)
    if s is not None:
        s[kind] += seconds


@contextmanager
def waiting():
    """Time spent waiting for the person to answer. Not counted as the run's."""
    t0 = time.perf_counter()
    try:
        yield
    finally:
        _waited[0] += time.perf_counter() - t0
        waited_in_all[0] += time.perf_counter() - t0


def waited():
    """Seconds spent waiting on the person since the last reset."""
    return _waited[0]


@contextmanager
def timed(kind):
    t0 = time.perf_counter()
    try:
        yield
    finally:
        took = time.perf_counter() - t0
        _seconds[kind] += took
        _count[kind] += 1
        _into_split(kind, took)


def add(kind, seconds, count=1):
    """Count time measured some other way, such as the model server's own report."""
    _seconds[kind] += seconds
    _count[kind] += count
    _into_split(kind, seconds)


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
    loads, load_count = _seconds.get("loading a model", 0.0), _count.get("loading a model", 0)
    if load_count >= SWAPPING_LOADS and loads >= SWAPPING_SECONDS:
        # A model loads once and stays. Loading again and again means the two
        # models do not fit in GPU memory together and are taking turns, which
        # nothing else reports: a popup run spent 31s of 70s this way.
        lines.append(f"  !! models were loaded {load_count} times ({loads:.1f}s): the planner "
                     f"and the vision model are not fitting in GPU memory together. "
                     f"Lower PLANNER_CTX or VLM_CTX in agent/config.py.")
    if _waited[0] >= 0.05:          # an answer the bench gave itself is not waiting
        lines.append(f"  {'(waiting for you)':<{w}} {_waited[0]:>8.1f}   not counted")
    return "\n".join(lines)
