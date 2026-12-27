"""Who works on the device, the control program or cuse's own code (internal notes). The one place that reads
[desktop] reads, acts, looks and [browser] drives for the tools. It holds no connection and never asks whether control is up:
control that is not there answers so itself, and cuse does the step. While the person has Control stopped and lets a run go on
(agent/native/stop.py), cuse does all of it."""
from __future__ import annotations

from typing import NamedTuple


class Who(NamedTuple):
    """True: control does it. False: cuse's own code."""
    reads: bool = False         # app windows
    acts: bool = False          # presses, fills and chooses in them
    looks: bool = False         # takes and reads the picture
    windows: bool = False       # places and closes windows
    hand: bool = False          # real pointer and keys by sight
    drives: bool = False        # the browser's tab


def choose(config, own: bool = False, own_control: bool = False) -> Who:
    """`own`: the run works on cuse's own desktop. `own_control`: a control was started there; the person's cannot see it."""
    from agent.native import stop
    if stop.without_control():
        return Who()
    desktop, browser = getattr(config, "desktop", None) or {}, getattr(config, "browser", None) or {}
    reads = desktop.get("reads") == "control"
    acts = reads and desktop.get("acts") == "control"       # only what control read can be named to it
    there = not own or own_control
    return Who(reads=reads, acts=acts, looks=reads and desktop.get("looks") == "control" and there, windows=acts and there,
               hand=acts and not own, drives=browser.get("drives") == "control")
