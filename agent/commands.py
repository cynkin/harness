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
# the line's start (sudo rm, ssh host rm ... included, as the words are seen);
# in a script, any line's start, a block's { and find -exec or xargs.
_START = (r"(?:^\s*|[;&|({]\s*|\bsudo\s+|\bssh\s+\S+\s+['\"]?|-exec\s+|\bxargs\s+(?:-\S+\s+)*"
          r"|\b(?:then|do|else)\s+)")
_CMD = lambda words: re.compile(_START + r"(?:" + words + r")(?=\s|$|;)", re.I | re.M)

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

# What a command does to files and programs, for the command-line agent's gate
# (gate(), agent/shell.py): the same patterns, sorted by what the person is asked.
_REDIRECT = IRREVERSIBLE[2][0]
_WRITES_TO = re.compile(r"\b(?:Set-Content|Out-File|sc)\s+(?:-(?:File)?Path\s+)?(['\"]?)([^\s'\"|;]+)\1", re.I)
# A download to a named file writes it as > does: curl -o, wget -O, -OutFile.
# -o and -O are case-sensitive: curl -O keeps the server's name, a file not known here.
_DOWNLOADS_TO = re.compile(r"(?:(?i:-OutFile)|\b(?i:curl)(?:\.exe)?\b[^|;\n]*?\s-o|\b(?i:wget)\b[^|;\n]*?\s-O)"
                           r"\s+(['\"]?)([^\s'\"|;]+)\1")
KINDS = [
    ("admin", [p for p, _ in ADMIN] + [
        _CMD(r"schtasks(\.exe)?\s+/(create|change|delete)|Register-ScheduledTask|Unregister-ScheduledTask"
             r"|New-Service|Set-Service|crontab")]),
    ("kill", [_CMD(r"taskkill|Stop-Process|spps|kill|pkill|killall")]),
    ("delete", [IRREVERSIBLE[0][0], IRREVERSIBLE[1][0],
                re.compile(r"\s-delete\b|\bos\.(remove|unlink|rmdir|removedirs)\(|\bshutil\.rmtree\("
                           r"|\.unlink\(|\[(System\.)?IO\.(File|Directory)\]::Delete\b", re.I)]),
    ("overwrite", [_REDIRECT, IRREVERSIBLE[3][0], IRREVERSIBLE[4][0], _DOWNLOADS_TO,
                   re.compile(r"\bcurl(?:\.exe)?\b[^|;\n]*\s-O\b|\bStart-BitsTransfer\b", re.I),
                   re.compile(r"\[(System\.)?IO\.File\]::Write(AllText|AllLines|AllBytes)\b", re.I)]),
    ("move", [_CMD(r"mv|move|Move-Item|mi"), re.compile(r"\brobocopy\b[^\n]*\s/mov", re.I),
              re.compile(r"\bshutil\.move\(|\bos\.(rename|replace)\(|\[(System\.)?IO\.(File|Directory)\]::Move\b", re.I)]),
    ("rename", [_CMD(r"ren|rename|Rename-Item|rni")]),
    ("copy", [_CMD(r"cp|copy|Copy-Item|cpi|xcopy|robocopy|scp|rsync"),
              re.compile(r"\bshutil\.copy\w*\(|\[(System\.)?IO\.File\]::Copy\b", re.I)]),
    ("create", [MOVES[1][0], MOVES[2][0], re.compile(r"\bos\.makedirs?\(|\.mkdir\(", re.I)]),
    ("start", [_CMD(r"Start-Process|saps|start|Start-Job|nohup|setsid")]),
]
# The goal's own words that say yes to a kind: "move it into Reports" is the
# yes to Move-Item (the owner, 27 Sept: the goal's words are the yes).
GOAL_SAYS = {
    # A rename is a move within a folder: mv a b, Move-Item.
    # "Sort my Downloads: PDFs into a folder called PDFs" asks to move (bench by-type).
    "move": re.compile(r"\b(move|put|organi[sz]e|sort|tidy|file (?:them|it)|renam\w*"
                       r"|into (?:a |the |their )?(?:\w+ )?folders?)\b", re.I),
    "rename": re.compile(r"\brenam", re.I),
    "copy": re.compile(r"\b(copy|back ?up|make a copy)\b", re.I),
    # "into a folder called Reports" asks for one; "in the Downloads folder" does not.
    "create": re.compile(r"\b(create|make|new|save|write|script|log|record|export|note down"
                         r"|(?:a|an|into a|to a) (?:\w+ )?folder)\b", re.I),
    "start": re.compile(r"\b(start|launch|run it|keep (?:it )?running|in the background)\b", re.I),
    # Asked always by default ([approval] delete and system = "ask"); these
    # words are the yes only when the person sets that kind to "goal".
    "delete": re.compile(r"\b(delete|remove|erase|get rid of|clean (?:it |them )?up)\b", re.I),
    "overwrite": re.compile(r"\b(overwrite|replace)\b", re.I),
    "kill": re.compile(r"\b(close|quit|kill|stop|end)\b", re.I),
}
ALWAYS_ASKED = ("admin", "kill", "delete", "overwrite")
# Which [approval] kind in policy.toml says what happens to each kind of command.
APPROVAL = {"admin": "system", "kill": "system", "delete": "delete", "overwrite": "delete"}
# "Find duplicates ... without deleting anything": a delete is refused, not asked.
NO_DELETING = re.compile(r"\b(without|no|never|not|don'?t|do not)\s+(deleting|delete|removing|remove)\b", re.I)
NULL_DEVICE = re.compile(r"^(\$null|nul|/dev/null|NUL:?)$", re.I)


def kinds(command):
    """What `command` does beyond reading: ["move", "create", ...], in KINDS'
    order, [] for a command that only reads. Word by word, as needs_yes reads."""
    return [kind for kind, patterns in KINDS if any(p.search(command) for p in patterns)]


def _writes(command, cwd):
    """What the files `command` writes with > or Set-Content are: "nothing"
    when each is the null device (> $null), "new" when each is that or a file
    not there yet, else "old": one is there, or where one points is not known.
    `cwd` is the home folder the command starts in: ~ and $HOME are it."""
    from pathlib import Path
    targets = [m.group(0).lstrip(">").strip().strip("'\"") for m in _REDIRECT.finditer(command)]
    targets += [m.group(2) for m in _WRITES_TO.finditer(command)]
    targets += [m.group(2) for m in _DOWNLOADS_TO.finditer(command)]
    files = [t for t in targets if not NULL_DEVICE.match(t)]
    if targets and not files:
        return "nothing"
    if not files or cwd is None:
        return "old"
    for t in files:
        t = re.sub(r"^(~|\$HOME|\$env:USERPROFILE)(?=[\\/]|$)", lambda _: str(cwd), t, flags=re.I)
        if "$" in t or (Path(cwd) / t).exists():    # a variable: where it points is not known
            return "old"
    return "new"


def effective_kinds(command, cwd=None):
    """kinds(), with a write to a file not there yet (> new.txt, curl -o
    new.zip) a "create", and one to the null device nothing."""
    found = kinds(command)
    if "overwrite" in found and (writes := _writes(command, cwd)) != "old":
        found = [k for k in found if k != "overwrite"] + (["create"] if writes == "new" else [])
    return found


def gate(command, goal, cwd=None):
    """("run" | "ask" | "refuse", why) for the command-line agent's `command`.

    Reading runs unasked. Moving, renaming, copying, creating and starting a
    program run unasked when the goal's words ask for that kind of change, and
    are asked about otherwise. Deleting, overwriting, killing a program and
    anything as administrator or scheduled are asked about always; a delete in
    a goal that says "without deleting" is refused. `cwd`: where a relative
    path in the command points, to tell a new file (> list.txt) from an
    existing one."""
    from . import policy
    found = effective_kinds(command, cwd)
    if "delete" in found and NO_DELETING.search(goal):
        return "refuse", "it deletes, and the request says not to delete anything"
    # policy.toml [approval]: block, ask, goal (the request's words are the yes) or allow.
    modes = {kind: policy.mode(APPROVAL.get(kind, "files")) for kind in found}
    for kind, mode in modes.items():
        if mode == "block":
            return "refuse", f"it {WHY[kind]}, and [approval] {APPROVAL.get(kind, 'files')} is set to block"
    for kind in sorted(found, key=lambda k: k not in ALWAYS_ASKED):
        if modes[kind] == "ask":
            return "ask", f"it {WHY[kind]}"
        if modes[kind] == "goal" and not (kind in GOAL_SAYS and GOAL_SAYS[kind].search(goal)):
            return "ask", f"it {WHY[kind]}, and the request does not ask to"
    return "run", ""


WHY = {"admin": "changes the system or runs as administrator", "kill": "closes a running program",
       "delete": "deletes files", "overwrite": "overwrites a file that is there",
       "move": "moves files", "rename": "renames files", "copy": "copies files",
       "create": "creates files or folders", "start": "starts a program that keeps running"}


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
