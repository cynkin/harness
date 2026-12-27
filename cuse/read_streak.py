"""How many replies in a row only read (docs/designs/bridge.md, section 2, "Only reading").

A run can hold its answer after three replies and go on checking it for twenty more. The loop
tells `ReadStreak` every call of a reply, those made inside a program or a list too; at the end of
a reply it says whether a reminder is due. It counts and nothing else: no judgement of the work.

A call is one of four things, by its tool's declared effect:

- "acts": any effect but "read" ("external" is an MCP tool nobody declared). Refused and failed
  calls count by their tool too: a try at acting is not checking again, and a read that failed is
  still reading.
- "waits": a wait, or a look at something started earlier that may still be running.
- "reads".
- "": the run's own bookkeeping, and a tool that does not exist.
"""
from __future__ import annotations

from .steps import STEP_TOOLS

WAITS = {"wait", "process_list", "shell_output", "terminal_read", "screen_watch",
         "task_wait", "task_list", "task_result"}
ASIDE = {"note", "update_plan", "use_tools", "tool_search", "report"}


def kind(tool, ok: bool = True) -> str:
    if tool is None or tool.name in ASIDE:
        return ""
    if tool.name in WAITS:
        return "waits"
    if tool.name == "ask_user":
        return "acts" if ok else ""     # the person answered; with nobody there it told the run nothing
    # A finish that comes back says what is missing. The agents set hands work to others, whose
    # calls are not seen here (its tools leave their effect at the default, "read").
    if tool.name == "finish" or tool.toolset == "agents" or tool.effect != "read":
        return "acts"
    return "reads"


class ReadStreak:
    def __init__(self):
        self.count = 0                  # reading replies in a row
        self.seen: set[str] = set()     # what the calls of this reply did
        self.after_wait = False         # the last reply waited: the next look is its check

    def start(self) -> None:
        """A model reply begins; calls the harness made itself before it are not its own."""
        self.seen = set()

    def saw(self, tool, ok: bool = True) -> None:
        """One call. A program or a list is told after the calls it made, which stand for it; one
        that made none only worked with what the run already had, so it counts as reading."""
        if tool is not None and tool.name in STEP_TOOLS:
            if not self.seen:
                self.seen.add("reads")
        else:
            self.seen.add(kind(tool, ok))
            self.seen.discard("")

    def reset(self) -> None:
        self.count, self.after_wait = 0, False

    def due(self, every: int | None) -> bool:
        """The reply is over: is a reminder due (at `every` reading replies and each `every` more)?"""
        after_wait = self.after_wait
        if "acts" in self.seen:
            self.reset()
        elif "waits" in self.seen:
            self.after_wait = "reads" not in self.seen
        elif self.seen:
            self.after_wait = False
            if not after_wait:
                self.count += 1
                return bool(every) and self.count % every == 0
        return False
