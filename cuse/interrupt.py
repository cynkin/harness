"""The person takes the PC from a task and hands it back (docs/designs/island.md, sections 1 and 2).

One `Interrupt` per task, in ctx.state["interrupt"], shared with its sub-agents. It is not a stop:
`hit()` drops the model call under way, skips what is left of the reply and holds the task until
`resume()`; the task never ends because of it. After a hand-back, real input to a surface is refused
until the task has looked at that surface again: the person may have moved things.
"""
from __future__ import annotations

import sys
import threading
from contextlib import contextmanager


class Interrupt:
    def __init__(self):
        self._lock = threading.Lock()
        self._go = threading.Event()
        self._go.set()
        self._wakes: list[threading.Event] = []
        self._looked: set[str] | None = None    # surfaces looked at since the last hit; None: never hit
        self.hits = 0
        self.headless = False                   # chosen for the task: none of its real input is ever sent
        self.hands = None                       # agent/native/stop.py Hands: the app's runs have some

    @property
    def held(self) -> bool:
        return not self._go.is_set()

    def hit(self) -> None:
        with self._lock:
            if self.held:
                return
            self.hits += 1
            self._looked = set()
            self._go.clear()
            wakes = list(self._wakes)
        for wake in wakes:
            wake.set()

    def resume(self) -> None:
        self._go.set()

    def wait(self, seconds: float) -> bool:
        """Until the PC is handed back, at most `seconds`. True when it is."""
        return self._go.wait(seconds)

    @contextmanager
    def waking(self, event: threading.Event):
        """Meanwhile a hit sets `event`, so what waits on it hears at once and polls nothing."""
        with self._lock:
            self._wakes.append(event)
            held = self.held
        if held:
            event.set()
        try:
            yield
        finally:
            with self._lock:
                self._wakes.remove(event)

    def looked(self, surface: str, hits: int) -> None:
        """The task looked at `surface`, in a look that began at `hits`: one the person came into says nothing."""
        with self._lock:
            if self._looked is not None and not self.held and self.hits == hits:
                self._looked.add(surface)

    def blind(self, surface: str) -> bool:
        """The PC came back from the person and the task has not looked at `surface` since."""
        looked = self._looked
        return looked is not None and surface not in looked


# ---- the tasks of this process, by session id

_tasks: dict[str, Interrupt] = {}
_calling = threading.local()                    # .now: (interrupt, surface) of the tool call on this thread


def begin(session_id: str, interrupt: Interrupt) -> None:
    _tasks[session_id] = interrupt


def end(session_id: str) -> None:
    _tasks.pop(session_id, None)


def of(session_id: str | None) -> Interrupt | None:
    """A running task's own, for the sub-agents it starts."""
    return _tasks.get(session_id or "")


def surface(toolset: str) -> str:
    """What a tool set acts on: app_* and screen_* look at the same windows."""
    return "desktop" if toolset in ("app", "screen") else toolset


@contextmanager
def calling(interrupt: Interrupt, toolset: str):
    """Around a tool call: real input sent on this thread meanwhile is this task's."""
    if sys.platform == "win32":
        if surface(toolset) == "desktop":
            import agent.primitives                 # noqa: F401  (its tools load it anyway)
        real = sys.modules.get("agent.primitives")
        if real is not None and hasattr(real, "INTERRUPTED"):
            real.INTERRUPTED, real.HELD, real.HEADLESS = input_held, held, headless
    from agent.native import stop
    before = getattr(_calling, "now", None)
    _calling.now = (interrupt, surface(toolset))
    try:
        with stop.working_for(interrupt.hands):
            yield
    finally:
        _calling.now = before


def input_held() -> bool:
    """agent.primitives.INTERRUPTED: may no real input be sent from this thread now?"""
    now = getattr(_calling, "now", None)
    if now is None:                             # a helper thread: any task of this process that is held
        return any(i.held for i in list(_tasks.values()))
    return now[0].held or now[0].blind(now[1])


def held() -> bool:
    """agent.primitives.HELD: does the person have the PC now, from the task on this thread?"""
    now = getattr(_calling, "now", None)
    return now is not None and now[0].held


def headless() -> bool:
    """agent.primitives.HEADLESS: is this thread's task one that sends no real input?"""
    now = getattr(_calling, "now", None)
    if now is None:                             # a helper thread: only when no task here may send any
        return bool(_tasks) and all(i.headless for i in list(_tasks.values()))
    return now[0].headless
