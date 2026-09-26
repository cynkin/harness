"""Commands typed into a terminal: which the goal asks for, and which need the person's yes.

A line typed into a terminal runs with the person's rights, on this machine or
one it has logged into over ssh. The owner's rules (26 Sept):

- Anything that cannot be undone is asked about, always: deleting, and
  overwriting a file (a `>` redirect, Set-Content, a copy onto a file).
- sudo and anything run as administrator is asked about, always.
- Moving, copying or renaming files, and saving to a path, are asked about
  unless the goal itself spells the command out.
- A password or passphrase is never typed: the terminal is handed to the
  person (asks_for_secret). A login by key asks nothing, and the run goes on.

The rules read the command's words; a model is never asked whether a command
is safe.
"""
import json
import re

from . import advisor

# A command's words, wherever it starts in the line: after ;, &&, ||, |, or
# the line's start (sudo rm, ssh host rm ... included, as the words are seen).
_START = r"(?:^|[;&|(]\s*|\bsudo\s+|\bssh\s+\S+\s+['\"]?)"
_CMD = lambda words: re.compile(_START + r"(?:" + words + r")(?=\s|$|;)", re.I)

ADMIN = [
    (re.compile(r"(?:^|[;&|(]\s*)(sudo|su|doas|runas|pkexec)\b", re.I), "runs as administrator"),
    (re.compile(r"-Verb\s+RunAs\b|\bSet-ExecutionPolicy\b|\bgsudo\b", re.I), "runs as administrator"),
    (_CMD(r"reg\s+(add|delete|import)|sc(\.exe)?\s+(config|delete|stop)|net\s+(user|localgroup)"
          r"|bcdedit|diskpart|chmod|chown|icacls|takeown|shutdown|reboot|Restart-Computer|Stop-Computer"),
     "changes the system"),
]
IRREVERSIBLE = [
    (_CMD(r"rm|rmdir|rd|del|erase|unlink|shred|Remove-Item|ri|Clear-Content|Clear-RecycleBin"
          r"|format|mkfs(\.\w+)?|dd|truncate|wipefs"), "deletes or wipes files"),
    (re.compile(r"\bgit\s+(reset\s+--hard|clean\s+-\w*f|push\s+.*(--force|-f\b)|checkout\s+--\s|restore\b"
                r"|branch\s+-D|stash\s+(drop|clear))", re.I), "throws away work in git"),
    (re.compile(r"(?<![>&0-9])>(?!>|&)\s*[^\s|&;]+"), "overwrites a file (a > redirect)"),
    (_CMD(r"Set-Content|Out-File(?![^|;]*-Append)|tee(?![^|;]*\s-a)"), "overwrites a file"),
    (re.compile(r"\b(cp|copy|Copy-Item|mv|move|Move-Item)\b[^;|&]*\s(-f|/y|-Force)\b", re.I),
     "copies or moves over a file that is there"),
]
MOVES = [
    (_CMD(r"mv|move|Move-Item|mi|ren|rename|Rename-Item|rni|cp|copy|Copy-Item|cpi|xcopy|robocopy"
          r"|scp|rsync"), "moves, copies or renames files"),
    (_CMD(r"New-Item|ni|mkdir|md|touch|Out-File|tee|Export-\w+"), "saves at a path"),
    (re.compile(r">>\s*[^\s|&;]+"), "saves at a path (a >> redirect)"),
]

# What a terminal shows when it waits for a secret, or for a yes about a host
# it has not met.
SECRET = re.compile(r"(password|passphrase|passcode|pin|verification code)[^\n]{0,60}:\s*$", re.I)
HOST_KEY = re.compile(r"continue connecting \(yes/no[^)]*\)\?\s*$", re.I)


# A shell waiting for a command: PowerShell's "PS C:\>", cmd's "C:\>", ssh into
# Windows "user@HOST C:\>", a Unix "$" or "#". Not a program's own prompt:
# Python's ">>>", or ollama's ">>> Send a message".
PROMPT = re.compile(r"^(?!>>>|\.\.\.)(PS .*>|.*[A-Za-z]:\\[^>]*>|.*[$#%])\s*$")


def at_prompt(shown):
    """Is the terminal waiting for a command, rather than running a program?"""
    lines = [line for line in (shown or "").splitlines() if line.strip()]
    return bool(lines) and bool(PROMPT.match(lines[-1]))


def _plain(text):
    return " ".join(text.lower().replace('"', "'").split())


def needs_yes(command, goal):
    """Why typing `command` needs the person's yes, or None to run it unasked."""
    for rules, always in ((ADMIN, True), (IRREVERSIBLE, True), (MOVES, False)):
        for pattern, why in rules:
            if pattern.search(command):
                if always or _plain(command) not in _plain(goal):
                    return f"TERMINAL: this command {why}"
    return None


def asks_for_secret(shown):
    """Why the terminal needs the person now (a password, a new host's key),
    from the last lines it shows; None when it does not."""
    tail = "\n".join((shown or "").rstrip().splitlines()[-3:])
    if SECRET.search(tail):
        return "the terminal asks for a password: type it yourself there, then hand back"
    if HOST_KEY.search(tail):
        return ("the terminal asks whether to trust a computer it has not connected to before: "
                "answer it yourself there, then hand back")
    return None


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
