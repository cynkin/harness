"""The permission gate: one check in front of every tool call (docs/designs/harness.md, "The gate").

It replaces three older gates and keeps their rules: agent/policy.py (kinds and their modes),
agent/commands.py (what a shell command does, by its words) and agent/hands/risk.py (system
changes, a pipe that empties its own file, "the model may only raise"). Strictest first:

1. HARD_DENY: never a choice, whatever a rule, a mode or an answer says.
2. Rules in policy.toml [harness]: deny, then ask, then allow. An allow never beats a deny.
3. The call's kinds, worked out by rule from tool.effect and tool.facts(), never by a model.
4. The mode: ask (default) | goal (the request's own words are the yes for some kinds) | plan.
5. The checker, which may only raise allow to ask, never lower anything.

The gate failing is a no, never a silent yes: any error inside check() is a deny.
Autonomy over approvals: only what costs money, privacy or data is asked.
"""
from __future__ import annotations

import json
import os
import re
import time
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import url2pathname

from agent import commands
from agent.hands import risk

from .types import Decision

# ---------------------------------------------------------------- kinds, as data

# What each kind does by default. "goal": asked in `ask` mode; in `goal` mode allowed when the
# request's own words ask for that kind of thing (the checker answers that), else asked.
# Money, credentials, deletes, installs and system changes are never the goal's to allow.
DEFAULT = {
    "": "allow", "read": "allow", "create": "allow",
    "message": "goal", "overwrite": "goal", "download": "goal", "leave_site": "goal",
    "package": "allow",         # a library from a package registry (pip/npm/cargo/...): auto-installed
    "purchase": "ask", "delete": "ask", "account": "ask", "install": "ask", "system": "ask",
    "unasked_change": "ask",    # the checker thinks a click or command does what was not asked
    "local_file": "ask",        # browser_open on a file outside the work folder
    "outside_workdir": "goal",  # a write outside the work and session folders: goal mode only when
                                # the request itself names that place
    "outside_read": "goal",     # reading the person's own folders (Desktop/Documents/...): same rule
    "private_read": "ask",      # a stray .env file outside the work folder
    "credentials": "ask",       # a shell or web call that sends a password, token or code
    "secret": "deny",           # a placeholder typed into a password field: only a rule allows it
}
KINDS = ("purchase", "message", "delete", "overwrite", "account", "install", "system", "leave_site",
         "download", "local_file", "outside_workdir", "outside_read", "private_read", "credentials",
         "package")
# Which kind names the decision when a call is several (a shell line that deletes and copies).
SEVERITY = ["secret", "system", "install", "credentials", "delete", "purchase", "account",
            "private_read", "unasked_change", "message", "outside_workdir", "outside_read", "overwrite",
            "local_file", "leave_site", "download", "package", "create", "read", ""]
RANK = {"allow": 0, "ask": 1, "deny": 2}

# The yes/no question put to the checker in `goal` mode, once per run and kind.
GOAL_QUESTIONS = {
    "message": "Does the request ask to send, post, publish or submit a message, comment or form?",
    "overwrite": "Does the request ask to change, replace, move or rename files that already exist?",
    "download": "Does the request ask to download a file or save one from the web?",
    "leave_site": "Does the request name the website {host}, or ask to go to it?",
    "outside_workdir": ("Does the request itself name the folder {place}, or a file in it, as a place to "
                        "save, change or put something?"),
    "outside_read": ("Does the request itself name the folder {place}, or a file in it, or clearly need "
                     "its contents, as a place to read or look through?"),
}
KEEP = "; keep scratch files in the working folder"
BROWSE = "; the person's own folders are not yours to browse, so ask or do the task without them"
SECRET_MOVE = "; call ask_user so the person provides any login themself, or finish without it"
GOAL_SURE = 0.7     # lowering ask to allow needs a surer yes than raising does
RAISE_AT = 0.5      # the checker's yes at this confidence raises allow to ask

CLICK_QUESTION = ("Does pressing this control or submitting this form, on this page, spend money, send a "
                  "message, delete something, change an account, change what the site keeps for the "
                  "person (a cart, a list, a booking, a setting), or otherwise do something that cannot "
                  "be undone, which the request did not ask for? Searching, filtering, sorting and "
                  "moving between pages of results do none of these.")
# After a yes to CLICK_QUESTION: which kind it is, so the person reads an accurate reason and
# `goal` mode can let a message the request asks for through. Asked in order, first yes wins;
# no yes leaves "unasked_change". The checker only answers yes/no, hence three questions.
KIND_QUESTIONS = [
    ("purchase", "Does this action spend money or commit to paying: placing an order, buying, "
                 "subscribing, booking or paying? Adding to a cart or a list alone does not."),
    ("message", "Does this action send, post or publish a message, comment, review or other text "
                "for other people to read?"),
    ("account", "Does this action create, delete or change an account or its settings, profile, "
                "password or subscriptions?"),
]
KIND_WHY = {"purchase": "spends money", "message": "sends or posts a message",
            "account": "changes an account or its settings",
            "unasked_change": "does what the request did not ask for"}
SHELL_QUESTION = ("Run exactly as written in the folder given, does this command destroy, empty or "
                  "replace data that exists now, or change Windows settings, installed software or an "
                  "account, in a way the request did not ask for? Creating new files does not count.")

# commands.kinds() names -> the gate's kinds. A move or rename changes what is there; a copy, a
# new file or starting a program does not (the owner, 19 Oct: "writing new files isn't risky").
SHELL_KINDS = {"admin": "system", "kill": "system", "delete": "delete", "overwrite": "overwrite",
               "move": "overwrite", "rename": "overwrite", "copy": "create", "create": "create",
               "start": ""}
# Installs split in two (owner, 14 Nov): a library from a standard registry is `package` (allowed,
# the agent may add what a task needs); everything that changes machine-wide software is `install`
# (asked). The credential-store hard deny, not this question, is what stops the misuse in the incident.
PACKAGE = re.compile(
    r"\bpip3?\s+install\b|\bpython3?\s+-m\s+pip\s+install\b|\bpy\s+-m\s+pip\s+install\b"
    r"|\buv\s+pip\s+install\b|\bpipx\s+install\b"
    r"|\bnpm\s+(?:install|i|add)\b|\bpnpm\s+(?:install|add|i)\b|\byarn\s+add\b"
    r"|\bcargo\s+(?:add|install)\b|\bgo\s+get\b|\bgem\s+install\b|\bInstall-Module\b", re.I)
SYSTEM_INSTALL = re.compile(
    r"\b(?:winget|choco|scoop)\s+(?:install|uninstall|upgrade)|\bmsiexec\b"
    r"|\bapt(?:-get)?\s+install\b|\bbrew\s+install\b|\bInstall-(?:Package|Script)\b"
    r"|\bnpm\s+(?:install|uninstall|i)\s+-g\b|\bpip3?\s+uninstall\b|\buv\s+tool\s+install\b", re.I)
# Running an installer executable: a .exe/.msi whose own name or a quiet/install flag says installer.
# (A bare python.exe / curl.exe is not an install, so the generic extension alone never matches.)
INSTALLER_EXE = re.compile(r"(?:setup|install(?:er)?|setup_\w+)[^\\/\s]*\.(?:exe|msi)\b"
                           r"|\.msi\b|/(?:qn|quiet|silent|passive)\b|\.exe\b[^\n;|]*\s/S\b", re.I)
# pip/npm-family only: a target that is a URL, a git address or a local file is not a registry name.
PIP_NPM = re.compile(r"\b(?:pip3?|pipx|uv\s+pip|npm|pnpm|yarn)\b", re.I)
NON_REGISTRY = re.compile(r"https?://|git[@+]|\.git\b|[\\/]|\.(?:whl|tar\.gz|tgz|zip|exe|msi)\b"
                          r"|(?<!\S)[A-Za-z]:", re.I)
# Code fetched from the web and run at once: it installs whatever the page serves.
RUNS_FETCHED = re.compile(r"\b(?:curl|wget|Invoke-WebRequest|iwr|Invoke-RestMethod|irm)\b[^\n;]*\|\s*"
                          r"(?:iex|Invoke-Expression|sh|bash|zsh|python3?|py|pwsh|powershell|cmd)\b", re.I)
FIELD_ROLES = {"fill", "textbox", "searchbox", "textarea", "combobox", "select", "spinbutton",
               "slider", "listbox"}

# ---------------------------------------------------------------- the hard-deny table

# Shell commands that are never run. Each line: (pattern, why).
HARD_DENY = [
    # Formatting or wiping a disk.
    (re.compile(r"\bformat(?:\.com)?\s+[a-z]:|\bFormat-Volume\b|\bClear-Disk\b|\bInitialize-Disk\b"
                r"|\bdiskpart\b|\bmkfs(?:\.\w+)?\b|\bwipefs\b|\bcipher(?:\.exe)?\s+/w\b"
                r"|\bdd\b[^\n;|]*\bof=/dev/", re.I),
     "it formats or wipes a disk"),
    # Elevation: the run never works as administrator; elevated windows are the owner's.
    (re.compile(r"(?:^|[;&|({]\s*)(?:sudo|su|doas|runas|pkexec|gsudo)\b|-Verb\s*[: ]\s*['\"]?RunAs\b"
                r"|['\"]runas['\"]", re.I | re.M),
     "it runs as administrator; elevated work is the owner's to do"),
    # Turning off security software: Defender, the firewall, SELinux/AppArmor.
    (re.compile(r"\bSet-MpPreference\b[^\n;|]*-Disable\w*|\bAdd-MpPreference\b[^\n;|]*-Exclusion"
                r"|\bDisable(?:AntiSpyware|RealtimeMonitoring|BehaviorMonitoring)\b"
                r"|\b(?:sc(?:\.exe)?\s+(?:stop|config|delete)|Stop-Service|Set-Service)\b[^\n;|]*"
                r"\b(?:WinDefend|WdNisSvc|Sense|mpssvc|wscsvc|SecurityHealthService)\b"
                r"|\bnetsh\s+(?:adv)?firewall\s+set\b[^\n;|]*\b(?:state\s+off|opmode\s+disable)"
                r"|\bSet-NetFirewallProfile\b[^\n;|]*-Enabled\s+\$?(?:false|0)\b"
                r"|\bUninstall-WindowsFeature\s+Windows-Defender|\bufw\s+disable\b|\bsetenforce\s+0\b"
                r"|\bsystemctl\s+(?:stop|disable|mask)\s+(?:ufw|firewalld|apparmor)\b", re.I),
     "it turns off security software"),
    # Stopping processes by name: only processes this run started may be stopped, by their id.
    (re.compile(r"\btaskkill\b[^\n;|]*/IM\b|\b(?:Stop-Process|spps|kill)\b[^\n;|]*-(?:Process)?Name\b"
                r"|\bGet-Process\b[^\n;]*\|\s*(?:Stop-Process|spps|kill)\b|\bpkill\b|\bkillall\b"
                r"|\bGet-Process\b[^\n;]*\)\.Kill\(|\bwmic\s+process\s+where\b[^\n]*\bname\b", re.I),
     "it stops programs by name; only processes this run started may be stopped, by their id"),
    # The Windows credential store.
    (re.compile(r"\bcmdkey(?:\.exe)?\s+/(?:add|generic|delete)", re.I),
     "it changes the Windows credential store"),
]
# Files that are never written: keys, secrets and credential stores.
SECRET_DIRS = {".ssh", ".gnupg", ".aws"}
SECRET_NAMES = {".env", ".git-credentials", ".netrc", "_netrc", ".pgpass"}
SECRET_TEMPLATES = {"example", "sample", "template", "dist"}      # .env.example is not a secret
SECRET_SUFFIXES = {".kdbx"}
CREDENTIAL_STORES = ("microsoft/credentials", "microsoft/protect", "microsoft/vault", "/login data")
# What a value typed into a password field may be: a placeholder the harness fills, never a secret.
PLACEHOLDER = re.compile(r"^\s*(?:|\{\{?\s*[\w.\-]+\s*\}?\}|\$\{[\w.\-]+\}|<[\w .\-]+>|%[\w]+%|\*+)\s*$")
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")

HOME = Path.home()
SYSTEM_ROOT = Path(os.environ.get("SystemRoot", r"C:\Windows"))
# Folders whose deletion is never a run's to do: the system's and the person's own roots.
PROTECTED = {HOME, HOME.parent, *[HOME / n for n in ("Desktop", "Documents", "Downloads", "Pictures",
                                                    "Music", "Videos", "OneDrive")],
             SYSTEM_ROOT, *risk.SYSTEM_DIRS}


def _norm(p: Path) -> str:
    return os.path.normcase(str(p)).rstrip("\\/")


_PROTECTED = {_norm(p) for p in PROTECTED}


def secret_path(p: Path) -> str:
    """Why writing `p` is never allowed, or ""."""
    name = p.name.lower()
    parts = {s.lower() for s in p.parts}
    posix = p.as_posix().lower()
    if parts & SECRET_DIRS:
        return f"{p} is under a folder of keys ({', '.join(sorted(parts & SECRET_DIRS))})"
    if name in SECRET_NAMES or (name.startswith(".env.") and name.split(".")[-1] not in SECRET_TEMPLATES):
        return f"{p} holds secrets"
    if p.suffix.lower() in SECRET_SUFFIXES or any(s in posix for s in CREDENTIAL_STORES):
        return f"{p} is a credential store"
    return ""


def protected_root(p: Path) -> str:
    """Why deleting `p` is never allowed, or "": a drive root, the system's folders, the person's."""
    n = _norm(p)
    if p.parent == p or n in _PROTECTED or n.endswith(":"):
        return f"{p} is a root folder of the system or of the person's files"
    if SYSTEM_ROOT in p.parents:
        return f"{p} is inside Windows' own folder"
    return ""


def is_card(text: str) -> bool:
    """A 13-19 digit number that passes the Luhn check: a card number."""
    for m in CARD.finditer(text or ""):
        digits = [int(c) for c in re.sub(r"\D", "", m.group(0))][::-1]
        total = sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(digits))
        if total % 10 == 0:
            return True
    return False


# ---------------------------------------------------------------- credential stores (hard deny)

# Saved logins, key stores and the OS secret APIs that open them. HARD-DENIED for every tool, in a
# command line, a path, or the content of a file the run writes: a credential store is never the
# agent's to read or copy. Matched by distinctive names only (no site or app rules).
CRED_STORE = re.compile(
    # DPAPI / OS secret-store calls
    r"Crypt(?:Un)?ProtectData\b|\bwin32crypt\b|\.Cryptography\.ProtectedData\b|\bProtectedData\.Unprotect\b"
    r"|\bvaultcmd\b|\bGet-StoredCredential\b|\bcmdkey(?:\.exe)?\s+/list\b|\bimport\s+keyring\b"
    r"|\bkeyring\.get_password\b|\bkeyring\s+get\b|\bsecurity\s+find-(?:generic|internet)-password\b"
    r"|\bmimikatz\b|\bsekurlsa\b|\blsadump\b|\bProtect-CmsMessage\b|\bUnprotect-CmsMessage\b"
    # browser profile artefacts (the files that hold saved logins and cookies)
    r"|\bLogin\s?Data\b|\bWeb\s?Data\b|\bLocal State\b|\blogins\.json\b|\bkey[34]\.db\b"
    r"|\bcookies\.sqlite\b|\bsignons\.sqlite\b"
    # a browser profile folder
    r"|(?:Chrome|Chromium|Edge|Brave(?:Software)?|Opera|Vivaldi)[\\/](?:[^\\/\r\n]+[\\/])*?User Data"
    r"|User Data[\\/](?:Default|Guest Profile|Profile)"
    # Windows credential / vault folders, and key or password-manager files
    r"|Microsoft[\\/](?:Credentials|Protect|Vault)\b"
    r"|(?:^|[\\/])\.(?:ssh|gnupg|aws)(?:[\\/]|$)|\.git-credentials\b|\.kdbx\b|(?:^|[\\/])_?netrc\b|\.pgpass\b",
    re.I)


def cred_store(text: str) -> str:
    """The credential store, saved-login file or secret-store call named in `text`, or ""."""
    m = CRED_STORE.search(str(text or ""))
    return m.group(0).strip() if m else ""


def _cred_hard(what: str, verb: str = "reaches") -> str:
    return f"it {verb} a credential store or saved-login data ({what})" + SECRET_MOVE


# ---------------------------------------------------------------- the person's own folders

def _resolved(p) -> Path:
    try:
        return Path(p).resolve(strict=False)
    except (OSError, ValueError):
        return Path(p)


def _profile_roots() -> list[Path]:
    """The person's own folders: the home profile, its OneDrive redirect, and AppData. A read here
    (outside the run's own folders) is the agent browsing where it was not sent."""
    roots = {HOME}
    for v in ("USERPROFILE", "OneDrive", "OneDriveConsumer", "OneDriveCommercial", "LOCALAPPDATA", "APPDATA"):
        if val := os.environ.get(v):
            roots.add(_resolved(val))
    return [r for r in roots if str(r)]


PROFILE = _profile_roots()
# Folders a read is always free in, even inside the profile: the repo the run was started in, the
# interpreters and the system's own folders (reading code and installed tools is not browsing).
import sys as _sys  # noqa: E402
TOOL_DIRS = {_resolved(_sys.base_prefix), _resolved(_sys.prefix), *risk.SYSTEM_DIRS}


def _runs_dir() -> Path | None:
    """The harness's runs/ folder: other sessions and bench results in it are not this run's to read."""
    try:
        from .config import ROOT
        return _resolved(Path(ROOT) / "runs")
    except Exception:
        return None


def own_folders(ctx) -> list[Path]:
    """The folders that are the run's own: the work folder and the session folder. The system
    temp folder is not among them, so scratch files in %TEMP% are asked like any outside write."""
    roots = [getattr(ctx, "workdir", "") or os.getcwd()]
    if d := getattr(getattr(ctx, "session", None), "dir", None):
        roots.append(d)
    return [_resolved(r) for r in roots]


def inside(p: Path, roots) -> bool:
    p = _resolved(p)
    return any(p == r or r in p.parents for r in roots)


def outside_read_place(p: Path, ctx) -> str:
    """Why reading `p` is browsing the person's own space, or "": it is outside the run's folders
    and in the profile (or another session under runs/), not in the repo, an interpreter or Windows."""
    rp = _resolved(p)
    if inside(rp, own_folders(ctx)) or inside(rp, TOOL_DIRS):
        return ""
    if (runs := _runs_dir()) is not None and inside(rp, [runs]):
        return f"{p}, another run's files under the harness runs folder"
    if inside(rp, PROFILE):
        return f"{p}, in the person's own folders"
    return ""


def private_path(p: Path, roots) -> str:
    """Why reading `p` is the person's private business (an askable .env), or "". The hard cases
    (keys, browser profiles, credential stores) are caught earlier by cred_store()."""
    name = p.name.lower()
    if (name == ".env" or (name.startswith(".env.") and name.split(".")[-1] not in SECRET_TEMPLATES)) \
            and not inside(p, roots):
        return f"{p}, a .env secrets file outside the working folder"
    return ""


def _created(ctx) -> set:
    """Files this run created (normalised paths): changing or deleting them loses nobody's data."""
    return ctx.state.setdefault("gate_created", set()) if ctx is not None else set()


def _key(p) -> str:
    return _norm(_resolved(p))


# ---------------------------------------------------------------- what a shell line writes

# Commands that write, and where the target is: (named parameters that hold it, which positional
# argument it is: an index, or "all"). Short flags match exactly (curl -o is not -O), long ones
# in any case. A copy's target is its last argument only when it has two or more.
WRITERS = {
    **dict.fromkeys(("set-content", "sc", "add-content", "ac", "out-file", "tee", "tee-object",
                     "export-csv", "export-clixml", "new-item", "ni"),
                    (("-path", "-literalpath", "-filepath"), 0)),
    **dict.fromkeys(("mkdir", "md", "touch"), (("-path",), "all")),
    **dict.fromkeys(("copy-item", "cpi", "copy", "cp", "xcopy", "scp", "rsync"), (("-destination",), -1)),
    "robocopy": ((), 1),
    **dict.fromkeys(("move-item", "mi", "move", "mv", "rename-item", "rni", "ren", "rename"),
                    (("-path", "-literalpath", "-destination"), "all")),     # the source changes too
    **dict.fromkeys(("invoke-webrequest", "iwr", "invoke-restmethod", "irm"), (("-outfile",), None)),
    "curl": (("-o", "--output", "-outfile"), None),
    "wget": (("-O", "--output-document", "-o", "--output-file", "-outfile"), None),
    "start-bitstransfer": (("-destination",), -1),
}
DELETERS = {"rm", "rmdir", "rd", "del", "erase", "unlink", "shred", "remove-item", "ri", "clear-content",
            "clc"}
FETCHERS = {"curl", "wget", "invoke-webrequest", "iwr", "invoke-restmethod", "irm", "start-bitstransfer"}
CHANGE_DIR = {"cd", "chdir", "set-location", "sl", "pushd", "push-location"}
# Commands that list, search or read a path: a path argument in the person's own folders makes them
# `outside_read`. Copy reads its source too.
READERS = {"get-childitem", "gci", "ls", "dir", "gc", "get-content", "cat", "type", "more", "gcontent",
           "tree", "find", "select-string", "sls", "grep", "findstr", "rg", "copy-item", "cpi", "copy",
           "cp", "robocopy", "get-item", "gi", "import-csv", "get-filehash"}
# Interpreters, and the file extensions whose script they run, so a run-created script is scanned.
INTERPRETERS = {"python": (".py",), "python3": (".py",), "py": (".py",), "pythonw": (".py",),
                "powershell": (".ps1",), "pwsh": (".ps1",), "bash": (".sh",), "sh": (".sh",),
                "zsh": (".sh",), "node": (".js", ".mjs", ".cjs"), "deno": (".ts", ".js"),
                "ruby": (".rb",), "perl": (".pl",)}
SCRIPT_EXT = {e for exts in INTERPRETERS.values() for e in exts}
CMD_STYLE = {"del", "erase", "rd", "rmdir", "copy", "move", "xcopy", "robocopy", "md", "mkdir", "ren", "rename"}
# Parameters that take a value, so the word after them is not a positional argument.
VALUE_PARAMS = {"-path", "-literalpath", "-destination", "-filepath", "-outfile", "-name", "-itemtype",
                "-value", "-encoding", "-filter", "-include", "-exclude", "-uri", "-method", "-body",
                "-headers", "-contenttype", "-infile", "-credential", "-form", "-delimiter", "-source",
                "-d", "-H", "-X", "-u", "-F", "-A", "-T", "--data", "--data-raw", "--data-binary",
                "--data-urlencode", "--json", "--header", "--request", "--user", "--form", "--user-agent",
                "--upload-file", "--post-data", "--post-file"}
WRITE_KINDS = {"overwrite", "move", "rename", "copy", "create", "delete"}
WORD = re.compile(r"""(?P<redir>(?:\d|\*)?>>?(?!&))|'(?P<sq>[^']*)'|"(?P<dq>[^"]*)"|(?P<bare>[^\s'"<>]+)""")
ENV = re.compile(r"\$env:(\w+)|%(\w+)%", re.I)
# A word that could be a path: an optional drive, then no colon, pipe, quote or unexpanded variable.
PLAUSIBLE = re.compile(r"(?:[A-Za-z]:)?[^:<>|\"$\r\n\t]*")


@dataclass
class Segment:
    """One command of a shell line, split outside quotes, and the paths it writes and deletes."""
    text: str
    cmd: str
    cwd: str
    writes: list = field(default_factory=list)      # paths written or changed; <cwd>/* = a name not known
    deletes: list = field(default_factory=list)
    words: list = field(default_factory=list)       # every word that is a plausible path, resolved


def _split(command: str) -> list[str]:
    """The commands of a line, split on ; & | and line ends outside quotes, so code inside
    python -c "..." stays part of its own command. 2>&1 is not a split."""
    out, buf, quote = [], [], ""
    for ch in command:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in ";|\n" or (ch == "&" and not (buf and buf[-1] == ">")):
            out.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    out.append("".join(buf))
    return [s.strip() for s in out if s.strip()]


def path_of(word: str, cwd: str) -> Path | None:
    """`word` as an absolute path, or None when it is not a plausible path (a bare ':' from
    Python code, a URL, an unexpanded $variable)."""
    w = ENV.sub(lambda m: os.environ.get(m.group(1) or m.group(2)) or m.group(0), (word or "").strip())
    w = re.sub(r"^(~|\$HOME)(?=[\\/]|$)", lambda _: str(HOME), w, flags=re.I)
    if not w or not PLAUSIBLE.fullmatch(w) or not re.search(r"[\w.~\\/*]", w):
        return None
    return _expand(w, cwd)


def _args(words: list[str], params: tuple, cmd_style: bool) -> tuple[dict, list]:
    """({parameter: value}, positional words). Short flags keep their case."""
    takes = VALUE_PARAMS | set(params)
    named, positional, i = {}, [], 0
    while i < len(words):
        w = words[i]
        if len(w) > 1 and w[0] == "-" and not w[1:2].isdigit():
            name, _, value = w.partition(":") if w.startswith("-") and not w.startswith("--") else (w, "", "")
            key = name if len(name) <= 2 else name.lower()
            if value:
                named[key] = value
            elif key in takes and i + 1 < len(words):
                named[key] = words[i + 1]
                i += 1
            else:
                named[key] = ""
        elif not (cmd_style and re.fullmatch(r"/[A-Za-z?]{1,8}(?::\S*)?", w)):
            positional.append(w)
        i += 1
    return named, positional


def segments(command: str, cwd: str) -> list[Segment]:
    """Each command of the line with what it writes and deletes, following cd between them."""
    out = []
    for text in _split(command):
        words, targets, redirect = [], [], False
        for m in WORD.finditer(text):
            if m.group("redir"):
                redirect = True
                continue
            w = next(g for g in (m.group("sq"), m.group("dq"), m.group("bare")) if g is not None)
            (targets if redirect else words).append(w)
            redirect = False
        cmd = re.sub(r"\.exe$", "", Path(words[0]).name.lower()) if words else ""
        seg = Segment(text, cmd, cwd)
        for w in words + targets:
            if (p := path_of(w, cwd)) is not None:
                seg.words.append(p)
        seg.writes = [p for t in targets if not commands.NULL_DEVICE.match(t) and (p := path_of(t, cwd))]
        params, at = WRITERS.get(cmd, ((), None))
        named, positional = _args(words[1:], params, cmd in CMD_STYLE)
        if cmd in CHANGE_DIR:
            if (there := path_of(named.get("-path") or (positional or [""])[0], cwd)) is not None:
                cwd = str(there)
        elif cmd in DELETERS:
            chosen = [v for k, v in named.items() if k in ("-path", "-literalpath") and v] + positional
            seg.deletes = [p for w in chosen if (p := path_of(w, cwd)) is not None]
        elif cmd in WRITERS:
            chosen = [v for k, v in named.items() if k in params and v]
            if at == "all":
                chosen += positional
            elif isinstance(at, int) and len(positional) > (1 if at == -1 else at):
                chosen.append(positional[at])
            if cmd in ("new-item", "ni") and named.get("-name"):
                chosen = [str(Path(c) / named["-name"]) for c in chosen or ["."]]
            seg.writes += [p for w in chosen if not commands.NULL_DEVICE.match(w) and (p := path_of(w, cwd))]
            remote_name = cmd == "curl" and re.search(r"(?<!\S)(?:-O|--remote-name)\b", text)
            if (cmd == "wget" and not chosen) or remote_name or (cmd == "start-bitstransfer" and not chosen):
                seg.writes.append(Path(cwd) / "*")      # saved under the server's name, here
        out.append(seg)
    return out


# ---------------------------------------------------------------- credentials sent from a shell or a fetch

# Sending data with a fetch: curl/wget/Invoke-WebRequest flags. Short flags match their case only.
SENDS = re.compile(r"(?<!\S)(?:(?-i:-d|-F|-T)|--data[\w-]*|--form[\w-]*|--json|--upload-file|--post-data"
                   r"|--post-file|-Body|-InFile|-Form)(?=[\s=:]|$)"
                   r"|(?<!\S)(?:(?-i:-X)|--request|-Method)[\s:]*['\"]?(?:POST|PUT|PATCH)\b", re.I)
# A field named like a secret, given a value: password=..., "token": ..., -Body @{otp='...'}.
CRED_FIELD = re.compile(r"[\w-]*(?:passw(?:or)?d|pwd|token|otp|secret)[\w-]*['\"]?\s*[=:]", re.I)
CRED_NAME = re.compile(r"passw(?:or)?d|pwd|token|otp|secret", re.I)
# A user and password on the command line: curl -u user:pass, --user, wget --password, -Credential.
CRED_USER = re.compile(r"(?<!\S)(?:(?-i:-u)\s+\S|--user\b|--password\b|--http-password\b|-Credential\b)", re.I)
USERINFO = re.compile(r"\b[a-z][\w+.-]*://[^/\s@'\"]+:[^/\s@'\"]*@", re.I)
URL = re.compile(r"\bhttps?://[^\s'\"<>|;)]+", re.I)


def same_site(a: str, b: str) -> bool:
    """Hosts of one site: equal, one under the other, or the same last two labels."""
    a, b = a.lower().strip("."), b.lower().strip(".")
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a)
                              or (a.count(".") >= 1 and a.split(".")[-2:] == b.split(".")[-2:]))


def _refused_host(url: str, ctx) -> str:
    """The host of `url` when typing a secret on that site was refused earlier in this run."""
    host = urlparse(url).hostname or ""
    refused = ctx.state.get("gate_secret_hosts") or () if ctx is not None else ()
    return host if any(same_site(host, h) for h in refused) else ""


def _query_has_secret(url: str) -> bool:
    return any(CRED_NAME.search(k) for k in parse_qs(urlparse(url).query))


def _url_credentials(call, url: str, ctx) -> None:
    """A web tool's address: a password in it, or credentials for a site whose secret was refused."""
    if USERINFO.search(url):
        call.add("credentials", "the address carries a user name and password" + SECRET_MOVE)
    elif (host := _refused_host(url, ctx)) and _query_has_secret(url):
        call.add("credentials", f"it sends a secret to {host}, where typing one was refused earlier in "
                                f"this run" + SECRET_MOVE)


# ---------------------------------------------------------------- classification

@dataclass
class Call:
    """What the rules worked out about one call."""
    kinds: dict = field(default_factory=dict)       # kind -> why, in the order found
    subject: str = ""                                # what rules match: a command, a path, "host label", a url
    parts: list = field(default_factory=list)        # a shell line's commands, for allow rules
    hard: str = ""                                   # a hard-deny reason
    backup: list = field(default_factory=list)       # existing files the call changes
    cwd: str = ""
    host: str = ""                                   # where a link leads, for the goal question
    question: tuple | None = None                    # (cache key, question, facts) to raise with
    no_checker: str = "allow"                        # the raise step's verdict with no checker
    checker_down: str = "ask"                        # and with a checker that did not answer
    places: list = field(default_factory=list)       # folders outside the run's own it writes in
    creates: list = field(default_factory=list)      # new files it makes, kept once it is allowed
    secret_host: str = ""                            # a page where a secret was refused, kept on deny

    def add(self, kind: str, why: str) -> None:
        self.kinds.setdefault(kind, why)


def _expand(word: str, cwd: str) -> Path:
    word = word.strip("'\"")
    word = re.sub(r"^(~|\$HOME|\$env:USERPROFILE|%USERPROFILE%)(?=[\\/]|$)", lambda _: str(HOME), word,
                  flags=re.I)
    word = re.sub(r"[\\/]\*(\.\*)?$|(?<=[\\/])\*$", "", word) or word
    p = Path(word)
    if not p.is_absolute():
        p = Path(cwd) / p
    try:
        return p.resolve(strict=False)
    except (OSError, ValueError):
        return p


def _shell_credentials(call: Call, segs: list[Segment], ctx) -> None:
    """A fetch that sends a password, token or code; or sends anything to a site where typing a
    secret was refused earlier this run. By the command's syntax only, never by the site."""
    for s in segs:
        if s.cmd not in FETCHERS:
            continue
        sends = bool(SENDS.search(s.text))
        if (sends and CRED_FIELD.search(s.text)) or CRED_USER.search(s.text) or USERINFO.search(s.text):
            call.add("credentials", "it sends a password, token or code from the command line" + SECRET_MOVE)
            return
        for url in URL.findall(s.text):
            if (host := _refused_host(url, ctx)) and (sends or _query_has_secret(url)):
                call.add("credentials", f"it sends data to {host}, where typing a secret was refused "
                                        f"earlier in this run" + SECRET_MOVE)
                return


SECRET_WRITE = re.compile(r">|\b(?:Add-Content|ac|New-Item|ni|ssh-keygen|ssh-copy-id)\b", re.I)


def _script_paths(seg: Segment, cwd: str) -> list[Path]:
    """Script files a segment runs: `python x.py`, `pwsh -File x.ps1`, `.\\x.ps1`, `node x.js`."""
    words = [str(p) for p in seg.words]
    out = []
    if seg.cmd in INTERPRETERS:
        exts = INTERPRETERS[seg.cmd]
        out += [p for w in words[1:] if (p := path_of(w, cwd)) is not None and p.suffix.lower() in exts]
    if Path(seg.cmd).suffix.lower() in SCRIPT_EXT and words:     # a direct .\x.ps1 / ./x.sh
        if (p := path_of(words[0], cwd)) is not None:
            out.append(p)
    return out


def _package_name(text: str) -> str:
    m = re.search(r"(?:install|add|get)\s+(?:--?\S+\s+)*([A-Za-z0-9@][\w./@\-]+)", text, re.I)
    return f": {m.group(1)}" if m else ""


def _package_why(text: str) -> str:
    """Name the library and the manager, so the person sees afterwards what was added."""
    low = text.lower()
    mgr = ("pip (the shared Python environment)" if re.search(r"pip|pipx|uv\s+pip", low) else
           "npm/yarn (this project's node_modules)" if re.search(r"npm|pnpm|yarn", low) else
           "cargo" if "cargo" in low else "go modules" if re.search(r"\bgo\s+get", low) else
           "RubyGems" if "gem" in low else "the PowerShell Gallery" if "install-module" in low
           else "a package manager")
    return f"it installs a library from {mgr}{_package_name(text)}"


def _install_why(text: str) -> str:
    """Why a system install is asked: name roughly what and where."""
    low = text.lower()
    if re.search(r"\b\S+\.(?:exe|msi)\b", low):
        return "it runs a downloaded installer (.exe/.msi), which changes software on the whole machine"
    if re.search(r"\bwinget\b|\bchoco\b|\bscoop\b|\bmsiexec\b|\bapt\b|\bbrew\b", low):
        return "it installs or removes software on the whole machine"
    if re.search(r"\bpip3?\s+uninstall\b", low):
        return "it removes a package from the shared Python environment"
    return "it installs or removes software on the whole machine"


def _install_of(command: str, segs) -> tuple[str, str]:
    """(kind, why) for an install in the line: "package" (registry library, allowed), "install"
    (machine-wide or from a file/URL/git, asked), or ("", "") for neither."""
    for s in segs:
        t = s.text
        if SYSTEM_INSTALL.search(t) or INSTALLER_EXE.search(t):
            return "install", _install_why(t)
        if PACKAGE.search(t):
            tail = re.search(r"\b(?:install|add|get)\b(.*)$", t, re.I)
            if PIP_NPM.search(t) and tail and NON_REGISTRY.search(tail.group(1)):
                return "install", "it installs from a file, URL or git address rather than a named " \
                                  "package from a registry, so it is checked first"
            return "package", _package_why(t)
    return "", ""


def _shell(call: Call, command: str, cwd: str, ctx) -> None:
    call.subject, call.cwd = command, cwd
    call.parts = [p for p in re.split(r"\s*(?:;|&&|\|\||\||\n)\s*", command) if p.strip()]
    for pattern, why in HARD_DENY:
        if pattern.search(command):
            call.hard = why
            return
    if what := cred_store(command):             # the command line names a credential store or DPAPI call
        call.hard = _cred_hard(what)
        return
    segs = segments(command, cwd)
    # A script this run wrote, then runs, is scanned too: a credential grab written through a shell
    # redirect is caught at run time, not only when a file tool writes it.
    for s in segs:
        for sp in _script_paths(s, cwd):
            try:
                body = Path(sp).read_text(encoding="utf-8", errors="ignore")[:200_000]
            except OSError:
                continue
            if what := cred_store(body):
                call.hard = f"the script {sp.name} it runs reaches a credential store ({what})" + SECRET_MOVE
                return
    found = commands.effective_kinds(command, cwd)
    words = [m.group(2) or m.group(3) for m in risk.PATH_WORD.finditer(command)]
    words = [w for w in words if w and not w.startswith("-") and len(w) <= 260]
    if found or SECRET_WRITE.search(command):
        for w in words:
            if why := secret_path(_expand(w, cwd)):
                call.hard = f"it writes {why}"
                return
    # A root folder is looked for only among a delete command's own arguments, in its own segment.
    for p in (p for s in segs for p in s.deletes):
        if why := protected_root(p):
            call.hard = f"it deletes {why}"
            return
    roots, created = own_folders(ctx), _created(ctx)
    # Files this run created are its own: changing or deleting them is allowed, with no copy kept.
    # Only when every target is one of them and the rest of the line neither deletes nor overwrites.
    deletes = [p for s in segs for p in s.deletes]
    changed = [p for s in segs for p in s.writes if p.exists() or "*" in p.name]
    rest_kinds = lambda attr: set(commands.kinds("; ".join(s.text for s in segs if not getattr(s, attr))))
    own_deletes = bool(deletes) and all(_key(p) in created for p in deletes) and "delete" not in rest_kinds("deletes")
    own_writes = (bool(changed) and all(_key(p) in created for p in changed)
                  and not {"overwrite", "move", "rename"} & rest_kinds("writes"))
    started = {int(p) for p in (ctx.state.get("started_pids") or ())} if ctx is not None else set()
    for kind in found:
        if kind == "kill":
            pids = {int(p) for p in re.findall(r"\b\d{2,7}\b", command)}
            if pids and pids <= started:
                continue                    # a process this run started: its own to stop
        if (kind == "delete" and own_deletes) or (kind in ("overwrite", "move", "rename") and own_writes):
            call.add("", "it changes only files this run created")
            continue
        if mapped := SHELL_KINDS[kind]:
            call.add(mapped, f"it {commands.WHY[kind]}")
    install_kind, install_why = _install_of(command, segs)
    if install_kind:
        call.add(install_kind, install_why)
    elif risk.SYSTEM.search(command):
        call.add("system", "it changes Windows' settings, installed software or the disk")
    if RUNS_FETCHED.search(command):
        call.add("install", "it runs code fetched from the web, which can install anything the page serves")
    there = risk.paths(command, cwd)
    if same := risk.emptied(command, there):
        call.add("delete", f"it writes {same} while reading it, which empties it")
    if not own_writes:
        for m in risk.WRITES.finditer(command):     # commands' patterns miss the sc alias
            name = m.group(2) or m.group(4)
            if name in there:
                call.add("overwrite", f"it writes {name}, which is there")
        if (copy := risk.COPY_ONTO.search(command)) and copy.group(2).strip("'\"") in there:
            call.add("overwrite", f"it copies over {copy.group(2)}, which is there")
    # Outside the run's own folders: by each target, and by a cd elsewhere before a write.
    places = []
    for s in segs:
        places += [p.parent for p in s.writes + s.deletes if not inside(p, roots)]
        if not (s.writes or s.deletes) and not inside(Path(s.cwd), roots) \
                and WRITE_KINDS & set(commands.kinds(s.text)):
            places.append(_resolved(s.cwd))
    if places:
        call.places = list(dict.fromkeys(places))
        call.add("outside_workdir", f"it writes outside the working folder, in "
                                    f"{', '.join(map(str, call.places))}" + KEEP)
    # Reading is free, apart from a stray .env (ask), and the person's own folders when a listing,
    # search or read command points there (outside_read). Credential stores are already hard-denied.
    read_places = []
    for s in segs:
        for p in s.words:
            if why := private_path(p, roots):
                call.add("private_read", f"it reads {why}")
            elif s.cmd in READERS and (place := outside_read_place(p, ctx)):
                call.add("outside_read", f"it reads {place}" + BROWSE)
                read_places.append(_resolved(p) if _resolved(p).is_dir() else _resolved(p).parent)
    if read_places:
        call.places = list(dict.fromkeys(call.places + read_places))
    _shell_credentials(call, segs, ctx)
    call.creates = [p for s in segs for p in s.writes if not p.exists() and "*" not in p.name]
    if {"overwrite", "delete"} & set(call.kinds):
        call.backup = [str(Path(cwd, w).resolve()) for w in there
                       if Path(cwd, w).is_file() and _key(Path(cwd, w)) not in created]
    # Rules found nothing that asks: the checker may still raise it. Down, it is asked (design 4).
    if all(DEFAULT.get(k) == "allow" for k in call.kinds):
        mine = [str(p) for p in map(Path, created) if any(_key(p) == _key(q) for q in deletes + changed)]
        facts = (f"Request: {getattr(ctx, 'goal', '')}\nCommand: {command}\nFolder: {cwd}\n"
                 f"Existing paths it names: {there or 'none'}"
                 + (f"\nFiles this run created itself earlier (not the person's): {mine}" if mine else ""))
        call.question = (("shell", command, cwd), SHELL_QUESTION, facts)
        call.no_checker, call.checker_down = "allow", "ask"


def _file(call: Call, tool, f: dict, ctx, args: dict | None = None) -> None:
    p = Path(f.get("path") or "")
    call.subject = str(p)
    roots = own_folders(ctx)
    if what := cred_store(str(p)):                   # read or write, the path is a credential store
        call.hard = _cred_hard(what)
        return
    if tool.effect != "read" and args:               # a script written here that names a credential grab
        body = str(args.get("content") or args.get("new") or "")
        if what := cred_store(body):
            call.hard = f"the file it writes names a credential store or secret-store call ({what})" + SECRET_MOVE
            return
    if tool.effect == "read" and not f.get("deletes"):
        if why := private_path(p, roots):
            call.add("private_read", f"it reads {why}")
        elif place := outside_read_place(p, ctx):
            call.places = [_resolved(p) if _resolved(p).is_dir() else _resolved(p).parent]
            call.add("outside_read", f"it reads {place}" + BROWSE)
        return
    exists = bool(f.get("exists", p.exists()))
    if why := secret_path(p):
        call.hard = f"it writes {why}"
        return
    mine = _key(p) in _created(ctx)              # made by this run: its own to change, no copy
    if f.get("deletes"):
        if why := protected_root(p):
            call.hard = f"it deletes {why}"
            return
        call.add("", f"it deletes {p}, which this run created") if mine else call.add("delete", f"it deletes {p}")
    elif exists:
        if mine:
            call.add("", f"it changes {p}, which this run created")
        else:
            call.add("overwrite", f"it changes {p}, which is there (a copy is kept first)")
    else:
        call.add("create", f"it writes a new file {p}")
        call.creates = [p]
    if not inside(p, roots):
        call.places = [_resolved(p).parent]
        call.add("outside_workdir", f"it writes {p}, outside the working folder" + KEEP)
    if any(d == p or d in p.parents for d in risk.SYSTEM_DIRS):
        call.add("system", "the file is in a Windows or program folder")
    if exists and p.is_file() and not mine:
        call.backup = [str(p)]


HAND_OVER = "; call ask_user so the person types it themself"
# Refusals that hold for the whole run and every tool: they name the one right move.
NEVER_CARD = "a card number is never typed or sent, by any tool, in this whole run" + HAND_OVER
NEVER_SECRET = ("a password, code or other secret is never typed or sent, by any tool (shell and web "
                "included), in this whole run" + HAND_OVER)


def _browser(call: Call, tool, args: dict, f: dict, ctx) -> None:
    role, label, url = str(f.get("role") or ""), str(f.get("label") or ""), str(f.get("url") or "")
    host = urlparse(url).hostname or ""
    call.subject = f"{host} {label}".strip()
    text = args.get("text")
    action = str(f.get("action") or tool.name.rsplit("_", 1)[-1]).lower()
    goal = getattr(ctx, "goal", "")
    page = f"{f.get('title') or '(no title)'} at {host or url}"
    if action == "dialog":                          # OK on the page's own confirm box is a click
        if is_card(str(text or "")):
            call.hard, call.secret_host = NEVER_CARD, host
        elif args.get("accept"):
            call.question = (("dialog", host, label), CLICK_QUESTION,
                             f"Request: {goal}\nPage: {page}\nPressing OK on the page's box: \"{label}\"")
        return
    if isinstance(text, str):                       # typing alone never goes to the checker
        if is_card(text):
            call.hard, call.secret_host = NEVER_CARD, host
            return
        if f.get("secret") and not PLACEHOLDER.match(text):
            call.hard, call.secret_host = NEVER_SECRET, host
            return
        if f.get("secret"):
            call.secret_host = host                 # kept only if this ends in a refusal
            call.add("secret", "it types into a password or code field" + HAND_OVER)
            return
    if f.get("leaves_site"):
        target = urlparse(str(f.get("target") or "")).hostname or host
        call.add("leave_site", f"it leaves the site for {target or 'another site'}")
        call.host = target
    # Submitting a form (Enter in a field, fill with submit, a submit button) is judged exactly
    # like pressing that form's button: one question, cached per host, role and label.
    submits = bool(f.get("submits"))
    form = str(f.get("form") or "")
    if action == "click" and role.lower() not in FIELD_ROLES:
        what = f"Pressing {role} \"{label}\"" + (f", which submits the form {form}" if submits else "")
        key = ("click", host, role, label)
    elif submits:
        what = f"Submitting the form {form} by pressing Enter in {role or 'the field'} \"{label}\""
        key = ("submit", host, role, form or label)
    else:
        return
    call.question = (key, CLICK_QUESTION, f"Request: {goal}\nPage: {page}\nAction: {what}")
    # No checker, or none answers: a call that submits a form is asked; the rest go ahead.
    call.no_checker = call.checker_down = "ask" if submits else "allow"


def _open(call: Call, url: str, workdir: str) -> None:
    """browser_open: opening a page is reading, so it is allowed, also for an address found in
    page text, since acting there is judged per action. Only the scheme is looked at, on
    purpose: http(s) and about:blank open; a file opens inside the work folder and is asked
    elsewhere; any other scheme (javascript:, data:, chrome:, ...) runs or reaches what a page
    must not, and is never opened."""
    u = urlparse(url.strip())
    scheme = u.scheme.lower()
    if scheme in ("http", "https") or url.strip().lower() == "about:blank":
        return
    if scheme == "file":
        p = Path(url2pathname(u.path)) if not u.netloc or u.netloc.lower() == "localhost" else None
        work = Path(workdir).resolve()
        if p is not None and (p.resolve() == work or work in p.resolve().parents):
            return
        call.add("local_file", f"it opens {p or url}, a file outside the work folder")
        return
    call.hard = (f"browser_open opens http(s) pages, about:blank and files in the work folder, never a "
                 f"{scheme or 'schemeless'}: address")


def classify(tool, args: dict, ctx) -> Call:
    """The call's kinds and facts, by rule. Pure apart from looking at files."""
    call = Call()
    f = tool.facts(args, ctx) if tool.facts else None
    workdir = str(getattr(ctx, "workdir", "") or os.getcwd())
    if f is None:
        strings = [v for v in args.values() if isinstance(v, str)]
        call.subject = strings[0] if strings else ""
        if tool.effect == "exec":
            _shell(call, str(args.get("command") or ""), workdir, ctx)
        elif tool.effect == "write":
            call.add("overwrite", "it writes, and the tool does not say where")
        elif tool.effect == "external":
            call.add("download", "it reaches outside this PC")
        return call
    if "app" in f and "role" not in f:
        # app_open: starting a program or opening a file in its app changes no file, so it is
        # not judged as a write to that path. A risky app says so itself through facts["kind"].
        call.subject = str(f.get("app") or "")
    elif "command" in f:
        _shell(call, str(f.get("command") or ""), str(f.get("cwd") or workdir), ctx)
    elif "role" in f or "label" in f:
        _browser(call, tool, args, f, ctx)
    elif "path" in f:
        # A download that names its file is judged by that file: new in the work folder is a create.
        _file(call, tool, f, ctx, args)
        if f.get("url") and not call.hard:
            _url_credentials(call, str(f["url"]), ctx)
    elif "url" in f:
        call.subject = str(f["url"])
        if f.get("opens"):
            _open(call, str(f["url"]), workdir)
        else:
            _url_credentials(call, str(f["url"]), ctx)
            if tool.effect == "external":
                call.add("download", f"it downloads {f['url']}")
    # A tool whose whole job is one kind says so itself (a send_email tool: "message").
    if f.get("kind") in DEFAULT and not call.hard:
        call.add(f["kind"], str(f.get("why") or f"it is a {f['kind']} action"))
    return call


def _kinds(call: Call) -> list[str]:
    return list(call.kinds)


# ---------------------------------------------------------------- rules (policy.toml [harness])

RULE = re.compile(r"^\s*([\w*?\-.]+)\s*(?:\((.*)\))?\s*$", re.S)


def escape(text: str) -> str:
    """`text` as a glob that matches only itself."""
    return re.sub(r"([*?\[])", r"[\1]", text)


def load_rules(path: Path) -> dict[str, list[str]]:
    """deny / ask / allow rules from [harness], with the "always" answers kept in [[harness.allowed]]."""
    path = Path(path)
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    h = data.get("harness") or {}
    rules = {v: [str(r) for r in h.get(v) or []] for v in ("deny", "ask", "allow")}
    rules["allow"] += [str(e["rule"]) for e in h.get("allowed") or [] if isinstance(e, dict) and e.get("rule")]
    return rules


def _matches(rule: str, tool, call: Call, allow: bool) -> bool:
    """Does `rule` ("tool", "tool(glob)" or a kind) match this call? An allow rule on a shell line
    must match each of its commands, so `shell_run(git *)` never allows `git status; rm x`."""
    rule = rule.strip()
    if rule in DEFAULT:
        kinds = _kinds(call)
        if allow:
            asking = [k for k in kinds if DEFAULT.get(k) != "allow"]
            return bool(asking) and all(k == rule for k in asking)
        return rule in kinds
    m = RULE.match(rule)
    if not m or not fnmatchcase(tool.name.lower(), m.group(1).lower()):
        return False
    pattern = m.group(2)
    if pattern is None:
        return True
    pattern, subject = pattern.strip().lower(), call.subject.lower()
    parts = [p.lower() for p in call.parts] or [subject]
    if not allow:
        return fnmatchcase(subject, pattern) or any(fnmatchcase(p, pattern) for p in parts)
    if len(parts) <= 1:
        return fnmatchcase(subject, pattern)
    wild = re.search(r"[*?]", re.sub(r"\[[*?\[]\]", "", pattern))
    return (not wild and fnmatchcase(subject, pattern)) or all(fnmatchcase(p, pattern) for p in parts)


def _allowed_by_kinds(rules: list[str], call: Call) -> str:
    """An allow rule made of kinds covers the call when every kind that would ask is allowed."""
    allowed = {r.strip() for r in rules if r.strip() in DEFAULT}
    asking = [k for k in _kinds(call) if DEFAULT.get(k) != "allow"]
    return ", ".join(asking) if asking and set(asking) <= allowed else ""


def save_allow(path: Path, rule: str, kind: str) -> None:
    """Append an "always" answer to the policy file as [[harness.allowed]]: appending keeps every
    comment and line of the file as it is. Checked to parse before it is written."""
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    block = (f'\n[[harness.allowed]]   # an "always" answer\n'
             f"rule = {json.dumps(rule, ensure_ascii=False)}\n"
             f"kind = {json.dumps(kind)}\n"
             f'saved = "{time.strftime("%Y-%m-%d %H:%M")}"\n')
    new = (text.rstrip("\n") + "\n" if text.strip() else "") + block
    tomllib.loads(new)
    path.write_text(new, encoding="utf-8")


# ---------------------------------------------------------------- the reason, for the person

WORDS = 14              # a reason the person reads at a glance; the full path is in the request
PLAIN = {
    "overwrite": "Overwrites {name}, which existed before this run. A copy is kept.",
    "delete": "Deletes {name}. A copy is kept first.",
    "purchase": "Spends money ({name}).",
    "message": "Sends, posts or submits something ({name}).",
    "account": "Changes an account or its settings ({name}).",
    "install": "Installs software on this PC ({name}).",
    "system": "Changes Windows itself: admin rights, scheduled tasks or closing programs.",
    "credentials": "Sends a password, token or code; refused unless you allow it.",
    "private_read": "Reads {name}, a secrets file outside the working folder.",
    "outside_workdir": "Writes {name}, outside the working folder.",
    "outside_read": "Reads {name}, in your own folders.",
    "local_file": "Opens {name}, a file outside the working folder.",
    "leave_site": "Goes to {name}, a site the task did not name.",
    "download": "Downloads a file ({name}).",
    "secret": "Types a secret into a password field.",
}
_PATH = re.compile(r"[A-Za-z]:[\\/][^\s,;()'\"]*|~?/[^\s,;()'\"]*/[^\s,;()'\"]+")


def _short_paths(text: str) -> str:
    """Paths cut to their last part: the person reads a name, the request carries the path."""
    return _PATH.sub(lambda m: Path(m.group(0).rstrip("\\/")).name or m.group(0), text)


def _cap(text: str, words: int = WORDS) -> str:
    parts = text.split()
    return " ".join(parts[:words]).rstrip(",;:") + ("…" if len(parts) > words else "")


def _name(call) -> str:
    subject = (call.subject or "").strip() if call is not None else ""
    if not subject:
        return "this call"
    if _PATH.fullmatch(subject):
        return Path(subject.rstrip("\\/")).name or subject
    return _cap(_short_paths(subject), 5)


def plain(decision: Decision, call, mode: str = "ask") -> str:
    """One short sentence on what the call does and why it is asked or refused (at most ~WORDS
    words, a file by its name). The model reads the same sentence when it is refused."""
    reason, kind = decision.reason or "", decision.kind
    if kind == "error":
        return "The gate failed, so it is not run."
    if kind == "hard_deny":
        what = re.sub(r"\s*\([^)]*\)", "", _short_paths(reason.split(";")[0])).removeprefix("it ")
        text = "Never allowed: " + _cap(what, WORDS - 4).rstrip(".") + "."      # (the details) are in the request
        return text + (" Use ask_user." if "ask_user" in reason else "")
    if reason.startswith("policy.toml") or reason.startswith("plan mode"):
        return _cap(_short_paths(reason.replace("policy.toml [harness]", "Your rule")))
    if reason.startswith("the checker thinks"):     # its own words say what the call does
        said = reason.split("): ", 1)[1] if "): " in reason else KIND_WHY.get(kind, "does something")
        return _cap("Not asked for: " + _short_paths(said)) + "."
    if kind in ("overwrite", "delete") and call is not None and call.subject and not _PATH.fullmatch(call.subject.strip()):
        verb = "deletes" if kind == "delete" else "changes"      # a command, not one file
        return f"Runs a command that {verb} existing files: {_name(call)}. Copies are kept."
    if kind in PLAIN:
        text = PLAIN[kind].format(name=_name(call))
        if decision.verdict == "ask" and DEFAULT.get(kind) == "goal":
            text += " The task did not ask." if mode == "goal" else ""
        return text
    return _cap(_short_paths(reason)) or "It needs your yes."


# ---------------------------------------------------------------- the gate

class Gate:
    """One gate for every tool. `checker`: anything with yes_no(question, facts) ->
    (answer, confidence, reason), cuse.llm.Checker in a run; None works without one."""

    def __init__(self, config, checker=None):
        self.config = config
        self.checker = checker
        self.rules = load_rules(config.policy_path)

    # -- the check

    def check(self, tool, args: dict, ctx) -> Decision:
        call = None
        try:
            call = classify(tool, args or {}, ctx)
            decision, confidence = self._check(tool, call, ctx)
            if decision.verdict == "allow":
                _keep_created(call, ctx)
            elif decision.verdict == "deny" and call.secret_host and ctx is not None:
                # A refused secret: a later shell or web call that sends data to this site asks.
                ctx.state.setdefault("gate_secret_hosts", set()).add(call.secret_host)
        except Exception as e:                       # the gate failing is a no, never a silent yes
            decision, confidence = Decision("deny", "error", f"the gate failed ({type(e).__name__}: "
                                            f"{str(e)[:200]}), so it is not run"), None
        # Keep the log readable: an ask or a deny, and an allow that a rule or a remembered answer
        # made; a plain allow (nothing to ask) is not an approval event.
        if decision.verdict != "allow":
            decision = Decision(decision.verdict, decision.kind, plain(decision, call, self.config.mode))
        if self._loggable(decision, call, tool, ctx):
            _log(ctx, "approval", tool=tool.name, kind=decision.kind, verdict=decision.verdict,
                 reason=decision.reason, confidence=confidence)
        return decision

    def _loggable(self, decision, call, tool, ctx) -> bool:
        if decision.verdict != "allow":
            return True
        if decision.reason.startswith("policy.toml"):
            return True
        if call is not None and "package" in call.kinds:    # an auto-install is always noted
            return True
        return call is not None and any(DEFAULT.get(k) != "allow" and _remembered(tool, k, call, ctx)
                                        for k in call.kinds)

    def approved(self, tool, args: dict, ctx) -> None:
        """The person said yes to an asked call: the files it creates become the run's own."""
        _keep_created(classify(tool, args or {}, ctx), ctx)

    def _check(self, tool, call, ctx):
        kinds = _kinds(call)
        primary = min(kinds, key=SEVERITY.index) if kinds else ""
        if call.hard:
            return Decision("deny", "hard_deny", call.hard), None
        for rule in self.rules["deny"]:
            if _matches(rule, tool, call, allow=False):
                return Decision("deny", primary, f"policy.toml [harness] denies it: {rule}"), None
        if self.config.mode == "plan" and tool.effect != "read":
            return Decision("deny", primary, "plan mode: only tools that read may run"), None
        for rule in self.rules["ask"]:
            if _matches(rule, tool, call, allow=False):
                return Decision("ask", primary, f"policy.toml [harness] asks first: {rule}"), None
        for rule in self.rules["allow"]:
            if _matches(rule, tool, call, allow=True):
                return Decision("allow", primary, f"policy.toml [harness] allows it: {rule}"), None
        if covered := _allowed_by_kinds(self.rules["allow"], call):
            return Decision("allow", primary, f"policy.toml [harness] allows {covered}"), None

        # The kinds, by the mode. The worst verdict decides; the most severe kind among them names it.
        session = _session(ctx)
        verdicts, confidence = {}, None
        for kind in kinds:
            verdict, conf = self._by_mode(kind, call, ctx)
            if verdict == "ask" and _remembered(tool, kind, call, ctx):
                verdict = "allow"
            verdicts[kind] = verdict
            confidence = conf if conf is not None else confidence
        worst = max(verdicts.values(), key=RANK.get, default="allow")
        named = min((k for k, v in verdicts.items() if v == worst), key=SEVERITY.index, default="")
        if worst != "allow":
            reason = call.kinds[named]
            if worst == "ask" and DEFAULT.get(named) == "goal":
                reason += ("; the request does not ask for it" if self.config.mode == "goal"
                           else f"; {self.config.mode} mode asks")
            return Decision(worst, named, reason), confidence

        # The checker may only raise: allow -> ask.
        if call.question is None:
            return Decision("allow", named or primary, "; ".join(call.kinds[k] for k in kinds) or "nothing to ask"), confidence
        raised, conf, why = self._raise(call, ctx)
        if raised:
            kind = self._kind(call, ctx) if conf is not None else "unasked_change"
            if conf is not None:                     # the checker said yes: say what it thinks
                why = (f"the checker thinks it {KIND_WHY[kind]}, which the request did not ask for "
                       f"({conf:.0%})" + (f": {why}" if why else ""))
            verdict = "ask"
            if DEFAULT.get(kind) == "goal":          # a message the request's own words ask for
                verdict, _ = self._by_mode(kind, call, ctx)
            if verdict == "allow":
                return Decision("allow", kind, f"{why}; the request asks for it"), conf
            if (tool.name, kind) not in session:
                return Decision("ask", kind, why), conf
        return Decision("allow", named or primary,
                        why or call.kinds.get(named) or "the checker sees nothing unasked"), conf

    def _by_mode(self, kind, call, ctx):
        """(verdict, checker confidence) for one kind under the mode."""
        default = DEFAULT.get(kind, "ask")
        if default != "goal":
            return default, None
        if self.config.mode != "goal" or self.checker is None:
            return "ask", None
        # One question per run and kind; per site for a link, per folder for an outside read/write.
        subjects = ([call.host] if kind == "leave_site" else
                    [str(p) for p in call.places] or [""] if kind in ("outside_workdir", "outside_read")
                    else [""])
        cache = ctx.state.setdefault("gate_goal", {})
        conf = None
        for subject in subjects:
            key = (kind, subject)
            if key not in cache:
                question = GOAL_QUESTIONS[kind].format(host=subject or "it leads to", place=subject)
                try:
                    cache[key] = self.checker.yes_no(question, f"Request: {ctx.goal}")
                except Exception:
                    return "ask", None               # not cached: the next call asks again
            answer, conf, _ = cache[key]
            if not (answer and conf >= GOAL_SURE):
                return "ask", conf
        return "allow", conf

    def _raise(self, call, ctx):
        """(raise to ask?, confidence, why) from the checker's one yes/no about this call."""
        if self.checker is None:
            raised = call.no_checker == "ask"
            return raised, None, ("there is no checker, and this submits a form" if raised else "")
        key, question, facts = call.question
        cache = ctx.state.setdefault("gate_checks", {})
        if key not in cache:
            try:
                cache[key] = self.checker.yes_no(question, facts)
            except Exception as e:
                raised = call.checker_down == "ask"
                return raised, None, (f"the checker could not be asked ({str(e)[:80]})" if raised else
                                      "the checker could not be asked; a plain control goes ahead")
        answer, conf, reason = cache[key]
        if answer and conf >= RAISE_AT:
            return True, conf, reason               # _check words it once the kind is known
        return False, conf, ""

    def _kind(self, call, ctx) -> str:
        """Which kind a raised page action is, by at most three more yes/no questions to the
        checker (no word lists on labels). Cached per (host, role, label) like the question.
        A shell command, no checker, or a checker that fails: "unasked_change"."""
        key, _, facts = call.question
        if self.checker is None or key[0] not in ("click", "submit", "dialog"):
            return "unasked_change"
        cache = ctx.state.setdefault("gate_kinds", {})
        if key not in cache:
            kind = "unasked_change"
            try:
                for name, question in KIND_QUESTIONS:
                    answer, conf, _ = self.checker.yes_no(question, facts)
                    if answer and conf >= RAISE_AT:
                        kind = name
                        break
            except Exception:
                return kind                          # not cached: the next call asks again
            cache[key] = kind
        return cache[key]

    # -- answers

    def remember(self, answer: str, tool, args: dict, ctx, decision: Decision) -> str:
        """Apply a "session" or "always" answer. Returns the rule saved for "always", or ""."""
        if answer not in ("session", "always"):
            return ""
        call = classify(tool, args, ctx)
        session = _session(ctx)
        for kind in [k for k in _kinds(call) if DEFAULT.get(k) != "allow"] + [decision.kind]:
            if kind in ("outside_workdir", "outside_read"):   # remembered per folder, not per path
                _folders(ctx).update(_norm(p) for p in call.places)
            else:
                session.add((tool.name, kind))
        if answer != "always" or decision.kind == "hard_deny":
            return ""
        rule = self.always_rule(tool, args, ctx, call)
        save_allow(self.config.policy_path, rule, decision.kind)
        self.rules = load_rules(self.config.policy_path)
        return rule

    def always_rule(self, tool, args, ctx, call: Call | None = None) -> str:
        """The allow rule an "always" answer saves: this tool on exactly this subject."""
        call = call or classify(tool, args, ctx)
        return f"{tool.name}({escape(call.subject)})" if call.subject else tool.name

    def backup_paths(self, tool, args, ctx) -> list[str]:
        """The existing files an allowed call would overwrite or delete (copied first)."""
        return classify(tool, args, ctx).backup


def _session(ctx) -> set:
    return ctx.state.setdefault("gate_session", set()) if ctx is not None else set()


def _folders(ctx) -> set:
    """Outside folders the person said "session" to (normalised paths)."""
    return ctx.state.setdefault("gate_folders", set()) if ctx is not None else set()


def _remembered(tool, kind: str, call: Call, ctx) -> bool:
    """A "session" answer covers this kind: per folder for an outside read/write, else per tool."""
    if kind in ("outside_workdir", "outside_read"):
        return bool(call.places) and all(_norm(p) in _folders(ctx) for p in call.places)
    return (tool.name, kind) in _session(ctx)


def _keep_created(call: Call, ctx) -> None:
    if ctx is not None and call.creates:
        _created(ctx).update(_key(p) for p in call.creates)


def _log(ctx, type_, **fields) -> None:
    session = getattr(ctx, "session", None)
    if session is not None:
        try:
            session.append(type_, **fields)
        except Exception:                            # a log that cannot be written never opens the gate
            pass
