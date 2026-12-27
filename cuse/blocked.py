"""Is a run that keeps getting stuck getting any further? (docs/designs/bridge.md, 2, "Blocked").

The loop tells `Blocker` every call, those made inside a program or a list too, and each stall. It
answers one question: is this the second stall (or a later one) with next to nothing new achieved
since the one before, and with several failed tries at one obstacle? It counts and nothing else.

The same obstacle: the page or window an action failed on, or the same words from the same tool. So
failures in different places, and files or addresses that are not there, are ordinary exploring.
Once the run was told, any further stall with something tried in vain is more of the same.

New is an action that worked with arguments that had not worked before, or that led to a page or
window not seen before (control 3 is another control on the next page). What unblocks a
page or a window is an action on one: helper files, commands and downloads beside it do not count,
except for a run that is stuck on a command itself.
"""
from __future__ import annotations

import json

from .steps import STEP_TOOLS

SURFACES = {"browser", "app", "screen"}
LISTED = 6                              # tools named at most in the reminder, the latest
TRIES = 4                               # failed tries at one obstacle: one more than make a single stall


class Blocker:
    def __init__(self):
        self.worked: set[tuple] = set()     # actions that worked, over the whole run
        self.seen: set = {None}             # what pages and windows looked like, over the whole run
        self.view = None                    # the page or window last seen
        self.reset()

    def reset(self) -> None:
        """Real progress, or new words from the person: whatever comes next is a new blocker."""
        self.stalls = 0
        self.tried: dict[tuple[str, str], int] = {}      # (tool, what came of it) -> times, latest last
        self.fails: dict[tuple, int] = {}                # obstacle -> failed tries
        self.on = False                 # the run was told, and has not got further since
        self.again = False              # this stall is not the first one it is told about
        self.since: dict[tuple[str, str], int] = {}      # like `tried`, also what worked, since then
        self.lately = self.since        # the same between the last two times it was told
        self._window()

    def _window(self) -> None:
        self.moves = self.asides = self.vain = 0         # since the last stall
        self.hit: set[tuple] = set()    # obstacles met since the last stall, or the last new move

    def saw(self, tool, args: dict, result, enough: int) -> None:
        """One call; `enough` new actions on a page or window are real progress."""
        if tool is None or tool.name in STEP_TOOLS:      # the calls inside one were told already
            return
        if tool.name == "ask_user" and result.ok:
            self.reset()                # the person answered
        if tool.toolset == "core" or result.text.startswith("Skipped:"):
            return
        acts = tool.effect != "read"
        fresh = result.signature not in self.seen
        self.seen.add(result.signature)
        surface = result.signature is not None or tool.toolset in SURFACES
        vain = not result.ok or acts and result.changed is False
        what = ("ran" if not vain else "changed nothing" if result.ok
                else "was refused" if result.text.startswith("Not run:") else "failed")
        self.view = result.signature or self.view
        for told in (self.tried, self.since) if vain else (self.since,):
            told[tool.name, what] = told.pop((tool.name, what), 0) + 1
        if vain:
            self.vain += 1
            at = {(tool.name, result.text[:200])}
            if acts and surface and self.view is not None:
                at.add(("", self.view))
            for obstacle in at:
                self.fails[obstacle] = self.fails.get(obstacle, 0) + 1
            self.hit |= at
        elif acts and (result.changed or not surface):
            did = (tool.name, json.dumps(args, sort_keys=True, default=str))
            if fresh or did not in self.worked:
                self.worked.add(did)
                if surface:
                    self.hit.clear()    # it got through: what failed before is no blocker now
                    self.moves += 1
                    if self.moves >= enough:
                        self.reset()
                else:
                    self.asides += 1

    def stalled(self, most: int | None, enough: int, command: bool = False) -> bool:
        """The run is stuck (`command`: on a command that keeps failing). Is it blocked: the
        `most`th stall or a later one, each with fewer than `enough` new actions before it, and an
        obstacle met just now that TRIES tries have failed at? Once told, any later stall is one.
        A stall where nothing was tried in vain (only looked at again) is no further one."""
        if command and self.moves + self.asides >= enough:
            self.stalls, self.on = 0, False
        self.stalls += self.vain > 0
        self.again = self.on
        self.on = bool(most) and self.stalls >= most and (
            self.on or any(self.fails[obstacle] >= TRIES for obstacle in self.hit))
        if self.on:
            self.lately, self.since = self.since, {}
        self._window()
        return self.on

    def said(self) -> str:
        """What was tried in vain; from the second time on, all that was done since the last one. Only
        tools and counts: arguments can hold secrets, and results are a page's words, not ours."""
        return ", ".join(f"{name} {what}" + (f" ({n} times)" if n > 1 else "") for (name, what), n in
                         list((self.lately if self.again else self.tried).items())[-LISTED:]) or "nothing new"
