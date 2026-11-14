"""The commands a goal asks to run in a terminal, in order, and which of them ran.

Split out of agent/commands.py when the engine was retired: the advisor writes
the list from the goal's words, and only the old engine (engine.py) uses it.
"""
import json

from . import advisor

_written = {}
_ran = {}                   # goal -> how many of its commands this run has run


def start(goal):
    """A run of `goal` begins: none of its commands has run yet."""
    _ran[goal] = 0


def ran(goal, command):
    """`command` was typed and entered: the goal's next one is the one after it."""
    if next_of(goal) == [command]:
        _ran[goal] = _ran.get(goal, 0) + 1


def next_of(goal):
    """The goal's next command, in its order ([] when all have run): typed
    before `cd e:`, `ssh wdesktop` puts the rest on the other machine."""
    return from_goal(goal)[_ran.get(goal, 0):][:1]


def from_goal(goal):
    """The commands `goal` asks to run in a terminal, in order, as the advisor
    writes them from its words ("cd e:" stays "cd e:"; "ssh into wdesktop"
    becomes "ssh wdesktop"). Kept per goal. [] when there is no advisor."""
    if goal not in _written:
        raw = advisor.write(
            "List, in order, the shell commands this goal asks to run in a terminal, each "
            "exactly as it would be typed. Only what the goal asks for: nothing added, no "
            "password. Opening the terminal itself is not a command.\n\nGoal: " + goal
            + '\n\nAnswer as JSON: {"commands": ["...", ...]}',
            {"type": "object", "properties": {"commands": {"type": "array", "items": {"type": "string"}}},
             "required": ["commands"]})
        try:
            found = json.loads(raw)["commands"] if raw else []
        except (TypeError, ValueError, KeyError):
            found = []
        _written[goal] = [c.strip() for c in found if isinstance(c, str) and c.strip()]
    return _written[goal]
