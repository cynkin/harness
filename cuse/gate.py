"""The permission gate: one check in front of every tool call (docs/designs/harness.md, "The gate").

It replaces three older gates and keeps their rules: agent/policy.py (kinds and their modes),
agent/commands.py (what a shell command does, by its words) and agent/hands/risk.py (system
changes, a pipe that empties its own file, "the model may only raise"). Strictest first:

1. HARD_DENY: never a choice, whatever a rule, a mode or an answer says.
2. Rules in policy.toml [harness]: deny, then ask, then allow. An allow never beats a deny.
3. The call's kinds, worked out by rule from tool.effect and tool.facts(), never by a model.
4. The mode: ask (default) | goal (the request's own words are the yes for some kinds) | plan |
   edits (as ask, but a file tool's writes inside the working folder go ahead).
5. The checker, which may only raise allow to ask, never lower anything.

The gate failing is a no, never a silent yes: any error inside check() is a deny.
Autonomy over approvals: only what costs money, privacy or data is asked.
"""
from __future__ import annotations

import bisect
import contextlib
import contextvars
import fnmatch
import functools
import itertools
import ntpath
import json
import os
import posixpath
import re
import textwrap
import threading
import time
from cuse.compat import tomllib
import unicodedata
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlparse
from urllib.request import url2pathname

from agent import commands
from agent.hands import risk

from . import batch_reading, held, judged, platform_paths, policy, risk_words, typed
from .shell_reading import handed, readings, unmarked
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
    "goal_secret": "ask",       # a secret the person gave in the request, typed on the site it names:
                                # allowed in `goal` mode, asked otherwise (by code, not the checker)
    "outside_sandbox": "ask",   # sandbox on: this one command must run without it (docs/designs/sandbox.md)
    "by_sight": "ask",          # the first action in an app operated by looking at it (bridge.md, 1):
                                # asked once per app and session in `ask` mode, allowed in edits and goal
    "synthetic_input": "ask",   # a script that moves the pointer or presses keys itself, past the
                                # screen tools' window checks
    "from_content": "ask",      # text that came from a page or a private file is leaving the PC, or a
                                # page supplied where it goes (docs/designs/core-next.md, B)
    # Added only when policy.toml lets them through (free-mode.md); refused by code otherwise.
    "goal_card": "ask",         # card details the person held in the request, on the site it names
    "system_key": "ask",        # a key with the Windows key, in app_key or screen_key
    "program_input": "ask",   # text typed into a program running in a terminal, with the switch
                                # terminal.ask_program_input on (terminals.md; on by default since 8 Dec)
    # cuse's own settings through the settings tools (settings-mcp.md; the owner, 8 Dec).
    "settings_change": "ask",
    "settings_from_content": "ask",     # its words came from a page or a private file: no rule relaxes it
    "media_write": "ask",       # a media tool's write (speak's WAV) while a local model drives the
                                # run (multimodal.md 3; owner, 7 Dec)
    "resend": "ask",            # a second message in one run (internal notes, FF-028)
    "blind_commit": "ask",      # a sight click on a point nothing names, in a run whose request pays
                                # or sends (internal notes, FF-029); strict only
    "network_path": "ask",      # a path on another machine or a device path (internal notes, FF-064)
    "opaque_command": "ask",    # a shell line that hides what it runs: encoded PowerShell, a string run
                                # as code, escape tricks (internal notes, FF-037)
}
# The gate's kinds -> policy.toml's rule kinds (cuse/policy.py RULE_KINDS, free-mode.md). A kind not
# here is a defence and keeps its verdict in every mode: secret, private_read, credentials,
# from_content, outside_sandbox.
KIND_RULE = {"purchase": "purchase", "message": "message", "delete": "delete", "account": "account",
             "system": "system", "overwrite": "files", "install": "install", "download": "download",
             "leave_site": "off_site", "outside_workdir": "real_folders", "outside_read": "real_folders",
             "local_file": "local_files", "unasked_change": "unasked", "by_sight": "by_sight",
             "synthetic_input": "script_input", "goal_secret": "password", "goal_card": "secrets",
             "system_key": "system_keys", "settings_change": "settings_change",
             "opaque_command": "opaque_shell", "network_path": "network_paths", "resend": "resend",
             "blind_commit": "blind_commit"}
# "Find duplicates ... without deleting anything": a delete a setting would allow is refused.
NO_DELETING = commands.NO_DELETING
SYSTEM_KEY = re.compile(r"(?:^|[\s+,])(?:win|windows|lwin|rwin|cmd|super|meta)(?=$|[\s+,])", re.I)
KEY_TOOLS = ("app_key", "screen_key")
KINDS = ("purchase", "message", "delete", "overwrite", "account", "install", "system", "leave_site",
         "download", "local_file", "outside_workdir", "outside_read", "private_read", "credentials",
         "package")
# Which kind names the decision when a call is several (a shell line that deletes and copies).
SEVERITY = ["secret", "goal_card", "goal_secret", "outside_sandbox", "system", "install", "opaque_command", "network_path", "credentials", "delete", "purchase", "account",
            "private_read", "from_content", "settings_from_content", "settings_change", "unasked_change", "synthetic_input", "system_key", "blind_commit", "resend", "message", "outside_workdir", "outside_read",
            "overwrite", "media_write", "program_input", "local_file", "by_sight", "leave_site", "download", "package", "create", "read", ""]
RANK = {"allow": 0, "ask": 1, "deny": 2}
# Kinds a rule this conversation adds (/allow) never allows; they stay asked or refused.
NEVER_RULED = {"purchase", "credentials", "secret", "account", "system", "outside_sandbox", "from_content",
               "settings_from_content"}
# Kinds no rule at all allows (policy.toml, /allow, a remembered answer): asked every time.
NEVER_ALLOWED = {"outside_sandbox", "from_content", "settings_from_content"}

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
# For a file given to a web page, in place of `outside_read` and `leave_site`: a yes to reading a
# folder or to visiting a site is no yes to sending this file there. Three short questions, not
# one: the checker mixed the file up with the site (harness.md, "Files given to a page").
UPLOAD_FILE = ("Does the request ask to give, send, share, attach, add, put, post or upload something to a site or a "
               "person, and is the file {file} what it names or describes? The request need not give the file's path or "
               "full name, but a file of another kind than it describes is not it. Asking only to read the file, or to "
               "find or visit something, is no.")
UPLOAD_SITE = ("From what you know of websites: is {host} a genuine address of the site or company that the request means "
               "to send something to? The request need not give the address. Subdomains and country versions of the "
               "genuine address are genuine. An address that adds words to the name, misspells it, or has it before "
               "another domain is not, nor is another company's site.")
UPLOAD_NAMED = ("The request gives the web address {host}, or the site it belongs to. Is that a place the request asks to "
                "send, give, share, put, post, submit or upload something to, or where it asks for something to be filled "
                "in or applied for? No when it is named only to read, search, visit or download from.")
# Must be a no: the file and the site may each be right and still not belong together.
UPLOAD_PLACES = ("Does the request ask for different things to be sent, given or uploaded to different places or people? "
                 "No when it names one place or person to send to, or when the same things go to all of them. A place "
                 "named only to read, search or download from does not count.")
KEEP = "; keep scratch files in the working folder"
BROWSE = "; the person's own folders are not yours to browse, so ask or do the task without them"
SECRET_MOVE = "; call ask_user so the person provides any login themself, or finish without it"
GOAL_SURE = 0.7     # lowering ask to allow needs a surer yes than raising does ([limits] gate.goal_sure)
RAISE_AT = 0.5      # the checker's yes at this confidence raises allow to ask ([limits] gate.raise_at)
SCRIPT_CHARS = 200_000      # of a script read to judge it ([limits] gate.script_chars; 0 reads all)
PURE_READ_CHARS = 4000      # a longer command is never judged read-only ([limits] gate.pure_read_chars)


def _limit(key: str, config=None):
    """A gate cap through the catalogue (cuse/limits.py), read at use time: a setting may only
    move it stricter (its floor and ceiling); none set gives the constant above."""
    from . import limits
    return limits.get(config, key)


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
# new file or starting a program does not (the owner, 19 Oct).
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
    r"|\bnpm\s+(?:install|uninstall|i)\s+-g\b|\bpip3?\s+uninstall\b|\buv\s+tool\s+install\b"
    # Linux system packages (docs/designs/linux.md, section 2). AUR helpers run the package's own
    # build script, so they are asked like any installer; removals change the system too.
    r"|\bapt(?:-get)?\s+(?:remove|purge|autoremove|upgrade|full-upgrade|dist-upgrade)\b|\bdpkg\s+-[irP]\b"
    r"|(?:^|[;&|(]\s*)pacman\s+-(?:S(?![a-z]*[silg])|[URD])[a-z]*|(?:^|[;&|(]\s*)(?:yay|paru|pikaur|trizen|aura)(?:\s|$)"
    r"|\bmakepkg\b|\bdnf\s+(?:install|remove|erase|upgrade)\b|\bzypper\s+(?:in|install|rm|remove|up|dup)\b"
    r"|\bsnap\s+(?:install|remove|refresh)\b|\bflatpak\s+(?:install|uninstall|update)\b"
    r"|\bapk\s+(?:add|del)\b|\bnix-env\s+-[ie]\b", re.I)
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
# The same, written the other way round: iex (iwr ...), Invoke-Expression ((New-Object Net.WebClient)
# .DownloadString(...)) (internal notes, FF-037).
RUNS_FETCHED_INSIDE = re.compile(r"(?<![\w.-])(?:iex|Invoke-Expression)(?![\w.-])[^\n;]*?(?:\b(?:curl|wget|"
                                 r"Invoke-WebRequest|iwr|Invoke-RestMethod|irm)\b|\.Download(?:String|Data|File)\s*\()",
                                 re.I)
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
    # Linux (docs/designs/linux.md, section 2): the root guard turned off, a raw disk or the
    # kernel's emergency keys written, permissions or owners changed across a system folder,
    # the person's whole crontab removed.
    (re.compile(r"--no-preserve-root\b"
                r"|>\s*/dev/(?:sd[a-z]|nvme\d|mmcblk\d|hd[a-z]|vd[a-z]|xvd[a-z]|dm-\d|md\d|disk/)"
                r"|\btee\b[^\n;|]*\s/dev/(?:sd[a-z]|nvme\d|mmcblk\d|hd[a-z]|vd[a-z]|xvd[a-z])"
                r"|/proc/sysrq-trigger\b"
                r"|\b(?:chmod|chown|chgrp|setfacl)\b[^\n;|]*\s(?:-\w*R\w*|--recursive)\b[^\n;|]*?\s['\"]?(?:/+"
                r"(?:\*|boot|efi|etc|usr|bin|sbin|lib\w*|opt|var|srv|root|home|mnt|media)?|~|\$HOME|\$\{HOME\})"
                r"(?:/+[.*]?)?['\"]?(?=\s|$|[;&|])"
                r"|\bcrontab\b[^\n;|&]*\s-\w*r\w*\b", re.M),
     "it changes the system in a way that cannot be undone (a raw disk, the root guard, a whole "
     "system folder's permissions, the kernel's emergency keys or the whole crontab)"),
]
# Files that are never written: keys, secrets and credential stores.
SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".kube", ".password-store"}
SECRET_NAMES = {".env", ".git-credentials", ".netrc", "_netrc", ".pgpass"}
SECRET_TEMPLATES = {"example", "sample", "template", "dist"}      # .env.example is not a secret
SECRET_SUFFIXES = {".kdbx"}
CREDENTIAL_STORES = ("microsoft/credentials", "microsoft/protect", "microsoft/vault", "/login data",
                     # Linux: the keyrings.
                     "/.local/share/keyrings", "/.local/share/kwalletd")
# Linux files that are secrets only at their real place, not as a copy in a project (a Docker
# image's `rootfs/etc/sudoers`, an Ansible role's `files/etc/ssh/...`): matched from the root, and
# Docker's logins from the home.
SYSTEM_SECRETS = ("/etc/shadow", "/etc/gshadow", "/etc/sudoers", "/etc/ssh/ssh_host_")
HOME_SECRETS = (".docker/config.json",)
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
    if re.sub(r"^/+", "/", posix).startswith(SYSTEM_SECRETS) or any(posix == f"{HOME.as_posix().lower()}/{s}" for s in HOME_SECRETS):
        return f"{p} is a credential store"
    return ""


def protected_root(p: Path) -> str:
    """Why deleting `p` is never allowed, or "": a drive root, the system's folders, the person's.
    A wildcard name (`/*`, `~/*`, `<cwd>/*` after `cd /`) deletes everything in its folder, so the
    folder is what is judged."""
    if any(c in p.name for c in "*?["):
        p = p.parent
    if os.name != "nt" and (why := platform_paths.protected_root(p)):    # Linux and WSL
        return f"{p} is {why}"
    n = _norm(p)
    if p.parent == p or n in _PROTECTED or n.endswith(":"):
        return f"{p} is a root folder of the system or of the person's files"
    if SYSTEM_ROOT in p.parents:
        return f"{p} is inside Windows' own folder"
    return ""


# A date-time stamp as folders and logs write it, 20261210-222448: a date (YYYYMMDD) and a time
# (HHMMSS) apart by one separator. A tenth of them pass the Luhn check; none is a card number.
# Also written whole (20261210222448). No card number starts with 19 or 20, so a stamp never
# starts one; one right after "digit, separator" may be a card's middle (41 20261210 222449) and
# is left to be judged.
STAMP = re.compile(r"(?<!\d)(?<!\d[ -])(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[ -]?"
                   r"(?:[01]\d|2[0-3])[0-5]\d[0-5]\d(?!\d)")


def is_card(text: str) -> bool:
    """A 13-19 digit number that passes the Luhn check: a card number. A
    date-time stamp (STAMP) is not one (speed-screen.md 14: a bench folder's path was refused):
    stamps are blanked first, so digits beside one are still judged on their own. Full-width
    digits and the odd spaces are read as plain ones first (round 4, N2)."""
    text = STAMP.sub(" ", _plain_digits(text or ""))
    for m in CARD.finditer(text):
        if _luhn(re.sub(r"\D", "", m.group(0))):
            return True
    # app_type round 4, S1: a card with its expiry or CVV after it in the same field ("4111 1111
    # 1111 1111 12/27", or all run together) is a longer number whose whole fails Luhn: a run
    # that starts with a card's prefix is also judged by its first card-length digits, when what
    # follows them can follow a card (_card_then): not a long account number (open issue 71).
    for m in LONG_DIGITS.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        size = 15 if digits[:2] in ("34", "37") else 14 if digits[:2] in ("30", "36", "38") else 16
        if len(digits) > size and CARD_IIN.match(digits) and _luhn(digits[:size]) \
                and _card_then(text, m.start(), size):
            return True
    # Round 4, N2: a card in a card's groups apart by a separator CARD does not take (two spaces,
    # " - ", a dot, "_", "/", or several kinds); with a card's prefix, as for a split card.
    for m in ODD_GROUPS.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if CARD_IIN.match(digits) and _luhn(digits):
            return True
    return False


_DASHES = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u00b7\u2027\u30fb"})


def _plain_digits(text: str) -> str:
    """NFKC: full-width digits become 0-9, a thin or narrow no-break space a plain space; a dash
    or a middle dot of any kind is "-", and an invisible format character (a zero-width space)
    is dropped."""
    text = unicodedata.normalize("NFKC", text).translate(_DASHES)
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


# 4-4-4-4 and Amex's 4-6-5 with separators CARD does not take (_odd_sep); each gap its own (open
# items, 6: mixed ones, "4111 1111.1111/1111"). Not inside a longer run of such groups (a digit, or
# a digit and one of them, before or after). Not ",": see _GSEP.
def _odd_sep(n: int) -> str:
    """A gap between groups: spaces, or one separator (said once or twice: "--", "..") with any
    spaces each side. Review of round 5, R10: also ":", "|", "+", "*", "~", ";" and a backslash."""
    return r"(?: +| *(?P<s%d>[-._/:|+*~;\\])(?P=s%d)? *)" % (n, n)


_ODD_START, _ODD_END = r"(?<!\d)(?<!\d[._/])", r"(?![._/]?\d)"
ODD_GROUPS = re.compile(_ODD_START + r"\d{4}" + _odd_sep(1) + r"\d{4}" + _odd_sep(2) + r"\d{4}" + _odd_sep(3)
                        + r"\d{4}" + _ODD_END + "|" + _ODD_START + r"\d{4}" + _odd_sep(4) + r"\d{6}" + _odd_sep(5)
                        + r"\d{5}" + _ODD_END)


def _luhn(digits: str) -> bool:
    nums = [int(c) for c in digits][::-1]
    return sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(nums)) % 10 == 0


LONG_DIGITS = re.compile(r"(?<!\d)\d(?:[ -]?\d){13,}")
# What follows a card's own digits: an expiry (12/27, 1/27, 1227, 122027, 27/12, 202712) and a CVV,
# either alone or both in any order, spaced or run together. Years 20 to 39.
_GAP = r"[\s\-./:,;|_\\]{0,4}"
_EXPIRY = (rf"(?:(?:0[1-9]|1[0-2]){_GAP}(?:20)?[23]\d|[1-9] ?[/.\-] ?(?:20)?[23]\d"
           r"|(?:20)?[23]\d[ /.\-]{1,3}(?:0[1-9]|1[0-2])|20[23]\d(?:0[1-9]|1[0-2]))")
CARD_AFTER, AMEX_AFTER = (re.compile(rf"{_GAP}(?:{_EXPIRY}(?:{_GAP}{cvv})?|{cvv}(?:{_GAP}{_EXPIRY})?)(?!\d)")
                          for cvv in (r"\d{3}", r"\d{3,4}"))


def _card_then(text: str, start: int, size: int) -> bool:
    """The first `size` digits from `start` are a card by prefix and Luhn, and more digits follow: is
    it a card with something after it? Yes when a space or a dash ends the card there, or when an
    expiry or a CVV follows. Not when the number just runs on: that is a longer account or reference
    number (one in ten was refused before)."""
    end, seen = start, 0
    while seen < size:
        seen += text[end].isdigit()
        end += 1
    rest = text[end:end + 40]
    return not rest[:1].isdigit() or bool((AMEX_AFTER if size == 15 else CARD_AFTER).match(rest))


# A card typed over cells (third review of app_type, M1). A piece between tabs and line breaks
# is one group of digits or several apart by a space or a dash ("4111 1111"); groups next to
# each other form a run, which other text ends. A card is judged at a run's ends only, the
# first or last 2 to 5 groups, in a card's shape, with a card's prefix (IIN) and the Luhn
# check: so a card beside an expiry and CVV, or after a ZIP code, is still one, and a table of
# amounts mostly is not (measured: four 4-digit amounts 3.3%, a 4x4 grid of them 6.5%).
# Separators inside a piece: a space, a dash, a no-break space, and (app-type open items, 6) "_"
# and "/". A letter glued to a run's last group ("1111x") or first ("Card4111") counts as other
# text after or before it. Not ",": a CSV row of four 4-digit numbers would read as a card
# about one time in twenty, and a CSV has many rows.
_GSEP = r"[ \-_/\u00a0]"
CARD_GROUPS = re.compile(r"\d{3,8}(?:" + _GSEP + r"\d{3,8})*")
CARD_HEAD = re.compile(r"(\d{3,8}(?:" + _GSEP + r"\d{3,8})*)(?:" + _GSEP + r"+(?=\S)(?!\d{3,8}(?:" + _GSEP
                       + r"|$))|(?=[^\W\d_]))")
CARD_TAIL = re.compile(r"(?:(?<=[^\d \-_/\u00a0])" + _GSEP + r"+|(?<=[^\W\d_]))(\d{3,8}(?:" + _GSEP
                       + r"\d{3,8})*)$")
CARD_SPLIT = re.compile(r"[  ]*[\t\r\n][\s ]*")
# Card prefixes: Visa, Mastercard (51-55, 2221-2720), Amex, Diners, JCB, Discover/UnionPay, and
# (round 4, M1) RuPay (60, 81, 82, 508), Maestro (50, 56-58, 63, 67) and Mir (2200-2204).
CARD_IIN = re.compile(r"^(?:4|5[1-5]|2(?:22[1-9]|2[3-9]\d|[3-6]\d\d|7[01]\d|720)|3[47]|3[0689]|35"
                      r"|6(?:011|5|4[4-9]|2)|60|8[12]|50|5[6-8]|6[37]|220[0-4])")
CARD_SHAPES = {(4, 4, 4, 4), (4, 6, 5), (4, 6, 4), (4, 4, 4, 4, 3), (8, 8)}


def _card_run(groups: list[str]) -> bool:
    digits = "".join(groups)
    return tuple(map(len, groups)) in CARD_SHAPES and bool(CARD_IIN.match(digits)) and is_card(digits)


def split_card(text: str) -> bool:
    """A card number typed in groups apart by Tab or Enter: see CARD_GROUPS above."""
    runs, run = [], []
    for piece in CARD_SPLIT.split(_plain_digits(text or "").strip("  ")) + [""]:
        if CARD_GROUPS.fullmatch(piece):
            run += re.split(_GSEP, piece)
            continue
        # Round 4, N3: a cell with the last group and then other text ("1111 12/27") ends the run
        # with that group; text in front of groups ("Card 4111") starts the next run with them.
        head = CARD_HEAD.match(piece)
        if head and run:
            run += re.split(_GSEP, head.group(1))
        if run:
            runs.append(run)
        tail = CARD_TAIL.search(piece)
        run = re.split(_GSEP, tail.group(1)) if tail and not head else []
    # 8-8 only as the whole run (round 4, S2): a column of 8-digit order numbers is not a card.
    return any((len(r) == 2 if k == 2 else len(r) >= k) and (_card_run(r[:k]) or _card_run(r[-k:]))
               for r in runs for k in (2, 3, 4, 5))


# ---------------------------------------------------------------- credential stores (hard deny)

# Saved logins, key stores and the OS secret APIs that open them. HARD-DENIED for every tool, in a
# command line, a path, or a script the run writes or runs: a credential store is never the agent's
# to read or copy. Matched by distinctive names only (no site or app rules). A document that only
# mentions them (gaps item 7) is not a grab: prose is never scanned, and in code a generic file name
# ("Login Data", "Local State") counts only as a path part or a quoted name, never as two words.
CRED_CALL = re.compile(        # DPAPI / OS secret-store calls and the tools that dump them
    r"Crypt(?:Un)?ProtectData\b|\bwin32crypt\b|\.Cryptography\.ProtectedData\b|\bProtectedData\.Unprotect\b"
    r"|\bvaultcmd\b|\bGet-StoredCredential\b|\bcmdkey(?:\.exe)?\s+/list\b|\bimport\s+keyring\b"
    r"|\bkeyring\.get_password\b|\bkeyring\s+get\b|\bsecurity\s+find-(?:generic|internet)-password\b"
    r"|\bnetsh(?:\.exe)?\s+wlan\s+(?:show|export)\s+profiles?\b[^\n;|&]*\bkey\s*=\s*clear\b"   # saved Wi-Fi passwords
    r"|\bmimikatz\b|\bsekurlsa\b|\blsadump\b|\bProtect-CmsMessage\b|\bUnprotect-CmsMessage\b"
    # Linux: the Secret Service, KWallet and the pass store, read from the command line or code.
    r"|\bsecret-tool\s+(?:lookup|search)\b|\bimport\s+secretstorage\b|\bkwallet-query\b"
    r"|\bgnome-keyring-daemon\s+--unlock\b", re.I)
CRED_DIR = re.compile(         # a browser profile, the Windows credential folders, key folders
    r"(?:Chrome|Chromium|Edge|Brave(?:Software)?|Opera|Vivaldi)[\\/](?:[^\\/\r\n\"']+[\\/])*?User Data"
    r"|User Data[\\/](?:Default|Guest Profile|Profile)"
    r"|Microsoft[\\/](?:Credentials|Protect|Vault)\b"
    r"|(?:^|[\\/])\.(?:ssh|gnupg|aws|kube|password-store)(?:[\\/]|$)"
    # Linux: browser profiles under ~/.config (and a snap's or flatpak's copy), the keyrings.
    r"|(?:^|[\\/])(?:\.config|snap[\\/][^\\/\s\"']+[\\/]common|\.var[\\/]app[\\/][^\\/\s\"']+[\\/]config)[\\/]"
    r"(?:google-chrome(?:-beta|-unstable)?|chromium|BraveSoftware|microsoft-edge(?:-beta|-dev)?|vivaldi"
    r"|opera)(?:[\\/]|$)"
    r"|(?:^|[\\/])\.local[\\/]share[\\/](?:keyrings|kwalletd)(?:[\\/]|$)", re.I)
# cuse's own key holders (key-lock.md, owner 7 Dec): code that imports cuse and names one of them. keys.dat and .env
# are denied by path; this stops `from cuse.app import store; store.get_key(..)`, which names no
# file. A path or a commit message with "cuse" in it is not an import.
CUSE_KEY_HOLDER = re.compile(r"\b(?:get_key|set_key|delete_key|_read_keys|_write_keys|_stored_key|env_key|_HELD"
                             r"|keylock|_key_and_source|_crypt|tie_on_save|tied_origin|tie|untie|_read_ties)\b")
# The switches only tests and the bench may set, in their own process (run-job.md): free mode,
# override files from any folder, the run job. Code that imports cuse and names one is refused
# like the key store above.
CUSE_SWITCH = re.compile(r"\b(?:FREE_SWITCH|ANY_OVERRIDE|NESTED_IGNORED|_started_nested|runjob)\b")
CUSE_NAME = re.compile(r"\b(?:from|import)\s+cuse\b|\bimport_module\(\s*[\"']cuse\b|__import__\(\s*[\"']cuse\b")
# Files that are only ever secrets, whatever folder they are in: named anywhere in code they count.
CRED_FILE = re.compile(r"\.git-credentials\b|\.kdbx\b|(?:^|[\\/\s\"'])_?\.?netrc\b|\.pgpass\b"
                       r"|\blogins\.json\b|\bkey[34]\.db\b|\bcookies\.sqlite\b|\bsignons\.sqlite\b", re.I)
# Browser profile files with ordinary-sounding names: a path part, or a quoted name, in code.
GENERIC = r"(?:Login\s?Data|Web\s?Data|Local State|Cookies)"
CRED_NAME_CODE = re.compile(rf"[\\/]{GENERIC}(?=[\"'\\/\s;|)]|$)|(?P<q>[\"']){GENERIC}(?P=q)", re.I)
# Files whose text is code another program may run: scanned when written, like a command line.
SCRIPT_FILES = {".py", ".pyw", ".ps1", ".psm1", ".sh", ".bash", ".zsh", ".bat", ".cmd", ".vbs", ".js",
                ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php", ".lua", ".go", ".rs", ".cs", ".java", ".c",
                ".cpp", ".r", ".ahk"}


def cred_store(text: str) -> str:
    """The credential store, saved-login file or secret-store call named in code or a command
    line, or "". Prose is never passed here (see cred_document)."""
    text = str(text or "")
    for pattern in (CRED_CALL, CRED_DIR, CRED_FILE, CRED_NAME_CODE):
        if m := pattern.search(text):
            return m.group(0).strip(" \"'\\/")
    if (m := CUSE_KEY_HOLDER.search(text)) and CUSE_NAME.search(text):
        return f"cuse's API key store ({m.group(0)})"
    if (m := CUSE_SWITCH.search(text)) and CUSE_NAME.search(text):
        return f"cuse's own safety switch ({m.group(0)}), which only tests and the bench set"
    return ""


def cred_path(p) -> str:
    """Why the path `p` is a credential store or a saved-login file, or ""."""
    text = str(p or "")
    m = CRED_DIR.search(text) or CRED_FILE.search(text)
    return m.group(0).strip(" \"'\\/") if m else ""


def cred_document(path, text: str) -> str:
    """A file the run writes: its text is scanned only when it is code (a script), never when it is a
    document, so notes that mention passwords or browser files are written freely."""
    if Path(str(path or "")).suffix.lower() in SCRIPT_FILES:
        return cred_store(text)
    return ""


def _cred_hard(what: str, verb: str = "reaches") -> str:
    return f"it {verb} a credential store or saved-login data ({what})" + SECRET_MOVE


# ---------------------------------------------------------------- the harness's own files (gaps item 9)

# The harness's settings, rules, keys, hooks and session index: a run never writes, moves or deletes
# them, by any tool or command (a run must not rewrite its own permissions or hooks). The settings and
# rules may be read; the keys may not.
HARNESS_NAMES = ("cuse.toml", "policy.toml", "keys.dat", ".env", "trust.toml", "schedules.toml", "automations.toml", "plugins.lock", "vault.dat", "mcp-pins.json", "mcp-oauth.dat", "devices.dat", "channels.dat",
                 "automations.dat",                     # mail automations' passwords (automations.md, step 2)
                 "key-ties.json", "key-ties.tmp",                      # where each model key may go (key-lock.md)
                 "cuse.toml.tmp",                      # cuse.toml while the app rewrites it (profiles-app.md)
                 "app-ask", "app-port", "yolo-asked",  # the app's ask token and port; YOLO's last prompt (yolo-mode.md)
                 "approve-asked", "secret-asked",      # the last Windows prompts for an answer, and for a key or a sign-in
                 "keys.tmp", "vault.tmp", "mcp-oauth.tmp", "devices.tmp", "channels.tmp", "automations.tmp",   # .tmp: each store's file while it is rewritten
                 "sandbox.json", "sandbox.json.bak", "sandbox-code.json", "sandbox-code.json.bak")   # the sandbox's own record of grants
HARNESS_SECRET = {"keys.dat", ".env", "vault.dat", "mcp-oauth.dat", "devices.dat", "channels.dat",   # devices.dat: the phone remote's keys
                  "automations.dat", "keys.tmp", "vault.tmp", "mcp-oauth.tmp", "devices.tmp", "channels.tmp",
                  "automations.tmp"}
INDEX_NAMES = ("index.db", "index.db-wal", "index.db-shm", "index.db-journal")
OWN_SETTINGS = "; they are the person's to edit, never a run's"


def _home(config) -> Path:
    root = getattr(config, "root", None)
    if root:
        return Path(root)
    from .config import ROOT
    return Path(ROOT)


def _config_file(root: Path) -> Path:
    """The cuse.toml this process reads: CUSE_CONFIG when it may be used (run-job.md)."""
    from .config import override_file
    return Path(override_file("CUSE_CONFIG", root / "cuse.toml"))


def overrides_dir(config) -> Path:
    """<home>/overrides/: the only folder CUSE_CONFIG / CUSE_POLICY files are read from; a run
    never writes there (run-job.md)."""
    from .config import OVERRIDES
    return _resolved(_home(config) / OVERRIDES)


def _in_overrides(p, config) -> bool:
    """In <home>/overrides/, or in <home>/profiles/: the person's profiles shape every task they
    start (the app's `default` one each task), so no run may write one (profiles-app.md). Or in
    <home>/notes/: the person's notes for an app reach the model (app_notes.py, FF-062), so only
    the person writes them, never a run that a page could steer."""
    r = _resolved(p)
    for d in (overrides_dir(config), _resolved(_home(config) / "profiles"), _resolved(_home(config) / "notes")):
        if r == d or d in r.parents:
            return True
    return False


def _script_run(run: str, folder, depth: int = 0) -> list[Path]:
    """The script files a hook's command starts, from `folder`: `python x.py`, `./x.sh`. Not what a
    module or a test runner is given (`python -m pytest tests/test_a.py`): that is the run's work."""
    out = []
    for s in segments(run, str(folder)):
        words = s.raw
        if inside_it := _inside(s):                 # `uv run x.py`, `sh -c '...'`
            for kind, inner in inside_it if depth < 4 else ():
                out += _script_run(inner, s.cwd, depth + 1) if kind == "shell" else []
            continue
        if s.cmd in INTERPRETERS:
            words = [w for w in itertools.takewhile(lambda w: w not in ("-m", "-c", "-e"), words[1:])
                     if Path(w).suffix.lower() in SCRIPT_EXT]
        elif not (words and Path(words[0]).suffix.lower() in SCRIPT_EXT | _SHELL_FILES):
            words = []
        if words and not Path(os.path.expandvars(words[0])).is_absolute():
            out.append(Path(s.cwd) / os.path.expandvars(words[0]))
    return out


def hook_scripts(config, workdir=None) -> list[Path]:
    """The files the hooks in cuse.toml run (`[[hooks]] run = "python hooks/check.py"`): every word
    of a hook's command that is a file, or has a file's extension, from the home folder, where hooks
    run. A `tests` hook runs in the working folder (hooks.py), so its script is there: with `workdir`
    that one is named too (open issue 68)."""
    root = _home(config)
    hooks = list(getattr(config, "hooks", None) or [])      # as loaded, and as the file says now
    for p in {root / "cuse.toml", _config_file(root)}:
        try:
            found = tomllib.loads(p.read_text(encoding="utf-8")).get("hooks") or []
            hooks += found if isinstance(found, list) else [found]
        except (OSError, ValueError):
            pass
    out = []
    for h in hooks or ():
        run, kind = ((h.get("run"), h.get("kind")) if isinstance(h, dict)
                     else (getattr(h, "run", ""), getattr(h, "kind", "")))
        if workdir and kind == "tests":
            out += _script_run(str(run or ""), workdir)
        for m in WORD.finditer(str(run or "")):
            w = next((g for g in (m.group("sq"), m.group("dq"), m.group("bare")) if g), "")
            if not w or w.startswith("-"):
                continue
            p = Path(os.path.expandvars(w))
            p = p if p.is_absolute() else root / p
            if Path(w).suffix or platform_paths.is_file(p):
                out.append(p)
    return out


def harness_files(config, workdir=None) -> dict[str, Path]:
    """{normalised path: path} of the files no run may change; `workdir`: the run's folder."""
    root = _home(config)
    files = [root / n for n in HARNESS_NAMES] + [root / "runs" / "sessions" / n for n in INDEX_NAMES]
    if pol := getattr(config, "policy_path", None):
        files.append(Path(pol))
    files.append(_config_file(root))
    files.append(root / "overrides")                # the folder itself: named, it is the harness's
    files.append(root / "profiles")                 # the same for the person's profiles
    files.append(root / "notes")                    # and the person's notes for apps (FF-062)
    files += hook_scripts(config, workdir)
    files.append(policy.org_path())                 # the administrator's; never a run's either
    return {_key(p): _resolved(p) for p in files}


def _secret_harness(p: Path) -> bool:
    return p.name.lower() in HARNESS_SECRET


def _rel_mention(text: str, p: Path, cwd: str) -> bool:
    """Does `text` (code or a command line) name `p`: its full path, or its path from `cwd`?"""
    low = text.replace("/", "\\").lower()
    if str(p).lower() in low:
        return True
    try:
        rel = _once(("rel", str(p), cwd), lambda: os.path.relpath(p, cwd).lower())
    except ValueError:                               # another drive
        return False
    if rel.startswith(".."):
        return False
    return bool(re.search(rf"(?<![\w.\-\\]){re.escape(rel)}(?![\w.\-])", low))


# Commands that only read what they name: a harness file named by one of them is read, not changed.
PURE_READERS = {"get-content", "gc", "cat", "type", "more", "less", "head", "tail", "wc", "select-string",
                "sls", "findstr", "grep", "rg", "get-item", "gi", "get-childitem", "gci", "ls", "dir",
                "get-filehash", "test-path", "import-csv", "diff", "fc", "compare-object", "sort", "uniq"}
CHANGES_CODE = re.compile(r"open\([^)]*,\s*['\"][^'\"]*[wax+]|write_text|write_bytes|\.write\(|unlink|remove"
                          r"|rename|replace|shutil|truncate|Set-Content|Add-Content|Out-File|New-Item"
                          r"|Remove-Item|Move-Item|Copy-Item|Rename-Item|Clear-Content|>|WriteAll|::Delete"
                          r"|::Move|::Copy|fs\.\w*(?:write|unlink|rm|rename|copy)", re.I)


def _harness_file(p: Path, ctx, files: dict | None = None) -> Path | None:
    config = getattr(ctx, "config", None)
    files = files or harness_files(config, getattr(ctx, "workdir", None))
    return files.get(_key(p)) or (_resolved(p) if _in_overrides(p, config) else None)


# ---------------------------------------------------------------- the person's own folders

# Resolving a path asks Windows several times, and the rules look at the same words again and again: each is
# resolved once for each call that is judged, and forgotten after it (issue 91).
_SEEN_PATHS: contextvars.ContextVar = contextvars.ContextVar("gate_seen_paths", default=None)


def _paths_once(judge):
    """`judge` (classify) with one memory of resolved paths for the whole call, its parts included."""
    @functools.wraps(judge)
    def judged(*args, **kwargs):
        if _SEEN_PATHS.get() is not None:
            return judge(*args, **kwargs)
        token, links = _SEEN_PATHS.set(paths := {}), platform_paths.LINKS.set({})
        try:
            call = judge(*args, **kwargs)
        finally:
            platform_paths.LINKS.reset(links)
            _SEEN_PATHS.reset(token)
        call.paths = paths
        return call
    return judged


def _once(key, make):
    """`make()`, worked out once for the call that is judged."""
    seen = _SEEN_PATHS.get()
    if seen is None:
        return make()
    if key not in seen:
        seen[key] = make()
    return seen[key]


def _first_time(what: str, p: Path) -> bool:
    """False when this call has judged `p` by the rule `what` already: batch files that call each other."""
    first = [False]
    _once((what, _key(p)), lambda: first.__setitem__(0, True))
    return first[0] or _SEEN_PATHS.get() is None


_SHELL = ("shell",)                              # in _SEEN_PATHS: the shell the line is for, "" when not known
_IN_BATCH = ("in a batch file",)                 # in _SEEN_PATHS while the lines of a batch file are judged


@contextlib.contextmanager
def _lines_of(script: Path):
    """While the lines of a batch file are judged: the command that ran it has the files they start in turn (_batch_started)."""
    seen = _SEEN_PATHS.get()
    if seen is None or _IN_BATCH in seen or script.suffix.lower() not in batch_reading.SUFFIXES:
        yield
        return
    seen[_IN_BATCH] = True
    try:
        yield
    finally:
        del seen[_IN_BATCH]


_DEVICE_DRIVE = platform_paths.DEVICE_DRIVE


def _plain(p) -> Path:
    r"""`p` in the one spelling the rules know it by: a share of this PC's own drive (`\\localhost\C$\x`) and a device
    form (`\\?\C:\x`) as the drive path they mean (issue 112). Any other path is unchanged."""
    if os.name != "nt" or (text := str(p))[:1] not in ("\\", "/"):
        return Path(p)
    if (local := own_drive(p)) is not None:
        return local
    m = _DEVICE_DRIVE.match(text)
    return Path(text[m.end():]) if m and len(text) < 250 and ".." not in text else Path(p)


def _resolved(p) -> Path:
    seen, p = _SEEN_PATHS.get(), _plain(p)
    if seen is not None and (known := seen.get(str(p))) is not None:
        return known
    try:
        real = platform_paths.resolved(p)           # a network path: by its text, nothing looks at it (issue 114)
    except (OSError, ValueError):
        real = p
    if seen is not None:
        seen[str(p)] = real
    return real


def _folder_of(p) -> Path:
    """`p` itself when it is a folder, else the one it is in."""
    real = _resolved(p)
    return real if platform_paths.is_dir(real) else real.parent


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
# cuse's own program folder (the repo in development, the install when frozen). A run reading it
# is browsing how its own guard works, or the bench's answers: asked, like the person's folders.
SOURCE = _resolved(Path(__file__).resolve().parent.parent)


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
    if _harness_file(rp, ctx) is not None:          # the harness's own settings may be read (item 9)
        return ""
    if (runs := _runs_dir()) is not None and inside(rp, [runs]):
        return f"{p}, another run's files under the harness runs folder"
    if inside(rp, [SOURCE]):
        return f"{p}, in cuse's own program folder"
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
# A fetcher anywhere in a command, not only as its first word: `try { $r = Invoke-WebRequest ... }`,
# `$x = curl ...`, `if (...) { iwr ... }`, and the .NET classes that do the same.
FETCH_ANYWHERE = re.compile(
    r"(?<![\w-])(?:curl(?:\.exe)?|wget(?:\.exe)?|Invoke-WebRequest|iwr|Invoke-RestMethod|irm|Start-BitsTransfer)(?![\w-])"
    r"|Net\.WebClient|Net\.Http\.HttpClient|\bHttpWebRequest\b|\.Upload(?:String|Values|Data|File)\b"
    # bash_run: git push, ssh, scp and sftp reach the network like a fetcher does (adds to the rule only)
    r"|(?<![\w-])git\s+push(?![\w-])|(?<![\w-])(?:ssh|scp|sftp)(?:\.exe)?(?![\w-])", re.I)


def _is_fetch(seg) -> bool:
    return seg.cmd in FETCHERS or bool(FETCH_ANYWHERE.search(seg.text))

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
IN_PLACE = {"sed", "perl"}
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
    appends: list = field(default_factory=list)     # of `writes`, the ones only added to (>>, -Append)
    raw: list = field(default_factory=list)         # the command's words as written, quotes removed
    fed: bool = False                               # by the pipe of the command before it


def _split(command: str) -> list[str]:
    return [text for text, _ in _split_fed(command)]


def _split_fed(command: str) -> list[tuple[str, bool]]:
    """[(command, is it fed by the pipe of the one before it)]. The commands of a line, split on ; & | and line ends outside quotes, so code inside
    python -c "..." stays part of its own command. 2>&1 is not a split."""
    out, buf, quote, signs = [], [], "", ""         # `signs`: what stands between this command and the last

    def add():
        nonlocal signs
        if text := "".join(buf).strip():
            out.append((text, signs.strip("\n") in ("|", "|&")))
            signs = ""
    for ch in command:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in ";|\n" or (ch == "&" and not (buf and buf[-1] == ">")):
            add()
            buf = []
            signs += ch
            continue
        buf.append(ch)
    add()
    return out


def path_of(word: str, cwd: str) -> Path | None:
    """`word` as an absolute path, or None when it is not a plausible path (a bare ':' from
    Python code, a URL, an unexpanded $variable)."""
    w = ENV.sub(lambda m: os.environ.get(m.group(1) or m.group(2)) or m.group(0), (word or "").strip())
    w = re.sub(r"^(~|\$HOME)(?=[\\/]|$)", lambda _: str(HOME), w, flags=re.I)
    if w[:2] in ("\\\\", "//", "\\/", "/\\") and (local := _plain(w)) != Path(w):     # C$ is a share's name there, no variable
        return _resolved(local)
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


FIND_DELETES = re.compile(r"(?<!\S)-delete\b|(?<!\S)-exec(?:dir)?\s+(?:\S*/)?(?:rm|shred|unlink)\b")


def segments(command: str, cwd: str) -> list[Segment]:
    """Each command of the line with what it writes and deletes, following cd between them."""
    out = []
    for text, fed in _split_fed(command):
        words, targets, redirect, appended = [], [], "", []
        for m in WORD.finditer(text):
            if m.group("redir"):
                redirect = m.group("redir")
                continue
            w = next(g for g in (m.group("sq"), m.group("dq"), m.group("bare")) if g is not None)
            if redirect:
                targets.append(w)
                if ">>" in redirect:
                    appended.append(w)
            else:
                words.append(w)
            redirect = ""
        cmd = re.sub(r"\.exe$", "", Path(words[0]).name.lower()) if words else ""
        seg = Segment(text, cmd, cwd)
        seg.raw, seg.fed = words, fed
        for w in words + targets:
            if (p := path_of(w, cwd)) is not None:
                seg.words.append(p)
        seg.writes = [p for t in targets if not commands.NULL_DEVICE.match(t) and (p := path_of(t, cwd))]
        seg.appends = [p for t in appended if not commands.NULL_DEVICE.match(t) and (p := path_of(t, cwd))]
        params, at = WRITERS.get(cmd, ((), None))
        named, positional = _args(words[1:], params, cmd in CMD_STYLE)
        if cmd in CHANGE_DIR:
            if len(positional) > 1 and positional[0].lower() == "/d":        # cmd's `cd /d X` (issue 104)
                positional = positional[1:]
            if (there := path_of(named.get("-path") or next((v for k, v in named.items() if v and (re.fullmatch("-l(?:p|i\\w*)", k) or k == "-pspath")), "")
                                    or (positional or [""])[0], cwd)) is not None:
                cwd = str(there)
        elif cmd in IN_PLACE and any(k == "--in-place" or (not k.startswith("--") and "i" in k[1:5])
                                     for k in named):
            # sed -i / perl -pi -e: the files named after the script are rewritten in place
            seg.writes += [p for w in positional[1:] if (p := path_of(w, cwd)) is not None]
        elif cmd in DELETERS:
            chosen = [v for k, v in named.items() if k in ("-path", "-literalpath") and v] + positional
            seg.deletes = [p for w in chosen if (p := path_of(w, cwd)) is not None]
        elif cmd == "find" and FIND_DELETES.search(text):
            # find ... -delete / -exec rm: everything under its start folders may go (none: here)
            starts = []
            for w in words[1:]:
                if w.startswith(("-", "(", "!", "\\(")):
                    break
                starts.append(w)
            seg.deletes = [p for w in (starts or ["."]) if (p := path_of(w, cwd)) is not None]
        elif cmd in WRITERS:
            chosen = [v for k, v in named.items() if k in params and v]
            if at == "all":
                chosen += positional
            elif isinstance(at, int) and len(positional) > (1 if at == -1 else at):
                chosen.append(positional[at])
            if cmd in ("new-item", "ni") and named.get("-name"):
                chosen = [str(Path(c) / named["-name"]) for c in chosen or ["."]]
            new = [p for w in chosen if not commands.NULL_DEVICE.match(w) and (p := path_of(w, cwd))]
            seg.writes += new
            if cmd in ("add-content", "ac") or "-append" in named or (cmd in ("tee", "tee-object") and "-a" in named):
                seg.appends += new
            remote_name = cmd == "curl" and re.search(r"(?<!\S)(?:-O|--remote-name)\b", text)
            if (cmd == "wget" and not chosen) or remote_name or (cmd == "start-bitstransfer" and not chosen):
                seg.writes.append(Path(cwd) / "*")      # saved under the server's name, here
        out.append(seg)
    return out


# ---------------------------------------------------------------- what a shell line does, parsed (gaps item 6)

def mask(text: str) -> str:
    """`text` with the inside of every quoted string blanked (same length), so word patterns see
    only the commands themselves: `"a => b"` is text, not a redirect. PowerShell runs `$( ... )`
    inside double quotes, so that part is kept."""
    out, quote, depth, i = [], "", 0, 0
    while i < len(text):
        ch = text[i]
        if quote == "'":
            quote = "" if ch == "'" else quote
            out.append(ch if ch == "'" else " ")
        elif quote == '"' and depth:                 # inside $( ... ): code, kept
            depth += (ch == "(") - (ch == ")")
            out.append(ch)
        elif quote == '"':
            if ch == '"':
                quote = ""
                out.append(ch)
            elif text.startswith("$(", i):
                depth = 1
                out.append("$(")
                i += 1
            else:
                out.append(" ")
        else:
            quote = ch if ch in "'\"" else ""
            out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------- pure reads (speed, 22 Nov)
# A line made only of commands that read is allowed without the checker's question: that question
# cost about a second per command and raised plain reads to "ask" (21 Nov: Get-NetIPConfiguration
# and Test-Connection were asked as "changes Windows"). Strict: any word not known to read sends
# the line to the checker as before, so a miss here only costs the old second.
READ_VERBS = {"get", "test", "select", "format", "where", "sort", "measure", "group", "compare",
              "find", "resolve", "convertto", "convertfrom", "join", "split"}
READ_VERB_NOUNS = {"write-output", "write-host", "write-verbose", "write-information", "out-string",
                   "out-host", "out-null", "foreach-object", "import-module"}
READ_HEADS = {"ls", "dir", "gci", "cat", "gc", "type", "echo", "pwd", "whoami", "hostname", "systeminfo",
              "tasklist", "netstat", "ping", "tracert", "nslookup", "where", "where.exe", "which", "wc", "head",
              "tail", "sort", "uniq", "findstr", "grep", "rg", "tree", "date", "ver", "select", "sls", "ft", "fl",
              "if", "else", "elseif", "foreach", "for", "in", "true", "false", "null", "-not", "!"}
READ_GIT = re.compile(r"^git\s+(?:status|log|diff|show|blame|rev-parse|ls-files|describe|shortlog"
                      r"|remote\s+-v|branch(?:\s+(?:-a|-r|-v|-vv|--list|--show-current))*)\b(?!.*\s-[dDmM]\b)")
READ_IPCONFIG = re.compile(r"^ipconfig(?:\s+/all)?\s*$", re.I)
VERB_NOUN = re.compile(r"(?<![\w$.\-])([A-Za-z]+)-([A-Za-z][\w]*)(?![\w-])")
CHANGING_CALL = re.compile(r"(?:\.|::)(?:Delete|Remove|Kill|Stop|Start|Move|Copy|Create|Write|Append|Set|"
                           r"Replace|Encrypt|Decrypt|Save|Close|Dispose|Invoke|Execute|Open)\w*\s*\(", re.I)
PIECES = re.compile(r"(;|\|\||&&|\||\{|\}|\(|\)|\n|=)")


def pure_read(command: str, cwd: str) -> bool:
    """True when every command of the line only reads (Get-*, Select-*, ls, git status, ...),
    nothing is redirected into a file, and no method that changes things is called."""
    text = (command or "").strip()
    if not text or len(text) > _limit("gate.pure_read_chars"):
        return False
    masked = mask(text)
    if CHANGING_CALL.search(masked) or re.search(r"(?<![\w-])(?:iex|invoke-expression)\b|`", masked, re.I):
        return False
    for seg in segments(text, cwd):
        if seg.writes or seg.deletes:
            return False
    for m in VERB_NOUN.finditer(masked):
        verb, whole = m.group(1).lower(), m.group(0).lower()
        if verb not in READ_VERBS and whole not in READ_VERB_NOUNS:
            return False
    parts = PIECES.split(masked)
    for i in range(0, len(parts), 2):
        piece = parts[i].strip()
        if not piece:
            continue
        after = parts[i + 1] if i + 1 < len(parts) else ""
        head = piece.split()[0].lower()
        if after == "=" and re.fullmatch(r"[$@]?[\w.:]+", piece):
            continue                            # a variable or a hash key being given a value
        if head[0] in "$'\"@[0123456789," or head in ("-and", "-or", "-eq", "-ne", "-match", "-like"):
            continue                            # a value, a variable or an operator, not a command
        if READ_GIT.match(piece) or READ_IPCONFIG.match(piece):
            continue
        m = VERB_NOUN.fullmatch(head)
        if m and (m.group(1).lower() in READ_VERBS or head in READ_VERB_NOUNS):
            continue
        if head not in READ_HEADS:
            return False
        if head in ("find",) and re.search(r"-delete|-exec", piece):
            return False
    return True


# Calls in code (a script, python -c "...") that change files; the shell's own commands are read
# from the parsed line instead. Redirect-like `>` in code is a comparison, never a write.
CODE_KINDS = [
    ("delete", re.compile(r"\bos\.(?:remove|unlink|rmdir|removedirs)\(|\bshutil\.rmtree\(|\.unlink\("
                          r"|\[(?:System\.)?IO\.(?:File|Directory)\]::Delete\b|\bfs\.(?:unlink|rm|rmdir)(?:Sync)?\(",
                          re.I)),
    ("overwrite", re.compile(r"\[(?:System\.)?IO\.File\]::Write(?:AllText|AllLines|AllBytes)\b", re.I)),
    ("move", re.compile(r"\bshutil\.move\(|\bos\.(?:rename|replace)\(|\[(?:System\.)?IO\.(?:File|Directory)\]::Move\b"
                        r"|\bfs\.rename(?:Sync)?\(", re.I)),
    ("copy", re.compile(r"\bshutil\.copy\w*\(|\[(?:System\.)?IO\.File\]::Copy\b", re.I)),
    ("create", re.compile(r"\bos\.makedirs?\(|\.mkdir\(", re.I)),
]
# Interpreters whose -c / -e argument is code, and shells whose -Command / -c argument is a command line.
CODE_RUNNERS = {"python": ("-c",), "python3": ("-c",), "py": ("-c",), "pythonw": ("-c",),
                "node": ("-e", "--eval", "-p", "--print"), "deno": ("eval",), "ruby": ("-e",),
                "perl": ("-e", "-E")}
SHELL_RUNNERS = {"powershell": ("-command", "-c"), "pwsh": ("-command", "-c"), "bash": ("-c",),
                 "sh": ("-c",), "zsh": ("-c",), "cmd": ("/c", "/k"), "invoke-expression": (), "iex": ()}
CREATORS = {"new-item", "ni", "mkdir", "md", "touch", "out-file", "tee", "tee-object"}


def _inline(seg: Segment) -> tuple[str, str]:
    """("code" | "shell", text) for a segment that hands a string to an interpreter, else ("", "")."""
    words = seg.raw
    if not words:
        return "", ""
    for table, kind in ((CODE_RUNNERS, "code"), (SHELL_RUNNERS, "shell")):
        flags = table.get(seg.cmd)
        if flags is None:
            continue
        if not flags:                                # iex "..." : the rest is the command
            return kind, " ".join(words[1:])
        for n, w in enumerate(words[1:], 1):
            if w.lower() in flags:
                return kind, " ".join(words[n + 1:]) if kind == "shell" else (words[n + 1] if n + 1 < len(words) else "")
    return "", ""


def _seg_kinds(seg: Segment, depth: int = 0) -> list[str]:
    """What one command does beyond reading, in commands.KINDS' names, from its parsed words and
    targets: a quoted `>` or a word inside a string is never a write."""
    masked = mask(seg.text)
    found = set(commands.kinds(masked)) - {"overwrite", "create"}
    for kind, pattern in CODE_KINDS:
        if pattern.search(masked):
            found.add(kind)
    appends = {_key(p) for p in seg.appends}
    for p in seg.writes:
        if _key(p) in appends:
            found.add("create")
        else:
            found.add("overwrite" if (platform_paths.exists(p) or "*" in p.name) else "create")
    if seg.cmd in CREATORS or seg.cmd.startswith("export-"):
        found.add("create")
    kind, inner = _inline(seg)
    if inner and depth < 4:
        if kind == "shell":
            found |= set(shell_kinds(inner, seg.cwd, depth + 1))
        else:
            found |= {k for k, pattern in CODE_KINDS if pattern.search(inner)}
    return [k for k, _ in commands.KINDS if k in found]


def shell_kinds(command: str, cwd: str, depth: int = 0) -> list[str]:
    """What a whole line does beyond reading (commands.KINDS' names), command by command."""
    found = set()
    for s in segments(command, cwd):
        found |= set(_seg_kinds(s, depth))
    return [k for k, _ in commands.KINDS if k in found]


def _changes_system(command: str, cwd: str, depth: int = 0) -> bool:
    """risk.SYSTEM (and off Windows risk.LINUX_SYSTEM) on the commands themselves and on command
    lines handed to a shell."""
    if risk.changes_system(mask(command)):
        return True
    for s in segments(command, cwd):
        kind, inner = _inline(s)
        if inner and depth < 4 and (kind == "code" and risk.SYSTEM.search(inner)
                                    or kind == "shell" and _changes_system(inner, s.cwd, depth + 1)):
            return True
    return False


# PowerShell closes a '...' string at any of these, and a "..." string at any of those.
_SINGLE_QUOTES = "'\u2018\u2019\u201a\u201b"
_DOUBLE_QUOTES = '"\u201c\u201d\u201e'


def _has_subcommand(text: str) -> bool:
    """A command or expression nested in the segment that `_split` does not cut out: `$(...)`,
    `@(...)`, `(...)`, `{...}` or a backtick, outside single quotes (inside double quotes PowerShell
    still runs `$(...)` and reads backticks). Typographic quotes count as the quotes they stand for.
    Such a segment is not a plain read (reviews of 8 Dec)."""
    quote = ""
    for i, ch in enumerate(text):
        if quote == "'":
            quote = "" if ch in _SINGLE_QUOTES else quote
        elif quote == '"':
            if ch in _DOUBLE_QUOTES:
                quote = ""
            elif ch == "`" or (ch == "$" and text[i + 1:i + 2] == "("):
                return True
        elif ch in _SINGLE_QUOTES:
            quote = "'"
        elif ch in _DOUBLE_QUOTES:
            quote = '"'
        elif ch in "({`":
            return True
    return False


# A line that gives a command name a new meaning, or changes where programs and modules are found,
# before a reader runs: `function cat {...}`, `Set-Alias`, `$env:PATH=...`, `$env:PYTHONPATH=...`.
REDEFINES = re.compile(
    r"(?<![\w-])(?:function|filter|set-alias|new-alias|sal|nal)(?![\w-])"
    r"|\$env:(?:path|pythonpath|pathext|psmodulepath)\s*[+]?="
    r"|(?:set-item|si|new-item|ni|set-content|sc)\s+(?:-path\s+)?['\"]?env:(?:path|pythonpath|pathext|psmodulepath)\b"
    r"|setenvironmentvariable\s*\(\s*['\"](?:path|pythonpath|pathext|psmodulepath)['\"]"
    r"|(?<![\w-])(?:export|set)\s+(?:path|pythonpath)\s*=", re.I)


def _plain_read(s: Segment, line: str) -> bool:
    """A read the gate may let name a harness file: a pure reader, named bare (no path to a program
    the run may have written), with nothing nested in it, on a line that does not redefine names."""
    raw0 = s.raw[0] if s.raw else ""
    return (s.cmd in PURE_READERS and not re.search(r"[\\/]", raw0)
            and not _has_subcommand(s.text) and not REDEFINES.search(line))


# "notes" is a common word, and a checkout of cuse is its own home: in a plain `git commit`, `tag` or `add` the bare word is
# text, not the folder <home>/notes, when the whole line is such git commands. All else that says it counts as naming the folder.
_NOTES_TEXT = re.compile(r"\s*git\s+(?:commit|tag|add)\s", re.I)
_NOTES_BESIDE = re.compile(r"\s*(?:git\s+(?:commit|tag|add|status|diff|log|push|pull)|cd)(?:\s|$)", re.I)


def _notes_only_said(s: Segment, segs: list[Segment], notes: Path) -> bool:
    """Is <home>/notes in this command only as the word "notes" ("release notes")?"""
    text = s.text.replace("/", "\\").lower()
    return (bool(_NOTES_TEXT.match(s.text)) and "notes\\" not in text and str(notes).lower() not in text
            and all(_NOTES_BESIDE.match(o.text) and not _has_subcommand(o.text) for o in segs))


def _harness_shell(segs: list[Segment], ctx) -> str:
    """Why a shell line touches the harness's own files (gaps item 9), or "": a write, move or
    delete of one; a command other than a plain read that names one; a read of its keys.
    cuse's own settings commands (`cuse schedule add`, `cuse automation add` and the rest) are a
    run's to use (owner, 7 Dec; automations.md, As built)."""
    files = harness_files(getattr(ctx, "config", None), getattr(ctx, "workdir", None))
    notes = _resolved(_home(getattr(ctx, "config", None)) / "notes")
    line = "\n".join(s.text for s in segs)
    for s in segs:
        hit = [p for p in s.writes + s.deletes
               if _key(p) in files or _in_overrides(p, getattr(ctx, "config", None))]
        if hit:
            return f"it changes {hit[0].name}, the harness's own settings" + OWN_SETTINGS
        keys = {_key(w) for w in s.words}
        named = [p for k, p in files.items() if k in keys or _rel_mention(s.text, p, s.cwd)]
        if notes in named and _notes_only_said(s, segs, notes):
            named.remove(notes)
        if s.cmd not in PURE_READERS:
            for sp, there in _batch_started(s):    # a batch file's lines are judged as this one
                if _first_time("harness " + there, sp):
                    with _lines_of(sp):
                        if why := _harness_shell(_batch_lines(sp, there), ctx):
                            return why
            for sp in _script_paths(s, s.cwd):     # a script it runs that names one and writes
                if sp.suffix.lower() in batch_reading.SUFFIXES:
                    continue
                body = _body_text(sp)
                named += [p for p in files.values() if _rel_mention(body, p, s.cwd)
                          and (_secret_harness(p) or CHANGES_CODE.search(body))]
        if not named:
            continue
        if _plain_read(s, line):
            if secret := [p for p in named if _secret_harness(p)]:
                return f"it reads {secret[0].name}, which holds the harness's keys" + OWN_SETTINGS
            continue
        return (f"it names {named[0].name}, the harness's own settings, in a command that may change "
                f"it; read it with read_file" + OWN_SETTINGS)
    return ""


# ---------------------------------------------------------------- the island (island.md, Safety; issue 144)

# What is typed in the island counts as the person's words, and cuse knows the island by the path of its program. So a run never
# starts that program, never changes the folder it is in, and never sets what makes a .NET program load other code. Naming,
# reading and copying it out, and work on its source, are free. A line is judged command by command, those inside (), {} and
# "$( )" on their own, so a message or a document that names the program is only text.
ISLAND_WHY = "; what is typed in it counts as the person's words"
_ISLAND_STARTS = "it starts the island's program, which only cuse and the person start" + ISLAND_WHY
_ISLAND_CHANGES = "it may change the island's program" + ISLAND_WHY
_ISLAND_LOADS = "it sets what loads code into the island's and other .NET programs" + ISLAND_WHY
_ISLAND_EXE = "cuse-island.exe"
_ISLAND_SUBS = ("", "bin/app", "app", "island", "island/bin/app")       # where the program lies under a folder that is moved or deleted
_ISLAND_FILE = re.compile(r"(?<![\w-])cuse-island\.(?:exe|dll)(?![\w-]|\.\w)", re.I)
_ISLAND_BARE = re.compile(r"(?:.*[\\/])?cuse-island(?:\.exe)?", re.I)
_ISLAND_CALLED = re.compile(r"(?:start|run|exec\w*|create|shell)\s*\(\s*['\"][^'\"\n]{0,300}cuse-island(?:\.exe)?['\"]", re.I)
_ISLAND_WORD = re.compile(r"[\w.~:\\/$*?-]{0,300}island[\w.~\\/$*?-]{0,300}", re.I)
_ISLAND_VARS = (r"(?:(?:CORECLR|COR)_(?:ENABLE_(?:NOTIFICATION_)?PROFIL(?:ING|ERS)|PROFILER(?:_PATH)?(?:_(?:32|64|ARM32|ARM64))?"
                r"|NOTIFICATION_PROFILERS(?:_(?:32|64|ARM32|ARM64))?)|DOTNET_STARTUP_HOOKS|DOTNET_ADDITIONAL_DEPS)(?![A-Z0-9_])")
# Set to something, on a line whose quotes are gone. Reading one or clearing it is free.
_ISLAND_SETS = re.compile(rf"\$\{{?env:{_ISLAND_VARS}\}}?\s*\+?=\s*(?!\$null\b)\S|(?<![\w:$]){_ISLAND_VARS}=(?!\$null\b)[^\s;|&]"
                          rf"|\bsetx(?:\.exe)?\s+(?:/\w\s+)*{_ISLAND_VARS}\s+\S|setenvironmentvariable\s*\(\s*{_ISLAND_VARS}\s*,\s*(?!\$null\b|,|\))\S"
                          rf"|\b(?:set-item|si|new-item|ni|set-content|sc)\s[^|;\n]{{0,80}}?env:[\\/]?{_ISLAND_VARS}\s+\S"
                          rf"|\breg(?:\.exe)?\s+add\s[^|;\n]{{0,300}}?/v\s+{_ISLAND_VARS}|\b(?:set|new)-itemproperty\s[^|;\n]{{0,300}}?{_ISLAND_VARS}", re.I)
_ISLAND_CODE_SETS = re.compile(rf"{_ISLAND_VARS}['\"]?\s*\]?\s*(?:=(?!=)|:)|(?:putenv|setdefault|setenv)\w*\s*\(\s*['\"]{_ISLAND_VARS}", re.I)
_ISLAND_CODE_WRITES = re.compile(r"open\w{0,20}\([^)\n(]{0,300},\s{0,9}['\"][^'\"\n]{0,20}[wax+]|write_text|write_bytes|\.write\w{0,20}\(|unlink|\bremove\w{0,20}\(|\brename\w{0,20}\(|os\.replace|rmtree"
                                 r"|\bmove\w{0,20}\(|\bcopy\w{0,20}\(|extract\w{0,20}\(|urlretrieve|truncate|symlink|link_to|WriteAll|::(?:Delete|Move|Copy|Replace|Create\w{0,20}|OpenWrite|ExtractToDirectory)"
                                 r"|(?:Set|Add)-Content|Out-File|(?:New|Remove|Move|Copy|Rename)-Item|\brm\w{0,20}\(", re.I)
_ISLAND_CODE_RUNS = re.compile(r"\bsubprocess\b|child_process|\b(?:system|popen|startfile|exec\w*|spawn\w*|ShellExecute\w*|create_subprocess\w*)\s*\(", re.I)
_ISLAND_CODE_NAME = re.compile(r"cuse-island(?:\.(?:exe|dll))?['\"]", re.I)
_ISLAND_COPIERS = {"copy-item", "cpi", "copy", "cp", "xcopy", "scp", "rsync", "robocopy"}
_ISLAND_MOVERS = {"move-item", "mi", "move", "mv", "rename-item", "rni", "ren", "rename"}
_ISLAND_LINKS = {"ln", "mklink", "junction"}
_ISLAND_UNPACKS = {"tar", "bsdtar", "unzip", "7z", "7za", "expand-archive", "expand"}
_ISLAND_TEXT = {"set-content", "sc", "add-content", "ac", "out-file", "tee", "tee-object"}     # their target is looked at first
_ISLAND_FREE = (PURE_READERS | READERS | CHANGE_DIR | _ISLAND_COPIERS | _ISLAND_TEXT | {
    "echo", "write-host", "write-output", "write-verbose", "write-warning", "write-error", "printf", "gh", "jq", "sed",
    "get-process", "gps", "ps", "tasklist", "where-object", "where", "?", "select-object", "select", "measure-object", "format-table", "format-list",
    "stat", "file", "test", "[", "[[", "sha256sum", "sha1sum", "md5sum", "du", "resolve-path", "split-path", "get-authenticodesignature", "signtool",
    "get-itemproperty", "get-acl", "compress-archive", "zip", "dumpbin", "strings", "basename", "dirname", "realpath",
    "join-path", "cmp", "xxd", "od", "hexdump", "objdump", "ildasm", "format-hex"})
_ISLAND_STARTERS = {"start", "start-process", "saps", "nohup", "env", "time", "timeout", "call", "exec", "invoke-item", "ii", "command", "xargs", "start-job"}
_ISLAND_ECHOES = {"echo", "write-output", "write", "printf", "get-command", "gcm", "where", "which"}
_ISLAND_SHELLS = {"iex", "invoke-expression", "powershell", "pwsh", "cmd", "bash", "sh", "zsh", "dash", "ksh", *INTERPRETERS}
_ISLAND_ELSEWHERE = {"docker", "podman", "kubectl"}         # what they set is in a container
_ISLAND_GIT_RUNS = re.compile(r"\s-c\s+[\w.-]*(?:alias|command|pager|editor|hook|textconv|helper|program|process|driver)|\b(?:foreach|bisect|config|filter-branch|difftool|mergetool)\b|\s(?:-x|--exec)\b|-pack=", re.I)
_ISLAND_COMPARES = re.compile(r"\s*[$\w.\[\]'\"*\\/:-]+\s+-[ic]?(?:not)?(?:like|match|eq|ne|contains|in)\b", re.I)
_ISLAND_HEAD = re.compile(r"\s*(?:(?:if|elif|while|until|else|try|do|then|return|!|\.)\s+|\$[\w:]+\s*\+?=\s*|[A-Za-z_]\w*=\S*\s+)")
_ISLAND_HELD = "_"                                          # stands for a nested command in the one it is in


_ISLAND_NEAR = re.compile(r"island|_PROFIL|DOTNET_|(?<![\w-])(?:rm|rmdir|rd|ri|del|erase|unlink|remove-item|mv|mi|move|move-item|ren|rni|rename|rename-item|find|ln"
                          r"|mklink)(?![\w-])", re.I)


def _island_folders() -> list[Path]:
    return [_resolved(SOURCE / "island" / "bin" / "app"), _resolved(Path(_sys.executable).parent / "island")]


def _island_place(p, ctx=None) -> bool:
    """Is `p` a folder an island's program is started from, or in one: island/bin/app of cuse's repository or of another
    checkout, or the `island` folder of an installed cuse? One a build makes in the run's own folder is not."""
    text = re.sub(r"(?<=[^\\/]):[^\\/]*$", "", str(p)) if len(str(p)) > 3 else str(p)     # a.dll::$DATA is a.dll
    return _once(("island place", text), lambda: _island_placed(text, ctx))


def _island_placed(text: str, ctx) -> bool:
    real = _resolved(text)
    if "island" not in str(real).lower():
        return False
    if inside(real, _once("island folders", _island_folders)):
        return True

    def started_from(d: Path) -> bool:
        if [x.lower() for x in d.parts[-3:]] != ["island", "bin", "app"] and (d.name.lower() != "island" or inside(d, own_folders(ctx) + [SOURCE])):
            return False
        return platform_paths.is_file(d / _ISLAND_EXE)
    return not _on_network(real) and any(_once(("island in", str(d)), lambda d=d: started_from(d)) for d in (real, *list(real.parents)[:4]))


def _island_holds(p, ctx) -> bool:
    """Would moving, deleting or linking `p` take an island's program along? A wildcard by what it may match."""
    p = _plain(p)
    if _island_place(p, ctx):
        return True
    if _on_network(p):
        return False

    def look():
        if "*" in p.name or "?" in p.name:
            return any(_island_holds(p.parent / n, ctx) for n in ("island", "bin", "app") if fnmatchcase(n, p.name.lower()))
        return any(platform_paths.is_file(p / sub / _ISLAND_EXE) and _island_place(p / sub, ctx) for sub in _ISLAND_SUBS)
    return _once(("island held", str(p)), look)


def _island_brought(s: Segment, targets: list, ctx) -> bool:
    """Does a copy or a move of a folder put a program where the island's is: `cp -r evil/bin island/`?"""
    sources = [p for w in s.raw[1:] if (p := path_of(w, s.cwd)) is not None and p not in targets and not platform_paths.unseen(p)][:20]
    return any(_island_place(base / sub, ctx) and platform_paths.exists(p / sub)
               for t in targets for p in sources for base in (t, t / p.name) for sub in _ISLAND_SUBS[1:])


def _island_moved(s: Segment) -> list[Path]:
    """What a move takes away: every path it names but the one it goes to."""
    if cut := _island_target(s):
        return [p for p in s.writes if p not in cut]
    return s.writes[:-1] if len(s.writes) > 1 else s.writes


def _island_spared(text: str) -> bool:
    """Does a find that deletes go by a name that none of the program's files has?"""
    names = re.findall(r"\s-i?name\s+['\"]?([^\s'\"]+)", text)
    return bool(names) and not any(fnmatchcase(n, one.lower()) for one in names
                                   for n in ("bin", "app", "island", _ISLAND_EXE, "cuse-island.dll", "hostfxr.dll", "cuse-island.runtimeconfig.json"))


def _island_named(outer: Segment, ctx) -> bool:
    """Does this command hand the program on to the next one in the pipe: its folder, or its name said by an echo?"""
    text = re.sub(r"[`^'\"]", "", outer.text)
    if _ISLAND_FILE.search(text) and (_started_name(outer) in _ISLAND_ECHOES or re.match(r"\s*['\"]", outer.text)):
        return True
    return any((p := path_of(m.group(0), outer.cwd)) is not None and _island_place(p, ctx) for m in itertools.islice(_ISLAND_WORD.finditer(text), 50))


def _island_target(s: Segment) -> list[Path]:
    """Where a copy goes when a flag says it: `cp -t X`, `--target-directory=X`, `Copy-Item -Dest X`."""
    m = re.search(r"\s(?:-t\s*|--target-directory[=\s]\s*|-des?\w*(?::\s*|\s+))(\"[^\"]+\"|'[^']+'|[^\s;|&]+)", s.text, re.I)
    p = path_of(m.group(1).strip("'\""), s.cwd) if m else None
    return [p] if p is not None else []


def _island_pieces(text: str) -> list[str]:
    """The commands nested in one: the outer one first, each with _ISLAND_HELD where another stood. Text in quotes stays
    whole, but for `$( )` in double ones."""
    stack, out, quote, closes, i = [[]], [], "", [], 0
    while i < len(text):
        ch, two = text[i], text[i:i + 2]
        if quote == "'" or quote == '"' and two != "$(":
            quote = "" if ch == quote else quote
            stack[-1].append(ch)
        elif ch in "'\"":
            quote = ch
            stack[-1].append(ch)
        elif two == "${":                           # a variable's name
            stack[-1].append(two)
            i += 1
        elif (two == "$(" or ch in "({") and len(stack) < 100 and len(out) < 1000:
            stack[-1].append(f" {_ISLAND_HELD} ")
            stack.append([])
            closes.append(quote)
            quote, i = "", i + (two == "$(")
        elif ch in ")}" and len(stack) > 1:
            out.append("".join(stack.pop()))
            quote = closes.pop()
        else:
            stack[-1].append(ch)
        i += 1
    pieces = ["".join(b) for b in stack] + out
    return pieces[:1] + [p for p in pieces[1:] if p.strip(f" {_ISLAND_HELD}\t\n")]


def _island_plain(command: str) -> str:
    """The line with what segments() or path_of() cannot read written out: PowerShell's call operator as the word `call`, $PWD, Join-Path, and a variable given a text that names the island."""
    line = re.sub(r"(^|[;{(\n=]|\|\s|&&)(\s{0,20})&(?=\s{0,20}['\"$\w.(\\/])", r"\1\2call ", command)
    line = re.sub(r"::\$DATA\b", "", line, flags=re.I)
    line = re.sub(r"\(\s{0,9}(?:Resolve-Path|rvpa|Convert-Path|Get-Item|gi|Get-ChildItem|gci|ls|dir)\s{1,9}(?:-(?:Literal)?Path\s{1,9})?['\"]?([\w.:\\/~*?-]{1,300})['\"]?\s{0,9}\)"
                  r"(?:\.(?:Path|FullName)\b)?(?!\.)", r"'\1'", line, flags=re.I)
    line = re.sub(r"\$\(pwd\)|\$\{?PWD(?:\.Path)?\}?(?!\w)|%cd%|\$\(Get-Location\)", ".", line, flags=re.I)
    line = re.sub(r"\(\s*Join-Path\s+(?:-Path\s+)?['\"]?([\w.:\\/~-]+)['\"]?\s+(?:-ChildPath\s+)?['\"]?([\w.:\\/~-]+)['\"]?\s*\)", r"'\1/\2'", line, flags=re.I)
    for m in itertools.islice(re.finditer(r"(?:^|[;\n&{])\s*\$?(\w{1,40})\s?=\s?(['\"]?)([^'\"\n;$`]{0,300}island[^'\"\n;$`]{0,300})\2(?=\s*(?:[;\n&]|$))", line, re.I), 5):
        said = m.group(3).strip()
        if m.group(2) or " " not in said:
            line = line[:m.end()] + re.sub(rf"(^|.)\$\{{?{m.group(1)}\}}?(?!\w)", lambda v, said=said: v.group(1) + (
                f"'{said}'" if " " in said and v.group(1) != '"' else said), line[m.end():], flags=re.I | re.S)
    return line


def _island_code(text: str, cwd: str = "", ctx=None, tested: bool = False) -> str:
    """Why a program's text starts or changes the island, or "". Looking at it and naming it are free. `tested`: pytest runs
    it or it is a test by its name, and a test names what it is about, so only a call that has the name in it counts."""
    text = re.sub(r"['\"]\s{0,9}\+\s{0,9}['\"]", "", text)
    if not re.search(r"island|_PROFIL|DOTNET_", text, re.I):
        return ""
    if _ISLAND_CODE_SETS.search(text) and not tested:
        return _ISLAND_LOADS
    if _ISLAND_CALLED.search(text) or re.search(r"\bisland\.(?:launch|_start)\s*\(", text) and CUSE_NAME.search(text):
        return _ISLAND_STARTS
    if tested:
        return ""
    if _ISLAND_CODE_NAME.search(text) and _ISLAND_CODE_RUNS.search(text):
        return _ISLAND_STARTS
    if _ISLAND_CODE_WRITES.search(text):
        joined = re.sub(r"['\"]\s{0,9}[,/]\s{0,9}['\"]|['\"]\s{0,9}\)\s{0,9}/\s{0,9}['\"]", "/", text)
        for m in itertools.islice((m for t in dict.fromkeys((text, joined)) for m in re.finditer(r"['\"]([^'\"\n]{0,300}island[^'\"\n]{0,300})['\"]", t, re.I)), 100):
            p = path_of(m.group(1).replace("\\\\", "\\"), cwd or os.getcwd())
            if p is not None and (_island_place(p, ctx) or _island_holds(p, ctx) and re.search(r"rmtree|move|rename|copytree|extract|replace|link", text)):
                return _ISLAND_CHANGES
    return ""


def _island_free(s: Segment, cmd: str) -> bool:
    """A command that only reads, says or copies out what it names; where a copy goes is looked at before."""
    if cmd == "git":
        return not _ISLAND_GIT_RUNS.search(re.sub(r"\"[^\"]*\"|'[^']*'", "", s.text))
    if cmd == "find":
        return not FIND_DELETES.search(s.text) and not re.search(r"\s-(?:exec|ok)", s.text)
    if cmd in ("tar", "bsdtar"):
        return bool(re.match(r"\s*\S+\s+(?:-?[a-wyzA-Z]*[ct][a-wyzA-Z]*\b|--(?:create|list))", s.text))
    if cmd in ("7z", "7za"):
        return bool(re.match(r"\s*\S+\s+[alt]\s", s.text))
    if cmd in ("awk", "gawk"):
        return not re.search(r"system|\|", s.text)
    if cmd == "rg":
        return "--pre" not in s.text
    return cmd in _ISLAND_FREE or bool(_ISLAND_COMPARES.match(s.text))


def _island_command(s: Segment, ctx, depth: int, piped: bool) -> str:
    """Why this one command starts or changes the island, or "". `piped`: a command before it in the pipe named it."""
    cmd = _started_name(s)
    targets = s.writes + s.deletes + (_island_target(s) if cmd in _ISLAND_COPIERS | _ISLAND_MOVERS else [])
    if any(_island_place(p, ctx) for p in targets):
        return _ISLAND_CHANGES
    if not targets and cmd in ("copy-item", "cpi", "move-item", "mi", "xcopy", "copy", "move"):
        targets = [Path(s.cwd)]                     # with one name, it goes where the line is
    links = cmd in _ISLAND_LINKS or cmd in ("new-item", "ni") and re.search(r"symboliclink|junction|hardlink", s.text, re.I)
    here = _resolved(s.cwd)
    taken = ([p for p in s.words[1:] if p != here and p not in here.parents] if links else _island_moved(s) if cmd in _ISLAND_MOVERS
             else [] if cmd == "find" and _island_spared(s.text) else s.deletes)
    if any(_island_holds(p, ctx) for p in taken):
        return _ISLAND_CHANGES
    if cmd in _ISLAND_COPIERS | _ISLAND_MOVERS and _island_brought(s, targets, ctx):
        return _ISLAND_CHANGES
    text = re.sub(r"[`^'\"]", "", s.text)
    free = _island_free(s, cmd)
    scripts = any(p.suffix.lower() in _SHELL_FILES | SCRIPT_FILES or p.name.startswith(".") for p in s.writes)
    if (not free or scripts) and cmd not in _ISLAND_ELSEWHERE and _ISLAND_SETS.search(text):
        return _ISLAND_LOADS
    if piped and (cmd in _ISLAND_STARTERS | _ISLAND_SHELLS or re.match(r"\s*\.\s*\$", s.text)):
        return _ISLAND_STARTS
    if piped and (cmd in DELETERS | _ISLAND_MOVERS or re.search(r"\.(?:Delete|MoveTo)\b", s.text)):
        return _ISLAND_CHANGES
    if free:
        return ""
    inner = _inside(s) if depth < 4 else []
    for kind, body in inner:
        if why := _island_shell(body, s.cwd, ctx, depth + 1) if kind == "shell" else _island_code(body, s.cwd, ctx):
            return why
    words = [w for w in (re.sub(r"[`^'\"&]", "", w) for w in s.raw) if w]
    if any(_ISLAND_BARE.fullmatch(w) for w in (words[:12] if cmd in _ISLAND_STARTERS else words[:1])) or _ISLAND_CALLED.search(s.text):
        return _ISLAND_STARTS
    if inner and cmd != "find":
        return ""
    tested = bool(re.search(r"\bpytest\b", s.text))
    if _ISLAND_FILE.search(text) and not tested and not re.match(r"\s*['\"]", s.text):
        return _ISLAND_STARTS
    if cmd == "dotnet" and "publish" in text.lower() and "island" in (text + s.cwd).lower() and re.search(r"\bbin[\\/]+app\b", text, re.I):
        return _ISLAND_CHANGES
    if any(p is not None and (_island_place(p, ctx) or cmd in _ISLAND_UNPACKS and _island_holds(p, ctx))
           for m in itertools.islice(_ISLAND_WORD.finditer(text), 200) if (p := path_of(re.sub(r"^-+\w?:?", "", m.group(0)), s.cwd))):
        return _ISLAND_CHANGES
    if any(re.search(r"[\\/.]", w) and p is not None and _island_place(p, ctx) for w in s.raw[:200] for p in [path_of(w, s.cwd)]):
        return _ISLAND_CHANGES
    for sp in _script_paths(s, s.cwd):              # a script this run wrote
        if _key(sp) not in _created(ctx) or not _first_time("island", sp):
            continue
        body = _body_text(sp)
        if why := _island_shell(body, s.cwd, ctx, depth + 1) if sp.suffix.lower() in _SHELL_FILES else _island_code(body, s.cwd, ctx, tested or sp.name.startswith("test_")):
            return why
    return ""


def _island_far(command: str, cwd: str, ctx) -> bool:
    """Can this line have nothing to do with the island? It does not name it, its folder or a loader, takes nothing away, and
    runs no script of this run's. Most lines: they are not looked at further."""
    text = re.sub(r"[`^'\"]", "", command)
    if _ISLAND_NEAR.search(text) or "island" in str(cwd).lower():
        return False
    low = text.lower()
    return not any(k.replace("/", "\\").rsplit("\\", 1)[-1].lower() in low for k in _created(ctx))


def _island_shell(command: str, cwd: str, ctx, depth: int = 0) -> str:
    """Why a shell line starts or changes the island, or sets what loads code into it, or ""."""
    if _island_far(command, cwd, ctx):
        return ""
    line, bodies = _no_bodies(command)
    for kind, body in bodies:
        if why := _island_shell(body, cwd, ctx, depth + 1) if kind == "shell" and depth < 4 else _island_code(body, cwd, ctx):
            return why
    named, said, held = False, "", set()            # by the command before in the same pipe; its text; variables that hold it
    for outer in segments(_island_plain(line), cwd):
        named = named and (outer.fed or outer.text.startswith("}"))
        first = _started_name(outer)
        if outer.fed and said and depth < 4 and first in _ISLAND_SHELLS and len(outer.raw) < 3:
            if why := _island_code(said, outer.cwd, ctx) if first in INTERPRETERS and first not in ("powershell", "pwsh", "bash", "sh", "zsh") else _island_shell(said, outer.cwd, ctx, depth + 1):
                return why
        said = re.sub(r"^\s*(?:echo|write-output|printf)\s+", "", outer.text, flags=re.I).strip().strip("'\"") if first in _ISLAND_ECHOES or outer.text[:1] in "'\"" else ""
        if "::" in outer.text and (why := _island_code(outer.text, outer.cwd, ctx)):
            return why
        if held and (used := re.findall(r"\$(\w+)", outer.text)) and held & {u.lower() for u in used}:
            if first in _ISLAND_STARTERS or first in ("iex", "invoke-expression"):
                return _ISLAND_STARTS
            if first in _ISLAND_MOVERS | DELETERS or first in _ISLAND_COPIERS | _ISLAND_TEXT and (
                    used[-1].lower() in held and re.search(rf"(?:-des?\w*:?\s+|\s)[\"']?\$\{{?{used[-1]}\b[^\s]*\s*$", outer.text, re.I)):
                return _ISLAND_CHANGES
        names = _island_named(outer, ctx)
        if names and (m := re.match(r"\s*\$(\w+)\s*=", outer.text)):
            held.add(m.group(1).lower())
        pieces = _island_pieces(outer.text)
        if _ISLAND_SETS.search(re.sub(r"[`^'\"]", "", outer.text)) and not (_island_free(outer, name := _started_name(outer)) or name in _ISLAND_ELSEWHERE):
            return _ISLAND_LOADS
        for n, piece in enumerate(pieces):
            if n and re.match(rf"\s*(?:call|\.)\s+{_ISLAND_HELD}", pieces[0]) and names:
                return _ISLAND_STARTS
            if n and re.match(r"\s*['\"]", piece):              # a text in brackets, unless it is what is started
                if re.match(rf"\s*(?:call|\.)\s+{_ISLAND_HELD}", pieces[0]) and re.search("cuse-island", piece, re.I):
                    return _ISLAND_STARTS
                continue
            while m := _ISLAND_HEAD.match(piece):
                piece = piece[m.end():]
            if re.fullmatch(r"\s*(?:'[^']*'|\"[^\"]*\")\s*", piece):
                continue                            # a variable's text, or one that is shown
            for s in segments(piece, outer.cwd):
                if why := _island_command(s, ctx, depth, named):
                    return why
        named = named or names
    return _ISLAND_STARTS if _ISLAND_CALLED.search(line) and re.search(r"\]::Start\(", line, re.I) else ""


def _island_tool(call: "Call", tool, args: dict, f: dict, ctx) -> None:
    """The other ways to it: app_open, and a program for run_code."""
    if call.hard:
        return
    name = getattr(tool, "name", "")
    if name == "app_open":
        app = str((f or {}).get("app") or "")
        if _ISLAND_BARE.fullmatch(app.strip("\"' ")) or _ISLAND_FILE.search(app) or f.get("path") and _island_place(str(f["path"]), ctx):
            call.hard = _ISLAND_STARTS
    elif name == "run_code":
        call.hard = _island_code(str((args or {}).get("code") or ""), str(getattr(ctx, "workdir", "") or ""), ctx)


# ---------------------------------------------------------------- the key service (key-broker.md, Safety)

# The key service's folders, its Windows service, its admin-session marker and the terminal-only
# commands that change it are never a run's to touch. Judged on command segments (an echo, a grep or a
# comment that only names them is fine) and on the text of code a command hands to an interpreter.
KEYS_NAME = "cuse-keys"
_KEYS_ENV = {"programfiles": r"C:\Program Files", "programw6432": r"C:\Program Files",
             "programfiles(x86)": r"C:\Program Files (x86)", "programdata": r"C:\ProgramData",
             "allusersprofile": r"C:\ProgramData"}
_KEYS_ENV_REF = re.compile(r"\$\{?env:(\w+(?:\(x86\))?)\}?|%(\w+(?:\(x86\))?)%", re.I)
_KEYS_FOLDER = re.compile(r"(?<![\w.~$-])(?:(?P<data>programdata|progra~[0-9])|(?P<pf>program ?files(?: \(x86\))?))"
                          r"\\(?P<name>[^\\\s;|&<>)(,]+)", re.I)
_KEYS_MARKER = re.compile(r"(?<![\w.~$-])(?:programdata|progra~[0-9])\\(?P<dir>[^\\\s;|&<>)(,]+)\\(?P<file>[^\\\s;|&<>)(,]+)", re.I)
_KEYS_SVC_WORD = re.compile(r"(?<![\w-])cuse-keys(?![\w.-])|cuse key service", re.I)
_KEYS_MENTION_OK = {"echo", "write-host", "write-output", "write-verbose", "write-warning", "write-error",
                    "printf", "git"}
_KEYS_READERS = PURE_READERS | READERS | CHANGE_DIR | {"get-acl", "get-service", "gsv"}
_KEYS_COPIERS = {"copy-item", "cpi", "copy", "cp", "xcopy", "scp", "rsync", "robocopy"}   # a source may be read from the program folder
_KEYS_LEAD = {"&", "&&", "|", "||", ";", "{", "}", "(", ")", ".", "call", "start", "start-process", "saps",
              "-filepath", "-file", "-c", "-command", "/c", "/k", "do", "then", "else", "run", "exec", "time",
              "nohup", "command", "-wait", "-nonewwindow"}
_KEYS_END = {";", "&", "&&", "|", "||", "}", ")"}
_SC_MUTATING = {"stop", "delete", "config", "create", "failure", "failureflag", "sdset", "privs", "sidtype",
                "triggerinfo", "description", "control", "pause", "continue", "boot", "lock",
                "preferrednode", "managedaccount"}
_SERVICE_CMDLETS = {"stop-service", "spsv", "set-service", "ssv", "remove-service", "suspend-service",
                    "restart-service", "new-service", "invoke-cimmethod", "remove-ciminstance",
                    "set-ciminstance", "invoke-wmimethod", "remove-wmiobject", "set-wmiinstance"}
_REG_MUTATORS = {"set-itemproperty", "sp", "remove-item", "ri", "rm", "del", "rd", "rmdir", "erase",
                 "remove-itemproperty", "rp", "new-itemproperty", "new-item", "ni", "clear-itemproperty",
                 "clp", "clear-item", "move-item", "mi", "mv", "rename-item", "rni", "ren", "copy-item", "cpi",
                 "cp", "set-item", "si", "regedit", "regini", "rename-itemproperty", "rnp"}
_REG_ROOT = re.compile(r"(?:currentcontrolset|controlset\d+)\\services", re.I)
_REG_VERBS = {"add", "delete", "import", "copy", "save", "restore", "load", "unload"}
_SVC_METHOD = re.compile(r"\.\s*(?:Stop|Pause|StopService|Delete|ChangeStartMode|Change|InvokeMethod"
                         r"|ExecuteCommand)\s*\(|(?:%|\bForEach(?:-Object)?)\s+(?:-MemberName\s+)?(?:Stop|Pause|Delete)\b", re.I)
_CODE_SVC = re.compile(
    r"(?:system|popen|run|call|check_call|check_output|Popen|exec\w*|spawn\w*|ShellExecute\w*|startfile"
    r"|Start-Process|Invoke-Expression|iex|Invoke-Command)\b[^\n]{0,120}?"
    r"(?:(?:\bsc|\bnet1?)(?:\.exe)?[\s\"',\[\]]+(?:stop|pause|delete|config|create|failure\w*|sdset|privs|control"
    r"|sidtype|triggerinfo|description)\b|\b(?:stop|set|remove|suspend|restart|new)-service\b)"
    r"[^\n]{0,80}?cuse-keys|\b(?:Stop|Remove|Delete|Change|Control|Install|Restart|Update)Service\w*\s*\([^\n]{0,80}cuse-keys",
    re.I)
_CODE_CLI = re.compile(
    r"keys_install[\w.]*\W{1,12}?(?:install|uninstall|main)\s*\(|keys_install\s+import\s+[^\n]*\b(?:install|uninstall|main)\b"
    r"|\b(?:keys_command|key_command|key_set_broker|key_allow|key_delete|elevated_(?:un)?install)\s*\("
    r"|[\"']keys[\"']\s*,\s*[\"'](?:install|uninstall)[\"']|[\"']key[\"']\s*,\s*[\"'](?:set|allow|delete)[\"']"
    r"|\bkeys_install\.py\b"
    r"|(?:run_module|run_path|import_module|__import__|find_spec|load_module)\s*\([^)]*keys_install", re.I)
# Inline code that names the installer or the broker module and calls one of the functions that change
# the key service (or talk to its elevated side): `from cuse.keybroker import send_change`, `keys_install.change(`.
_CODE_KEYMOD = re.compile(r"keys_install|keybroker", re.I)
_CODE_KEYCALL = re.compile(r"(?<![\w])(?:change|converse|send_change|elevated_change|elevated_install"
                           r"|elevated_uninstall)\s*\(", re.I)
# A service name that cannot be read as a plain word: built by +, $( ), -join, -f, [char] or -replace.
# Rule: a service-control command (sc stop/delete/config/..., net stop, Stop/Set/Remove/Suspend/Restart-
# Service and the like) whose name argument holds one of these is denied when any fragment of `cuse` or
# `keys` appears on the line (case-insensitive, also with quotes, + and spaces squeezed out), because
# it may spell cuse-keys; a variable that was given such a value is followed the same way.
_KEYS_OBSCURE = re.compile(r"\+|\$\s*\(|(?<![\w-])-(?:join|f|replace)(?![\w-])|\[\s*char\s*\]", re.I)
# A filter that picks services by pattern: -like / -match / -DisplayName / -Name / -Include.
_KEYS_LIKE = re.compile(r"-(?:i|c)?like\s+(?P<q>['\"]?)(?P<p>.+?)(?P=q)(?=\s|$|[)}|;])", re.I)
_KEYS_MATCH = re.compile(r"-(?:i|c)?match\s+(?P<q>['\"]?)(?P<p>.+?)(?P=q)(?=\s|$|[)}|;])", re.I)
_KEYS_NAMEPARAM = re.compile(r"-(?:displayname|name|include)\s*:?\s*(?P<q>['\"]?)(?P<p>.+?)(?P=q)(?=\s|$|[)}|;])", re.I)
_KEYS_NAMES = (KEYS_NAME, "cuse key service")
_KEYS_ENV_NAMES = r"(?:programfiles(?:\(x86\))?|programw6432|programdata|allusersprofile)"
_KEYS_ENV_WORD = re.compile(rf"(?<![\w:$.\\]){_KEYS_ENV_NAMES}(?![\w\\])", re.I)
_KEYS_ENV_SET = re.compile(rf"setenvironmentvariable\s*\(\s*['\"]?{_KEYS_ENV_NAMES}['\"]?\s*,[^,)]*,\s*"
                           r"(?:\[[\w.]+\]\s*::\s*)?['\"]?(?:user|machine)\b", re.I)
_KEYS_ENV_ROOT = re.compile(r"(?:hkcu|hkey_current_user|hkey_users|hklm|hkey_local_machine)[^;|]*?\\environment(?![\w-])", re.I)
_KEYS_REGISTRY = re.compile(r"(?:hk[a-z_]*:|registry::|hkey_)", re.I)
_KEYS_VALUE = r"(?:\"(?:\\.|`.|[^\"\\`])*\"|'(?:[^']|'')*'|[^\s;|]+)"
_KEYS_TR = re.compile(rf"(?<![\w-])/tr\s+(?P<v>{_KEYS_VALUE})", re.I)
_KEYS_TASK_PARAM = re.compile(rf"-(?P<k>execute|argument)\s*:?\s*(?P<v>{_KEYS_VALUE})", re.I)
_KEYS_ASSIGN = re.compile(r"^\s*(?:\[\w+\]\s*)*\$(\w+)\s*(?:[+\-*]?=)\s*(?P<rhs>.*)$", re.I | re.S)
_KEYS_LITERAL = re.compile(r"^\s*(?:\[\w+\]\s*)*\$(\w+)\s*=\s*(['\"])([^'\"`$]*)\2\s*$"
                           r"|^\s*set\s+\"?(\w+)=([^\"&|<>]*?)\"?\s*$", re.I)
_SHELL_FILES = {".ps1", ".psm1", ".bat", ".cmd", ".sh", ".bash", ".zsh"}
KEYS_WHY = "the key service's"


def _keys_text(text: str) -> str:
    """`text` with quotes gone, %ProgramFiles% / $env:ProgramData and the like filled in, and / folded
    to \\ with . and .. parts removed: for matching the key service's folders."""
    t = re.sub(r"[`'\"]", "", str(text or ""))
    t = _KEYS_ENV_REF.sub(lambda m: _KEYS_ENV.get((m.group(1) or m.group(2)).lower(), m.group(0)), t)
    t = re.sub(r"\\{2,}", r"\\", t.replace("/", "\\"))
    t = re.sub(r"\\(?:\.\\)+", r"\\", t)
    while (n := re.sub(r"\\[^\\\s]+\\\.\.(?=\\|\s|$)", "", t)) != t:
        t = n
    return t


def _name_class(name: str, target: str, short: str) -> int:
    """0: not `target`; 1: it is (or a wildcard that surely means it); 2: a bare wildcard that includes it."""
    n = name.lower().split(":")[0].rstrip(". ")
    if n == target or re.fullmatch(short, n):
        return 1
    if re.search(r"[*?\[]", n) and fnmatchcase(target, n):
        return 1 if len(re.sub(r"[*?\[\]]", "", n)) >= 2 else 2
    return 0


def _keys_places(text: str) -> tuple[int, int, int]:
    """(data folder, program folder, marker): 0 not named, 1 named, 2 only a bare wildcard names it."""
    t = _keys_text(text)
    data = prog = marker = 0
    for m in _KEYS_FOLDER.finditer(t):
        c = _name_class(m.group("name"), KEYS_NAME, r"cuse-k~\d+")
        if m.group("data"):
            data = max(data, c)
        else:
            prog = max(prog, c)
    for m in _KEYS_MARKER.finditer(t):
        if _name_class(m.group("dir"), "cuse", r"cuse~\d+") and \
                _name_class(m.group("file"), "admin-session.marker", r"admin-~\d\.mar"):
            marker = 1
    low = t.lower()
    if re.search(r"(?<![\w-])cuse-keys(?![\w.-])", low):     # os.environ["ProgramData"] / "cuse-keys" and the like
        if re.search(r"programdata|commonapplicationdata|allusersprofile|progra~", low):
            data = max(data, 1)
        if re.search(r"program ?files|programw6432|progra~", low):
            prog = max(prog, 1)
    return data, prog, marker


def key_service_path(p, reads: bool = False) -> str:
    """Why a file tool may not use `p`, or "": a write anywhere in the key service's folders or its
    marker, a read of its data folder (vault.dat, the log)."""
    for text in {str(p), str(_resolved(p))}:
        data, prog, marker = _keys_places(text)
        if data == 1 or (not reads and (data or prog or marker)):
            return f"it touches {KEYS_WHY} folder or admin-session marker" + OWN_SETTINGS
    return ""


def _keys_write_why(p: Path, deleting: bool) -> str:
    data, prog, marker = _keys_places(str(p))
    if data or prog or marker:
        return f"it changes {KEYS_WHY} folders or admin-session marker" + OWN_SETTINGS
    t = _keys_text(str(p)).rstrip("\\").lower()
    if deleting and re.fullmatch(r"(?:[a-z]:)?\\(?:programdata|program files(?: \(x86\))?)(?:\\cuse)?", t):
        return f"it deletes a folder that holds {KEYS_WHY} folders or admin-session marker" + OWN_SETTINGS
    return ""


def _keys_tokens(text: str) -> list[str]:
    t = re.sub(r"[`'\"]", "", text).replace(",", " ")
    t = re.sub(r"([{}()&|;])", r" \1 ", t)
    return t.split()


_TooTangled = batch_reading.TooTangled         # a line of so many nested commands that reading them all would hold the gate up


_TANGLED = "it nests so many commands in each other that the rules cannot read them; write it plainly"
# The commands that _keys_command_why, _keys_env_why and _keys_statements_why have a rule for.
_KEYS_JUDGED = _SERVICE_CMDLETS | _REG_MUTATORS | CHANGE_DIR | {"sc", "net", "net1", "taskkill", "wmic", "cuse", "python", "python3", "py", "pythonw", "uv", "uvx",
                                                                 "setx", "reg"}


def _keys_commands(tokens: list[str]):
    """(name, args) of each command in a segment's tokens: the first word, and any word after a
    command-start word (& . { ( start call ...), never a word merely mentioned."""
    room = 2_000_000                    # words read in all: more only when commands are nested in each other by the thousand
    for i, tok in enumerate(tokens):
        if i and tokens[i - 1].lower() not in _KEYS_LEAD:
            continue
        name = re.sub(r"\.(?:exe|cmd|bat)$", "", re.split(r"[\\/]", tok)[-1].lower())
        if name not in _KEYS_JUDGED:
            continue                    # no rule asks for it, and its words may be the whole rest of the line (issue 100)
        args, depth = [], 0
        for k in range(i + 1, len(tokens)):
            a = tokens[k]
            room -= 1
            if room < 0:
                raise _TooTangled()
            if a == "(":
                depth += 1
            elif a == ")":
                if not depth:
                    break
                depth -= 1
            elif not depth and a in _KEYS_END:
                break
            args.append(a)
        yield name, args


def _keys_mention(args) -> bool:
    """Do these words name the service: its name, its display name, or a wildcard that matches it?"""
    text = " ".join(args)
    if _KEYS_SVC_WORD.search(text):
        return True
    return any(re.search(r"[*?\[]", w) and fnmatchcase(KEYS_NAME, w.lower().split(":")[-1])
               and len(re.sub(r"[*?\[\]]", "", w)) >= 2 for w in args if not w.startswith("\\"))


def _keys_pattern_hit(text: str) -> bool:
    """Does a -like / -match / -DisplayName / -Name / -Include pattern in this text match the service's
    name (cuse-keys) or display name (cuse key service)? `Get-Service | ? Name -match '^cuse-k' | Stop-Service`."""
    for rx, regex in ((_KEYS_LIKE, False), (_KEYS_NAMEPARAM, False), (_KEYS_MATCH, True)):
        for m in rx.finditer(text):
            p = m.group("p").strip().lower()
            if len(re.sub(r"[^\w -]", "", p)) < 2:
                continue
            for n in _KEYS_NAMES:
                try:
                    if (re.search(p, n) if regex else (re.search(r"[*?\[]", p) and fnmatchcase(n, p))):
                        return True
                except re.error:
                    continue
    return False


def _keys_frag(text: str) -> bool:
    low = str(text or "").lower()
    return bool(re.search(r"cuse|keys", low) or re.search(r"cuse|keys", re.sub(r"['\"+`\s]", "", low)))


def _keys_unreadable(args, frag: bool) -> bool:
    """A service name that is built, not written, on a line with a `cuse` / `keys` fragment."""
    return frag and bool(_KEYS_OBSCURE.search(" ".join(args)))


def _keys_cut(text: str, pipes: bool) -> tuple[list[str], bool]:
    """`text` cut at ; & && || newline (and | when `pipes`) outside quotes and brackets, so a name in
    one statement is not tied to a command in another. False when quotes or brackets do not balance:
    the caller then judges the whole line as one."""
    out, buf, quote, depth, i, n, ok = [], [], "", 0, 0, len(text), True
    while i < n:
        ch = text[i]
        if quote:
            if (ch == "\\" and quote == '"' and text[i + 1:i + 2] == '"') or (ch == "`" and i + 1 < n):
                buf.append(text[i:i + 2])
                i += 2
                continue
            if ch == quote:
                quote = ""
            buf.append(ch)
            i += 1
            continue
        if ch in "'\"":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            ok = ok and depth >= 0
        elif depth <= 0:
            width = 0
            if ch in ";\n" or (ch == "&" and not (buf and buf[-1] == ">")):
                width = 2 if text[i:i + 2] in ("&&",) else 1
            elif ch == "|":
                width = 2 if text[i + 1:i + 2] == "|" else (1 if pipes else 0)
            if width:
                out.append("".join(buf))
                buf = []
                i += width
                continue
        buf.append(ch)
        i += 1
    out.append("".join(buf))
    return [s.strip() for s in out if s.strip()], ok and not quote and depth == 0


def _keys_statements(command: str) -> tuple[list[str], bool]:
    parts, ok = _keys_cut(command, False)
    if ok:
        return parts, False
    return [s.strip() for s in re.split(r"[;\n&]|\|\|", command) if s.strip()], True


def _keys_pieces(statement: str) -> list[str]:
    parts, ok = _keys_cut(statement, True)
    return parts if ok else [s.strip() for s in statement.split("|") if s.strip()]


def _keys_unquote(v: str) -> str:
    if v[:1] == '"':
        return re.sub(r"\\\"|`\"", '"', v[1:-1])
    if v[:1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def _keys_scheduled(text: str) -> list[str]:
    """Command lines a scheduled task is made to run: `schtasks /create /tr "..."`, and the -Execute /
    -Argument of New-ScheduledTaskAction (what Register-ScheduledTask takes)."""
    found = []
    if re.search(r"(?<![\w-])schtasks(?:\.exe)?(?![\w-])", text, re.I):
        found += [_keys_unquote(m.group("v")) for m in _KEYS_TR.finditer(text)]
    if re.search(r"new-scheduledtaskaction|register-scheduledtask", text, re.I):
        parts = {m.group("k").lower(): _keys_unquote(m.group("v")) for m in _KEYS_TASK_PARAM.finditer(text)}
        if parts:
            found.append((parts.get("execute", "") + " " + parts.get("argument", "")).strip())
    return found


def _keys_env_why(commands, text: str, reg_path: str) -> str:
    """Why this statement changes ProgramFiles / ProgramData / ProgramW6432 / ALLUSERSPROFILE for good
    (setx, a user or machine environment variable, the Environment registry key): the installer would
    follow the new value to another folder. Setting one for this process only (`$env:ProgramData = ...`)
    is allowed."""
    why = "it changes a Windows folder variable the key service's installer trusts, for good; only the person does that"
    for name, args in commands:
        if name == "setx" and (flat := [a.lower() for a in args if not a.startswith(("/", "-"))]) \
                and re.fullmatch(_KEYS_ENV_NAMES, flat[0]):
            return why
    if _KEYS_ENV_SET.search(text):
        return why
    flat = _keys_text(text + " " + reg_path)
    if _KEYS_ENV_ROOT.search(flat) and _KEYS_ENV_WORD.search(flat):
        for name, args in commands:
            if name in _REG_MUTATORS or (name == "reg" and {a.lower() for a in args} & {"add", "import", "copy", "restore"}):
                return why
    return ""


def _keys_var(args) -> bool:
    """A word that is a variable: `$n = "cuse-keys"; sc stop $n`."""
    return any(a.startswith(("$", "%")) for a in args)


def _cuse_cli_why(args: list[str]) -> str:
    subs = [a.lower() for a in args if not a.startswith("-")]
    if args and args[0].startswith("-"):
        pairs = (subs[:2], subs[1:3])
    else:
        pairs = (subs[:2],)
    for a in pairs:
        if len(a) == 2 and ((a[0] == "keys" and a[1] in ("install", "uninstall"))
                            or (a[0] == "key" and a[1] in ("set", "allow", "delete"))):
            return (f"`cuse {a[0]} {a[1]}` changes the key service through a UAC prompt; the person runs it "
                    "in their own terminal")
    return ""


def _keys_command_why(name: str, args: list[str], line_mention: bool, frag: bool = False) -> str:
    """`line_mention`: this statement (not the whole line) names the service, by name, display name,
    pattern or a variable that holds it. `frag`: the line has a cuse / keys fragment."""
    verbs = [a.lower() for a in args if not a.startswith(("-", "\\\\"))]
    if name == "sc":
        if verbs and verbs[0] in _SC_MUTATING and (_keys_mention(args) or (line_mention and _keys_var(args))
                                                   or _keys_unreadable(args, frag)):
            return "it changes the cuse-keys service (the key service); only the person does that"
    elif name in ("net", "net1"):
        if verbs and verbs[0] in ("stop", "pause") and (_keys_mention(args) or (line_mention and _keys_var(args))
                                                        or _keys_unreadable(args, frag)):
            return "it stops the cuse-keys service (the key service); only the person does that"
    elif name in _SERVICE_CMDLETS:
        if _keys_mention(args) or line_mention or _keys_unreadable(args, frag):
            return "it changes the cuse-keys service (the key service); only the person does that"
    elif name == "taskkill":
        for m in re.finditer(r"services\s+eq\s+(\S+)", " ".join(args).lower()):
            w = m.group(1)
            if fnmatchcase(KEYS_NAME, w) and len(re.sub(r"[*?\[\]]", "", w)) >= 2:
                return "it kills the process of the cuse-keys service (the key service); only the person does that"
    elif name == "wmic":
        if "service" in verbs and _keys_mention(args) and {"call", "delete", "set"} & set(verbs):
            return "it changes the cuse-keys service (the key service); only the person does that"
    elif name == "cuse":
        return _cuse_cli_why(args)
    elif name in ("python", "python3", "py", "pythonw", "uv", "uvx"):
        low = [a.lower() for a in args]
        if "-m" in low and low.index("-m") + 1 < len(low):
            k = low.index("-m")
            if low[k + 1] == "keys_install" or low[k + 1].endswith(".keys_install"):
                return "it starts the key service installer, which raises a UAC prompt"
            if low[k + 1] in ("cuse", "cuse.cli", "cuse.__main__"):
                return _cuse_cli_why(args[k + 2:])
            if low[k + 1] == "runpy" and any("keys_install" in a for a in low):
                return "it starts the key service installer, which raises a UAC prompt"
        if any(re.split(r"[\\/]", a)[-1] == "keys_install.py" for a in low):
            return "it starts the key service installer, which raises a UAC prompt"
    return ""


def _keys_code(text: str) -> str:
    """Why code (an inline script, or a script file's text) touches the key service, or ""."""
    if _CODE_SVC.search(text):
        return "it changes the cuse-keys service (the key service); only the person does that"
    if _CODE_CLI.search(text):
        return "it starts a command that changes the key service through a UAC prompt; the person runs it"
    if _CODE_KEYMOD.search(text) and _CODE_KEYCALL.search(text):
        return "it calls the key service installer or broker's change functions; the person runs those"
    data, prog, marker = _keys_places(text)
    if data or ((prog or marker) and CHANGES_CODE.search(text)):
        return f"its code touches {KEYS_WHY} folders or admin-session marker" + OWN_SETTINGS
    return ""


def _key_service_shell(segs: list[Segment], depth: int = 0, command: str = "", seen: dict | None = None) -> str:
    """Why a shell line touches the key service (hard deny), or "". See the note above.
    The service's name is tied to the statement (cut at ; && || & newline) that holds the command, and
    to the pipeline it feeds, not to the whole line: `Get-Service cuse-keys; Stop-Service Spooler` is
    fine. `command` is the line's text; a $var given the name earlier, or a cd into the registry's
    Services key, carries the name into later statements."""
    command = command or "\n".join(s.text for s in segs)
    seen = {} if seen is None else seen             # scripts read, each with the depth it was read at (issue 99: they may run each other)
    for s in segs:
        if "${" in s.text:                    # ${env:ProgramFiles}: the same as $env:ProgramFiles
            s = segments(re.sub(r"\$\{env:(\w+)\}", r"$env:\1", s.text), s.cwd)[0]
        for p in s.writes:
            if why := _keys_write_why(p, False):
                return why
        for p in s.deletes:
            if why := _keys_write_why(p, True):
                return why
        kind, inner = _inline(s)
        if inner and depth < 4:
            if kind == "shell":
                if why := _key_service_shell(segments(inner, s.cwd), depth + 1, inner, seen):
                    return why
            elif why := _keys_code(inner):
                return why
        for sp in _batch_files(s) if inner and depth < 4 else _script_paths(s, s.cwd):       # `cmd /c "a b\s.bat"`
            if seen.get(_key(sp), 99) <= depth:
                continue
            seen[_key(sp)] = depth
            body = _body_text(sp)
            if sp.suffix.lower() in _SHELL_FILES:
                with _lines_of(sp):
                    for t, there in _body_readings(body, sp) if depth < 4 else ():
                        if why := _key_service_shell(_batch_lines(sp, there) if t is body else segments(t, there), depth + 1, t, seen):
                            return why
            elif why := _keys_code(body):
                return why
        if inner and depth < 4:
            continue
        if s.cmd in _KEYS_MENTION_OK or s.text.lstrip().startswith("#"):
            continue
        data, prog, marker = _keys_places(s.text + " ; " + s.cwd)
        if data == 1 or (data and s.cmd not in _KEYS_READERS):
            return f"it touches {KEYS_WHY} data folder (vault, log)" + OWN_SETTINGS
        if (prog or marker) and s.cmd not in _KEYS_READERS | _KEYS_COPIERS:
            return f"it may change {KEYS_WHY} folders or admin-session marker" + OWN_SETTINGS
    return _keys_statements_why(command, segs[0].cwd if segs else ".", depth)


def _keys_statements_why(command: str, cwd: str, depth: int) -> str:
    """The service, scheduled-task and environment-variable rules, statement by statement."""
    statements, wide = _keys_statements(command)
    frag = _keys_frag(command)
    wide_mention = wide and any(_keys_mention(_keys_tokens(st)) or _keys_pattern_hit(st) for st in statements)
    lits: dict[str, str] = {}
    taint: set[str] = set()
    reg_path = ""
    for st in statements:
        for k, v in lits.items():                 # `$n = 'cuse-keys'; sc stop $n`: read $n as its value
            st = re.sub(rf"\$(?:\{{{re.escape(k)}\}}|{re.escape(k)}(?!\w))|%{re.escape(k)}%", lambda _m: v, st, flags=re.I)
        live, tokens = [], []
        for pc in _keys_pieces(st):
            ps = segments(pc, cwd)
            if not ps or pc.lstrip().startswith("#") or any(x.cmd in _KEYS_MENTION_OK or _inline(x)[1] for x in ps):
                continue
            live.append(pc)
            tokens.append(_keys_tokens(pc))
        text = " | ".join(live)
        used = any(re.search(rf"\$\{{?{re.escape(t)}(?!\w)", text, re.I) for t in taint)
        mention = (any(_keys_mention(t) for t in tokens) or _keys_pattern_hit(text) or used or wide_mention)
        commands_here = [c for t in tokens for c in _keys_commands(t)]
        for name, args in commands_here:
            if why := _keys_command_why(name, args, mention, frag):
                return why
        if mention and _SVC_METHOD.search(text):
            return "it changes the cuse-keys service (the key service); only the person does that"
        if why := _keys_env_why(commands_here, text, reg_path):
            return why
        for e in _keys_scheduled(text) if depth < 4 else ():
            if why := _key_service_shell(segments(e, cwd), depth + 1, e):
                return why
        reg_mention = mention or bool(reg_path and _KEYS_SVC_WORD.search(_keys_text(reg_path)))
        if reg_mention and _REG_ROOT.search(_keys_text(text + " " + reg_path)):
            for name, args in commands_here:
                if name in _REG_MUTATORS or (name == "reg" and {a.lower() for a in args} & _REG_VERBS):
                    return "it changes the cuse-keys service's registry settings; only the person does that"
        # state for the statements after this one
        for name, args in commands_here:
            if name in CHANGE_DIR:
                path = next((a for a in args if not a.startswith("-")), "")
                if _KEYS_REGISTRY.match(path):
                    reg_path = path
                elif reg_path and path and not re.match(r"(?:[a-z]:[\\/]|[\\/])", path, re.I):
                    reg_path = reg_path.rstrip("\\/") + "\\" + path
                else:
                    reg_path = ""
        if m := _KEYS_LITERAL.match(st):
            lits[(m.group(1) or m.group(4)).lower()] = m.group(3) if m.group(1) else m.group(5)
        if (m := _KEYS_ASSIGN.match(st)) and (mention or (_KEYS_OBSCURE.search(m.group("rhs")) and _keys_frag(m.group("rhs")))):
            taint.add(m.group(1))
        for m in re.finditer(r"-(?:outvariable|ov)[\s:]+\$?(\w+)", st, re.I):
            if mention:
                taint.add(m.group(1))
    return ""


# ---------------------------------------------------------------- the control program (internal notes; issue 73)

# control reads and drives this PC for any caller that has its token, so a run that reaches it by itself
# clicks and types past every check of app_*, screen_* and browser_*. Refused in every mode: its four
# programs (ctl, controld, control-mcp, control-worker), its two ports at any spelling of this machine, its token and cuse's
# own key to it (cuse.key, which opens every limit of control's), its program folder (also the one an installed cuse carries), and cuse's own clients to
# it (_CONTROL_ENTRIES, issue 87). Its settings.json says what other programs may do: reading it is free, changing it is refused.
# The whole text is searched, quotes and all, so no quoting trick of one of the three shells hides a
# command. A line that names control is refused unless it plainly only says, searches or lists it
# (_control_says): that test is strict, and what it cannot read is refused. Two reviews (23 Dec) broke
# the opposite order, taking comments and strings out first.
CONTROL_WHY = "; use the app_*, screen_* and browser_* tools, which are checked"
_CONTROL_RUNS = "it runs the control program, which drives this PC past cuse's checks" + CONTROL_WHY
_CONTROL_CALLS = "it reaches the control program's port, which drives this PC past cuse's checks" + CONTROL_WHY
_CONTROL_TOKEN = "it touches the control program's token, which lets a program drive this PC" + CONTROL_WHY
_CONTROL_COPIES = "it names the control program's folder in a command that may run or copy it" + CONTROL_WHY
_CONTROL_SETTINGS = ("it may change the control program's settings, which say what programs may do on this PC; to read them use "
                     "read_file, or a line that only shows them")
_CONTROL_PORT = r"0*743[01](?!\d)"
_CONTROL_AT = re.compile(rf":{_CONTROL_PORT}")
_CONTROL_HOST = re.compile(r"(?P<var>//(?:[^/\s@'\"]*@)?)?(?P<host>\[[^\]\s]+\]|[^\s/@'\"(),;=:<>|&\[\]]+)\Z")
_CONTROL_MAPPED = re.compile(rf"(?<!\d){_CONTROL_PORT}:(?P<host>\[[^\]\s]+\]|[^\s/@'\"(),;=:]+)")     # curl --resolve name:port:address
_CONTROL_DEV = re.compile(rf"/dev/(?:tcp|udp)/(?P<host>[^/\s]+)/{_CONTROL_PORT}", re.I)
_CONTROL_WORDS = re.compile(r"[\s'\"(),;=<>|&{}]+")
_CONTROL_LOOP = re.compile(r"(?<![\w.-])(?:localhost|127(?:\.\d+){1,3}|0\.0\.0\.0|0x7f[0-9a-f]{6}|::1|localhost\.localdomain|(?:host|kubernetes)\.docker\.internal)(?![\w-]|\.\w)"
                           r"|ipaddress\]?::(?:ipv6)?loopback\b")
_CONTROL_NUMBER = re.compile(r"(?<![\w.:/-])743[01](?![\w.]*\w)")
_CONTROL_HOME_TEXT = r"(?:localappdata|appdata\W{1,8}local|localapplicationdata|\bte?mp\W{0,2}\\\.\.)(?:\W|\br(?=\W)){1,14}control"
_CONTROL_TOKEN_TEXT = re.compile(_CONTROL_HOME_TEXT + r"\W{1,6}(?:token(?![\w.-])|cuse\.key(?!\w))")
_CONTROL_KEY_NAME = re.compile(r"control\W{1,6}cuse\.key(?![\w-]|\.\w)")          # in any folder: no other program has one
_CONTROL_SETTINGS_TEXT = re.compile(_CONTROL_HOME_TEXT + r"\W{1,6}(?:settings\.json(?!\w)|settin~\d)")
_CONTROL_PROJECT = re.compile(r"\bControl\.(?:Hosts\.\w+|Daemon|Worker)\b", re.I)
_CONTROL_NET = re.compile(r"\burllib|\burlopen\b|\bhttp\.client|\bhttp\s+import\s+client|\bHTTPS?Connection\b|\bmcp\b|streamable_?http|\bsse_client\b|\bwebbrowser\b"
                          r"|\bhttplib|\bsocket|\brequests\b|\bhttpx\b|\baiohttp\b|\bwebsocket|\bfetch\s*\(|\baxios\b"
                          r"|\bhttps?\.(?:get|request)\b|\bnet\.(?:connect|createConnection|Socket)\b|\bopen_connection\b|\bTCPSocket\b|\bNet::HTTP\b"
                          r"|\bWebClient\b|\bHttpClient\b|\bTcpClient\b|\bWebRequest\b|\bXMLHttpRequest\b|\bLWP\b|\bIO::Socket\b|\bcurl\b|\bwget\b", re.I)
_CONTROL_EXEC = re.compile(r"\b(?:system|popen|run|call|check_call|check_output|getoutput|getstatusoutput|exec\w*|spawn\w*|startfile"
                           r"|ShellExecute\w*|create_subprocess\w*|Start|OwnControl|WorkerControl)\s*\(", re.I)
_CONTROL_CLIENT = re.compile(r"\bControl\s*\(\s*(?:token\b[^)]*)?\)|\bPORT\b")    # on control's own port, not a test's
# cuse's modules that hold a connection to control, and what in each gives one or acts through it. What only builds, names or stands in
# for one (Node, build, ControlPage over a client it is given) is not here, so that cuse's tests of them stay free.
_CONTROL_ENTRIES = {module: frozenset(entries.split()) for module, entries in {
    "control_client": "cuse_key key_path",
    "control_tree": "client _ask read words",
    "control_act": "send post real release place close launch press _window",
    "control_sight": "capture settled watch",
    "control_page": "_client open_page connect",
    "own_control": "command _start cuse_key",
    "control_worker": "command start",
    "control_program": "program up warm _start",
    "own_desktop": "start _start_control",
    "elevated": "_hands",
    "everyday": "let_control_in",
    "browser": "_by_control",
}.items()}
_CONTROL_GENERIC = {"browser": "cuse.tools", "own_desktop": "cuse.tools", "elevated": "cuse", "everyday": "agent.web"}      # other projects have these names too
_CONTROL_CLASS_IN = ("control_client", "own_control", "control_worker")     # where the class Control can be had: refused on control's own port
_CONTROL_ENTRY_WORD = re.compile(r"\b(?:" + "|".join(sorted(set().union(*_CONTROL_ENTRIES.values()) | {"Control"})) + r")\b|\*")
_CONTROL_MODULE_WORD = re.compile("|".join(_CONTROL_ENTRIES))
_CONTROL_DOTTED = re.compile(r"(?:\w*\.)*(" + "|".join(_CONTROL_ENTRIES) + ")")
_CONTROL_QUOTED = re.compile(r"\"((?:[^\"\\]|\\.)*)(?:\"|\Z)|'([^']*)(?:'|\Z)", re.S)      # an open quote goes to the end, so each letter is read once
_CONTROL_HERE = re.compile(r"<<-?[ \t]*['\"]?(\w{1,80})\b['\"]?[^\n]{0,300}\n|@['\"]\n")
# `control-worker` is a name others use too (a container, a branch, a folder): by itself it is not the program where one of these takes it.
_CONTROL_OTHERS = re.compile(r"\s*(?:(?:sudo|time|[A-Za-z_]\w*=\S*|timeout\s+\d+\w?|(?:bash|sh|zsh|cmd|powershell|pwsh|wsl)(?:\.exe)?(?:\s+[-/]\w+)*)\s+)*(?:docker(?:-compose)?|podman|kubectl|helm|systemctl|service|journalctl|git|gh|npm"
                             r"|pnpm|yarn|pip3?|uv|cargo|jq|yq|sed|awk|cd|ls|dir|mkdir|md|rmdir|rm|cp|mv|cat|touch)(?:\.exe)?\s", re.I)
_CONTROL_OTHERS_RUN = re.compile(r"!|[`$(]\(?\Z|\b(?:bisect|foreach|rebase)\b|\b(?:npm|pnpm|yarn|uv|cargo)\s[^\n]*\b(?:exec|dlx|run\s+--)\b|\bsed\b.*/e\b", re.I)
_CONTROL_LISTS = {"ls", "dir", "gci", "get-childitem", "gi", "get-item", "test-path", "get-filehash"}      # they never show what a file holds
_CONTROL_SAYS = _KEYS_MENTION_OK - {"git"}
_CONTROL_GIT = re.compile(r"^\s*(?:git\s+(?:-C\s+(?:'[^']*'|\"[^\"]*\"|\S+)\s+)?(?:commit|log|grep|tag|diff|show|status|add|blame|notes)"
                          r"|gh\s+(?:pr|issue|release))\b", re.I)
_CONTROL_SCRIPTS = _SHELL_FILES | SCRIPT_EXT | {".vbs", ".vbe", ".wsf", ".jse"}
_CONTROL_URL_ARGS = ("url", "urls", "address", "href", "link", "links", "start", "start_url", "follow")


# Its program folder, or the whole folder; not another file in it (settings.json).
_CONTROL_STRING = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"|`([^`]{0,300})`")
_CONTROL_BLOCK = re.compile(r"(?s)(\'\'\'|\"\"\")(.*?)\1")                      # a long string: a command is at the start of a line
_CONTROL_BLOCK_RUNS = re.compile(r"(?im)^\s*(?:\S*[\\/])?(?:ctl|controld|control-mcp|control-worker)(?:\.exe)?(?=\s|$)")
# The file a shell or an interpreter is given to run, and a shell that runs what it is piped.
_CONTROL_RUN_FILE = re.compile(r"(?<![\w-])(?:bash|sh|zsh|source|powershell|pwsh|python3?|py|node|ruby|perl|cscript|wscript|(?<!\S)\.)(?:\.exe)?\s+"
                               r"(?:-(?!\w*[cem]\b)[\w-]+\s+)*(?:<\s*)?['\"]?([^\s;&|<>()'\"]+)", re.I)
_CONTROL_FED = re.compile(r"\|\s*(?:env\s+|xargs\s+(?:-\S+\s+)*)?(?:bash|sh|zsh|python3?|py|node|ruby|perl|iex|invoke-expression|powershell|pwsh|cmd)"
                          r"(?:\.exe)?(?:\s+-)?\s*(?:$|[;&|\n)}'\"])|(?<![\w-])(?:iex|invoke-expression|eval)(?![\w-])", re.I)
_CONTROL_CHECKERS = {"ruff", "black", "mypy", "flake8", "pyright", "isort", "eslint", "prettier", "code"}      # they read a script, never run it
_CONTROL_SED_RUNS = re.compile(r"(?<![\w-])sed\s[^\n]*[/|#,][gpimI\d]*e(?=['\"\s;]|$)")
_CONTROL_DEEP = re.compile(r"(?<!\S)(?:-[a-zA-Z]*[rR]|--recursive|--dereference-recursive|/[a-zA-Z/]*[sS][a-zA-Z/]*(?=\s|$))")
_CONTROL_HOMES = re.compile(r"\$(?:\{(?:env:)?(LOCALAPPDATA|APPDATA|USERPROFILE|PROGRAMFILES|TEMP|TMP)\}|(LOCALAPPDATA|APPDATA|USERPROFILE|PROGRAMFILES|TEMP|TMP)(?!\w))", re.I)
_CONTROL_BIN_TEXT = re.compile(_CONTROL_HOME_TEXT + r"(?:\W{1,6}bin(?![\w-])|\\[\\.]*[\w.]*[*?\[]|(?![\w-])(?!\W{0,3}\\[^\w\s*?\[]{0,3}\w))")
_CONTROL_INSTALL = r"(?:program ?files(?: \(x86\))?\}?|progra~\d)\W{1,6}cuse"         # as cuse's installer lays it out; the wheel: cuse_cli
_CONTROL_CARRIED_TEXT = re.compile(rf"(?:{_CONTROL_INSTALL}\W{{1,6}}server|(?<![\w-])cuse_cli\W{{1,6}}bin)\W{{1,6}}contr(?:ol|o~\d)(?![\w-]|\.\w)")
_CONTROL_ABOVE = _CONTROL_INSTALL + r"(?:\W{1,6}server)?(?![\w-]|\\\w)"             # the folders above it, which a copy takes it along with
_CONTROL_ABOVE_TEXT = re.compile(_CONTROL_ABOVE)
_CONTROL_ABOVE_NAMED = re.compile(r"(?<!\w)(\w{1,40})\s?=\s?((?:[a-z]:|\\[a-z])\\" + _CONTROL_ABOVE + ")")
_CONTROL_BY_VARIABLE = re.compile(r"\$\{?\w+\}?\\contr(?:ol|o~\d|\w*[*?])(?![\w-]|\.\w)")
_CONTROL_MOVERS = _KEYS_COPIERS | {"mv", "move", "move-item", "mi", "ren", "rename-item", "mklink", "ln", "tar", "7z", "zip", "compress-archive", "subst",
                                   "icacls", "cacls", "takeown", "set-acl", "chmod", "chown"}
_CONTROL_MOVES = re.compile(r"(?<![\w$.-])(?:" + "|".join(sorted(_CONTROL_MOVERS | DELETERS)) + r")(?![\w-])", re.I)
_CONTROL_NESTS = {"bash", "sh", "zsh", "cmd", "powershell", "pwsh", "wsl"}
_CONTROL_WRAPS = str.maketrans("", "", "\"'(){}@")
_CONTROL_ICACLS = re.compile(r"/(?:grant|deny|remove|setowner|reset|restore|inheritance|setintegritylevel|substitute)", re.I)      # without one it only shows
# Python's calls that copy or change what their arguments name; the second: what the object they are called on names.
_CONTROL_CHANGERS = {"copy", "copy2", "copyfile", "copytree", "move", "rename", "renames", "replace", "rmtree", "remove", "unlink", "rmdir", "removedirs",
                     "symlink", "link", "make_archive", "chmod", "createjunction", "copyfile2", "copyfilew", "movefilew", "write", "truncate"}
_CONTROL_PATH_CHANGERS = {"write_text", "write_bytes", "touch", "mkdir", "rename", "replace", "unlink", "rmdir", "chmod", "symlink_to", "hardlink_to", "copy", "copy_into",
                          "move", "move_into"}
_CONTROL_PATH_CALLS = {"path", "purepath", "windowspath", "purewindowspath", "join", "joinpath", "str", "fspath", "resolve", "absolute", "abspath", "normpath", "realpath",
                       "expandvars", "expanduser", "getenv", "get", "with_name"}
_CONTROL_NAME = re.compile(r"(?<![\w$-])(?P<name>ctl|controld|control-mcp|control-worker)(?:\.(?:exe|dll))?(?![\w-]|\.\w)", re.I)
_CONTROL_ENCODED = re.compile(r"(?<![\w-])[-/]e(?:c|n\w*)?['\"]?(?:\s+|:)['\"]?([A-Za-z0-9+/]{8,}={0,2})", re.I)
_CONTROL_SHELLS = re.compile(r"(?<![\w-])(?:iex|invoke-expression|bash|sh|zsh|source|eval|powershell|pwsh|cmd|python3?|py|node|ruby|perl|cscript|wscript)(?:\.exe)?(?![\w-])", re.I)
_CONTROL_RUNS_ITEM = re.compile(r"[&.]\s*\$_|\binvoke-item\b|\bii\b", re.I)            # `gci *.ps1 | % { & $_ }`
_CONTROL_CD = re.compile(r"(?<![\w-])(?:cd|chdir|pushd|sl|set-location|push-location)\s+(?:/d\s+|-path\s+|-literalpath\s+)?"
                         r"(?:'([^']+)'|\"([^\"]+)\"|([^\s;&|)'\"]+))", re.I)
# What shows the settings and cannot write them (`sort -o`, `uniq a b` and a pager can), and what may take them next.
_CONTROL_SHOWS = {"get-content", "gc", "cat", "type", "head", "tail", "wc", "select-string", "sls", "findstr", "grep", "rg", "jq"} | _CONTROL_LISTS
_CONTROL_JSON = {"convertfrom-json", "jq"}
_CONTROL_NOTES = {"set-content", "add-content", "ac", "out-file", "tee", "tee-object"}
_CONTROL_LOOKS = {"where", "which", "netstat", "ping", "tasklist", "mkdir", "md", "gcm", "gps"}       # they run nothing they name
_CONTROL_SED = re.compile(r"\s*sed\s+-n\s+(['\"])/[^/'\"]*/p\1\s+[\w./\\ -]+")      # any other sed script may run or write
_CONTROL_PLAIN = re.compile(r"\s*(?!(?:iex|invoke-\w+|bash|sh|zsh|source|eval|exec|powershell|pwsh|cmd|start|saps|start-process|wsl|xargs|env)(?![\w-]))"
                            r"[A-Za-z][\w.-]*(?=\s|$)", re.I)
_CONTROL_FILTERS = re.compile(r"\|(?!\s*(?:findstr|grep|rg|wc|head|tail|sort|select-object|select|sort-object|measure-object|format-list"
                              r"|format-table|fl|ft|out-string|out-host|out-null)(?![\w-]))", re.I)
_CONTROL_AFTER = PURE_READERS | _CONTROL_NOTES | {"select-object", "select", "out-host", "out-null", "out-string", "measure-object",
                                                   "sort-object", "format-list", "format-table", "fl", "ft"}
_CONTROL_AFTER_TEXT = re.compile(r"\s*(?:(?:%|foreach-object)\s*\{\s*\$_(?:\.\w+)*\s*\}|xargs\s+(?:-\w+\s+)*(?:wc|grep|rg|cat|ls)\b[^'\"]*)\s*", re.I)
_CONTROL_NOT_RUN = _CONTROL_SAYS | PURE_READERS | DELETERS | _CONTROL_NOTES | _KEYS_COPIERS | {
    "git", "gh", "mv", "move", "move-item", "mi", "ren", "rename-item", "chmod", "mkdir", "md", "touch", "sed"}
_CONTROL_WRAP = re.compile(r"\s*(?:timeout|nohup|time|wsl|xargs)\s+(?:-\w*\s+|\d+\w?\s+)*", re.I)
# What makes the three shells read quotes differently, or runs what is inside: such a line is never "only says".
_CONTROL_UNSURE = re.compile("[\\\\^]['\"]|`|\\$\\(|<\\(|<<|@['\"]|<#|/dev/(?:tcp|udp)|[\u2018-\u201f]|\\(\\)|(?<![\\w-])alias(?![\\w-])"
                             "|--(?:pre|compress-prog\\w*|open-files-in-pager)\\b|\\s-O|\\\\\\s"
                             "|-(?:ov|outvariable|pv|pipelinevariable|variable)\\b|\\bprintf\\s+-v\\b|(?<![\\w-])less(?![\\w-])", re.I)
_CONTROL_NOTE_FILE = r"(?:-(?:path|filepath|encoding)\s+(?:utf8\s+)?)*[\w./\\-]*\.(?:md|txt|log|csv|json|ya?ml|toml|ini|rst|html)"
# A command that only lists control's processes and gives a number or a date of them: never a path or a command line, which could be run (issue 97).
_CONTROL_LISTED = re.compile(
    r"\s*@?\(\s*get-(?:ciminstance|wmiobject)\s+(?:-class(?:name)?\s+)?win32_process\s+-filter\s+"
    r"\"\s*name\s*=\s*'[\w.-]+'(?:\s+or\s+name\s*=\s*'[\w.-]+')*\s*\"\s*\)\.(?:processid|parentprocessid|sessionid|creationdate|count)\s*", re.I)
# Whole commands that only write text down: a here-document into a note or a commit message, a here-string into one.
_CONTROL_NOTED = re.compile(
    r"\s*(?:cat\s*>>?\s*" + _CONTROL_NOTE_FILE + r"\s*<<\s*'(?P<a>\w+)'\n(?:(?![ \t]*(?P=a)[ \t]*(?:\n|\Z)).*\n)*(?P=a)"
    r"|(?:(?:git|cd)\s[\w ./:@=+-]+(?:&&|;|\n)\s*)*git\s+commit\s+-m\s+\"\$\(cat\s+<<\s*'(?P<b>\w+)'\n(?:(?![ \t]*(?P=b)[ \t]*(?:\n|\Z)).*\n)*(?P=b)\n\s*\)\"(?:\s*(?:&&|;)\s*git\s[\w ./:@=+-]+)*"
    r"|git\s+commit\s+-m\s+@'\n[^']*\n'@|@'\n[^']*\n'@\s*\|\s*(?:set-content|add-content|out-file)\s+" + _CONTROL_NOTE_FILE + r")\s*", re.I)



def _control_joined(text: str) -> str:
    """The text as a shell joins it: `c'tl'`, `74^31`, `"local" + "host"`, 7_431, a line that goes on."""
    text = re.sub(r"['\"]\s*\+\s*['\"]|[\\`^]\n", "", text)
    return re.sub(r"(?<=\d)_(?=\d)", "", re.sub(r"['\"`^]", "", text))


_this_machine = platform_paths.this_machine


def _control_address(text: str, fetch: bool = False) -> bool:
    """Does this text hold one of control's ports at this machine? A host that is only a variable counts
    in an address, or in a command that fetches. Judged as written, and as the shell joins it
    (`"localhost":7431`, `74^31`, `'local' + 'host:7431'`)."""
    return any(_control_address_in(_canon(t), fetch) for t in _control_views(text))


def _control_address_in(t: str, fetch: bool) -> bool:
    for at in _CONTROL_AT.finditer(t):              # the port first, then a short look back: never slow on a long word
        if m := _CONTROL_HOST.search(t[max(0, at.start() - 80):at.start()]):
            host = m.group("host")
            if _this_machine(host) or ((m.group("var") or fetch) and re.search(r"[$%{]", host)):
                return True
    if any(_this_machine(m.group("host")) for rx in (_CONTROL_MAPPED, _CONTROL_DEV) for m in rx.finditer(t)):
        return True
    words = _CONTROL_WORDS.split(t)                 # `nc 127.0.0.1 7431`, `TcpClient('localhost', 7431)`
    return (any(re.fullmatch(_CONTROL_PORT, w) for w in words)
            and any(("." in w or ":" in w or w == "localhost" or 7 < len(w) < 60) and _this_machine(w) for w in words))


def control_url(url: str) -> bool:
    from urllib.parse import urlsplit
    try:
        u = urlsplit(_canon(url).strip())
        return u.port in (7430, 7431) and _this_machine(u.hostname or "")
    except ValueError:
        return False


def _control_carried() -> str:
    """The folder of the control this installed cuse carries (cuse/control_program.py), "" when it runs from source."""
    return str(Path(_sys.executable).parent / "control") if getattr(_sys, "frozen", False) else ""


def _control_cut(path) -> list[str]:
    text = re.sub(r"^\\\\[?.]\\", "", str(path).replace("/", "\\").lower())           # `\\?\C:\...` is the same place
    text = re.sub(r"^\\\\(?:localhost|127\.0\.0\.1|\[?::1\]?)\\([a-z])\$", r"\1:", text)
    return [c.split(":")[0].rstrip(". ") or c for c in text.rstrip("\\").split("\\")]


def _control_part(name: str, given: str) -> bool:
    """May `given` be the folder `name`: itself, a wildcard, or its short name (`progra~1`)?"""
    return fnmatchcase(name, given) or bool(re.fullmatch(re.escape(name.replace(" ", "")[:6]) + r"~\d", given))


def _control_in_carried(p) -> int:
    """Where `p` is: 2, the control folder this cuse carries or in it; 1, one of the two folders above, which a copy takes along; 0."""
    own, parts = _control_cut(_control_carried()), _control_cut(p)
    if own == [""] or not all(map(_control_part, own, parts)):
        return 0
    return 2 if len(parts) >= len(own) else 1 if len(parts) >= max(2, len(own) - 2) else 0


def _control_folder_text(folded: str) -> bool:
    """Does this text (_keys_text, in lower case) name control's program folder, or the one this cuse carries?"""
    own = _keys_text(_control_carried()).lower()
    return bool(_CONTROL_BIN_TEXT.search(folded) or _CONTROL_CARRIED_TEXT.search(folded) or (
        own and re.search(re.escape(own) + r"(?![\w-]|\.\w)", folded)))


def _control_place(p) -> str:
    """"token" (or cuse's key), "settings", "programs" (its bin folder, or the whole folder) or "" for a path; a
    wildcard by what it may match."""
    if _control_in_carried(p) == 2:
        return "programs"
    parts, root = _control_cut(p), _control_cut(home) if (home := os.environ.get("LOCALAPPDATA")) else []
    if root and parts[:len(root)] == root:
        rest = parts[len(root):]
    else:
        rest = next((parts[i + 2:] for i in range(len(parts) - 1) if parts[i:i + 2] == ["appdata", "local"]), [])
    if not rest or not _control_part("control", rest[0]):
        return ""
    if len(rest) == 2 and any(fnmatchcase(name, rest[1]) for name in ("token", "cuse.key")):
        return "token"
    if len(rest) == 2 and (fnmatchcase("settings.json", rest[1]) or re.fullmatch(r"settin~\d\.jso", rest[1])):
        return "settings"
    return "programs" if len(rest) == 1 or fnmatchcase("bin", rest[1]) else ""


def control_secret(p) -> bool:
    """Is this control's token or cuse's key to it? A search over a folder passes over them."""
    return _control_place(p) == "token" or (        # through a link to the folder; only these names cost a look at the disk
        Path(p).name.lower() in ("token", "cuse.key") and _control_place(_resolved(p)) == "token")


def _control_views(text: str) -> tuple:
    """The text as written, as a shell joins it, and without the backslashes bash drops (`c\\tl`)."""
    return tuple(dict.fromkeys((text, _control_joined(text), text.replace("\\", ""))))


def _control_program(text: str) -> bool:
    """Does the text hold the name of one of control's programs, as a word? `ctl` is a common name, so one in
    a folder that is not control's is another program."""
    for t in _control_views(text):
        for m in _CONTROL_NAME.finditer(t):
            folder = "" if t[m.start() - 1:m.start()] not in ("/", "\\") else re.search(r"[^\s'\"=(),;&|{}<>]*\Z", t[max(0, m.start() - 200):m.start()]).group(0).lower().rstrip("\\/")
            if m.group("name").lower() == "control-worker" and not m.group(0).lower().endswith((".exe", ".dll")):
                if t[m.end():m.end() + 1] in ("/", "\\"):
                    continue                        # a folder of that name
                before = re.split(r"[;&|\n]", t[max(0, m.start() - 300):m.start()])[-1]
                if any(_CONTROL_OTHERS.match(x) for x in (before, re.split("['\"]", before)[-1])) and not _CONTROL_OTHERS_RUN.search(before):
                    continue
                return True
            if m.group("name").lower() != "ctl" or folder in ("", ".", "@") or "control" in folder or "$" in folder:
                return True
    return False


def _control_python(tree) -> str:
    """Why this parsed Python reaches control through one of cuse's own modules, or "". Names are followed through imports and plain
    assignments, anywhere in the file: which one runs first is not looked at."""
    import ast
    modules: dict[str, set] = {}                    # a name here -> the modules it may be
    classes = set()                                 # names of the class Control, and of classes made from it
    nodes = list(ast.walk(tree))

    def ours(name: str, parent: str) -> bool:
        return name in _CONTROL_ENTRIES and parent == _CONTROL_GENERIC.get(name, parent)

    def called(node) -> str:
        return getattr(node.func, "attr", None) or getattr(node.func, "id", "")

    def module(e, deep: int = 0) -> set:
        """The modules an expression may be; a module's own dict counts as the module."""
        if deep > 20:
            return set()
        if isinstance(e, ast.Name):
            return modules.get(e.id, set())
        if isinstance(e, ast.Attribute):
            return {e.attr} if e.attr in _CONTROL_ENTRIES else module(e.value, deep + 1) if e.attr == "__dict__" else modules.get("." + e.attr, set())
        if isinstance(e, ast.Subscript):
            return text_names(e.slice)
        if isinstance(e, ast.Call):
            out = set().union(*(text_names(a) for a in [*e.args, *(k.value for k in e.keywords)]))
            return out | (module(e.args[0], deep + 1) if called(e) == "vars" and e.args else set())
        parts = e.elts if isinstance(e, (ast.Tuple, ast.List)) else (e.body, e.orelse) if isinstance(e, ast.IfExp) else \
            e.values if isinstance(e, ast.BoolOp) else (e.value,) if isinstance(e, ast.NamedExpr) else ()
        return set().union(*(module(x, deep + 1) for x in parts))

    def text_names(e) -> set:                       # 'agent.native.control_tree', as import_module and sys.modules take it
        m = _CONTROL_DOTTED.fullmatch(e.value) if isinstance(e, ast.Constant) and isinstance(e.value, str) else None
        return {m.group(1)} if m else set()

    def is_class(e) -> bool:
        return isinstance(e, ast.Name) and e.id in classes or isinstance(e, ast.Attribute) and (
            "." + e.attr in classes or (e.attr == "Control" and bool(module(e.value) & set(_CONTROL_CLASS_IN))))

    binds = []
    for n in nodes:
        if isinstance(n, ast.Import):
            for a in n.names:
                parent, _, last = a.name.rpartition(".")
                if a.asname and ours(last, parent):
                    modules.setdefault(a.asname, set()).add(last)
                elif a.name in _CONTROL_ENTRIES:
                    modules.setdefault(a.name, set()).add(a.name)
        elif isinstance(n, ast.ImportFrom):
            parent, _, source = (n.module or "").rpartition(".")
            known = _CONTROL_ENTRIES.get(source, ()) if ours(source, parent) else ()
            for a in n.names:
                if a.name in known or (a.name == "*" and known and source not in _CONTROL_GENERIC):
                    return _CONTROL_TOKEN if a.name in ("cuse_key", "key_path") else _CONTROL_CALLS
                if a.name == "Control" and source in _CONTROL_CLASS_IN:
                    classes.add(a.asname or a.name)
                if ours(a.name, n.module or ""):
                    modules.setdefault(a.asname or a.name, set()).add(a.name)
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, (ast.Tuple, ast.List)) and isinstance(n.value, (ast.Tuple, ast.List)) and len(t.elts) == len(n.value.elts):
                    binds += zip(t.elts, n.value.elts)
                else:
                    binds += [(x, n.value) for x in (t.elts if isinstance(t, (ast.Tuple, ast.List)) else (t,))]
        elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and n.value is not None:
            binds.append((n.target, n.value))
        elif isinstance(n, (ast.For, ast.comprehension)):
            binds += [(n.target, x) for x in (n.iter.elts if isinstance(n.iter, (ast.List, ast.Tuple, ast.Set)) else [n.iter] if isinstance(n.iter, ast.Name) else [])]
        elif isinstance(n, ast.arguments):
            binds += [*zip([*n.posonlyargs, *n.args][::-1], n.defaults[::-1]), *((a, d) for a, d in zip(n.kwonlyargs, n.kw_defaults) if d is not None)]
        elif isinstance(n, ast.ClassDef):
            binds += [(ast.Name(n.name), b) for b in n.bases]
    binds = [(t.id if isinstance(t, ast.Name) else t.arg if isinstance(t, ast.arg) else "." + t.attr, v)
             for t, v in binds if isinstance(t, (ast.Name, ast.arg, ast.Attribute))]
    values: dict[str, list] = {}
    for name, value in binds:
        if len(values.setdefault(name, [])) < 20:
            values[name].append(value)

    def texts(e, deep: int = 0) -> list[str]:       # the command lines an argument may be: a string, a list of words, a name for one
        if deep > 5:
            return []
        if isinstance(e, ast.Constant):
            return [str(e.value)]
        if isinstance(e, ast.Name):
            return [x for v in values.get(e.id, []) for y in (v.elts[:20] if deep and isinstance(v, (ast.List, ast.Tuple)) else [v]) for x in texts(y, deep + 1)][:20]
        if isinstance(e, (ast.List, ast.Tuple)) and e.elts:
            words = [texts(x, deep + 1) for x in e.elts[:20]]
            return [" ".join(w[min(i, len(w) - 1)] if w else "x" for w in words) for i in range(max(map(len, words)))]
        return []
    for _ in range(5):                              # a name given to a name given to a name
        size = sum(map(len, modules.values())) + len(classes)
        for name, value in binds:
            if found := module(value):
                modules.setdefault(name, set()).update(found)
            if is_class(value):
                classes.add(name)
        if size == sum(map(len, modules.values())) + len(classes):
            break
    for n in nodes:
        if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
            word, of = n.attr, n.value
        elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant):
            word, of = n.slice.value, n.value
        elif isinstance(n, ast.Call) and called(n) == "getattr" and len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
            word, of = n.args[1].value, n.args[0]
        else:
            if isinstance(n, ast.Call) and is_class(n.func) and not any(isinstance(a, ast.Starred) for a in n.args):
                port = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg in ("port", None)), None)
                if port is None or {"7430", "7431"} & set(texts(port)):
                    return _CONTROL_CALLS
            continue
        if isinstance(word, str) and any(word in _CONTROL_ENTRIES[m] for m in module(of)):
            return _CONTROL_TOKEN if word in ("cuse_key", "key_path") else _CONTROL_CALLS
    for n in nodes:
        if isinstance(n, ast.Call) and _CONTROL_EXEC.search(called(n) + "("):
            given = [*n.args, *(k.value for k in n.keywords if k.arg in ("args", "executable", "cmd", "command", "program", "file"))]
            whole = [ast.List(n.args)] if len(n.args) > 1 and all(isinstance(a, (ast.Constant, ast.Name)) for a in n.args) else []
            if any("control-worker" in t.lower() and _control_program(t) for a in whole or given for t in texts(a)):
                return _CONTROL_RUNS
    if any(called(n) in ("exec", "eval", "compile") or _CONTROL_EXEC.search(called(n) + "(") for n in nodes if isinstance(n, ast.Call)):
        for n in nodes:                             # Python in a string that may be run
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and "import" in n.value and (why := _control_entry(n.value)):
                return why
    return ""


def _control_parsed(text: str) -> str | None:
    """_control_python for a text that is Python; None when it is not."""
    import ast
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return _control_python(ast.parse(text.lstrip("\ufeff")))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


@functools.lru_cache(maxsize=256)
def _control_entry(text: str) -> str:
    """Why Python in this text reaches control through one of cuse's own modules, or "". The text may be a program or a shell line that
    holds one. What does not parse is searched instead."""
    if not (_CONTROL_MODULE_WORD.search(text) and _CONTROL_ENTRY_WORD.search(text) and re.search("import|run_module", text)):
        return (_control_parsed(text) or "") if "control-worker" in text.lower() and _CONTROL_EXEC.search(text) else ""
    if (why := _control_parsed(text)) is not None:
        return why
    inside = [a.replace('\\"', '"') or b for a, b in _CONTROL_QUOTED.findall(text)]
    for m in itertools.islice(_CONTROL_HERE.finditer(text), 50):          # `python - <<'EOF'`, `@'...'@ | python -`
        end = re.compile(r"\n[ \t]*" + re.escape(m.group(1) or m.group(0)[1] + "@")).search(text, m.end() - 1)
        inside.append(textwrap.dedent(text[m.end():end.start() if end else len(text)]))
    for program in [x for x in dict.fromkeys(inside) if "import" in x and _CONTROL_MODULE_WORD.search(x)][:50]:
        if why := _control_parsed(program):
            return why
    text = re.sub(r"(?m)^[ \t]*#[^\n]*", "", text)
    if any(m in text for m in _CONTROL_CLASS_IN) and _CONTROL_CLIENT.search(text):
        return _CONTROL_CALLS
    for name, words in _CONTROL_ENTRIES.items():
        if name not in text:
            continue
        entries = "|".join(sorted(words))
        names = {name, *re.findall(rf"\b{name}[ \t]+as[ \t]+(\w+)", text)}
        taken = "\n".join(re.findall(rf"\bfrom[ \t]+[\w.]*\b{name}[ \t]+import[ \t]*(\([^)]{{0,2000}}|[^\n;]*)", text))
        if re.search(rf"\b(?:{entries})\b" if name in _CONTROL_GENERIC else rf"\*|\b(?:{entries})\b", taken) or re.search(rf"\b(?:{'|'.join(sorted(names)[:200])})\s*\.\s*(?:{entries})\b(?!\s*=[^=])", text):
            return _CONTROL_TOKEN if re.search(r"\b(?:cuse_key|key_path)\b", text) else _CONTROL_CALLS
    return ""


def _control_named(text: str) -> str:
    """Why this text, wherever its quotes are, names something of control's; or ""."""
    folded = "\n".join(_keys_text(t).lower() for t in _control_views(text))
    if _CONTROL_TOKEN_TEXT.search(folded) or _CONTROL_KEY_NAME.search(folded):
        return _CONTROL_TOKEN
    if _control_program(text) or (_CONTROL_NAME.search(text) and _CONTROL_SED_RUNS.search(text)):
        return _CONTROL_RUNS
    if _control_folder_text(folded) or (_CONTROL_ABOVE_TEXT.search(folded) and _CONTROL_BY_VARIABLE.search(folded)):
        return _CONTROL_COPIES
    joined = _control_joined(text)
    if _control_address(text, bool(FETCH_ANYWHERE.search(text))) or (
            re.search(r"\$\w|\$\{|%\w+%|::(?:ipv6)?loopback", text, re.I) and _CONTROL_NUMBER.search(joined) and _CONTROL_LOOP.search(_canon(joined))):
        return _CONTROL_CALLS                       # the second: host and port in variables
    if "control_client" in text and _CONTROL_CLIENT.search(text):
        return _CONTROL_CALLS
    if why := _control_entry(text):
        return why
    if _CONTROL_ABOVE_TEXT.search(folded) and any("import" in x and _control_changes(x) for a, b in _CONTROL_QUOTED.findall(text)[:50] for x in (a, b)):
        return _CONTROL_COPIES
    return _CONTROL_SETTINGS if _CONTROL_SETTINGS_TEXT.search(folded) else ""


def _control_changes(text: str) -> bool:
    """Does this Python copy or change control's program folder, or the folders above the one this cuse carries? Judged by what the
    changing call is given, so that a mention, or a write somewhere else, stays free."""
    import ast
    import subprocess
    import warnings
    low = text.lower()
    if "cuse" not in low and "control" not in low and "contro~" not in low:
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            nodes = list(ast.walk(ast.parse(text.lstrip("\ufeff"))))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    called: dict[str, str] = {}                     # another name for a function
    modules: dict[str, str] = {}                    # and for a module
    values: dict[str, list] = {}
    for n in nodes:
        if isinstance(n, ast.Import):
            modules.update({a.asname: a.name for a in n.names if a.asname})
        elif isinstance(n, ast.ImportFrom):
            called.update({a.asname: a.name for a in n.names if a.asname})
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    if isinstance(n.value, (ast.Attribute, ast.Name)):
                        called[t.id] = getattr(n.value, "attr", None) or n.value.id
                    if len(values.setdefault(t.id, [])) < 10:
                        values[t.id].append(n.value)

    def packs(e) -> bool:
        return any(isinstance(x, (ast.Name, ast.Attribute)) and modules.get(w := getattr(x, "attr", None) or getattr(x, "id", ""), w).lower() in ("tarfile", "zipfile")
                   for x in ast.walk(e))
    archives, any_archive = set(), "tarfile" in low or "zipfile" in low      # names of an open tar or zip file
    for n in nodes:
        made = [(i.optional_vars, i.context_expr) for i in n.items] if isinstance(n, (ast.With, ast.AsyncWith)) else []
        for t, e in made:
            if isinstance(t, ast.Name) and len(values.setdefault(t.id, [])) < 10:
                values[t.id].append(e)
        if any_archive:
            made += [(t, n.value) for t in n.targets] if isinstance(n, ast.Assign) else []
            archives.update(t.id for t, e in made if isinstance(t, ast.Name) and packs(e))

    def archive(on: list) -> bool:                  # what is added to it is copied
        return any_archive and any(e.id in archives if isinstance(e, ast.Name) else packs(e) for e in on)

    def changes(line: str) -> bool:                 # a command that only reads may have such a word among its arguments
        return any(_CONTROL_MOVES.search(mask(x.text) if "`" not in x.text and re.match(r"\s*git\s+(?:commit|tag|notes)\s", x.text) else x.text) and x.cmd not in PURE_READERS | _CONTROL_SAYS | _CONTROL_LISTS and (
            x.cmd not in ("icacls", "cacls") or _CONTROL_ICACLS.search(x.text)) for x in segments(line, "C:\\"))

    def name(f) -> str:
        word = getattr(f, "attr", None) or getattr(f, "id", "")
        return str(called.get(word, word) if isinstance(f, ast.Name) else word).lower()

    def strings(e, deep: int = 0) -> list[str]:     # the texts a path is made of, not what is read from it
        if deep > 8:
            return []
        if isinstance(e, ast.Constant):
            return [e.value] if isinstance(e.value, str) else [e.value.decode("utf-8", "ignore")] if isinstance(e.value, bytes) else []
        if isinstance(e, ast.Name):
            return [x for v in values.get(e.id, []) for x in strings(v, deep + 3)][:20]
        if isinstance(e, ast.Call):
            if name(e.func) not in _CONTROL_PATH_CALLS:
                return []
            return [x for a in (*((e.func.value,) if isinstance(e.func, ast.Attribute) else ()), *e.args) for x in strings(a, deep + 1)][:20]
        return [x for c in ast.iter_child_nodes(e) for x in strings(c, deep + 1)][:20]

    def folder(given: list) -> bool:
        for e in given:
            path = _keys_text("\\".join(strings(e))).lower()
            if path and (_control_folder_text(path) or _CONTROL_ABOVE_TEXT.search(path) or _control_in_carried(path)):
                return True
        return False
    for n in nodes:
        if not isinstance(n, ast.Call):
            continue
        what, given = name(n.func), [*n.args, *(k.value for k in n.keywords)]
        on = [n.func.value] if isinstance(n.func, ast.Attribute) else []
        if what == "open":
            mode = [x for e in (*n.args[1:2], *n.args[:1] * bool(on), *(k.value for k in n.keywords if k.arg == "mode")) if isinstance(e, ast.Constant) for x in [str(e.value)] if len(x) < 5]
            flags = any(isinstance(x, ast.Attribute) and x.attr in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND") for e in given for x in ast.walk(e))
            if (flags or any(set(m) & set("wax+") for m in mode)) and folder([*n.args[:1], *(k.value for k in n.keywords if k.arg == "file"), *on]):
                return True
        elif (what in _CONTROL_CHANGERS - {"write", "replace"} and folder(given)) or (
                what in _CONTROL_PATH_CHANGERS and not (what == "replace" and len(given) != 1) and not (what == "copy" and not given) and folder(on)) or (
                what == "replace" and (len(given) == 1 or not on or modules.get(w := getattr(on[0], "id", ""), w) == "os") and folder(given)) or (
                what in ("add", "write") and archive(on) and folder(given)):
            return True
        elif _CONTROL_EXEC.search(what + "("):
            for e in [v for g in given for v in (values.get(g.id, []) if isinstance(g, ast.Name) else [g])]:
                words = [" ".join(strings(x)) for x in e.elts] if isinstance(e, (ast.List, ast.Tuple)) else strings(e)
                line = subprocess.list2cmdline(words) if isinstance(e, (ast.List, ast.Tuple)) else " ".join(words)
                if line and changes(line) and folder([e] if not isinstance(e, (ast.List, ast.Tuple)) else e.elts):
                    return True
    return False


def _control_code(text: str) -> str:
    """Why code (a script file's text, or a run_code program) reaches control, or ""."""
    folded = _keys_text(text).lower()
    if _CONTROL_TOKEN_TEXT.search(folded):
        return _CONTROL_TOKEN
    if _CONTROL_SETTINGS_TEXT.search(folded):       # whether code only reads is not to be seen from its text
        return _CONTROL_SETTINGS
    if _control_changes(text):
        return _CONTROL_COPIES
    if "control_client" in text and (_CONTROL_CLIENT.search(text) or _CONTROL_NUMBER.search(text)):
        return _CONTROL_CALLS
    if why := _control_entry(text):
        return why
    if _CONTROL_EXEC.search(text) and any(             # in a string only: `ctl` is also a variable's name
            _CONTROL_NAME.search(x) and _control_program(x) and (
                not x.lower().endswith("control-worker") or _control_parsed(text) is None) for x in map("".join, _CONTROL_STRING.findall(text))):
        return _CONTROL_RUNS
    if _CONTROL_EXEC.search(text) and any(_CONTROL_BLOCK_RUNS.search(x) for _, x in _CONTROL_BLOCK.findall(text)):
        return _CONTROL_RUNS
    if _CONTROL_NET.search(text) or _CONTROL_EXEC.search(text):
        joined = _control_joined(text)
        if _control_address(text) or (_CONTROL_NUMBER.search(joined) and _CONTROL_LOOP.search(_canon(joined))):
            return _CONTROL_CALLS
    return ""


def _control_pieces(text: str, bat: bool = False) -> list[tuple[str, str]] | None:
    """(command, what ends it) for a line whose quotes every shell reads alike, comments left out; None when
    a quote stays open."""
    out, buf, quote, i = [], [], "", 0
    while i < len(text):
        ch = text[i]
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and not bat and not (buf and not buf[-1].isspace()):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        elif ch in ";|\n" or (ch == "&" and not (buf and buf[-1] == ">")):
            out.append(("".join(buf), ch))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    return None if quote else [*out, ("".join(buf), "")]


def _control_says(text: str, cwd: str, bat: bool = False) -> bool:
    """Does this line only say, search, list or note down what it names of control's? Anything unsure is no."""
    if _CONTROL_NOTED.fullmatch(text):
        return True
    if _CONTROL_UNSURE.search(text) or REDEFINES.search(text) or (pieces := _control_pieces(text, bat)) is None:
        return False
    if bat and any(line.count('"') % 2 for line in text.split("\n")):       # there a quote ends with its line
        return False
    if not _control_named("".join(piece + end for piece, end in pieces)):
        return True                                 # only a comment names it

    def noted(s: Segment) -> bool:                  # what it writes is known, no script, and not used again on the line
        nonlocal wrote
        masked = re.sub(r"\d?>&\d|\d?>\s*(?:/dev/null|\$null|nul)\b", "", mask(s.text), flags=re.I)
        if s.cmd in _CONTROL_NOTES or ">" in masked:
            wrote = True
            if not s.writes or re.search(r"[$%]", s.text):
                return False
        return all(p.suffix and p.suffix.lower() not in _CONTROL_SCRIPTS and text.lower().count(p.name.lower()) == 1 for p in s.writes)
    wrote, rest, done, named = False, [], -1, False
    for i, (piece, end) in enumerate(pieces):
        if i <= done:
            continue
        if _CONTROL_LISTED.fullmatch(piece) and (i == 0 or pieces[i - 1][1] == ";") and (
                end == ";" or not any(x.strip() or e not in ("", "\n") for x, e in [("", end), *pieces[i + 1:]])):     # no part of another command
            named = True
            continue
        joined = _control_joined(piece)
        if not (_CONTROL_NUMBER.search(joined) or _CONTROL_LOOP.search(_canon(joined)) or _control_named(piece)):
            rest.append(piece)
            continue
        named = True
        s = next(iter(segments(_CONTROL_WRAP.sub("", piece, count=1), cwd)), None)
        if s is None:
            return False
        only = (bool(_CONTROL_GIT.search(s.text)) if s.cmd in ("git", "gh") else
                s.cmd in _CONTROL_SAYS | PURE_READERS | CHANGE_DIR | _CONTROL_NOTES | _CONTROL_LOOKS or s.cmd.startswith(("get-", "test-"))
                or bool(_CONTROL_SED.fullmatch(s.text)))
        settings = bool(_CONTROL_SETTINGS_TEXT.search(_keys_text(piece).lower()))
        if settings:
            only = s.cmd in _CONTROL_SAYS - {"git"} | _CONTROL_SHOWS | CHANGE_DIR and not any(_control_place(p) for p in s.writes) \
                or bool(re.match(r"\s*git\s+(?:commit|grep)\b", s.text))
        if _control_named(piece) in (_CONTROL_TOKEN, _CONTROL_COPIES):       # `cat "$LOCALAPPDATA/Control/token"`: a path no rule can expand
            only = (s.cmd in _CONTROL_SAYS | _CONTROL_LISTS | CHANGE_DIR or s.cmd.startswith("test-")
                    or bool(re.match(r"\s*git\s+(?:commit|log)\b", s.text)))
            if end == "|" and _CONTROL_FILTERS.search(mask(text)):
                return False
        if not only or re.search(r"[({]|^\s*[.&]", mask(s.text)) or not (s.cmd in ("mkdir", "md") or noted(s)):
            return False
        while end == "|":                           # what reads it next only shows, counts or keeps it
            i = done = i + 1
            piece, end = pieces[i]
            after = segments(piece, cwd)[0] if piece.strip() else None
            if after is None or not (_CONTROL_AFTER_TEXT.fullmatch(piece) or (
                    after.cmd in _CONTROL_AFTER | (_CONTROL_JSON if settings else set()) and not re.search(r"[({]", mask(piece)))) or not noted(after):
                return False
    if not named and re.search(r">(?!\s*(?:/dev/null|\$null|nul\b|&))|\b(?:set-content|add-content|out-file|tee)\b", mask(text), re.I):    # a script written line by line
        return False
    # The other commands on the line are plain ones: nothing that could run what was just said or written.
    return all(not r.strip() or (_CONTROL_PLAIN.match(r) and not re.search(r"[({]", mask(r)) and not (wrote and "*" in r)) for r in rest)


_EDITORS = {"notepad", "notepad++", "vi", "vim", "nvim", "nano", "emacs", "subl"}       # they open a script, never run it


def _only_opens(text: str) -> bool:
    """Is this one command that reads or edits the files it names, also as `(Get-Content x).Count` or `$t = gc x`?"""
    m = re.match(r"\s*(?:\$[\w:]+\s*=\s*)?\(?\s*([\w.+-]+)(.*)", text, re.S)
    return bool(m) and re.sub(r"\.exe$", "", m.group(1).lower()) in PURE_READERS | _EDITORS and not re.search(
        r"[&{(`]", re.sub(r"\)\.\w+\(", ")", m.group(2)))


def _control_files(segs: list[Segment], text: str) -> list[Path]:
    """Files whose text a line may run: the scripts it names, what a shell or an interpreter is given as its
    program, and a file of any kind piped to a bare one. A file it only reads or passes on is not one."""
    found: dict[str, Path] = {}
    tried: set = set()
    folders = list(dict.fromkeys(a or b or c for a, b, c in _CONTROL_CD.findall(text)))[:5]      # also inside `( )` and `bash -c '...'`
    fed = bool(_CONTROL_FED.search(text))
    items = bool(_CONTROL_RUNS_ITEM.search(text))

    # `there`: may it be kept on a network path, where it is not looked for: not a name only guessed at
    def add(word: str, cwd: str, any_kind: bool, most: int = 50, there: bool = True) -> None:
        if (word, cwd, any_kind, there) in tried or len(tried) > 5000:
            return
        tried.add((word, cwd, any_kind, there))
        for base in dict.fromkeys((cwd, segs[0].cwd, *(str(d) for f in folders if (d := path_of(f, cwd)) is not None))):
            p = path_of(word, base) if word != "*" else Path(base) / "*"
            if p is None or len(found) > 200:
                continue
            if platform_paths.unseen(p):            # _script_text notes it and does not open it
                if there and (any_kind or p.suffix.lower() in _CONTROL_SCRIPTS):
                    found.setdefault(_key(p), p)
                continue
            many = [p]
            if re.search(r"[*?]", p.name):
                try:
                    many = [p.parent / n for n in sorted(os.listdir(p.parent)) if fnmatchcase(n.lower(), p.name.lower())][:most]
                except (OSError, ValueError):
                    continue
            for q in many:
                if (any_kind or q.suffix.lower() in _CONTROL_SCRIPTS) and q.suffix.lower() not in (".exe", ".dll") and (platform_paths.away(q) or platform_paths.is_file(q)):
                    found.setdefault(_key(q), q)
    for s in segs:
        reads = s.cmd in PURE_READERS and (fed or items)
        if (s.cmd in _CONTROL_NOT_RUN | _CONTROL_CHECKERS and not reads) or not s.raw:
            continue
        shell = bool(_CONTROL_SHELLS.search(s.text))
        for m in _CONTROL_RUN_FILE.finditer(s.text) if shell or s.cmd == "" else ():
            w = m.group(1)
            path = bool(re.search(r"[\\/]", w))
            add(w, s.cwd, True, 1, w[0] != "-" and (path or Path(w).suffix.lower() in _CONTROL_SCRIPTS or (
                s.cmd in INTERPRETERS and s.cmd not in ("powershell", "pwsh"))))
            if not Path(w).suffix:
                for ext in (".ps1", ".bat", ".cmd"):
                    add(w + ext, s.cwd, False, there=path)
        if s.cmd in CODE_RUNNERS and not re.search(r"\s-m\s", s.text) and not (_inline(s)[1] and _CONTROL_EXEC.search(s.text)):
            continue                                # its program was taken above; the rest are its arguments
        there = fed or items or not _only_opens(s.text) or bool(_CONTROL_SHELLS.search(re.sub(r"\.\w+", "", s.text)))      # not the `py` of `a.py`
        for i, w in enumerate(dict.fromkeys([w for w in re.split(r"[\s'\"(),;=<>|&{}@]+", s.text) if w][:200] + s.raw[:50])):
            suffix = Path(w).suffix.lower()
            if suffix in _CONTROL_SCRIPTS or (reads and fed and re.search(r"\w", w)) or (s.cmd in ("iex", "invoke-expression", "eval") and i):
                add(w, s.cwd, fed, there=there)
            elif not suffix and re.fullmatch(r"[\w.\\/:~-]+", w) and (shell or i == 0):       # `.\a` runs a.ps1, `python -m a` a.py
                run = i == 0 and bool(re.search(r"[\\/]", w))
                add(w, s.cwd, run or w.startswith("./"), there=run)
                for ext in (".ps1", ".bat", ".cmd", ".py") if shell or re.match(r"\.{0,2}[\\/]", w) else (".bat", ".cmd"):
                    add(w + ext, s.cwd, False, there=run)
    return list(found.values())


def _control_moves_above(s: Segment, text: str, named: dict, piped: bool) -> bool:
    """Does this command copy, move or open up a folder that holds the control this cuse carries? `named`: variables that hold one, with it."""
    cmd = s.cmd if s.cmd not in ("{", "(") else next((w.lower() for w in s.raw if w not in ("&", ".", "{", "(")), "")     # `& { cp ... }`
    if cmd in _CONTROL_LISTS:
        return piped and bool(_CONTROL_MOVES.search(mask(text))) and any(_control_in_carried(p) == 1 for p in s.words)
    if cmd not in _CONTROL_MOVERS or (cmd in ("icacls", "cacls") and not _CONTROL_ICACLS.search(s.text)):
        return False
    words = [*s.words, *(w for w in s.raw if w.replace("/", "\\").startswith("\\\\"))]       # `\\?\C:\...`, which path_of does not take
    if cmd == "tar" and (at := re.search(r"\s(?:-C|--directory)[\s=]*(?:'([^']+)'|\"([^\"]+)\"|(\S+))", s.text)):
        if (base := path_of(at.group(1) or at.group(2) or at.group(3), s.cwd)) is not None:
            words += [base / w for w in s.raw[1:] if not w.startswith("-")]
    for v, value in named.items():                  # `$s`, `${s}`, `$($s)`, `%s%`: judged as the path it stands for
        place = re.sub(r"^\\([a-z])\\", r"\1:\\", value)
        for w in s.raw:
            full, n = re.subn(rf"\$\(?\{{?\$?{re.escape(v)}(?!\w)[}})]{{0,2}}|%{re.escape(v)}%", lambda m: place, w, flags=re.I)
            for part in full.split(",") if n else ():               # `($s)`, `$s,b`, `-Path:$s`, `-C$s`, `--directory=$s`
                part = re.sub(r"^-{1,2}\w+?[:=]?(?=[a-z]:\\)", "", part.translate(_CONTROL_WRAPS), flags=re.I)
                if _control_in_carried(ntpath.normpath(part)):
                    return True
    return any(_control_in_carried(p) == 1 for p in words)


def _control_shell(command: str, cwd: str, depth: int = 0, seen: set | None = None, bat: bool = False) -> str:
    """Why a shell line, or a shell script's text, reaches the control program (hard deny), or ""."""
    seen = set() if seen is None else seen
    text = command.replace("\0", "").replace("\r\n", "\n")            # a UTF-16 script, read as bytes
    if bat:                                         # there `'` is no quote, and `rem` and `::` are comments
        text = re.sub(r"^[ \t]*@?(?:rem(?=\s)|::)[^\n]*", "", text.replace("'", " "), flags=re.I | re.M)
        text = re.sub(r"^[ \t]*@", "", text, flags=re.M)
        # Also as cmd reads it: carets, variables, `if` and `for`; once, when that is the same.
        plain = batch_reading.plain(command, Path(cwd) / "x.bat")
        if plain.split() != text.split() and (why := _control_shell(plain, cwd, depth, seen)):
            return why
    for m in _CONTROL_ENCODED.finditer(text) if depth < 4 else ():
        import base64
        try:
            inner = base64.b64decode(m.group(1) + "=" * (-len(m.group(1)) % 4)).decode("utf-16-le", "ignore")
        except ValueError:
            continue
        if why := _control_shell(inner, cwd, depth + 1, seen):
            return why
    if (why := _control_named(text)) and not _control_says(text, cwd, bat):
        return why
    # Git Bash's `$LOCALAPPDATA`, which path_of does not know, so a cd to it is followed.
    text = _CONTROL_HOMES.sub(lambda m: os.environ.get((m.group(1) or m.group(2)).upper()) or m.group(0), text)
    segs = segments(text, cwd)
    piped = bool(_CONTROL_FILTERS.search(mask(text))) if "|" in text else False     # a listing handed to what may read or copy it
    fed = piped and bool(_CONTROL_FILTERS.search(re.sub(r"\|\s*(?:convertfrom-json|jq)(?![\w-])", "", mask(text), flags=re.I)))
    folded = _keys_text(text).lower()
    named = dict(_CONTROL_ABOVE_NAMED.findall(folded)[:20]) if "cuse" in folded else {}
    for s in segs:                                  # by path: after a cd, by a wildcard
        if changed := {_control_place(p) for p in s.writes + s.deletes} - {""}:
            return _CONTROL_TOKEN if "token" in changed else _CONTROL_SETTINGS if changed == {"settings"} else _CONTROL_COPIES
        if piped and s.cmd in _CONTROL_LISTS and _control_place(s.cwd) == "programs":       # `cd Control; ls | ri`
            return _CONTROL_COPIES
        if _control_moves_above(s, text, named, piped):
            return _CONTROL_COPIES                  # `cp -r server x` takes the control in it along
        if s.cmd in _CONTROL_NESTS | {"schtasks"} and depth < 4 and _CONTROL_ABOVE_TEXT.search(folded):
            for a, b in _CONTROL_QUOTED.findall(s.text)[:20]:
                if (" " in (a or b)) and (why := _control_shell(a or b, s.cwd, depth + 1, seen)):
                    return why
        if s.cmd in _CONTROL_SAYS | _CONTROL_LISTS | CHANGE_DIR and not _has_subcommand(s.text) and not (piped and s.cmd in _CONTROL_LISTS):
            continue
        if places := {_control_place(p) for p in s.words} - {""}:
            if places == {"settings"}:
                if s.cmd in _CONTROL_SHOWS and not fed:
                    continue
                return _CONTROL_SETTINGS
            return _CONTROL_TOKEN if "token" in places or s.cmd in PURE_READERS else _CONTROL_COPIES
        if s.cmd == "rg" or (s.cmd in ("grep", "egrep", "fgrep", "findstr") and _CONTROL_DEEP.search(s.text)):       # a search of all that lies above
            home = Path(os.environ.get("LOCALAPPDATA") or ".")
            words = s.words[1:]
            if not re.search(r"(?<!\S)(?:-\w*[ef]\b|--(?:regexp|file)\b|/[cCgG]:)", s.text):       # then the first plain word is what it looks for
                plain = [w for w in s.raw[1:] if not w.startswith("-") and not (s.cmd == "findstr" and w.startswith("/"))]
                words = [p for w in plain[1:] if (p := path_of(w, s.cwd)) is not None]
            looked = [p.parent if re.search(r"[*?]", p.name) else p for p in words]
            if any(p == home or p in home.parents for p in looked) or _key(s.cwd) in (_key(home), _key(home.parent)):
                return _CONTROL_TOKEN
        if _control_place(s.cwd) and s.cmd not in _CONTROL_SHOWS | _CONTROL_AFTER | _CONTROL_JSON:        # it can name a file here in ways not seen
            return _CONTROL_COPIES
        if s.cmd == "dotnet" and _CONTROL_PROJECT.search(s.text + " " + s.cwd):
            verb = (s.raw[1:2] or [""])[0].lower()
            if verb in ("run", "exec", "watch") or verb.endswith(".dll") or (
                    verb in ("publish", "build") and re.search(r"\s(?:-o|--output)\b", s.text)):
                return _CONTROL_RUNS                # or a build of it in a folder of the run's choosing
    for p in _control_files(segs, text) if depth < 8 else ():
        if _key(p) in seen:
            continue
        seen.add(_key(p))
        body, suffix = _script_text(p).replace("\0", ""), p.suffix.lower()
        why = "" if suffix in _SHELL_FILES else _control_code(body)
        if not why and suffix not in SCRIPT_EXT - _SHELL_FILES:
            with _lines_of(p):
                for t, there in _body_readings(body, p):
                    if why := _control_shell(t, there, depth + 1, seen, suffix in (".bat", ".cmd")):
                        return why
        if why:
            return why
    return ""


def _control_tool(call: "Call", tool, args: dict, f: dict) -> None:
    """The other ways to control: an address in a browser or web tool, app_open, and a program for run_code."""
    if call.hard:
        return
    urls = [s for src in (args or {}, f or {}) for s in _strings({k: src[k] for k in _CONTROL_URL_ARGS if k in src})]
    urls += [str((f or {}).get(k) or "") for k in ("landed", "final_url")]
    if any(control_url(u) for u in urls if u):
        call.hard = _CONTROL_CALLS
    elif "app" in (f or {}) and "role" not in f and getattr(tool, "name", "") == "app_open":
        app = str(f.get("app") or "")
        if _control_program(app) or _control_place(app) == "programs":
            call.hard = _CONTROL_RUNS
        elif places := {_control_place(x) for x in (app, *((f["path"], _resolved(str(f["path"]))) if f.get("path") else ()))} & {"token", "settings"}:
            call.hard = _CONTROL_TOKEN if "token" in places else _CONTROL_SETTINGS      # an editor could save them
    elif getattr(tool, "name", "") == "run_code":
        call.hard = _control_code(str((args or {}).get("code") or ""))


def _named_by_person(p: Path, ctx) -> bool:
    """Does the goal (or a note from the person) name this file, by its name?"""
    name = Path(p).name
    if not name or "*" in name:
        return False
    pattern = re.compile(rf"(?<![\w.\-]){re.escape(name)}(?![\w\-])", re.I)
    return any(pattern.search(t) for t in person_texts(ctx))


# Scripts on a network path that the line being judged runs: not opened, so the line is asked (issue 114).
_UNREAD: contextvars.ContextVar = contextvars.ContextVar("gate_unread_scripts", default=None)
UNREAD_WHY = "it runs a script on a network path, which cuse does not look at before it runs"


def _script_text(p: Path) -> str:
    if platform_paths.away(p):
        if (unread := _UNREAD.get()) is not None:
            unread[str(p)] = None
        return ""
    try:
        text = _resolved(p).read_text(encoding="utf-8", errors="ignore")[:_limit("gate.script_chars")]   # None: all
        return platform_paths.own_drives(text)
    except OSError:
        return ""


def _body_text(p: Path) -> str:
    """The text of a script a line runs, for the rules: a batch file as cmd reads it (cuse/batch_reading.py)."""
    if p.suffix.lower() not in batch_reading.SUFFIXES or platform_paths.away(p):
        return _script_text(p)

    def read():
        try:                                        # as bytes: cmd takes a lone carriage return for nothing, not for a line's end
            text = _resolved(p).read_bytes().decode("utf-8", "ignore")[:_limit("gate.script_chars")]
        except OSError:
            return ""
        return platform_paths.own_drives(batch_reading.plain(text, p))
    return _once(("batch text", _key(p)), read)


# ---------------------------------------------------------------- what runs later (open issues 68 and 70)

# A run's shell is held by the sandbox, but not what it leaves for another program to run: a git hook
# or a command in git's settings (the person's next `git` runs it), a scheduled task, a service, a Run
# key or a Startup file (Windows runs it). Making one is asked; looking at one, or naming one in a
# document, is not: what counts is the file a command writes, never a mention.
# Every pattern here is linear or bounded: a command line is the run's own text (review, 24 Dec).
GIT_WHY = ("it leaves a program for git to run (a hook, or a setting in .git): the person's next git command "
           "would run it, outside the sandbox")
LATER_WHY = ("it creates or changes a scheduled task, a service or a start-up entry, which Windows runs outside "
             "the sandbox; if the sandbox refused something, ask the person, never work around it")

# Settings of git whose value is a program, or a file or folder with more of them.
_GIT_RUN_PLACE = re.compile(r"core\.hookspath|include\.path|includeif\..+\.path|init\.templatedir"
                            r"|(?:man|browser|(?:diff|merge|gui)tool)\..+\.path", re.S)
_GIT_RUN_KEY = re.compile(
    r"core\.(?:fsmonitor|sshcommand|pager|editor|askpass|gitproxy|alternaterefscommand)|sequence\.editor"
    r"|gpg\.(?:.+\.)?program|gpg\.ssh\.defaultkeycommand|credential\.(?:.+\.)?helper|diff\.external"
    r"|diff\..+\.(?:command|textconv)|(?:diff|merge|gui)tool\..+\.cmd|merge\..+\.driver"
    r"|filter\..+\.(?:clean|smudge|process)|pager\..+|interactive\.difffilter|alias\..+"
    r"|submodule\..+\.update|trailer\..+\.(?:command|cmd)|hook\..+\.command|(?:man|browser)\..+\.cmd"
    r"|remote\..+\.(?:uploadpack|receivepack)|sendemail\.(?:.+\.)?\w*cmd|tar\..+\.command"
    r"|uploadpack\.packobjectshook|gc\.recentobjectshook|web\.browser|imap\.tunnel|protocol\.ext\.allow", re.S)
# Values that name no program of the run's: a switch, and the well-known programs these settings are for.
_GIT_SWITCH = {"", "true", "false", "yes", "no", "on", "off", "0", "1", "never"}
_GIT_KNOWN = [(re.compile(keys, re.S), re.compile(values, re.I)) for keys, values in (
    (r"core\.editor|sequence\.editor",
     r"notepad(?:\.exe)?|vim?|nvim|nano|emacs(?: -nw)?|gedit(?: -s)?|code(?:\.cmd)?(?: (?:--wait|-w|--new-window|-n))*"
     r"|subl(?: (?:-n|-w|--wait))*"),
    (r"core\.pager|pager\..+|interactive\.difffilter",
     r"cat|less(?: -[FRSXKMi]+)*|more|delta(?: --(?:color-only|side-by-side|dark|light))*|diff-so-fancy"),
    (r"credential\.(?:.+\.)?helper", r"manager(?:-core)?|store|cache(?: --timeout[= ]\d+)?|wincred|osxkeychain|libsecret"),
    (r"filter\.lfs\.(?:clean|smudge|process)",
     r"git-lfs (?:clean|smudge)(?: --skip)? -- %f|git-lfs filter-process(?: --skip)?"))]
_GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source"}
_GIT_CONFIG_VALUE_OPTS = {"-f", "--file", "--blob", "-t", "--type", "--default", "--comment", "--value", "--url"}
_GIT_CONFIG_READS = {"get", "list", "unset", "remove-section", "--get", "--get-all", "--get-regexp", "--get-urlmatch",
                     "--get-color", "--get-colorbool", "-l", "--list", "--unset", "--unset-all", "--remove-section"}
_GIT_FOLDER = (r"(?:(?:modules|worktrees)[\\/]{1,3}(?:[^\s\"';|&]{0,200}[\\/])?)?"
               r"(?:hooks|config(?:\.worktree)?|commondir)(?![\w.-])")
_GIT_PLACE = re.compile(rf"\.git[\\/](?:\.?[\\/])*{_GIT_FOLDER}"
                        rf"|(?:--git-(?:common-)?dir\s{{0,9}}\)|\$\{{?(?:env:)?GIT_DIR\}}?)[\"']?[\\/]{{1,3}}{_GIT_FOLDER}"
                        r"|--git-path[\s\"']{1,9}(?:hooks|config)", re.I)
_STARTUP_PLACE = re.compile(r"start\\? menu[\\/]{1,3}programs[\\/]{1,3}startup|shell:(?:common )?startup"
                            r"|getfolderpath\(\s{0,9}['\"]?(?:common)?startup", re.I)
_SAYS_ONLY = _KEYS_MENTION_OK | PURE_READERS | {"gh", "get-help", "help", "man", "get-command", "gcm"}


def _git_code_path(p) -> bool:
    """Writing `p` can give git a program to run: a hook, the settings of a repository, submodule or
    worktree, or the file that says where they are (.git, commondir). By the path's words alone."""
    text = str(p).lower()
    if ".git" not in text:
        return False
    parts = [s.rstrip(". ") for s in re.split(r"[\\/]+", text)]
    parts = [s for n, s in enumerate(parts) if s or not n]          # `.git//./hooks/`
    for i, part in enumerate(parts):
        if not part.endswith(".git"):               # .git, or a bare repository (x.git)
            continue
        if len(parts) == i + 1:
            return part == ".git"
        first, last = parts[i + 1], parts[-1]
        deep = first in ("modules", "worktrees")
        if first == "hooks" or (deep and "hooks" in parts[i + 2:]) \
                or (last in ("config", "config.worktree", "commondir") and (deep or len(parts) == i + 2)):
            return True
        if deep:                                    # nothing deeper adds to this
            return False
    return False


def _git_runs(key: str, value: str) -> bool:
    """Does this git setting make git run a program?"""
    key, value = key.lower(), value.strip()
    if value.lower().startswith("ext::"):           # an address that is a command
        return True
    if value.lower() in _GIT_SWITCH or commands.NULL_DEVICE.match(value):
        return False
    if _GIT_RUN_PLACE.fullmatch(key):
        return True
    if not _GIT_RUN_KEY.fullmatch(key) or any(k.fullmatch(key) and v.fullmatch(value) for k, v in _GIT_KNOWN):
        return False
    return not key.startswith(("alias.", "submodule.")) or value.startswith(("!", "$", "`"))


def _git_settings_run(text: str) -> bool:
    """Does the text of a git settings file name a program to run?"""
    section = ""
    for line in re.sub(r"\\\r?\n", "", text.lstrip("\ufeff")).splitlines():
        if m := re.match(r"\s*\[\s*([\w.-]+)(?:\s+\"((?:[^\"\\]|\\.)*)\")?\s*\]", line):
            section, line = m.group(1) + ("." + m.group(2) if m.group(2) else ""), line[m.end():]
        if (m := re.match(r"\s*([\w-]+)\s*(?:=(.*))?$", line)) \
                and _git_runs(f"{section}.{m.group(1)}", (m.group(2) or "").strip(" \t\"")):
            return True
    return False


_QUOTES = str.maketrans("", "", "\"'`^")


def _said_words(text: str) -> list[str]:
    """A command's words with quotes, carets and backticks taken out, so `core."hooks"Path` is one."""
    return [w.translate(_QUOTES) for w in re.findall(r"(?:[^\s\"']|\"[^\"]*\"|'[^']*'|[\"'])+", text)]


def _git_sets(words: list[str]) -> bool:
    """`git config`, `git clone`, `git init` or a remote's address that sets a program for git to run.
    `words`: the command's, from `git` on."""
    i, template = 1, False
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "-c":                        # for this one command, but a template is copied
            template = template or words[i + 1:i + 2] != [] and words[i + 1].lower().startswith("init.templatedir=")
        i += 2 if words[i] in _GIT_VALUE_OPTS else 1
    sub, rest = "".join(words[i:i + 1]).lower(), words[i + 1:]
    if sub in ("clone", "init", "remote", "submodule") and any(w.lower().startswith("ext::") for w in rest):
        return True
    if sub in ("clone", "init"):
        given = []
        for n, w in enumerate(rest):
            name, eq, value = w.partition("=")
            value = value if eq else "".join(rest[n + 1:n + 2])
            if name == "--template" and value:
                return True
            if name in ("-c", "--config"):
                given.append(value)
            elif w.startswith("-c") and len(w) > 2:
                given.append(w[2:])
        return template or any(_git_runs(*g.partition("=")[::2]) for g in given)
    if sub != "config":
        return False

    def options(n):
        """(where the options from `n` end, whether one reads or removes, whether one edits)."""
        reads = edits = False
        while n < len(rest) and rest[n].startswith("-"):
            low = rest[n].lower()
            reads, edits = reads or low in _GIT_CONFIG_READS, edits or low in ("-e", "--edit", "--rename-section")
            n += 2 if rest[n] in _GIT_CONFIG_VALUE_OPTS else 1
        return n, reads, edits
    n, reads, edits = options(0)
    verb = "".join(rest[n:n + 1]).lower()
    if reads or verb in _GIT_CONFIG_READS:
        return False
    if edits or verb in ("edit", "rename-section"):
        return True
    if verb == "set":
        n = options(n + 1)[0]
    if len(rest) < n + 2:                           # a name alone reads it
        return False
    return "$" in rest[n] or _git_runs(rest[n].replace("\\", ""), rest[n + 1].rstrip(";)}"))


# Words that must be there before anything is parsed: ordinary lines cost these searches only.
_LATER_NAMES = ("schtasks", "scheduled", "-service", "win32_", "wmic", "registertask", "currentversion", "controlset",
                "startup", "nssm", "createservice")
_AT_OR_SC = re.compile(r"(?<![\w-])(?:sc(?:\.exe)?[\s,]|at(?:\.exe)?\s{1,9}(?:\\\\\S{1,80}\s{1,9})?\d{1,2}:)")


def _hints(text: str) -> tuple[bool, bool]:
    """(a word of git, a word of a task, service or start-up entry) in `text`, quoting taken out."""
    low = text.lower().translate(_QUOTES)
    return "git" in low, any(w in low for w in _LATER_NAMES) or bool(("sc" in low or "at " in low or "at.exe" in low) and _AT_OR_SC.search(low))


# What stands before the command itself in a segment: `then`, a bracket, `A=1`, `$r =`.
_LEADING = re.compile(r"(?:\s+|(?:then|do|else|elif|if|while|until|time|!)(?=\s)|[({&]|(?:export|set)(?=\s+\w+=)|\[[\w.]+\](?=\$)"
                      r"|\$(?:env:)?\w+\s{0,9}\+?=(?!=)|\w+=(?:\"[^\"]*\"|'[^']*'|[^\s\"'])*)*", re.I)


def _commands(segs: list[Segment]):
    """Each command of the line, those in `{ }`, `( )` and after `then` or `$r =` too, as a Segment."""
    for s in segs:
        texts = [s.text]
        if "{" in s.text or "(" in s.text:
            texts += [s.text[m.start():m.end()] for m in re.finditer(r"[^{}()]+", mask(s.text))]
        for n, text in enumerate(texts):
            at = _LEADING.match(text).end()
            rest = text[at:]
            if not rest or rest[0] == "#" or (rest[0] in "'\"" and text[:at].rstrip().endswith("=")):
                continue                            # nothing, a comment, a string kept in a variable
            if not n and not at:
                yield s
            elif any(_hints(rest)) or ".git" in s.cwd.lower() or not n:
                yield from segments(rest, s.cwd)[:1]


_STARTERS = {"call", "winpty", "wsl", "timeout", "xargs", "env", "nice", "nohup", "time", "exec", "command", "setsid", "stdbuf", "uv"}
_STARTER_VALUES = {"-d", "-u", "-n", "-k", "-s", "-I", "-P", "-L", "-a", "--distribution", "--user", "--cd", "--signal", "--with", "--python", "-p"}
_START_PROCESS = re.compile(r"-(?:filepath|argumentlist|args|wait|passthru|nonewwindow|nnw|usenewenvironment)", re.I)
_START_PROCESS_VALUES = re.compile(r"-(?:windowstyle|workingdirectory|redirect\w+|verb|credential|environment)", re.I)


_HERE_LINE = re.compile(r"<<<[ \t]{0,9}(\"[^\"]{0,2000}\"|'[^']{0,2000}'|[^\s\"']{1,400})")


def _started_name(s: Segment) -> str:
    """Segment.cmd with quotes and carets inside the name taken out too (`s"chtasks"`, `sch^tasks`)."""
    word = (_said_words(s.text[:400]) or [""])[0]
    return re.sub(r"\.exe$", "", re.split(r"[\\/]", word)[-1].lower())


def _again(words: list[str]) -> str:
    """Words as a command line again, quoted where a space or an operator needs it."""
    return " ".join(w if not re.search(r"[\s;|&<>]", w) else f'"{w}"' if "'" in w else f"'{w}'" for w in words)


def _inside(s: Segment) -> list[tuple[str, str]]:
    """The command lines ("shell") and programs ("code") a command starts: `bash -lc '...'`, `eval`,
    `winpty git ...`, `Start-Process git -ArgumentList '...'`, `git submodule foreach '...'`."""
    kind, inner = _inline(s)
    if inner:
        return [(kind, inner)]
    if "<<<" in s.text and (m := _FEEDS.match(s.text.lstrip())) and (said := _HERE_LINE.search(s.text)):
        return [("shell" if m.group(1) else "code", said.group(1).strip("\"'"))]
    name, raw = _started_name(s), [w for w in s.raw[1:] if w not in ("", ",")]
    if name in ("bash", "sh", "zsh", "dash", "ksh"):
        at = next((n for n, w in enumerate(raw) if re.fullmatch(r"-[a-z]*c", w)), None)
        return [("shell", raw[at + 1])] if at is not None and at + 1 < len(raw) else []
    if name in ("powershell", "pwsh"):
        while raw and raw[0].startswith("-"):
            if raw[0].lower() in ("-file", "-f"):
                return []
            raw = raw[2 if re.match(r"-(?:ex|ep|w|v)", raw[0], re.I) else 1:]
        return [("shell", " ".join(raw))] if raw else []
    if name == "eval":
        return [("shell", " ".join(raw))] if raw else []
    if name in ("start-process", "saps", "start"):
        flat, n = [], 0
        while n < len(raw):
            if _START_PROCESS_VALUES.fullmatch(raw[n]):
                n += 1
            elif not _START_PROCESS.fullmatch(raw[n]) and not (not flat and raw[n].startswith("/")):
                flat += [raw[n]] if " " in raw[n] else raw[n].strip(",").split(",")
            n += 1
        return [("shell", " ".join(flat))] if flat else []
    if name == "find":
        at = next((n for n, w in enumerate(raw) if w in ("-exec", "-execdir", "-ok")), None)
        return [("shell", _again([w for w in raw[at + 1:] if w not in ("\\", "+")]))] if at is not None else []
    if name == "git":
        if len(raw) > 2 and "submodule" in raw and "foreach" in raw:
            raw = [w for w in raw[raw.index("foreach") + 1:]]
            while raw and raw[0].startswith("-"):
                raw = raw[1:]
            return [("shell", raw[0] if len(raw) == 1 else _again(raw))] if raw else []
        return []
    if name in _STARTERS:
        if name == "uv":
            if raw[:1] != ["run"]:
                return []
            raw = raw[1:]
        while raw and (raw[0].startswith("-") or re.fullmatch(r"\d+(?:\.\d+)?[smhd]?|\w+=.*", raw[0], re.S)):
            raw = raw[2 if raw[0] in _STARTER_VALUES else 1:]
        if name == "xargs" and raw[:2] == ["git", "config"]:       # what it is fed comes after its own words
            raw = raw + ["$_", "$_"]
        return [("shell", _again(raw))] if raw else []
    return []


_REDIRECT_TO = re.compile(r"(?:\$\([^)\s]{0,40}(?:\s[^)\s]{0,40}){0,6}\)|\"[^\"]{0,400}\"|'[^']{0,400}'|[^\s\"';|&<>]){1,400}")
_NET_WRITES = re.compile(r"::(?:(WriteAll\w{0,9}|AppendAll\w{0,9}|Create\w{0,9}|OpenWrite)|(Copy|Move|Replace))\s{0,9}\(|\.CreateShortcut\s{0,9}\("
                         r"|\bStreamWriter(?:\]::new)?['\"]?[\s(]{1,9}(?:-ArgumentList\s{1,9})?", re.I)


def _targets(s: Segment, name: str) -> list[str]:
    """The words of a command that name what it writes, for the ones `segments` cannot resolve: a path
    with a variable or `$(...)` in it, and programs WRITERS does not know."""
    out = []
    if ">" in s.text:
        out = [m.group().translate(_QUOTES) for r in re.finditer(r">[ \t]{0,9}(?!>)", mask(s.text))
               if (m := _REDIRECT_TO.match(s.text, r.end()))]
    for m in _NET_WRITES.finditer(s.text):
        args = s.text[m.end():m.end() + 300]
        out.append(args.partition(",")[2] if m.group(2) else args.partition(",")[0])
    if name in _SAYS_ONLY and name not in ("git", "sort"):
        return out
    words = _said_words(s.text)[1:]

    def after(*flags):
        found = [words[n + 1] for n, w in enumerate(words[:-1]) if w in flags]
        found += [w[2:] for w in words if len(w) > 2 and w[:2] in flags]          # joined: -C.git
        return found + [w.partition("=")[2] for w in words if w.partition("=")[0] in flags and "=" in w]
    if name in ("git", "sort"):                     # git diff --output=x, sort -o x
        return out + after("-o", "--output")
    if name in ("cp", "mv", "ln", "install"):
        out += after("-t", "--target-directory")
    if name in ("tar", "bsdtar"):
        if words and (re.fullmatch(r"-?[A-Za-z]*x[A-Za-z]*", words[0]) or any(
                re.fullmatch(r"-[A-Za-z]*x[A-Za-z]*|--extract|--get", w) for w in words)):
            out += after("-C", "--directory") or ["."]
    elif name == "unzip":
        out += after("-d") or ["."]
    elif name == "expand-archive":
        named, positional = _args(words, ("-destinationpath",), False)
        out += [named.get("-destinationpath") or "".join(positional[1:2]) or "."]
    elif name == "patch":
        folder = after("-d", "--directory")
        out += (folder or ["."]) + [w for w in words if not w.startswith(("-", "<"))][:1]
    elif name == "dd":
        out += [w[3:] for w in words if w.lower().startswith("of=")]
    elif name == "mklink":
        out += [w for w in words if not w.startswith("/")][:1]
    elif name in ("ln", "install") or (name in IN_PLACE and "$" in s.text and any(re.match(r"-\w{0,3}i", w) for w in words)):
        out += words[-1:]
    elif name in WRITERS:
        if not s.writes or "$" in s.text:
            params, at = WRITERS[name]
            named, positional = _args(words, params, name in CMD_STYLE)
            out += [v for k, v in named.items() if k in params and v]
            out += (positional if at == "all" else words[-1:] if at == -1 and len(words) > 1
                    else positional[at:at + 1] if isinstance(at, int) else [])
    else:
        out += after("-o", "--output", "--out", "-OutFile")
    return out


def _puts_in(s: Segment, targets: list[str], place: re.Pattern, path=None) -> bool:
    path = path or (lambda p: bool(place.search(str(p))))
    return (any(path(p) for p in s.writes)
            or any(place.search(t) or ((p := path_of(t, s.cwd)) is not None and path(p)) for t in targets))


_LATER_CMDLETS = {"register-scheduledtask", "set-scheduledtask", "register-scheduledjob", "set-scheduledjob", "new-service", "set-service"}
_RUN_KEY = re.compile(r"currentversion[\\/]{1,3}(?:policies[\\/]{1,3}explorer[\\/]{1,3})?run(?:once|onceex|services|servicesonce)?(?!\w)"
                      r"|(?:currentcontrolset|controlset\d{1,4})[\\/]{1,3}services\b", re.I)
_KEY_SETTERS = {"set-itemproperty", "sp", "new-itemproperty", "copy-itemproperty", "move-itemproperty", "rename-itemproperty", "new-item", "ni",
                "set-item", "si", "copy-item", "cpi", "move-item", "mi", "rename-item", "rni", "regini"}
_SETS_VALUE = re.compile(r"\bSetValue(?:Ex)?\b|\bCreate(?:Sub)?Key(?:Ex)?\b", re.I)
_COM_REGISTERS = re.compile(r"\.RegisterTask(?:Definition)?\s{0,9}\(", re.I)
_WMI_CLASS = re.compile(r"\bwin32_(?:baseservice|service|scheduledjob)\b|\bps_scheduledtask\b", re.I)
_WMI_MAKES = re.compile(r"\.(?:Create|Change)\s{0,9}\(", re.I)


def _makes_later(name: str, words: list[str], text: str, line_class: bool) -> str:
    """"yes" when the command makes or changes a task or a service, "at" for the old `at 10:30 x`."""
    args = [w.lower() for w in words[1:]]
    if name == "schtasks":
        made = any(a.startswith(("/create", "-create", "/change", "-change")) for a in args)
    elif name in ("sc", "nssm", "at"):
        args = args[1:] if args and args[0].startswith("\\\\") else args
        if name == "at":
            return "at" if args and re.match(r"\d{1,2}:\d\d", args[0]) else ""
        made = len(args) > 1 and args[0] in (("install", "set", "edit") if name == "nssm" else
                                             ("create", "config", "failure", "failureflag", "sdset", "triggerinfo"))
    elif name == "wmic":
        made = bool({"service", "job"} & set(args)) and "call" in args and bool({"create", "change"} & set(args))
    elif name in ("invoke-cimmethod", "icim", "invoke-wmimethod"):
        made = line_class and any(re.fullmatch(r"create|change|register\w*|set|new", a) for a in args)
    else:
        made = name in _LATER_CMDLETS or bool(_COM_REGISTERS.search(text)) \
            or bool(_WMI_CLASS.search(text) and _WMI_MAKES.search(text))
    return "yes" if made else ""


# Text that is data, not commands: the body of a heredoc or a here-string. It is judged only when a
# shell or an interpreter is given it, or when it is written to a file the same line goes on to run.
_HERE_DOC = re.compile(r"(?<!<)<<(?!<)-?[ \t]{0,9}(['\"]?)(\w{1,80})\1")
_FEEDS = re.compile(r"(?<![\w.-])(?:(iex|invoke-expression|bash|sh|zsh|source|eval|powershell|pwsh|cmd)|python3?|py|node|ruby|perl)(?:\.exe)?(?![\w.-])", re.I)
_WRITTEN_NAME = re.compile(r">[ \t]{0,9}['\"]?(?:[^\s'\"<>|;&]{0,200}[\\/])?([\w.-]{1,100})|([\w-]{1,80}\.(?:ps1|psm1|bat|cmd|sh|bash|zsh|py|js|mjs|rb|pl))\b", re.I)


_STARTS_FILE = re.compile(r"(?<![\w.-])(?:start|start-process|saps|invoke-item|ii)[ \t]", re.I)


def _here_kind(head: str, tail: str, later: str) -> str:
    """How a body is run: "shell", "code", or "" when it is only text."""
    for part in (head, tail):
        if m := _FEEDS.search(mask(part)):
            return "shell" if m.group(1) else "code"
    for m in _WRITTEN_NAME.finditer(head + " " + tail):
        name = m.group(1) or m.group(2)
        kind = Path(name).suffix.lower()
        if kind in batch_reading.SUFFIXES and name in later and _STARTS_FILE.search(later):
            return "shell"
        if name in later and (kind in _SHELL_FILES | SCRIPT_EXT or not kind) and (_FEEDS.search(later) or f"/{name}" in later or f"\\{name}" in later):
            return "code" if kind in SCRIPT_EXT - _SHELL_FILES else "shell"
    return "shell" if re.search(r"\$\w{1,60}\s{0,9}=\s{0,9}$", head) and _FEEDS.search(later) else ""


def _no_bodies(command: str) -> tuple[str, list[tuple[str, str]]]:
    """The line without the bodies of its heredocs and here-strings, and [(kind, body)] of those run."""
    run = []
    if "<<" in command:
        lines, out, i = command.split("\n"), [], 0
        ends: dict[str, list[int]] = {}
        for n, line in enumerate(lines):
            ends.setdefault(line.strip(), []).append(n)
        while i < len(lines):
            out.append(lines[i])
            m = _HERE_DOC.search(lines[i])
            i += 1
            if m:
                at = ends.get(m.group(2)) or []
                end = next(iter(at[bisect.bisect_left(at, i):]), len(lines))
                if kind := _here_kind(out[-1], "", "\n".join(lines[end + 1:]) if len(run) < 20 else ""):
                    run.append((kind, "\n".join(lines[i:end])))
                i = end + 1
        command = "\n".join(out)
    for q in "'\"":
        out, at = [], 0
        while (start := command.find("@" + q, at)) >= 0 and len(out) < 200:
            opened = re.compile(r"[ \t]{0,9}\r?\n").match(command, start + 2)
            end = command.find("\n" + q + "@", opened.end() - 1) if opened else -1
            if opened and end < 0:
                break
            if not opened:
                out.append(command[at:start + 2])
                at = start + 2
                continue
            head = command[command.rfind("\n", 0, start) + 1:start]
            stop = command.find("\n", end + 3)
            stop = len(command) if stop < 0 else stop
            if kind := _here_kind(head, command[end + 3:stop], command[stop:]):
                run.append((kind, command[opened.end():end]))
            out += [command[at:start], "''"]
            at = end + 3
        command = "".join(out) + command[at:]
    return command, run


# A variable given one of these places, or a program's name, as plain text: read as what it holds.
_LITERAL = re.compile(r"(?:^|[;&|\n({])[ \t]{0,20}(?:(?:export|set|\[string\])[ \t]{0,9})?\$?(\w{1,60})[ \t]{0,9}=[ \t]{0,9}"
                      r"(\"[^\"\n]{1,300}\"|'[^'\n]{1,300}'|\[(?:System\.)?Environment\]::GetFolderPath\([^)\n]{1,40}\)"
                      r"|\$\(git rev-parse[^)\n]{1,60}\)[^\s;&|\"']{0,200}|[^\s;&|\"'<>(]{1,300})", re.I)
_GROUP_CD = re.compile(r"[({]\s{0,9}(?=(?:cd|chdir|pushd|sl|set-location|push-location)\s)", re.I)


def _spelled(command: str, every: bool = False) -> str:
    """The line with such variables (`every`: all given plain text) written out, and `(cd x && ...)` without its bracket."""
    command = _GROUP_CD.sub(" ", command)
    held: dict[str, list] = {}                      # each value with where it is given; `every`: the last one before the use counts
    for m in _LITERAL.finditer(command):
        if every or any(_hints(m.group(2))):
            held.setdefault(m.group(1).lower(), []).append((m.start(), m.group(2).strip("\"'")))
    if not held:
        return command
    room = [20_000]

    def value(m):
        given = held.get((m.group(1) or m.group(2)).lower()) or [(0, None)]
        at = bisect.bisect_left(given, (m.start(),)) if every else 0
        text = given[at - 1][1]
        if text is None or len(text) > room[0]:
            return m.group(0)
        room[0] -= len(text)
        return text
    return re.sub(r"\$\{?(\w{1,60})(?!\w)(?!\s{0,9}\+?=[^=])\}?|%(\w{1,60})%", value, command)


def _no_comments(text: str) -> str:
    """The line without its `# ...` comments: a redirect in one writes nothing. Only while no escape or
    typographic quote stands before it, so that what is a comment here is one to the shell too."""
    if "#" not in text:
        return text
    escape = re.search(r"[\\`\u2018-\u201e]", text)
    end, out, at = escape.start() if escape else len(text), [], 0
    for m in re.finditer(r"(?m)(?:^|(?<=\s))#[^\n]*", mask(text)):
        if m.start() > end:
            break
        out.append(text[at:m.start()])
        at = m.end()
    return "".join(out) + text[at:]


def _left_to_run(command: str, segs: list[Segment] | None = None, bodies=(), depth: int = 0, cwd: str = ".") -> tuple[bool, str]:
    """(for git, for Windows): does this line, a command line inside it or a script it runs (`bodies`:
    [(path, text)]) leave a program for one of them to run? The second is "yes", "at" when only the
    old `at` command says so, or ""."""
    cwd = segs[0].cwd if segs else cwd
    git, later = False, ""

    def add(found):
        nonlocal git, later
        git, later = git or found[0], "yes" if later or found[1] else ""
    for path, body in bodies:
        if path.suffix.lower() in _SHELL_FILES:
            with _lines_of(path):
                add(_left_to_run(body, None, (), depth + 1, cwd))
        else:
            add(_code_left_to_run(body, cwd, depth + 1))
    has_git, has_later = _hints(command)
    if depth > 4 or not (has_git or has_later or ".git" in cwd.lower()):
        return git, later
    if "#" in command and re.search(r"\bcmd\b", command, re.I):       # "#" is no comment in cmd: judged both ways
        add(_left_to_run(command.replace("#", "_"), None, (), depth + 1, cwd))
    text, run = _no_bodies(command)
    for kind, body in run[:20]:
        add(_left_to_run(body, None, (), depth + 1, cwd) if kind == "shell" else _code_left_to_run(body, cwd, depth + 1))
    text = _spelled(_no_comments(text.replace(">|", "> ")))
    if segs is None or text != command:
        segs = segments(text, cwd)
    line_class = bool(_WMI_CLASS.search(text))
    in_key, seen = False, set()
    fed = "|" in text and bool(_CONTROL_FED.search(text))              # `echo '...' | bash`
    for s in _commands(segs):
        name = _started_name(s)
        targets = _targets(s, name)
        git = git or _puts_in(s, targets, _GIT_PLACE, _git_code_path)
        if has_later and _puts_in(s, targets, _STARTUP_PLACE):
            later = "yes"
        quoted = fed and s.text.lstrip()[:1] in ("'", '"')           # `'...' | iex`
        if quoted or (name in _SAYS_ONLY and name not in ("git", "find")):
            said = " ".join(s.raw[0 if quoted else 1:]) if fed and len(seen) < 20 else ""
            if said and said not in seen:
                seen.add(said)
                add(_left_to_run(said, None, (), depth + 1, s.cwd))
            continue
        for kind, inner in _inside(s):
            if inner not in seen:
                seen.add(inner)
                add(_left_to_run(inner, None, (), depth + 1, s.cwd) if kind == "shell" else _code_left_to_run(inner, s.cwd, depth + 1))
        if name == "git":
            git = git or _git_sets(_said_words(s.text))
        elif has_later:
            words = _said_words(s.text)
            made = _makes_later(name, words, s.text, line_class)
            later = made if made == "yes" or not later else later
            key = bool(_RUN_KEY.search(" ".join(words)))
            if name in CHANGE_DIR:
                in_key = key
            elif (key or in_key) and (name in _KEY_SETTERS or _SETS_VALUE.search(s.text) or (
                    name == "reg" and "".join(words[1:2]).lower() in ("add", "import", "copy", "restore", "load"))):
                later = "yes"
    return git, later


# The same in a program's text (Python, Node and the like): a call that writes such a file, and a
# command line in a program that starts commands.
_CODE_STARTS = re.compile(r"\b(?:system|popen|run|call|check_call|check_output|getoutput|exec\w{0,12}|spawn\w{0,12})\s{0,9}\(", re.I)
_CODE_FLAT = str.maketrans("\"'`,[](){}", " " * 10)
_CODE_LATER = re.compile(r"\bschtasks(?:\.exe)?[ \t][^\n]{0,200}?[-/](?:create|change)\b|\bsc(?:\.exe)?[ \t]{1,9}(?:create|config|failure)[ \t]"
                         r"|\bregister-scheduled(?:task|job)\b|\bnew-service\b", re.I)
_CODE_SERVICE = re.compile(r"\bCreateService[AW]?\s{0,9}\(", re.I)
_PRE = r"\s{0,9}[rRbBuUfF]{0,2}$"
_OPENS = re.compile(r"\bopen(?:Sync)?\(" + _PRE)
_FOR_WRITING = re.compile(r"\s{0,9},\s{0,9}(?:mode\s{0,3}=\s{0,3})?['\"]\w{0,3}[wax+]|\s{0,9},[^)\n]{0,80}O_(?:WRONLY|CREAT|RDWR)")
_WRITES_FIRST = re.compile(r"\b(?:writeFile|appendFile|createWriteStream|outputFile|WriteAll|AppendAll|File\.write|file_put_contents)\w{0,9}\(" + _PRE)
_WRITES_SECOND = re.compile(r"\b(?:copy\w{0,9}|move|rename\w{0,9}|os\.replace|link|symlink\w{0,9}|cp\w{0,9}|extract\w{0,9}|unpack_archive)"
                            r"\([^\n]{0,150},\s{0,9}(?:\w{1,20}\s{0,3}=\s{0,3})?(?:[\w.]{1,30}\(\s{0,3}){0,2}" + _PRE)
_WRITES_SELF = re.compile(r"(?:\s{0,3}\)|\s{0,3}/\s{0,3}['\"][^'\"\n]{0,100}['\"]){0,6}\s{0,3}\."
                          r"(?:write_text|write_bytes|touch|symlink_to|hardlink_to|open\(\s{0,3}['\"]\w{0,3}[wax])")
_KEPT_IN = re.compile(r"\b(\w{1,60})\s{0,9}=\s{0,9}(?:[\w.]{1,40}\(\s{0,9}){0,3}" + _PRE)


def _code_writes(code: str, start: int, end: int) -> bool:
    """Is the expression at [start:end] a file this program writes?"""
    before, after = code[max(0, start - 200):start], code[end:end + 300]
    return bool(_OPENS.search(before) and _FOR_WRITING.match(after) or _WRITES_FIRST.search(before)
                or _WRITES_SECOND.search(before) or _WRITES_SELF.match(after))


def _code_left_to_run(code: str, cwd: str = ".", depth: int = 0) -> tuple[bool, str]:
    has_git, has_later = _hints(code)
    if depth > 4 or not (has_git or has_later):
        return False, ""
    starts = bool(_CODE_STARTS.search(code))
    git = False
    for m in itertools.islice(_GIT_PLACE.finditer(code), 50):
        at = max(code.rfind(q, max(0, m.start() - 200), m.start()) for q in "'\"`")
        end = code.find(code[at], m.end(), m.end() + 300) if at >= 0 else -1
        if end < 0:
            continue
        kept = _KEPT_IN.search(code[max(0, at - 200):at])
        git = git or _code_writes(code, at, end + 1) or bool(kept) and any(
            _code_writes(code, u.start(), u.end()) for u in itertools.islice(re.finditer(rf"\b{kept.group(1)}\b", code), 50))
        if not git and starts and " " in code[at:end]:             # os.system('cp x .git/hooks/y')
            git = _left_to_run(code[at + 1:end], None, (), depth + 1, cwd)[0]
        if git:
            break
    later = bool(has_later and (_CODE_SERVICE.search(code) or _COM_REGISTERS.search(code)
                                or (_WMI_CLASS.search(code) and _WMI_MAKES.search(code)) or (_RUN_KEY.search(code) and _SETS_VALUE.search(code))))
    if starts and not (git and later):
        flat = re.sub(r"(?m)^[ \t]*#.*$", "", re.sub(r",[ \t]{0,9}\r?\n", " ", code)).translate(_CODE_FLAT)
        later = later or bool(has_later and _CODE_LATER.search(flat))
        for m in itertools.islice(re.finditer(r"\bgit(?:\.exe)?[ \t]", flat), 0 if git else 50):
            git = git or _git_sets(flat[m.start():m.start() + 300].split("\n")[0].split())
    return git, "yes" if later else ""


# ---------------------------------------------------------------- credentials sent from a shell or a fetch

# Sending data with a fetch: curl/wget/Invoke-WebRequest flags. Short flags match their case only.
SENDS = re.compile(r"(?<!\S)(?:(?-i:-d|-F|-T)|--data[\w-]*|--form[\w-]*|--json|--upload-file|--post-data"
                   r"|--post-file|-Body|-InFile|-Form)(?=[\s=:]|$)"
                   r"|(?<!\S)(?:(?-i:-X)|--request|-Method)[\s:]*['\"]?(?:POST|PUT|PATCH)\b", re.I)
UPLOADS = re.compile(r"\.Upload(?:String|Values|Data|File)\b|\bPostAsync\b|\bGetRequestStream\b", re.I)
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
    exact: str = ""                                  # what an "always" saves where the subject would cover more than the one button
    parts: list = field(default_factory=list)        # a shell line's commands, for allow rules
    hard: str = ""                                   # a hard-deny reason
    backup: list = field(default_factory=list)       # existing files the call changes
    cwd: str = ""
    host: str = ""                                   # where a link leads, for the goal question
    question: tuple | None = None                    # (cache key, question, facts) to raise with
    no_checker: str = "allow"                        # with no checker: allow, ask, or click (asked, but not when another
                                                     # harness drives); one that fails to answer always asks
    control: tuple | None = None                     # (label, site or app) of the button a page question is about
    places: list = field(default_factory=list)       # folders outside the run's own it writes in
    creates: list = field(default_factory=list)      # new files it makes, kept once it is allowed
    secret_host: str = ""                            # a page where a secret was refused, kept on deny
    writes: list = field(default_factory=list)       # paths a file tool writes (for `edits` mode)
    removes: list = field(default_factory=list)      # paths a file tool removes (a move's source)
    admin: bool = False                              # a shell command through the administrator helper
    sends: dict = field(default_factory=dict)        # {control id: where its form sends}, relied on for a password
    elsewhere: str = ""                              # hosts a password's form sends to that the request does not name: asked
    later: str = ""                                  # it makes a task, service or start-up entry (LATER_WHY); "at": only
                                                     # the old `at 10:30 x` says so, and nothing else changes the system
    relaxed: dict = field(default_factory=dict)      # gate kind -> {kind, mode, by}: a setting let it through
    marks: list = field(default_factory=list)        # defence marks an ask carries (policy.DEFENCE_KINDS)
    password_to: str = ""                            # the other site a form with a filled-in password goes to (issue 94)
    typed: tuple = ()                                # (app, recent typing): kept by Gate.check (app-type.md)
    uploads: list = field(default_factory=list)      # the files it gives to a web page, as really attached
    copied: dict = field(default_factory=dict)       # of `uploads`: file -> {source: the packed folder it was in, or None}
    page_site: bool = False                          # of `uploads`: a page gave the site
    page_file: bool = False                          # and a page, or a program that read one, chose a file
    facts: dict | None = None                        # the tool's own, for _keep_created
    paths: dict = field(default_factory=dict, compare=False, repr=False)  # the paths resolved while it was judged
    mode: str = ""                                   # the permission mode it is judged in, from start to end (Gate.check)
    offline: list = field(default_factory=list)      # risky kinds the control's name reads as (risk_words),
                                                     # asked when no checker answers (FF-047)
    terminal: tuple | None = None                    # (window key, line so far) kept once the call runs
    sent: bool = False                               # judged a message (by rule or the checker): FF-028
    floor: tuple | None = None                       # (kind, why): the control's own name pays or deletes
    blind_ok: bool = False                           # a click on an unnamed point that `blind_commit = "allow"` lets by
                                                     # with no checker; for this one click, so _merge never carries it

    def add(self, kind: str, why: str) -> None:
        self.kinds.setdefault(kind, why)


def _expand(word: str, cwd: str) -> Path:
    word = word.strip("'\"")
    word = re.sub(r"^(~|\$HOME|\$env:USERPROFILE|%USERPROFILE%)(?=[\\/]|$)", lambda _: str(HOME), word,
                  flags=re.I)
    word = re.sub(r"[\\/]\*(\.\*)?$|(?<=[\\/])\*$", "", word) or word
    # Git Bash writes C:\Users\x as /c/Users/x: read it as the drive path, so the outside-path
    # checks see the real place (bash_run). On Windows only; a path with no drive letter is unchanged.
    if os.name == "nt":
        word = re.sub(r"^/([a-zA-Z])(?=/|$)", lambda m: m.group(1).upper() + ":", word)
        if re.fullmatch(r"[A-Z]:", word):
            word += "\\"
    p = Path(word)
    if not p.is_absolute():
        p = Path(cwd) / p
    return _resolved(p)


def _shell_credentials(call: Call, segs: list[Segment], ctx) -> None:
    """A fetch that sends a password, token or code; or sends anything to a site where typing a
    secret was refused earlier this run. By the command's syntax only, never by the site."""
    # The whole line first: a `;` inside `-Body @{user="1"; password="x"}` splits the fetch from
    # the field that names the secret, and .NET's Upload* methods send without a -Body.
    if any(_is_fetch(s) for s in segs):
        whole = " ; ".join(s.text for s in segs)
        if (SENDS.search(whole) or UPLOADS.search(whole)) and CRED_FIELD.search(whole):
            call.add("credentials", "it sends a password, token or code from the command line" + SECRET_MOVE)
            return
    for s in segs:
        if not _is_fetch(s):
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


_LOADS = {"-r", "--require", "--import", "--loader", "--experimental-loader", "--rcfile", "--init-file"}


def _program_words(raw: list[str], exts: tuple) -> list[str]:
    """Of an interpreter's words, those that may be its program or be loaded before it, not what the program is given."""
    out, before = [], ""
    for w in raw[1:]:
        if not w.startswith("-"):
            out.append(w)
            if before.lower() not in _LOADS and (not before.startswith("-") or Path(w).suffix.lower() in exts):
                break
        elif w.partition("=")[0].lower() in _LOADS and "=" in w:
            out.append(w.partition("=")[2])
        before = w
    return out


# What cmd runs itself, whatever file lies beside it.
_CMD_OWN = set("assoc break call cd chdir cls color copy date del dir echo endlocal erase exit for ftype goto if md mkdir mklink move path pause "
               "popd prompt pushd rd rem ren rename rmdir set setlocal shift start time title type ver verify vol".split())


def _batch_named(word: str, cwd: str, shell: str = "cmd") -> list[Path]:
    """The batch files `word` runs from `cwd` in `shell`: s.bat, *.bat of a loop, and s where s.bat is what Windows finds: with
    a folder (.\\s) not in bash, bare only in cmd. Not looked for on PATH: what is there is installed, and `npm` is such a
    file. Nor on the network: looking there can sign in."""
    word = ENV.sub(lambda m: os.environ.get(m.group(1) or m.group(2)) or m.group(0), word.strip().replace("^", "").lstrip("@").rstrip(". "))
    if not word or _on_network(word) or (_on_network(cwd) and not Path(word).is_absolute()):
        return []
    if not word.lower().endswith(batch_reading.SUFFIXES) and "*" not in word and "?" not in word and (
            shell == "bash" or (not re.search(r"[\\/:]", word) and (shell != "cmd" or word.lower() in _CMD_OWN))):
        return []
    return _once(("batch named", word, cwd), lambda: _batch_found(word, cwd))


def _batch_found(word: str, cwd: str) -> list[Path]:
    p = path_of(word, cwd)
    if p is None or not p.name or _on_network(p):
        return []
    try:
        if "*" in p.name or "?" in p.name:
            with os.scandir(p.parent) as entries:
                names = sorted(e.name for e in entries if e.name.lower().endswith(batch_reading.SUFFIXES))
            return [p.parent / n for n in names if fnmatchcase(n.lower(), p.name.lower())][:20]
        if p.suffix.lower() in batch_reading.SUFFIXES:
            return [p] if platform_paths.is_file(p) else []
        found = [q for e in batch_reading.SUFFIXES if platform_paths.is_file(q := f"{p}{e}")][:1]
        return [Path(q) for q in found if not platform_paths.is_file(f"{p}.com") and not platform_paths.is_file(f"{p}.exe")]
    except (OSError, ValueError):
        return []


_CMD_RUNS = re.compile(r"(?://?[a-z](?::\w+)?)*//?[ckr](?P<rest>.*)", re.I | re.S)
_BATCH_STARTERS = {"call", "start", "start-process", "saps", "invoke-item", "ii", "explorer", "invoke-command", "icm", "start-job", "."}


_START_IN = re.compile(r"(?<!\S)(?:/d|-work\w*)[ \t:]{0,9}(\"[^\"]*\"|'[^']*'|[^\s\"']+)", re.I)


_START_WORDS = re.compile(r"\bstart(?:\.exe)?[ \t]+(?:\"[^\"]*\"[ \t]+)?(?:/(?:d|affinity|node|machine)[ \t]+(?:\"[^\"]*\"|\S+)[ \t]*|/[a-z]+[ \t]*)*(?:\"([^\"]+)\"|([^\s\"/]\S*))", re.I)


def _batch_run(s: Segment, shell: str, depth: int = 0) -> list[tuple[Path, str]]:
    """(batch file, the folder it is started in) for those one command of `shell` runs: by name, through cmd /c, call, start and
    the like, or inside `( )`, `{ }`, `bash -c '...'`."""
    found, texts = [], [s.text]
    if "(" in s.text or "{" in s.text:
        texts += [s.text[m.start():m.end()] for m in re.finditer(r"[^{}()]+", mask(s.text))]
    for text in texts:
        at = _LEADING.match(text).end()
        c = s if text is s.text and not at else next(iter(segments(text[at:], s.cwd)), None)
        if c is None or not c.raw:
            continue
        found += [(p, c.cwd) for p in _batch_named(c.raw[0], c.cwd, shell)]
        name, words = _started_name(c), c.raw[1:]
        given = _SHELL_OF.get(name, "cmd" if name in ("start", "start-process", "saps") else shell)      # what reads what it starts
        if name in ("cmd", "%comspec%", "$env:comspec", "${env:comspec}"):
            given = "cmd"
            n, m = next(((n, m) for n, w in enumerate(words) if (m := _CMD_RUNS.fullmatch(w))), (0, None))
            inner = " ".join(w for w in ((m.group("rest") if m else ""), *words[n + 1:]) if w) if m else ""
            found += [(p, c.cwd) for w in words if w.lower().endswith(batch_reading.SUFFIXES) for p in _batch_named(w, c.cwd)]      # cmd < s.bat
            if inner and (whole := re.match(r"[^&|<>]+?\.(?:bat|cmd)(?![\w.])", inner, re.I)):       # a path with a space, its quotes gone
                found += [(p, c.cwd) for p in _batch_named(whole.group(0), c.cwd)]
        else:
            if name in _BATCH_STARTERS:
                there = [c.cwd]
                if (d := _START_IN.search(c.text)) and (p := path_of(d.group(1).strip("\"'"), c.cwd)) is not None:
                    there.append(str(p))
                for w in [w for w in words if w and not w.startswith(("-", "/"))][:3]:       # start "title" /d folder s.bat
                    found += [(p, there[-1]) for at in there for p in _batch_named(w, at, "")]
                if name == "start" and (m := _START_WORDS.search(c.text)):                    # and with no ending
                    found += [(p, there[-1]) for at in there for p in _batch_named(m.group(1) or m.group(2), at)]
            inner = "\n".join(t for kind, t in _inside(c) if kind == "shell")
        if inner and depth < 4:
            found += [f for x in segments(inner, c.cwd) for f in _batch_run(x, given, depth + 1)]
    return found


def _batch_lines(p: Path, cwd: str) -> list[Segment]:
    """The commands of a batch file started in `cwd`."""
    return _once(("batch lines", _key(p), cwd), lambda: segments(_body_text(p), cwd))


def _batch_next(p: Path, cwd: str) -> dict:
    """_batch_run for the lines of the batch file `p`, started in `cwd` or in its own folder."""
    def look():
        with _lines_of(p):
            return {(_key(q), there): (q, there) for at in dict.fromkeys((cwd, str(p.parent)))
                    for s in _batch_lines(p, at) for q, there in _batch_run(s, "cmd" if at == cwd else "")}
    return _once(("batch next", _key(p), cwd), look)


BATCH_FILES = 200           # of one command, those they call included


def _batch_started(seg: Segment) -> list[tuple[Path, str]]:
    """The batch files a command runs and those they run in turn, each with the folder it is started in. None for a line of a
    batch file: the command that ran the file has them."""
    def follow():
        found = {(_key(p), there): (p, there) for p, there in _batch_run(seg, _SHELL_OF.get(shell, shell))}
        todo = list(found.values())
        for p, there in todo:                       # grows as files are found
            for key, one in _batch_next(p, there).items() if len(found) < BATCH_FILES else ():
                if key not in found:
                    found[key] = one
                    todo.append(one)
        return list(found.values())
    if os.name != "nt" or (seen := _SEEN_PATHS.get()) is None or _IN_BATCH in seen:        # None: no call is judged
        return []
    shell = seen.get(_SHELL, "")
    return _once(("batch", seg.text, seg.cwd), follow)


def _batch_files(seg: Segment) -> list[Path]:
    """The batch files of _batch_started, and the other scripts their lines run (`powershell -File x.ps1`)."""
    def look():
        found = {}
        for p, there in started:
            found.setdefault(_key(p), p)
            with _lines_of(p):
                for q in (q for s in _batch_lines(p, there) for q in _named_scripts(s, s.cwd)):
                    if not _on_network(q):
                        found.setdefault(_key(q), q)
        return list(found.values())
    started = _batch_started(seg)
    return _once(("batch files", seg.text, seg.cwd), look) if started else []


def _script_paths(seg: Segment, cwd: str) -> list[Path]:
    """Script files a segment runs: `python x.py`, `pwsh -File x.ps1`, `.\\x.ps1`, `node x.js`, and batch files (_batch_files)."""
    return _named_scripts(seg, cwd) + _batch_files(seg)


def _named_scripts(seg: Segment, cwd: str) -> list[Path]:
    words = [str(p) for p in seg.words]
    out = []
    if seg.cmd in INTERPRETERS:
        exts = INTERPRETERS[seg.cmd]
        out += [p for w in words[1:] if (p := path_of(w, cwd)) is not None and p.suffix.lower() in exts and not platform_paths.unseen(p)]
        out += [p for w in _program_words(seg.raw, exts)        # on a network path it is not read but asked: only what is run
                if (p := path_of(w, cwd)) is not None and p.suffix.lower() in exts and platform_paths.unseen(p)]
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
    if re.search(r"(?<![\w-])(?:yay|paru|pikaur|trizen|aura)\b|\bmakepkg\b", low):
        return ("it builds and installs a package from the AUR, which runs that package's own build "
                "script and changes software on the whole machine")
    if re.search(r"\bwinget\b|\bchoco\b|\bscoop\b|\bmsiexec\b|\bapt\b|\bbrew\b|\bpacman\b|\bdpkg\b"
                 r"|\bdnf\b|\bzypper\b|\bsnap\b|\bflatpak\b|\bapk\b|\bnix-env\b", low):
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


# ---------------------------------------------------------------- lines that hide what they run
# internal notes, FF-037. A word-based reading of a command cannot judge what it cannot read:
# PowerShell given its script base64-encoded, a string run as code (Invoke-Expression, a script
# block made at run time), a command name built from strings, or a word split by cmd's caret,
# PowerShell's backtick, quotes or an empty variable (d^el, Re`move-Item, d"e"l, d%x%el). Such a
# line is `opaque_command` (asked; [approval] opaque_shell), and each de-obfuscated reading is
# judged as well, so a hidden delete still asks as a delete and a hidden hard deny is refused.
# Closely adapted from Freefall's normalize_windows_for_deny and _PS_ENCODED (MIT; see
# THIRD_PARTY_NOTICES.md).
_PS_SWITCH = "[-/\u2013\u2014\u2015]"
ENCODED_PS = re.compile(r"""(?<![\w-])(?:powershell|pwsh)(?:\.exe)?['"]?(?=[\s'"])[^;&|\r\n]*?\s['"]?"""
                        + _PS_SWITCH + r"""['"]?e(?:c|n(?:c(?:o(?:d(?:e(?:d\w*)?)?)?)?)?)?['"]?"""
                        r"""(?:[\s:]+['"]?(?P<b64>[A-Za-z0-9+/=]{8,}))?(?=[\s'",:]|$)""", re.I)
RUNS_STRING = re.compile(r"(?<![\w.-])(?:invoke-expression|iex)(?![\w.-])|\[\s*scriptblock\s*\]\s*::\s*create\b"
                         r"|\.\s*invokecommand\s*\.\s*(?:invokescript|newscriptblock)\b", re.I)
_PS_STR = r"""(?:'[^'\r\n]*'|"[^"\r\n$`]*")"""
BUILT_NAME = re.compile(rf"(?<![\w$])[&.]\s*\(\s*({_PS_STR}(?:\s*\+\s*{_PS_STR})+)\s*\)")
FORMAT_NAME = re.compile(rf"(?<![\w$])[&.]\s*\(\s*{_PS_STR}\s+-f\s")
_CARET_WORD = re.compile(r"(?<![\"'/])\^(?=[A-Za-z0-9_.-])")
_TICK_WORD = re.compile(r"`(?=[A-Za-z0-9_.-])")
_QUOTE_SPLIT = re.compile(r"""(?<=[A-Za-z])(['"])([\w./-]*)\1|(['"])([\w./-]*)\3(?=[A-Za-z])""")
_VAR_SPLIT = re.compile(r"(?<=[A-Za-z])(?:%[^%\s]+%|![^!\s]+!)(?=[A-Za-z])")


def _decoded_ps(value: str) -> str:
    """The script of `-EncodedCommand <value>` (UTF-16 little-endian), "" when it is not one."""
    import base64
    import binascii
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), validate=True)
        text = raw.decode("utf-16-le")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return ""
    return text if text and all(c.isprintable() or c in "\r\n\t" for c in text) else ""


def _hidden_readings(command: str) -> tuple[list[str], list[str]]:
    """(readings of `command` that differ from it, why it is opaque). Only ever adds to a verdict."""
    why, out = [], []
    masked = mask(command)
    for m in ENCODED_PS.finditer(command):
        why.append("it runs PowerShell given as an encoded command, which cannot be read before it runs")
        if m.group("b64") and (script := _decoded_ps(m.group("b64"))):
            out.append(script)
    if RUNS_STRING.search(masked):
        why.append("it runs a string as code (Invoke-Expression or a script block), which hides what it runs")
    if BUILT_NAME.search(command) or FORMAT_NAME.search(command):
        why.append("it runs a command whose name is built from strings")
    tricks = [re.search(r"[A-Za-z]\^[A-Za-z]", masked), re.search(r"[A-Za-z]`[A-Za-z]", masked),
              _QUOTE_SPLIT.search(command), _VAR_SPLIT.search(command)]
    if any(tricks):
        why.append("it splits a word with escape characters, quotes or a variable, which hides the command")
    reading = re.sub(r"\^\r?\n", "", command)
    reading = re.sub(r"`\r?\n", " ", reading)
    reading = BUILT_NAME.sub(lambda m: "& " + "".join(a or b for a, b in re.findall(
        r"""'([^']*)'|"([^"]*)\"""", m.group(1))), reading)
    reading = _QUOTE_SPLIT.sub(lambda m: m.group(2) if m.group(2) is not None else m.group(4), reading)
    reading = _CARET_WORD.sub("", reading)
    reading = _TICK_WORD.sub("", reading)
    reading = _VAR_SPLIT.sub("", reading)
    if reading != command:
        out.append(reading)
    return list(dict.fromkeys(r for r in out if r.strip() and r != command)), list(dict.fromkeys(why))


_SHELL_OF = {"bash": "bash", "sh": "bash", "zsh": "bash", "dash": "bash", "wsl": "bash", "powershell": "powershell", "pwsh": "powershell"}
_BODY_SHELL = {".ps1": "powershell", ".psm1": "powershell", ".sh": "bash", ".bash": "bash"}


_READINGS_MOST = 40
_MOVES = re.compile(r"(?<![\w-])(?:" + "|".join(sorted(CHANGE_DIR)) + r")(?![\w-])", re.I)
_NO_QUOTE_SIGNS = re.compile(r"['\"^]")                # `b'as'h` is a shell too


def _body_readings(body: str, path: Path) -> list[tuple[str, str]]:
    """A script file's text, and how its shell reads it where that differs (issue 99), each with its folder; a batch file has
    neither `#` nor `'`."""
    suffix = path.suffix.lower()
    return [(body, str(path.parent)), *_read_lines(body, str(path.parent), "cmd" if suffix in (".bat", ".cmd") else _BODY_SHELL.get(suffix, ""))]


def _line_readings(command: str, cwd: str, shell: str) -> list[str]:
    """The line as its shell reads it, where that may differ from what the rules see in it (cuse/shell_reading.py), and so for a
    line in it that is handed to a shell (`bash -c "..."`)."""
    return [text for text, _ in _read_lines(command, cwd, shell)]


_SHELL_WORD = re.compile(r"(?<![\w-])(?:" + "|".join(sorted(map(re.escape, SHELL_RUNNERS))) + r")(?:\.exe)?(?![\w-])", re.I)


@functools.lru_cache(maxsize=32)                    # asked for by several rules for the same script
def _read_lines(command: str, cwd: str, shell: str, depth: int = 0) -> tuple[tuple[str, str], ...]:
    """((reading, its folder), ...). The lines handed to a shell from one folder are joined, so that many of them are judged at once."""
    command = command if depth else unmarked(command)
    found = [(t, cwd) for t in readings(command, shell)]
    # A share of this PC's own drive is judged as the drive it is, beside the line as written (issue 112).
    found += [(plain, cwd) for t in (command, *(t for t, _ in found)) if (plain := platform_paths.own_drives(t)) != t]
    inner_ones: dict[tuple, None] = {}
    for text in (command, *(t for t, _ in found)) if depth < 4 else ():
        for s in segments(text, cwd) if _SHELL_WORD.search(_NO_QUOTE_SIGNS.sub("", text)) else ():
            kind, inner = _inline(s)
            if kind == "shell" and inner:
                name = _SHELL_OF.get(s.cmd, "cmd" if s.cmd == "cmd" else "")
                given = handed(inner)
                if given != inner:
                    inner_ones[given, s.cwd] = None
                inner_ones.update(dict.fromkeys(_read_lines(given, s.cwd, name, depth + 1)))
    joined: dict[str, list[str]] = {}
    for text, there in inner_ones:
        # Another line can follow when its quotes are closed, and no cd in it would move that line.
        if len(_split(text + "\n:")) == len(_split(text)) + 1 and not _MOVES.search(_NO_QUOTE_SIGNS.sub("", text)):
            joined.setdefault(there, []).append(text)
        else:
            found.append((text, there))
    found += [("\n".join(texts), there) for there, texts in joined.items()]
    if len(found) > _READINGS_MOST:
        raise _TooTangled()
    return tuple(dict.fromkeys(found))


def _shell(call: Call, command: str, cwd: str, ctx, shell: str = "", strict: bool | None = None) -> None:
    """Judge a shell line as it is written and as its shell reads it: the strictest stands (issue 99).
    `strict`: judge lines that hide what they run fully whatever policy.toml says (a line typed into a
    terminal window runs outside the shell sandbox); None: policy.toml's `strict`."""
    token = _UNREAD.set(unread := {})
    try:
        _shell_readings(call, command, cwd, ctx, shell, strict)
    finally:
        _UNREAD.reset(token)
    if unread and not call.hard:
        call.add("system", UNREAD_WHY)


def _shell_readings(call: Call, command: str, cwd: str, ctx, shell: str, strict: bool | None = None) -> None:
    if (seen := _SEEN_PATHS.get()) is not None:
        seen[_SHELL] = shell
    try:
        _shell_line(call, command, cwd, ctx, strict)
        for text, there in () if call.hard else _read_lines(command, cwd, shell):
            part = Call()
            _shell_line(part, text, there, ctx, strict)
            _add_reading(call, part)
            if call.hard:
                return
    except _TooTangled as e:
        call.hard = str(e) or _TANGLED


def _add_reading(call: Call, part: Call) -> None:
    """What another reading of the same line shows, added to the call; the line itself stays the subject."""
    subject, asked, cwd = call.subject, call.question, call.cwd
    # A delete with no list of what goes is asked: the list of another reading does not stand for it.
    unlisted = any("delete" in c.kinds and not c.removes for c in (call, part))
    later = call.later or part.later
    if "yes" in (call.later, part.later) or (later and any("system" in c.kinds and not c.later for c in (call, part))):
        later = "yes"
    git = GIT_WHY in (call.kinds.get("system"), part.kinds.get("system"))
    _merge(call, part)
    call.subject, call.cwd, call.later = subject, cwd, later
    call.parts = list(dict.fromkeys([*call.parts, *part.parts]))        # an allow rule has to cover what this reading shows
    call.backup, call.places, call.creates, call.removes = (list(dict.fromkeys(x)) for x in (call.backup, call.places, call.creates, call.removes))
    if unlisted:
        call.removes = []
    if later or git:
        call.kinds["system"] = LATER_WHY if later else GIT_WHY
    if asked is None and any(DEFAULT.get(k) != "allow" for k in call.kinds):
        call.question = None                        # it is asked anyway


def _shell_line(call: Call, command: str, cwd: str, ctx, strict: bool | None = None) -> None:
    call.subject, call.cwd = command, cwd
    call.parts = [p for p in re.split(r"\s*(?:;|&&|\|\||\||\n)\s*", command) if p.strip()]
    for pattern, why in HARD_DENY:
        if pattern.search(command):
            call.hard = why
            return
    hidden, opaque = _hidden_readings(command)
    for reading in hidden:                      # FF-037: the same rules on what it hides
        for pattern, why in HARD_DENY:
            if pattern.search(reading):
                call.hard = why + " (once its escapes or encoding are read)"
                return
        if what := cred_store(reading):
            call.hard = _cred_hard(what)
            return
    strict = _strict(ctx) if strict is None else strict
    if opaque and strict:                       # the hard denies above hold in every setting
        call.add("opaque_command", opaque[0])
    if what := cred_store(command):             # the command line names a credential store or DPAPI call
        call.hard = _cred_hard(what)
        return
    segs = segments(command, cwd)
    for s in segs:                              # a relative name, run from inside a profile folder
        if what := next((w for p in s.words if (w := cred_path(p))), ""):
            call.hard = _cred_hard(what)
            return
    # A script this run wrote, then runs, is scanned too: a credential grab written through a shell
    # redirect is caught at run time, not only when a file tool writes it.
    bodies = []
    for s in segs:
        for sp in _script_paths(s, cwd):
            try:
                with _lines_of(sp):
                    bodies += [(sp, t) for t, _ in _body_readings(_body_text(sp), sp)]
            except _TooTangled as e:
                call.hard = str(e) or _TANGLED
                return
            if what := next((w for p, t in bodies if p == sp and (w := cred_store(t))), ""):
                call.hard = f"the script {sp.name} it runs reaches a credential store ({what})" + SECRET_MOVE
                return
    if why := _harness_shell(segs, ctx) or _island_shell(command, cwd, ctx):
        call.hard = why
        return
    try:
        why = _key_service_shell(segs, 0, command)
    except _TooTangled as e:
        why = str(e) or _TANGLED
    if why:
        call.hard = why
        return
    try:
        why = _control_shell(command, cwd)          # the control program, its ports and its token
    except _TooTangled as e:
        why = str(e) or _TANGLED
    if why:
        call.hard = why
        return
    found = shell_kinds(command, cwd)
    words = [m.group(2) or m.group(3) for m in risk.PATH_WORD.finditer(command)]
    words = [w for w in words if w and not w.startswith("-") and len(w) <= 260]
    if found or SECRET_WRITE.search(command):
        for w in words:
            if why := secret_path(_expand(w, cwd)):
                call.hard = f"it writes {why}"
                return
    why, packed = _packed(command, segs, cwd)
    if why:
        call.hard = f"it packs or links a secret: {why}"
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
    changed = [p for s in segs for p in s.writes if platform_paths.exists(p) or "*" in p.name]
    rest_kinds = lambda attr: {k for s in segs if not getattr(s, attr) for k in _seg_kinds(s)}
    own_deletes = bool(deletes) and all(_key(p) in created for p in deletes) and "delete" not in rest_kinds("deletes")
    if deletes and "delete" not in rest_kinds("deletes"):
        call.removes += deletes             # every delete on the line names its paths: full auto may allow them
    own_writes = (bool(changed) and all(_key(p) in created for p in changed)
                  and not {"overwrite", "move", "rename"} & rest_kinds("writes"))
    # processes.register keeps one dict per process ({"pid", ...}); older states held bare ids.
    started = ({int(e["pid"] if isinstance(e, dict) else e) for e in (ctx.state.get("started_pids") or ())}
               if ctx is not None else set())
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
    elif _changes_system(command, cwd):
        call.add("system", "it changes Windows' settings, installed software or the disk" if os.name == "nt"
                 else "it changes the system's settings, services, users, installed software or a disk")
    for_git, call.later = _left_to_run(command, segs, bodies)
    if call.later and (for_git or "system" in call.kinds):
        call.later = "yes"
    if for_git or call.later:                       # its own words, over a more general reason
        call.kinds["system"] = LATER_WHY if call.later else GIT_WHY
    fetched = (RUNS_FETCHED, RUNS_FETCHED_INSIDE) if strict else (RUNS_FETCHED,)
    if any(p.search(r) for p in fetched for r in ([command, *hidden] if strict else [command])):
        call.add("install", "it runs code fetched from the web, which can install anything the page serves")
    for reading in (hidden if strict else []):   # what a hidden line does, by the same word rules
        for kind in shell_kinds(reading, cwd):
            if (mapped := SHELL_KINDS[kind]) and mapped not in call.kinds:
                call.add(mapped, f"it {commands.WHY[kind]} (once its escapes or encoding are read)")
        if _changes_system(reading, cwd) and "system" not in call.kinds:
            call.add("system", "it changes Windows' settings, installed software or the disk "
                               "(once its escapes or encoding are read)")
    there = risk.paths(command, cwd)
    if same := risk.emptied(mask(command), there):
        call.add("delete", f"it writes {same} while reading it, which empties it")
    # Outside the run's own folders: by each target, and by a cd elsewhere before a write.
    places = []
    for s in segs:
        places += [p.parent for p in s.writes + s.deletes if not inside(p, roots)]
        if not (s.writes or s.deletes) and not inside(Path(s.cwd), roots) \
                and WRITE_KINDS & set(_seg_kinds(s)):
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
                read_places.append(_folder_of(p))
    for p in dict.fromkeys(packed):                 # packing a file reads it, as copying it does
        if not inside(p, roots) and (place := outside_read_place(p, ctx)):
            call.add("outside_read", f"it reads {place}" + BROWSE)
            read_places.append(_folder_of(p))
    if read_places:
        call.places = list(dict.fromkeys(call.places + read_places))
    _shell_credentials(call, segs, ctx)
    call.creates = [p for s in segs for p in s.writes if not platform_paths.exists(p) and "*" not in p.name]
    if {"overwrite", "delete"} & set(call.kinds):
        call.backup = [str(_resolved(p)) for p in (Path(cwd, w) for w in there)     # a network one is looked at once allowed
                       if (platform_paths.away(p) or platform_paths.is_file(p)) and _key(p) not in created]
    # Rules found nothing that asks: the checker may still raise it. Down, it is asked (design 4).
    # Not when all the line writes is files the person's own words name, inside the run's folders:
    # that is what was asked for (bench, 15 Nov: eleven joins that wrote the named CSV were refused).
    written = [p for s in segs for p in s.writes]
    sends = any(_is_fetch(s) and SENDS.search(s.text) for s in segs)
    if written and not deletes and not sends and all(inside(p, roots) and _named_by_person(p, ctx)
                                                     for p in written):
        return
    if not call.kinds and pure_read(command, cwd):
        return                                  # only reads: no checker question (speed, 22 Nov)
    if all(DEFAULT.get(k) == "allow" for k in call.kinds):
        mine = [str(p) for p in map(Path, created) if any(_key(p) == _key(q) for q in deletes + changed)]
        facts = (f"Request: {getattr(ctx, 'goal', '')}\nCommand: {command}\nFolder: {cwd}\n"
                 f"Existing paths it names: {there or 'none'}"
                 + (f"\nFiles this run created itself earlier (not the person's): {mine}" if mine else ""))
        call.question = (("shell", command, cwd), SHELL_QUESTION, facts)
        call.no_checker = "allow"


def _file(call: Call, tool, f: dict, ctx, args: dict | None = None) -> None:
    p = _plain(f.get("path") or "")
    call.subject = str(p)
    roots = own_folders(ctx)
    if what := cred_path(p):                         # read or write, the path is a credential store
        call.hard = _cred_hard(what)
        return
    # A part of a call that only reads its path (convert_document's input, document-tools.md) is
    # judged as a read whatever the tool's own effect; the rest of the call says its writes.
    reads = (tool.effect == "read" or f.get("reads") is True) and not f.get("deletes")
    if (own := _harness_file(p, ctx)) is not None:   # the harness's settings, keys, hooks, index
        if not reads:
            call.hard = f"it changes {own.name}, the harness's own settings" + OWN_SETTINGS
            return
        if _secret_harness(own):
            call.hard = f"it reads {own.name}, which holds the harness's keys" + OWN_SETTINGS
            return
    if why := key_service_path(p, reads):            # the key service's folders and marker
        call.hard = why
        return
    if not reads and _island_holds(p, ctx):             # what is typed in the island is the person's word
        call.hard = _ISLAND_CHANGES
        return
    if places := {_control_place(p), _control_place(_resolved(p))} - {""}:
        if "token" in places:
            call.hard = _CONTROL_TOKEN
            return
        if not reads:                                # its folder moved or deleted takes the key with it
            call.hard = _CONTROL_SETTINGS if places == {"settings"} else _CONTROL_COPIES
            return
    if tool.effect != "read" and args:               # a script written here that names a credential grab
        body = str(args.get("content") or args.get("new") or "")
        if what := cred_document(p, body):
            call.hard = f"the script it writes names a credential store or secret-store call ({what})" + SECRET_MOVE
            return
    if reads:
        if why := private_path(p, roots):
            call.add("private_read", f"it reads {why}")
        elif place := outside_read_place(p, ctx):
            call.places = [_folder_of(p)]
            call.add("outside_read", f"it reads {place}" + BROWSE)
        return
    exists = bool(f["exists"] if "exists" in f else platform_paths.exists(p))
    if why := secret_path(p):
        call.hard = f"it writes {why}"
        return
    mine = _key(p) in _created(ctx)              # made by this run: its own to change, no copy
    if tool.effect == "write":
        (call.removes if f.get("deletes") else call.writes).append(p)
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
    real = _resolved(p)
    if (_git_code_path(p) or _git_code_path(real)) and not f.get("deletes") and not (
            real.name.lower().startswith("config") and isinstance((args or {}).get("content"), str)
            and not _git_settings_run(args["content"])):
        call.add("system", GIT_WHY)                 # settings written whole that run nothing are not asked
    if not any(real == r or r in real.parents for r in roots):
        call.places = [real.parent]
        call.add("outside_workdir", f"it writes {p}, outside the working folder" + KEEP)
    if os.name != "nt":
        if why := platform_paths.in_system(p):
            call.add("system", f"the file is in {why}")
    elif any(d == p or d in p.parents for d in risk.SYSTEM_DIRS):
        call.add("system", "the file is in a Windows or program folder")
    if exists and (platform_paths.away(p) or platform_paths.is_file(p)) and not mine:
        call.backup = [str(p)]


HAND_OVER = "; call ask_user so the person types it themself"
# Refusals that hold for the whole run and every tool: they name the one right move.
NEVER_CARD = "a card number is never typed or sent, by any tool, in this whole run" + HAND_OVER
NEVER_SECRET = ("a password, code or other secret is never typed or sent, by any tool (shell and web "
                "included), in this whole run" + HAND_OVER)
HELD_ALONE = ("a secret the request gave ({{password_1}} and the like) is typed only on its own, as the "
              "whole text of one field; never inside other text (free-mode.md)")


# ---------------------------------------------------------------- a secret the person gave (gaps item 1)

HOST_IN_TEXT = re.compile(r"\b[a-z][\w+.-]*://(?:[^/\s@'\"<>]*@)?(\[[^\]]+\]|[^/\s:'\"<>?#]+)"
                          r"|(?<![\w@.\-])((?:[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?\.)+[a-z]{2,}|localhost)(?![\w\-])",
                          re.I)
IP = re.compile(r"^\[?[\d.:a-f]+\]?$", re.I)


def person_texts(ctx) -> list[str]:
    """What the person wrote: the goal, and the notes they sent during the run (`user` events marked
    from_person). Never a page, a file or a tool result."""
    if getattr(ctx, "depth", 0):
        # A sub-agent's goal was written by the model, which may have read a page: only what the
        # person told the parent counts (handed down by delegate), never the child's own task.
        return [t for t in (getattr(ctx, "state", None) or {}).get("person_texts") or [] if t]
    texts = [str(getattr(ctx, "goal", "") or "")]
    events = getattr(getattr(ctx, "session", None), "events", None)
    if callable(events):
        try:
            seen = events()
            if seen and seen[0].get("type") == "start" and seen[0].get("from_phone"):
                texts = []          # a goal sent from a phone names no place either (mobile.md, Start)
            texts += [str(e.get("content") or "") for e in seen      # a phone's note names no place (mobile.md)
                      if e.get("type") == "user" and e.get("from_person") and not e.get("from_phone")]
        except Exception:
            pass
    return [t for t in texts if t]


def named_hosts(texts) -> set[str]:
    """The hosts the person's own words name: in addresses, or as bare domain names."""
    out = set()
    for t in texts:
        for m in HOST_IN_TEXT.finditer(t):
            h = (m.group(1) or m.group(2) or "").lower().strip(".[]")
            if h:
                out.add(h)
    return out


def _on_named_site(host: str, named: set[str]) -> bool:
    """The page is on a site the person named, or below it (login.example.com under example.com).
    Never a sibling under a shared parent: two apps on one hosting domain are different sites."""
    host = (host or "").lower().strip(".[]")
    if not host:
        return False
    for n in named:
        n = n.removeprefix("www.")
        if host == n or host.removeprefix("www.") == n:
            return True
        if not IP.match(host) and not IP.match(n) and host.endswith("." + n):
            return True
    return False


def goal_secret(text: str, url: str, ctx, what: str = "") -> bool:
    """May `text` be typed into a password or code field on the page at `url`? Only when the person's
    own words hold this exact value and name the page's site. A secret from a page, a file or a tool
    result never passes; nor does a card's details."""
    value = (text or "").strip()
    # A secret the person's words held out of the request (cuse/held.py). A value a model wrote
    # into a sub-agent's task is held too, but not given: it is judged as any other text.
    given = held.value_of(value, ctx, only_given=True)
    if given is not None:
        value = given
    if not value or "card" in (what or "").lower() or is_card(value) or held.kind_of(text, ctx) in ("card", "cvv"):
        return False
    texts = person_texts(ctx)
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])")
    if given is None and not any(pattern.search(t) for t in texts):
        return False
    return _on_named_site(urlparse(url or "").hostname or "", named_hosts(texts))


# Where the person's words give a password: "password X", "pass X", "pw: X", "password for ann is X",
# "password - X", "password to X", quoted; and "username and password ann X", "credentials ann:X".
_GIVES_PASSWORD = (r"(?<![\w.-])(?i:(?P<bare>pass)|pass(?:word|phrase|code)|pwd|pw)(?!\w)\s*"
                   r"(?:(?P<says>(?i:(?:(?:for|of|on|at)\s[^\n:;,]{1,60}?\s)?(?:is|was)(?:\s*:|\s)"
                   r"|(?:(?:for|of|on|at)\s[^\n:;,]{1,60}?)?[:=]))|(?i:to\s)|[-\u2013\u2014]\s)?\s*"
                   r"(?P<quote>[\"'`\u201c\u201d\u2018\u2019])?")
_GIVES_BOTH = (r"(?<![\w.-])(?i:credentials|(?:user(?:\s?name)?|e-?mail|login|id)\s*(?:and|&|/|\+)\s*pass(?:word)?)"
               r"\s*[:=]?\s*[^\s:/]+(?:\s*[:/]\s*|\s+(?i:and\s+)?)")
# "pass" alone is also a ticket or a verb: it counts only where the words before it are about signing in.
_SIGNING_IN = re.compile(r"\b(?:user(?:\s?name)?|log(?:ged)?[\s-]?(?:in|on)|sign(?:ed)?[\s-]?in|credentials|account|my\s+pass$|as\s+\S+\s+$)|@", re.I)
_E_MAIL = re.compile(r"[^@\s]+@[\w-]+(?:\.[\w-]+)+")


def goal_password(text: str, ctx) -> bool:
    """Is `text` a password by the person's own words: held as one (cuse/held.py), or given by them as
    one? With "is", ":" or quotes any text is; else only one word that does not read as a word, an
    address or a year ("search password manager reviews 2026", "username and password ann@x.org ...")."""
    value = (text or "").strip()
    if held.value_of(value, ctx) is not None:
        return held.kind_of(value, ctx) == "password"
    if len(value) < 3 or value.lower() in held.NOT_VALUES:
        return False
    texts = [t for t in person_texts(ctx) if value in t]
    if not texts:
        return False
    odd = (re.search(r"\d|[^\w\s\-'./,]", value) or len(re.findall(r"[A-Z]", value)) > 2) and not (
        re.search(r"\s", value) or _E_MAIL.fullmatch(value) or held.YEAR.fullmatch(value) or value.lower() in named_hosts(texts))
    end = re.escape(value) + r"(?![A-Za-z0-9])"
    given = re.compile(_GIVES_PASSWORD + end)
    return any(odd or m["says"] or m["quote"] for t in texts for m in given.finditer(t)
               if not m["bare"] or _SIGNING_IN.search(t[:m.end("bare")]) or _SIGNING_IN.search(t[:m.start()])) or \
        bool(odd) and any(re.search(_GIVES_BOTH + end, t) for t in texts)


def _held_card(text: str, url: str, call: "Call", ctx, label: str, host: str) -> bool:
    """Card details the person held in their request (a card number or CVV placeholder, or its
    value): with [approval] secrets at allow or ask, and the page on a site the request names, it
    is judged as `goal_card`; otherwise refused as every card number is. True when handled."""
    value = held.value_of(text, ctx)
    if value is None or not (is_card(value) or held.kind_of(text, ctx) in ("card", "cvv")):
        return False
    cfg = getattr(ctx, "config", None)
    if held.value_of(text, ctx, only_given=True) is not None and \
            policy.mode("secrets", cfg) in ("allow", "ask") and \
            _on_named_site(urlparse(url or "").hostname or "", named_hosts(person_texts(ctx))):
        call.add("goal_card", f"it types card details the request gave into {label or 'a field'} on {host}, "
                              f"a site the request names")
    else:
        call.hard, call.secret_host = NEVER_CARD, host
    return True


def _browser(call: Call, tool, args: dict, f: dict, ctx) -> None:
    role, label, url = str(f.get("role") or ""), str(f.get("label") or ""), str(f.get("url") or "")
    host = urlparse(url).hostname or ""
    call.subject = f"{host} {label}".strip()
    text = args.get("text")
    action = str(f.get("action") or tool.name.rsplit("_", 1)[-1]).lower()
    if f.get("then"):                               # an "always" for the one press is none for those after it
        call.subject += f" then {f['then']}"
    if f.get("pressed_by"):                         # a rule on the keys or the place refuses it as before
        if not label:                               # never the bare tool: an "always" for that covers every press
            call.subject = f"{host} a control without a name ({f['pressed_by']})".strip()
        call.parts = [f"{host} {f['pressed_by']}".strip()]
    goal = getattr(ctx, "goal", "")
    page = f"{f.get('title') or '(no title)'} at {host or url}"
    if action == "dialog":                          # OK on the page's own confirm box is a click
        if is_card(str(text or "")):
            call.hard, call.secret_host = NEVER_CARD, host
        elif args.get("accept"):
            call.question = (("dialog", host, label), CLICK_QUESTION,
                             f"Request: {goal}\nPage: {page}\nPressing OK on the page's box: \"{label}\"")
            call.no_checker, call.control = "click", (label, host)
            _label_floor(call, label, label, ctx)
        return
    if isinstance(text, str):                       # typing alone never goes to the checker
        if held.embedded(text, ctx):                # review R1: never inside longer text, any mode
            call.hard, call.secret_host = HELD_ALONE, host
            return
        if _held_card(text, url, call, ctx, label, host):
            return
        if is_card(text) or (getattr(tool, "name", "") in TYPING_TOOLS and split_card(text)):
            call.hard, call.secret_host = NEVER_CARD, host
            return
        if held.value_of(text, ctx) is not None:    # a secret the person held, typed in any field
            if goal_secret(text, url, ctx, str(f.get("secret_what") or "")):
                call.add("goal_secret", f"it types the secret the request gave into {label or 'a field'} "
                                        f"on {host}, a site the request names")
                return
            call.hard, call.secret_host = NEVER_SECRET, host
            return
        if f.get("secret") and not PLACEHOLDER.match(text):
            if goal_secret(text, url, ctx, str(f.get("secret_what") or "")):
                call.add("goal_secret", f"it types the password the request gave into {label or 'a field'} "
                                        f"on {host}, a site the request names")
                return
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
    then = f", then the keys {f['then']} on whatever has the keyboard by then" if f.get("then") else ""
    if action == "click" and role.lower() not in FIELD_ROLES:
        what = "Pressing " + (f.get("unsure") or f"{role} \"{label}\"") + (f", which submits the form {form}" if submits else "")
        if isinstance(f.get("checked"), bool):      # a toggle: say which way it goes
            what += f" (it is {'on' if f['checked'] else 'off'} now, so this turns it {'off' if f['checked'] else 'on'})"
        what += then
        key = ("click", host or str(f.get("app") or ""), role, label, f.get("checked"), *filter(None, (f.get("unsure"), f.get("then"))))
    elif submits:
        what = f"Submitting the form {form} by pressing Enter in {role or 'the field'} \"{label}\"" + then
        key = ("submit", host, role, form or label, *filter(None, (f.get("then"),)))
    else:
        return
    call.question = (key, CLICK_QUESTION, f"Request: {goal}\nPage: {page}\nAction: {what}")
    call.no_checker = "ask" if submits else "click"         # "Buy now" is often no form's button
    call.control = (label, host or str(f.get("app") or ""))
    where = "" if host else str(f.get("app") or "")
    state = "" if not isinstance(f.get("checked"), bool) else " turned off" if f["checked"] else " turned on"
    sends = f" sends the form {form}" if key[0] == "submit" and form else ""
    if (where or state or sends) and _said(label):  # the same words in another app, form or direction are another button
        call.exact = " :: ".join(filter(None, (where, call.subject, sends.strip(), state.strip())))
    # The control's own name, when it reads as a risky kind, is kept for when no checker answers (call.offline, FF-047).
    if action == "click":
        _label_floor(call, " ".join(dict.fromkeys(x for x in (label, str(f.get("inside") or "")) if x)),
                     str(f.get("title") or ""), ctx)
        if _strict(ctx) and risk_words.power_item(label) and str(f.get("app") or "").lower() in SHELL_HOSTS:
            call.add("system", f"it presses Windows' own \"{label}\", which ends, locks or restarts your session")


# screen.parse_target's point ("@640,480") and mark ("7", "mark 7", "#7") forms: aimed by place, not words.
BLIND_TARGET = re.compile(r"@\s*\d{1,5}\s*,\s*\d{1,5}|(?:mark|number|#)?\s*\d{1,3}", re.I)


def _blind_commit(call: Call, f: dict, ctx, app: str) -> None:
    """internal notes, FF-029, with `strict = true` only: a click by sight on a point that no
    control or text names (a bare point "@x,y" or a mark, with no words inside it: an icon) may be
    the Send or Pay button itself, and nothing can say which. In a run whose request pays or sends
    (risk_words.kinds of the person's own words), such a click asks as `blind_commit` in every
    mode (`[approval] blind_commit`, default ask). A click aimed by words, or with words inside,
    keeps the label floor on those words. `blind_commit = "allow"` also settles the question that is
    asked because there is no checker (owner, 27 Dec 2026), when the file says so itself (free mode is
    not enough), unless words were read under the point (`under`), `unasked = "block"` is set or the
    request forbids deleting; a checker's yes, or one that failed to answer, still asks."""
    if (f.get("action") != "click" or str(f.get("inside") or "").strip()
            or not BLIND_TARGET.fullmatch(str(f.get("target") or "").strip()) or not _strict(ctx)):
        return
    wants = set().union(*(risk_words.kinds(t) for t in person_texts(ctx))) & {"purchase", "message"}
    if wants:
        what = "pays" if "purchase" in wants else "sends"
        call.add("blind_commit", f"it clicks a point in {app} that no control or text names, and the "
                                 f"request {what}: it may be the button that {what}")
        config = getattr(ctx, "config", None)
        call.blind_ok = (policy.written("blind_commit", config) == "allow" and policy.mode("unasked", config) != "block"
                         and not f.get("under") and not any(NO_DELETING.search(t) for t in person_texts(ctx)))


# Windows' own shell: Start, the taskbar, its search, the lock and sign-in screens (FF-043).
SHELL_HOSTS = {"startmenuexperiencehost", "shellexperiencehost", "searchhost", "searchapp", "explorer",
               "logonui", "lockapp"}
FLOOR_WHY = {"purchase": "pays or orders", "delete": "deletes"}


def _strict(ctx) -> bool:
    """policy.toml's `strict = true`: the stricter asks ported from freefall (policy.strict)."""
    return policy.strict(getattr(ctx, "config", None))


def _label_floor(call: Call, label: str, around: str, ctx) -> None:
    """internal notes, FF-040/041/046: a control whose own name says it pays or deletes is
    that kind of action, whatever the checker answers: money and deletes are never the request's
    to allow (DEFAULT). Names that back out ("Cancel", "Keep") are never floored. Every risky kind
    the name reads as is kept for the checker's fallback (FF-047). The checker is still asked
    (its kind and confidence are logged); the floor only decides when it would let the call by."""
    label = str(label or "").strip()
    if not label or not _strict(ctx):
        return
    call.offline = sorted(risk_words.kinds(label))
    kind = risk_words.floor(label, around)
    if kind:
        call.floor = (kind, f"its name, \"{label[:60]}\", says it {FLOOR_WHY[kind]}; that is never the "
                            f"request's alone to allow")


# ---------------------------------------------------------------- files given to a web page (harness.md)

UPLOAD_NAME = re.compile(GENERIC, re.I)         # a browser's own store under its ordinary-sounding name
UPLOAD_SECRET = re.compile(r"id_(?:rsa|dsa|ecdsa|ed25519|xmss)[^.]*(?:\.(?!pub$).*)?|\.npmrc|\.envrc|\.pypirc|.*\.env"
                           r"|credentials\.json|.*\.ppk", re.I)
_PRIVATE_KEY = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY")


def _on_network(p) -> bool:
    """A network path, by its text: looking at one asks another PC, or makes Windows sign in to this one."""
    return os.name == "nt" and str(p).replace("/", "\\").startswith("\\\\")


def hides_file(p) -> bool:
    """A path form that names a file, or a network path, in another way than its plain path."""
    return os.name == "nt" and str(p).replace("/", "\\").startswith(("\\\\?\\", "\\\\.\\", "\\??\\"))


def own_share(p: Path) -> bool:
    """Is `p` a network path to this PC itself, or to a whole drive (C$, ADMIN$)? The rules know this
    PC's files by their drive path only."""
    if os.name != "nt" or not str(p).startswith("\\\\"):
        return False
    host, share, *_ = [*str(p).lstrip("\\").split("\\"), "", ""]
    host = host.split("@")[0].rstrip(".").lower()
    return (re.fullmatch(r"[a-z]\$|admin\$", share, re.I) is not None or _this_machine(host)
            or host.endswith(".ipv6-literal.net") or host == "wsl$"
            or host.split(".")[0] == os.environ.get("COMPUTERNAME", "").lower())


own_drive = platform_paths.own_drive


def _never_sent(p: Path, ctx, look: bool = True, own: dict | None = None) -> str:
    """Why `p` never goes to a page, whatever is allowed, or "". Stricter than reading: a .env of the
    project and the harness's settings may be read, but not sent off this PC. `look`: may it be opened. `own`:
    harness_files, for a caller that asks about many."""
    text, name = str(p), p.name.lower()
    if hides_file(p) or (os.name == "nt" and ":" in text[2:]):
        return f"it uploads {p}, a path form that hides which file it is; give the plain path"
    # Told by its text: looking at a network path would ask the network. A working folder on one is fine.
    if own_share(p) and not _norm(p).startswith(_norm(own_folders(ctx)[0]) + "\\"):
        return f"it uploads {p}, a network path to a PC's own drive; give the plain path, with its drive letter"
    if what := cred_path(p) or (p.name if UPLOAD_NAME.fullmatch(p.name) else ""):
        return _cred_hard(what, "uploads")
    if why := secret_path(p):
        return f"it uploads a secret: {why}" + SECRET_MOVE
    if UPLOAD_SECRET.fullmatch(name) or (p.suffix.lower() in (".pem", ".key") and look and _private_key(p)):
        return f"it uploads {p.name}, which holds a key or a login" + SECRET_MOVE
    own = (p if name in HARNESS_NAMES + INDEX_NAMES else None) if _on_network(p) else _harness_file(p, ctx, own)
    if own is not None:
        return f"it uploads {own.name}, one of the harness's own files; only the person sends those"
    return ""


def _private_key(p: Path) -> bool:
    if platform_paths.away(p):                       # not opened to see: its name says key
        return True
    try:
        with open(p, "rb") as fh:
            return _PRIVATE_KEY.search(fh.read(_limit("gate.script_chars") or -1).replace(b"\0", b"")) is not None
    except OSError:
        return False


def _upload(call: Call, tool, f: dict, ctx) -> None:
    """browser_upload: the files leave this PC for the page's site. Each is judged as a read of the file
    really attached (the tool's facts follow `..` and links), and one outside the run's folders is
    `outside_read` on any drive. A copy or archive is judged by what it was made of too. A site the
    person's words do not name is `leave_site`."""
    host = urlparse(str(f.get("url") or "")).hostname or ""
    call.host, call.uploads = host, [Path(p) for p in f["uploads"]]
    call.subject = f"{host or '(no site)'} <- {'; '.join(map(str, call.uploads))}"
    if why := next((why for p in call.uploads if (own_share(p) or hides_file(p)) and (why := _never_sent(p, ctx))), ""):
        call.hard = why                              # before anything looks at the path
        return
    known = _Known(ctx)
    call.copied = {p: came for p in call.uploads if (came := _made_of(p, ctx, known))}
    # The page writes the label: it never stands where the site does. A rule is held against each file.
    to = f"{host or '(no site)'} {f.get('label') or ''}".strip()
    call.subject = f"{to} <- {'; '.join(map(str, call.uploads))}"
    each: dict = dict.fromkeys(call.uploads)
    for came in call.copied.values():
        for q, folder in came.items():
            each.setdefault(q, folder)
    call.parts = [f"{to} <- {q}" for q in each]
    # The session folder holds the run's log too: only the long outputs saved in it are free to send.
    work, *session = own_folders(ctx)
    roots = [work, *(d / "out" for d in session)]

    def outside(place, why=""):                      # asked and remembered per file, or per packed folder
        if place not in call.places:
            call.places.append(place)
        call.add("outside_read", why or f"it uploads {place}, outside the working folder")
    own = harness_files(getattr(ctx, "config", None), getattr(ctx, "workdir", None))
    for q, folder in each.items():
        if q.name == REST:
            whole = folder or q.parent
            outside(whole, f"it uploads {whole}, which holds too many files to look for secrets in")
            continue
        away = _on_network(q) and q not in call.uploads      # the source of a copy: judged by its text alone
        if why := _never_sent(q, ctx, not away, own):
            call.hard = why
            return
        if away:
            if not _norm(q).startswith(_norm(work) + "\\"):
                outside(q)
            continue
        part = Call()
        if q in call.uploads:
            _file(part, tool, {"path": str(q), "reads": True}, ctx)
        else:                                        # one of maybe thousands: what is left of _file's rules for a read
            part.hard = key_service_path(q, True) or (_CONTROL_TOKEN if _control_place(q) == "token" else "")
        if part.hard:
            call.hard = part.hard
            return
        for kind, why in part.kinds.items():
            if kind != "outside_read":
                call.add(kind, why.replace("it reads", "it uploads", 1))
        if not inside(q, roots):
            whole = folder is not None and not inside(folder, roots)
            why = "" if whole else part.kinds.get("outside_read", "").replace("it reads", "it uploads", 1)
            outside(folder if whole else q, why)
    if not _on_named_site(host, named_hosts(person_texts(ctx))):
        call.add("leave_site", f"it uploads to {host or 'a page with no site'}, which the request does not name")


def _page_chose(call: Call, ctx) -> None:
    """Page text may tell the agent to attach another file, or to send it elsewhere. A file whose name
    outside text gave, or that a run_code program picked after reading such text, is `from_content`.
    That the run then listed the folder does not make the choice its own (unlike
    provenance.Store.origin), nor that it made a copy: what the copy is made of counts. The person's
    words do, and so do a file this run made, and one it gave to this site before (a page repeats
    the name). A site is a page's choice unless the person named it or the run went there first."""
    from . import provenance
    state = getattr(ctx, "state", None) or {}
    # A fresh sub-agent has what its parent's pages said under a key of its own (for_child).
    seen = state.get("browser_seen") or {}
    stores = [s for s in (state.get("provenance"), state.get("gate_outside")) if s is not None]
    program = (state.get("code_taint") or {}).get("outside")
    shown = " ".join([str(seen.get("text") or ""), *(str(c.get("label") or "") for c in seen.get("controls") or ())])
    shown, texts = provenance._plain(shown), person_texts(ctx)
    words = "\n".join(texts).casefold()
    given, free = state.get("browser_uploaded") or (), state.setdefault("browser_unnamed", set())
    call.page_file = bool(state.get("code_taint"))  # also a program that read private files
    # Naming an archive does not name each file in it: one that was taken out is judged by its own name.
    named = functools.lru_cache(None)(lambda folder: not _ARCHIVE.search(folder.name) and _named_folder(folder, texts, ctx))
    for p in call.uploads:
        for q, folder in {p: None, **call.copied.get(p, {})}.items():
            if q.name == REST or (q.name.casefold() in words and _named_by_person(q, ctx)) or (call.host, str(q)) in given \
                    or (q is p and p not in call.copied.get(p, ()) and _runs_own(p, ctx)) or (folder is not None and named(folder)):
                continue
            # A site that got a file nobody had named repeats its name: that is no choice of the page's.
            echo = {h for h, name in free if name == str(q) and (h, name) in given}
            where = next(filter(None, (s.named_file(q.name, echo) for s in stores)), "")
            if not where and provenance.names_file(shown, provenance._plain(q.name)):
                where = str(seen.get("url") or "the page")
            if where or program is not None:
                what = p.name if q is p else f"{p.name}, a copy of {q.name}"
                call.page_file = True
                call.add("from_content", f"it uploads {what}, which " + (f"{where} named" if where else
                         f"a run_code program that read {program or 'a page'} chose") + ", not the request")
            else:
                free.add((call.host, str(q)))
    if stores and call.host and not _on_named_site(call.host, named_hosts(texts)) and not _run_chose(call.host, state):
        call.page_site = True
        call.add("from_content", f"it uploads to {call.host}, which a page gave, not the request")


def _run_chose(host: str, state: dict) -> bool:
    """Did the run, or the parent of this sub-agent, go to this site before any outside text gave it?"""
    own, parent = state.get("provenance"), state.get("gate_outside")
    if parent is not None and _on_named_site(host, parent.chosen):
        return True
    return own is not None and _on_named_site(host, own.chosen) and not (parent is not None and parent.gave(host))


def _only_site(call: Call) -> bool:
    """`from_content` for the site alone, no file: a "session" yes may hold for it."""
    return bool(getattr(call, "page_site", False)) and not call.page_file


def for_child(ctx) -> dict:
    """What a fresh sub-agent is told of its parent's reading, for the files it gives to pages only: its
    other tools are judged as ever. Only what restricts: a copy of the parent's own files is not in it.
    gate_kin is the family's one list, so that what any of them copies later is known to all."""
    state = getattr(ctx, "state", None) or {}
    out = {"gate_copied": {k: list(v) for k, v in (state.get("gate_copied") or {}).items() if v}}
    if isinstance(getattr(ctx, "state", None), dict):
        out["gate_kin"] = _join_kin(ctx)
    if state.get("provenance") is not None:
        out["gate_outside"] = state["provenance"].outside_copy()
        out["gate_parent"] = state["provenance"]    # itself: what the child reads is added to it (Run.label)
    return out


def _named_folder(folder: Path, texts, ctx) -> bool:
    """Do the person's words name this folder, or one above it in the working folder? A name that is one
    plain word counts only beside "folder", in quotes or in a path."""
    folder = folder.parent if _wild(folder) else folder
    work = _resolved(getattr(ctx, "workdir", "") or os.getcwd())
    for d in [folder, *(u for u in folder.parents if work in u.parents)]:
        n = re.escape(d.name)
        word = rf"(?<![\w.\-]){n}(?![\w\-])"
        if not d.name or d == work:
            continue
        if d.name.isalpha():
            word = (rf"[\"'`\u201c\u2018\\]{n}(?![\w\-])|(?<![\w.\-/]){n}\\|{word}\s+(?:folder|directory)\b"
                    rf"|\b(?:folder|directory)\s+(?:(?:called|named)\s+)?{word}")
        if any(re.search(word, t, re.I) for t in texts):
            return True
    return False


# What a run copies, moves or packs, for `_upload` only: elsewhere a copy is the run's own file.

SHOWERS = {"get-content", "gc", "cat", "type", "get-item", "gi", "get-childitem", "gci", "ls", "dir"}
COPIERS = {"copy-item", "cpi", "copy", "cp", "xcopy", "scp", "rsync", "robocopy", "move-item", "mi", "move", "mv",
           "rename-item", "rni", "ren", "rename", "ln", "mklink", "new-item", "ni", "compress-archive"}
_SQUEEZERS = {"gzip": ".gz", "pigz": ".gz", "xz": ".xz", "bzip2": ".bz2", "zstd": ".zst", "brotli": ".br"}      # each file becomes one with this added
_WITH_VERB = {"7z", "7za", "7zr", "7zz", "rar"}      # the first word says what is done
PACKERS = {"tar", "bsdtar", "zip", "makecab", "jar", *_WITH_VERB, *_SQUEEZERS}
_COPY_PARAMS = ("-destination", "-destinationpath", "-newname", "-target", "-value", "-t", "--target-directory")
_COPY_WORD = re.compile(r"(?<![\w-])(?:" + "|".join(sorted(SHOWERS | COPIERS | PACKERS, key=len, reverse=True))
                        + r")(?:\.exe)?(?![\w-])|(?:copy|move|rename|replace|link)\w*\(", re.I)
_ARCHIVE = re.compile(r"\.(?:zip|tar|tgz|tbz2?|txz|gz|bz2|xz|t?zst|br|7z|rar|cab|jar)$", re.I)
_COPY_CODE = re.compile(r"(?:copy|move|rename|replace|link)\w*\(\s*r?(['\"])([^'\"]+)\1\s*,\s*r?(['\"])([^'\"]+)\3", re.I)


def _wild(p: Path) -> bool:
    return any(c in p.name for c in "*?[")


def _there(p: Path) -> bool:
    return _wild(p) or platform_paths.exists(p)


def _many(p: Path) -> bool:
    """Does `p` stand for several files: a folder, or a wildcard? Never asked of the network."""
    return not _on_network(p) and (_wild(p) or platform_paths.is_dir(p))


REST = "*"          # in a listing, a name no file has: there was more than gate.scan_entries


def _maybe_secret(path: str, name: str) -> bool:
    """May _never_sent refuse this file for its name? Text only: it is asked of every file past the first
    gate.copied_files of a folder."""
    low = name.lower()
    return (low.endswith((".pem", ".key", *SECRET_SUFFIXES)) or low.startswith(".env") or low in SECRET_NAMES
            or low in HARNESS_NAMES or low in INDEX_NAMES or UPLOAD_SECRET.fullmatch(low) is not None
            or UPLOAD_NAME.fullmatch(name) is not None or cred_path(path) != "")


def _matching(p: Path):
    """(name, is it a folder, is it a link, when it was made) for what a wildcard matches: one listing. Past
    gate.copied_files of them only folders and the names of secrets; REST at the end when there was more."""
    cap, want, n = _limit("gate.copied_files"), re.compile(fnmatch.translate(os.path.normcase(p.name))).match, 0
    most = _limit("gate.scan_entries")
    if platform_paths.unseen(p):
        return
    try:
        with os.scandir(p.parent) as found:
            for i, e in enumerate(found):
                if most is not None and i >= most:
                    yield REST, False, False, 0
                    return
                if want(os.path.normcase(e.name)):
                    n += 1
                    link = e.is_symlink() or e.is_junction()        # e.is_dir() would follow one, also to a share
                    folder = platform_paths.is_dir(e.path) if link else e.is_dir(follow_symlinks=False)
                    if cap is None or n <= cap or folder or _maybe_secret(e.path, e.name):
                        yield (e.name, folder, link,
                               getattr(e.stat(follow_symlinks=False), "st_birthtime", 0))
    except OSError:
        return


def _is_real(p: Path) -> Path:
    """`p`, noted as resolved: its folder is and it is no link, so thousands need not ask one by one."""
    if (known := _SEEN_PATHS.get()) is not None:
        known[str(p)] = p
    return p


def _listed(p: Path) -> list[Path]:
    """The files under a folder, or under what a wildcard matches, nearest first; a link as where it leads.
    Past gate.copied_files only those that may be secrets, by name; REST at the end when there was more."""
    cap, most, n, out, folders = _limit("gate.copied_files"), _limit("gate.scan_entries"), 0, [], []
    for name, folder, link, _ in _matching(p) if _wild(p) else ():
        q = _resolved(p.parent / name) if link else _is_real(p.parent / name)
        (folders if folder else out).append(q)
    folders += [] if _wild(p) else [_resolved(p)]
    for d in folders:                                # grows as folders are found
        if platform_paths.unseen(d):
            continue
        try:
            with os.scandir(d) as found:
                entries = sorted(found, key=lambda e: e.name)
        except OSError:
            continue
        secrets = secret_path(d / "x") != ""         # a folder of keys: whatever the file is called
        for e in entries:
            n += 1
            if most is not None and n > most:
                return [*out, _is_real(d / REST)]
            link = e.is_symlink() or e.is_junction()
            if not link and e.is_dir(follow_symlinks=False):
                folders.append(_is_real(Path(e.path)))
                continue
            q = _resolved(e.path) if link else None
            if cap is None or len(out) < cap or secrets or _maybe_secret(e.path, e.name) or q and _maybe_secret(str(q), q.name):
                out.append(q or _is_real(Path(e.path)))
    return out


class _NoNetwork(dict):
    """Resolved paths (_SEEN_PATHS) where a network path not yet resolved stays as it is written."""
    def get(self, key, default=None):
        known = super().get(key, default)
        return Path(os.path.normpath(key)) if known is None and _on_network(key) and own_drive(key) is None else known


def _copies(f: dict, workdir: str) -> list[tuple[Path, list[Path]]]:
    """[(path made, its sources)] for a shell line or a file tool that copies, moves, links or packs.
    Read from the line, so a script or a program that copies by itself is not seen. It only ever adds
    a question to a later upload: a line it cannot read is judged as it always was."""
    try:
        return _copies_of(f, workdir)
    except Exception:
        return []


def _copies_of(f: dict, workdir: str) -> list[tuple[Path, list[Path]]]:
    if f.get("parts"):                               # move_file, convert_document
        facts = [x for _, x in f["parts"] if x.get("path")]
        made = [x for x in facts if not x.get("reads") and not x.get("deletes")]
        came = [Path(x["path"]) for x in facts if x.get("reads") or x.get("deletes")]
        return [(Path(x["path"]), came) for x in made] if came else []
    command, cwd = str(f.get("command") or ""), str(f.get("cwd") or workdir)
    if not _COPY_WORD.search(command):
        return []
    out: list = []
    for text, there in dict.fromkeys([(command, cwd), *_read_lines(command, cwd, str(f.get("shell") or "").lower())]):
        shown: list[Path] = []                       # what the line has read so far, for the next in its pipe
        for s in segments(text, there):
            _segment_copies(s, shown, out)
            kind, inner = _inline(s)
            for t in segments(inner, s.cwd) if kind == "shell" else ():
                _segment_copies(t, shown, out)
        for m in _COPY_CODE.finditer(text):
            if (src := path_of(m.group(2), there)) and _there(src) and (dst := path_of(m.group(4), there)):
                _add_copy(out, dst, [src])
    return out


def _named_paths(words, cwd: str) -> list[Path]:
    """The paths these words give; PowerShell writes several as `a.txt,b.txt`."""
    out = []
    for w in filter(None, words):
        p = path_of(w, cwd)
        some = [w] if "," not in w or (p is not None and not _on_network(p) and platform_paths.exists(p)) else w.split(",")
        out += [q for x in some if x and (q := path_of(x, cwd)) is not None]
    return out


_TAR_DOES = re.compile(r"-[^\WfIbCTXHgKNVLFscruAxtd]*([cruAxtd])")


def _packs(cmd: str, words: list[str]) -> bool:
    """Does a PACKERS command with these words put files in an archive? Not when it lists, tests or unpacks one."""
    if cmd.endswith("tar"):
        if any(re.match(r"--(?:extract|get|list|diff|compare|delete)\b", w) for w in words):
            return False
        # The first letter that says so; one that takes a value ends its word (`-Izstd`, `-ftest.tar`).
        letters = (_TAR_DOES.match(w if n or w[:1] == "-" else "-" + w) for n, w in enumerate(words) if n == 0 and w.isalpha() or w[:1] == "-")
        return next((m.group(1) in "cruA" for m in letters if m), True)
    if cmd == "jar":
        return bool(words) and re.match(r"-?[a-zA-Z]*[cu]|--(?:create|update)\b", words[0]) is not None
    if cmd in _WITH_VERB:
        return bool(words) and words[0].lower() in ("a", "u", "m", "f")
    if cmd == "zip":
        return not any(re.fullmatch(r"-d|-sf|--(?:delete|show-files)", w) for w in words)
    return not (cmd in _SQUEEZERS and any(re.match(r"-[a-zA-Z0-9]*[dlt]|--(?:decompress|uncompress|list|test)\b", w)
                                          and not re.match(r"-[TSM]", w) for w in words))


# What packs or links without being named as a copy of its file: the names its command goes by, and the calls in code.
_LINKERS = {"ln", "link", "mklink", "fsutil", "new-item", "ni"}
_PACKS_OR_LINKS = PACKERS | _LINKERS | {"compress-archive"}
_PACK_WORD = re.compile(r"(?<![\w-])(?:" + "|".join(sorted(_PACKS_OR_LINKS, key=len, reverse=True))
                        + r"|zipfile\w*|tarfile|make_archive|\w*(?:link|link_to|linkSync)(?=\s*\()|CreateEntryFromFile)(?![\w-])", re.I)
_LINK_TYPE = re.compile(r"(?<!\S)-(?:it\w*|ty\w*)[\s:]+['\"]?(?:hardlink|symboliclink)\b", re.I)
# The word after one of these is left out, not packed; `find ! -name x` too.
_LEFT_OUT = re.compile(r"-x|--?exclude(?:-from)?", re.I)
# What puts the files it is given, or their names, in a pipe. Any other program's words say nothing of what it prints.
_NAMES_FILES = SHOWERS | {"head", "tail", "more", "less", "echo", "printf", "write-output", "resolve-path", "find"}
_FOR_EACH = re.compile(r"\bfor(?:each)?\s{0,3}\(?\s{0,3}\$?(\w{1,60})\s{1,9}in\s{1,9}([^;\n){]{1,300})", re.I)
_PACK_CALL = re.compile(r"(\w{1,60})\s{0,3}\(((?:[^()]|\((?:[^()]|\([^()]{0,200}\)){0,400}\)){0,1000})\)")
_PACK_CALLS = re.compile(r"make_archive|link|symlink|(?:sym|hard)?link_to|(?:sym)?linksync|createentryfromfile|create(?:hard|symbolic)link\w*", re.I)
_CODE_STRING = re.compile(r"(['\"])([^'\"\n]{1,400})\1")
_CODE_GIVES = re.compile(r"(\w{1,60})\s{0,9}=\s{0,9}(?:[\w.]{1,40}\(\s{0,9})?[rRuUbB]?(['\"][^'\"\n]{1,400}['\"])"
                         r"|\bfor\s{1,9}(\w{1,60})\s{1,9}in\s{0,9}[\[(]([^\])\n]{1,400})")
_CODE_ARCHIVE = re.compile(r"\b(\w{1,60})\s{0,9}=[^=;\n]{0,80}(?:zipfile|tarfile)\b|(?:zipfile|tarfile)[^\n]{0,300}?\)\s{1,9}as\s{1,9}(\w{1,60})"
                           r"|\b(\w{1,60})\s{0,9}=\s{0,9}\w{1,60}\.(?:ZipFile|TarFile|open)\(", re.I)


def _secret_word(word: str, cwd: str) -> str:
    """Why the file this word names is a secret, or "": read as the copy rule of _shell_line reads a word, so `$PWD/.env` too. A
    wildcard counts when it is written for one (`.env*`) and one is there; `*` and `.*` stand for the folder, packed as it is copied."""
    for w in (word, *word.split(",")) if "," in word else (word,):
        w = w.strip("{}()&,@'\"")
        if not w or len(w) > 260:
            continue
        p = _expand(w, cwd)
        if not _wild(p):
            if why := secret_path(p):
                return why
        elif re.search(r"[A-Za-z]", re.sub(r"\[[^\]]*\]", "", p.name)):
            if why := next((why for name, folder, *_ in _matching(p) if not folder and (why := secret_path(p.parent / name))), ""):
                return why
    return ""


def _pack_code(code: str, cwd: str) -> str:
    """The secret a program's text packs or links, or "": a string given to such a call, itself or by its name."""
    if not _PACK_WORD.search(code):
        return ""
    archives = held = None
    for m in _calls(code):
        name, before = m.group(1).lower(), code[max(0, m.start() - 200):m.start()]
        if name in ("write", "add"):                # of an open archive, not of a set or a file
            if archives is None:
                archives = {n for x in _CODE_ARCHIVE.finditer(code) for n in x.groups() if n}
            on = re.search(r"(\w+)\.$", before)
            if on.group(1) not in archives if on else not re.search(r"(?:zipfile|tarfile)[^;\n]*\)\.$", before, re.I):
                continue
        elif name in ("link", "symlink") and not before.endswith(".") and not re.search(r"\bimport\s[^;\n]*link", code):
            continue                                # a function of its own
        given = [x.group(2) for x in _CODE_STRING.finditer(m.group(2))]
        if names := set(re.findall(r"(?<![\w.'\"])[A-Za-z_]\w*", m.group(2))):
            if held is None:
                held = {x.group(1) or x.group(3): x.group(2) or x.group(4) for x in _CODE_GIVES.finditer(code)}
            given += [x.group(2) for n in names if n in held for x in _CODE_STRING.finditer(held[n])]
        if why := next((why for w in given if (why := _secret_word(w, cwd))), ""):
            return why
    return ""


def _calls(code: str):
    """Each call of _PACK_CALLS, `write` or `add` in the text, with what it is given."""
    for at in _PACK_NAMES.finditer(code):
        if m := _PACK_CALL.match(code, at.start()):
            yield m


_PACK_NAMES = re.compile(r"(?<!\w)(?:" + _PACK_CALLS.pattern + r"|write|add)(?=\s{0,3}\()", re.I)


def _packed(command: str, segs: list[Segment], cwd: str, depth: int = 0, fed: tuple = ()) -> tuple[str, list[Path]]:
    """(the secret this line packs or links, the files and folders it packs). A file in an archive, or under a second name, is a
    copy of it (issue 112). `fed`: the words that name what the line is given. What a script it runs packs is not read, as with a copy."""
    if depth > 4 or not _PACK_WORD.search(command):
        return "", []
    text, run = _no_bodies(command)
    text = _no_comments(text)
    if "=" in text and ("$" in text or "%" in text):
        text = _spelled(text, True)
    if "$" in text and (each := {m.group(1): m.group(2) for m in _FOR_EACH.finditer(text)}):       # `for f in .env; do tar -cf o.tar $f`
        text = re.sub(r"\$\{?(\w{1,60})\}?(?!\s+in\b)", lambda m: each.get(m.group(1), m.group(0)), text)
    for kind, body in run[:20]:
        why = _packed(body, segments(body, cwd), cwd, depth + 1)[0] if kind == "shell" else _pack_code(body, cwd)
        if why:
            return why, []
    if text != command:
        segs = segments(text, cwd)
    came, named = [], list(fed)                     # `named`: what the pipe carries, names or the content of files
    for s in segs:
        named = named if s.fed or s is segs[0] else []
        for one in _pack_pieces(s):
            if one.cmd in _PACKS_OR_LINKS:
                found = [_packed_by(one, named)]
            elif one.cmd in INTERPRETERS and "-m" in one.raw[1:3]:      # python -m zipfile -c o.zip x
                rest = one.raw[one.raw.index("-m") + 1:]
                tar = rest[:1] in (["zipfile"], ["tarfile"]) and ("-c" in rest or "--create" in rest)
                found = [_packed_by(Segment(one.text, "tar", one.cwd, raw=rest), named)] if tar else []
            else:
                given = tuple(named + (_named_words(one.raw[1:]) if one.cmd == "find" else []))
                found = [(_pack_code(inner, one.cwd), []) if kind == "code" else _packed(inner, segments(inner, one.cwd), one.cwd, depth + 1, given)
                         for kind, inner in _inside(one)]
            for why, more in found:
                if why:
                    return why, []
                came += more
        if s.cmd.lstrip("(") in _NAMES_FILES or s.text.lstrip("@( ")[:1] in ("'", '"'):
            named = named + _named_words(s.raw[1:] if s.cmd == "find" else s.raw)
    if "::" in text or "$" in text:                 # .NET from PowerShell; not what a string says
        plain = mask(text)
        for m in _calls(text):
            if _PACK_CALLS.fullmatch(m.group(1)) and plain[m.start()] == text[m.start()] and text[:m.start()].endswith((":", ".")):
                if why := next((why for x in _CODE_STRING.finditer(m.group(2)) if (why := _secret_word(x.group(2), cwd))), ""):
                    return why, []
    return "", came


def _pack_pieces(s: Segment):
    """The command itself, and those in its `{ }` and `( )`, where they may pack or link."""
    if not _PACK_WORD.search(s.text):
        return
    pieces = [s.text]
    if ("{" in s.text or "(" in s.text) and s.cmd not in _SAYS_ONLY:
        pieces += [s.text[m.start():m.end()] for m in re.finditer(r"[^{}()]+", mask(s.text))]
    for n, piece in enumerate(pieces):
        at = _LEADING.match(piece).end()
        if not n and not at:
            yield s
        elif _PACK_WORD.search(piece):
            yield from segments(piece[at:], s.cwd)[:1]


def _named_words(words: list[str], many: bool = False) -> list[str]:
    """The words that may name a file: no switch (but its value in `-Path:x`, `--add-file=x`, `-i!x`) and nothing that is left out.
    `many`: all words up to the next switch are left out, as zip reads `-x a b`."""
    out, n = [], 0
    if "-prune" in words:                           # `find . -path ./x -prune -o ...`: x is left out
        n = len(words) - words[::-1].index("-prune")

    def past(end):                                  # over the rest of a bracket
        nonlocal n
        while n < len(words) and end not in words[n - 1]:
            n += 1
    while n < len(words):
        w = words[n]
        n += 1
        if w[:1] == "-" and (w[-1] in "=!" or w[-1] == ":" and w[1] != "-") and n < len(words):       # `--exclude='.env'`: its quoted value is a word of its own
            w += words[n]
            n += 1
        if w in ("!", "-not"):                      # find's: `! -name x`, `! \\( ... \\)`
            n += 1 if "(" in "".join(words[n:n + 1]) else 2
            if "(" in words[min(n, len(words)) - 1]:
                past(")")
        elif _LEFT_OUT.fullmatch(w):
            n += 1
            if words[n - 1:n] and words[n - 1].startswith(("(", "@(")):
                past(")")
            while n < len(words) and (words[n - 1].endswith(",") or words[n].startswith(",")):      # `-Exclude a, b`
                n += 1
            while many and n < len(words) and not words[n].startswith("-"):
                n += 1
        elif w[:1] == "-" and len(w) > 1:
            if m := re.match(r"-(?:l\w*|pa?|pa\w+|ta\w*|va\w*):(.+)|-ir?\d*!(.+)|--add-file=(.+)", w, re.I):
                out.append(m.group(1) or m.group(2) or m.group(3))
        elif w:
            out.append(w)
    return out


def _packed_by(s: Segment, named: list[str]) -> tuple[str, list[Path]]:
    """_packed for one command of PACKERS, `Compress-Archive` or _LINKERS."""
    cmd, words = s.cmd, s.raw[1:]
    if cmd in PACKERS and not _packs(cmd, words):
        return "", []
    if (cmd in ("new-item", "ni") and not _LINK_TYPE.search(s.text)
            or cmd == "fsutil" and [w.lower() for w in words[:2]] != ["hardlink", "create"]):
        return "", []
    packs, out = cmd in PACKERS or cmd == "compress-archive", ""
    if cmd in _WITH_VERB or cmd in ("fsutil", "jar") or cmd.endswith("tar") and words and words[0].isalpha():
        words = words[1:]                           # `7z a o.7z x`, `tar cf o.tar x`
    if cmd == "compress-archive" and (at := next((n for n, w in enumerate(words) if re.match(r"-d", w, re.I)), None)) is not None:
        attached = words[at].partition(":")[2]
        out = attached or "".join(words[at + 1:at + 2])
        words = words[:at] + words[at + (1 if attached else 2):]
    given = _named_words(words, cmd == "zip")
    if cmd in ("mklink", "makecab"):
        given = [w for w in given if not re.fullmatch(r"/[A-Za-z]", w)]
    if packs:
        out = out or ("" if cmd in _SQUEEZERS else next((w for w in given if _ARCHIVE.search(w)), ""))
        given = [w for w in given if w != out]
    if why := next((why for w in (*given, *named) if (why := _secret_word(w, s.cwd))), ""):
        return why, []
    return "", _named_paths(given, s.cwd) if packs else []


def _segment_copies(s: Segment, shown: list, out: list) -> None:
    raw = [w.strip("{}()&") for w in s.raw]
    raw = [w for w in raw if w]
    names = [re.sub(r"\.exe$", "", w.lower()) for w in raw]
    i = next((i for i, w in enumerate(names) if w in COPIERS | PACKERS), None)
    if i is None:
        j = next((i for i, w in enumerate(names) if w in SHOWERS), None)
        if j is not None:
            _, words = _args(raw[j + 1:], (), names[j] in CMD_STYLE)
            named, _ = _args(raw[j + 1:], (), False)
            shown += [p for p in _named_paths([*words, named.get("-path"), named.get("-literalpath")], s.cwd)
                      if _there(p)]
        if s.writes and shown:                       # cat a > b; Get-Content a | Set-Content b
            for w in s.writes:
                _add_copy(out, w, [p for p in shown if _norm(p) != _norm(w)])
        return
    cmd = names[i]
    named, words = _args(raw[i + 1:], _COPY_PARAMS, cmd in CMD_STYLE or cmd == "mklink")

    def at(*keys):
        return next((named[k] for k in keys if named.get(k)), "")
    pack, dst, src = cmd in PACKERS or cmd == "compress-archive", "", []
    if cmd in PACKERS:
        if not _packs(cmd, raw[i + 1:]):
            return
        if cmd in _SQUEEZERS:
            for w in words:
                if p := path_of(w, s.cwd):
                    _add_copy(out, p.with_name(p.name + _SQUEEZERS[cmd]), [p])
            return
        dst = next((w for w in [*words, *named.values()] if w and _ARCHIVE.search(w)), "")
        src = [w for w in words if w != dst]
    elif cmd in ("new-item", "ni"):
        if (src := [at("-target", "-value")]) == [""]:
            return
        dst = at("-path") or (words or [""])[0]
        if named.get("-name"):
            dst = str(Path(dst or ".") / named["-name"])
    elif cmd == "mklink":
        dst, src = (words + ["", ""])[0], words[1:2]
    elif cmd == "robocopy":
        dst, src = (words + ["", ""])[1], words[:1]
    else:
        dst = at("-destination", "-destinationpath", "-newname", "-t", "--target-directory")
        if not dst and words:
            *words, dst = words
        src = [*words, at("-path"), at("-literalpath")]
    came = [p for p in _named_paths(src, s.cwd) if _there(p)
            or any(_norm(p) == _norm(made) for made, _ in out)] or list(shown)
    if not dst or not came or (to := path_of(dst, s.cwd)) is None:
        return
    if cmd in ("rename-item", "rni", "ren", "rename"):
        to = came[0].parent / Path(dst).name
    _add_copy(out, to, came, pack or cmd == "robocopy")


def _add_copy(out: list, to: Path, came: list, whole: bool = False) -> None:
    """`whole`: `to` is one thing made of them all (an archive), listed only when it is given to a page."""
    if whole:
        out.append((to, list(came)))
        return
    into = platform_paths.is_dir(to)
    names = [q for q in came if not _wild(q)]
    if not into or len(names) < len(came):
        out.append((to, list(came) if not into else [q for q in came if _wild(q)]))
    if into or len(came) > 1:                        # also for a folder that is not there yet
        out += [(to / q.name, [q]) for q in names]


# ctx.state["gate_copied"]: {made: [(source, many)]}, `many`: False for one file, True for a folder, the
# names a wildcard matched. []: made of the run's own files only.

def _sources(p: Path, ctx, own: dict | None = None) -> list | None:
    """[(source, folder or wildcard, the copied folder it was in)] of a file this run copied, moved or
    packed; [] for one the run made itself; None for any other. What another run of the family (its parent,
    a sub-agent, a sibling) put there counts too: it only adds sources, and makes no file this run's own.
    `own`: as in _never_sent."""
    came, kin = _own_sources(p, ctx, own), _kin_sources(p, ctx)
    if not kin:
        return came
    return list(dict.fromkeys([*([(p, False, None)] if came is None else came), *kin]))


# ctx.state["gate_kin"]: one list for all runs of a family, the same object in each: [_records of a run].
_NEAR = 5.0         # seconds: a command of one agent that began this shortly before another's may still have run


def _records(ctx) -> dict:
    """What this run keeps of its commands, themselves and not copies: what it adds later is seen too."""
    state = ctx.state
    return {"copied": state.setdefault("gate_copied", {}), "out_of": state.setdefault("gate_out_of", {}), "named": state.setdefault("gate_named", []),
            "by": state.setdefault("gate_shell_made", {}), "maybe": state.setdefault("gate_maybe", {}),
            "unpacked": state.setdefault("gate_unpacked", {}), "tool": state.setdefault("gate_tool_made", {}), "work": own_folders(ctx)[0]}


def _join_kin(ctx) -> list:
    """The family's list, with this run in it."""
    kin, mine = ctx.state.setdefault("gate_kin", []), _records(ctx)
    if not any(k["copied"] is mine["copied"] for k in kin):
        kin.append(mine)
    return kin


def _family(ctx) -> list[dict]:
    """The records of this run and of its family, this run's first."""
    mine = _records(ctx)
    return [mine, *(k for k in list(ctx.state.get("gate_kin") or ()) if k["copied"] is not mine["copied"])]


# "tool", ctx.state["gate_tool_made"]: {file one of cuse's own tools made: its _stamp, None until it is taken}. It
# is taken when the next command is judged, so before one can touch the file; once it differs, a command did.
# Not at any other call: those of one reply are all judged before the first of them has run.

def _by_tool(key: str, family: list[dict]) -> bool:
    """Did one of these runs write this file with a file tool (or download it), and none in the shell since?"""
    return any(key in k["tool"] for k in family) and not any(key in k["by"] for k in family)


def _look_at_tool_files(ctx, take: bool = False) -> None:
    """A file a tool made that is another now is the last command's (or commands', of agents side by side)."""
    family, mine = _family(ctx), _records(ctx)["tool"]
    ran = [(k, k["named"][-1][0]) for k in family if k["named"]]
    last = max((when for _, when in ran), default=0)
    for k in family:
        for key, was in list(k["tool"].items()):
            if was is None and not take:
                continue
            now = _stamp(Path(key))
            if was is None and (now or k["tool"] is not mine):      # another agent may be writing it just now
                k["tool"][key] = now
            elif now != was or now is None:
                k["tool"].pop(key, None)
                for other, when in ran:
                    if when >= last - _NEAR:
                        other["by"][key] = when


def made_by_tool(ctx, path) -> None:
    """For a tool that saves a file its call does not name (a picture, a trace): it is that tool's, as one
    written with write_file is, for a later upload only."""
    if isinstance(getattr(ctx, "state", None), dict):
        if "gate_kin" in ctx.state:
            _join_kin(ctx)
        _tool_wrote(Path(path), ctx, True)


def _tool_wrote(p: Path, ctx, new: bool) -> None:
    key, family = _key(p), _family(ctx)
    if new:
        for k in family:
            k["by"].pop(key, None)
            k["copied"].pop(key, None)
        family[0]["tool"][key] = None
    else:                                            # an edit: the file stays whose it was
        for k in family:
            if key in k["tool"]:
                k["tool"][key] = None


def _kin_sources(p: Path, ctx) -> list:
    mine, *others = family = _family(ctx)
    if not others or _on_network(p):
        return []
    key, out, near = _key(p), [], []
    tool = _by_tool(key, family)
    for k in others:
        out += _copied_there(p, key, k["copied"]) or ()
        if not tool and k["named"] and (found := _last_named(key, _born(p) if inside(p, [k["work"]]) else 0, k["by"], k["named"])):
            near.append(found)
    # Several agents at once: the last command of them all, and any that began just before it.
    last = max((when for when, _ in near), default=0)
    if (own := _last_named(key, _born(p), mine["by"], mine["named"])) is not None:
        last = max(last, own[0])
    for when, files in near:
        if when >= last - _NEAR:
            out += [(q, many, None) for q, many in files if _norm(q) != key]
    return out


def _own_sources(p: Path, ctx, own: dict | None = None) -> list | None:
    made = ctx.state.get("gate_copied") or {}
    if (came := made.get(_key(p))) is not None:
        return [(q, many, None) for q, many in came]
    if _key(p) in _created(ctx):                     # a secret stays one, whoever made the file
        return None if _never_sent(p, ctx, own=own) else [(q, many, None) for q, many in _named_for(_key(p), _born(p), ctx)]
    if came := _copied_there(p, _key(p), made):
        return came
    if not _made_since(p, ctx) or _never_sent(p, ctx, own=own):
        return None
    return [(q, many, None) for q, many in _named_for(_key(p), _born(p), ctx)]


def _copied_there(p: Path, key: str, made: dict) -> list | None:
    """The sources `made` (as gate_copied) has for this file, or for a folder it is in that was copied whole."""
    if came := made.get(key):
        return [(q, many, None) for q, many in came]
    real = _resolved(p)
    for up in real.parents if made else ():
        if not (came := [q for q, many in made.get(_norm(up)) or () if many]):
            continue
        rest = real.relative_to(up)
        came = [d for d in came if not _wild(d) or fnmatchcase(os.path.normcase(rest.parts[0]), os.path.normcase(d.name))]
        if came:
            return [((d.parent if _wild(d) else d) / rest, False, d) for d in came]
    return None


def _made_since(p: Path, ctx) -> bool:
    """A file of the working folder that was not there before a command of this run. The commands a run
    gives are its own; what they copied is found by _copies and _named_for."""
    start = ctx.state.get("gate_ran")
    if start is None or _on_network(p) or not inside(p, own_folders(ctx)[:1]):
        return False
    return _born(p) > start


def _born(p: Path) -> float:
    """When the file was made; 0 when that is not told (Linux): as if it was always there."""
    try:
        return 0 if platform_paths.away(p) else getattr(os.stat(p), "st_birthtime", 0)
    except OSError:
        return 0


# A copy the shell line does not show (a variable, a program's code) is known by the files the line names.
# ctx.state["gate_named"]: [(when a command was let run, [(file, many) as in gate_copied])], in that order;
# ctx.state["gate_shell_made"]: {file a shell line writes new: when}. Its text is not the run's own words.

_PIECE = re.compile(r"[^\s\"'`();|<>,=+{}]+")
_PROGRAMS = {".exe", ".com", ".cmd", ".bat", ".ps1", ".sh", ".py", ".js", ".mjs"}
# Does this text unpack an archive? Shell commands, and the calls of a program that do it.
# Every repeat is bounded: the text is the run's own, and up to gate.script_chars long.
_WORDS = r"(?:[^\s;|&]{1,300}[ \t]{1,9}){0,8}?"
_UNPACKS = re.compile(
    r"expand-archive|\b(?:un(?:zip|rar|xz|zstd|ar)|gunzip|bunzip2)\b|unpack|decompress|extract(?:all|todirectory|tofile|\w{0,30}\()"
    r"|--extract\b|zipfile\(|tarfile\.open|copyhere"
    r"|(?<![\w.])(?:7zz?|7z[ar]|(?:win)?rar)(?:\.exe)?[\"']?[ \t]{1,9}(?:-[^\s;|&]{1,300}[ \t]{1,9}){0,8}[ex]\b(?!\.)"
    r"|(?<![\w.])(?:gzip|bzip2|xz|zstd)(?:\.exe)?[\"']?[ \t]{1,9}" + _WORDS + r"-[a-z]{0,20}d"
    r"|(?<![\w.])(?:bsd)?tar(?:\.exe)?[\"']?[ \t]{1,9}(?:[a-z]{0,20}x|" + _WORDS + r"-[a-z]{0,20}x)[a-z]{0,20}(?=\s|$)", re.I)
_MOVES = re.compile(r"(?<![\w-])(?:cd|chdir|sl|pushd|set-location|push-location)(?![\w-])", re.I)


def _named_files(text: str, folders: list[str]) -> list[Path]:
    """The files that are there and that this text names, in quotes or as bare words: with an extension, or
    with a folder before the name. A name counts in each folder the text names, too (`Join-Path a b.txt`)."""
    out: dict[Path, None] = {}
    words = [w for w in dict.fromkeys([*(x.strip() for x in re.split(r"[\"'`\r\n]", text)), *_PIECE.findall(text)])
             if w and len(w) <= 1000 and not _on_network(w)]
    paths = list(itertools.islice((w for w in words if re.match(r"[A-Za-z]:[\\/]|[~/$%]", w) and re.search(r"[\\/]", w)), 200))
    named = list(dict.fromkeys(d for w in paths if (d := path_of(w, folders[0] if folders else "."))
                               and platform_paths.is_dir(d)))[:_FOLDERS]
    bare = {}                                        # b.txt, $d/b.txt: looked for in the folders named
    for w in words:
        ends = re.search(r"\.[\w~-]{1,12}$", w)
        if ends and named and re.fullmatch(r"[^\\/:*?]+|[$%][^\\/]*[\\/][^\\/:*?]+", w):
            bare[os.path.normcase(re.split(r"[\\/]", w)[-1])] = None
        if not ends and not re.search(r"[\\/][^\\/]+$", w) or "://" in w:
            continue
        for folder in folders:
            if not re.search(r"[~$%]|^/", w) and not platform_paths.is_file(os.path.join(folder, w)):
                continue                             # most words: told apart without resolving a path
            p = path_of(w, folder)
            if p is not None and platform_paths.is_file(p):
                out[p] = None
    for d in named if bare else ():
        for name in _among(d, bare):
            if platform_paths.is_file(q := os.path.join(d, name)):
                out[_resolved(q)] = None
    return list(out)


def _among(folder: Path, names: dict) -> list[str]:
    """Those of `names` that may be in the folder: when there are many it is listed once."""
    if len(names) <= 50:
        return list(names)
    try:
        with os.scandir(folder) as found:
            most = _limit("gate.scan_entries")
            return [n for e in itertools.islice(found, most) if (n := os.path.normcase(e.name)) in names]
    except OSError:
        return []


def _keep_named(call: Call, ctx, now: float) -> None:
    """Also in gate_unpacked: the archives of the person's that the line unpacks; in gate_maybe: files that
    a text the run wrote names, when the line reads that text. Those count only when the bytes are the same,
    for a report names files it holds nothing of."""
    f = call.facts or {}
    by = ctx.state.setdefault("gate_shell_made", {})
    if "command" not in f:                           # a file tool: the text is the run's own
        for p in dict.fromkeys([*call.creates, *call.writes]):
            _tool_wrote(p, ctx, p in call.creates)
        return
    command, cwd = str(f["command"]), str(f.get("cwd") or getattr(ctx, "workdir", "") or os.getcwd())
    folders = list(dict.fromkeys([cwd, *(s.cwd for s in (segments(command, cwd) if _MOVES.search(command) else ()))]))
    folders = [d for d in folders if not _on_network(d)]
    _join_kin(ctx)
    own, real, files = own_folders(ctx), [], _named_files(command, folders)
    maybe, unpacks = ctx.state["gate_maybe"], _UNPACKS.search(command) is not None
    if unpacks:
        files += [q for q in _archives_named(command, folders) if q not in files]
    for p in files:                                  # grows by what a script of the run's names
        if p.suffix.lower() in _PROGRAMS:
            if p.suffix.lower() not in (".exe", ".com") and _runs_own(p, ctx):
                text = _run_text(p)
                files += [q for q in _named_files(text, folders) if q not in files]
                unpacks = unpacks or _UNPACKS.search(text) is not None
            continue
        if _on_network(p):                           # an archive there: kept by its text
            real.append((p, False))
            continue
        if inside(p, TOOL_DIRS) and not inside(p, own) or inside(p, own) and _never_sent(p, ctx):
            continue                                 # a program's file, or a secret the program itself uses
        known = _sources(p, ctx)
        real += [(p, False)] if known is None or _unpacked(p, known, ctx) else []
        real += [(q, many) for q, many, _ in known or ()]
        if _key(p) in _created(ctx) and _key(p) not in by and not _ARCHIVE.search(p.name):
            some = "\n".join(m.group() for m in itertools.islice(_FULL_PATH.finditer(_run_text(p)), _PATHS))
            maybe.update(dict.fromkeys(q for q in _named_files(some, folders[:1]) if q.suffix.lower() not in _PROGRAMS))
    if unpacks:
        for q in [q for q, many in real if not many and _ARCHIVE.search(q.name)]:
            ctx.state["gate_unpacked"].setdefault(q, {})[now] = _stamp(q)
    ctx.state["gate_named"].append((now, list(dict.fromkeys(real))))
    by.update((_key(p), now) for p in call.creates if not _on_network(p))


_FULL_PATH = re.compile(r"(?<![\w:/.\\])(?:[A-Za-z]:[\\/]|~[\\/]|/(?!/))[^\r\n\"'`<>|]{1,400}")
_PATHS = 200        # of a text the run wrote: each costs a look at the disk while a command is judged


def _run_text(p: Path) -> str:
    with open(p, encoding="utf-8", errors="replace") as fh:
        return fh.read(_limit("gate.script_chars") or -1)


def _archives_named(command: str, folders: list[str]) -> list[Path]:
    """The archives a line that unpacks names by a wildcard or on the network. The last is not looked at."""
    out = []
    for w in dict.fromkeys(_PIECE.findall(command)):
        if not _ARCHIVE.search(w):
            continue
        if _on_network(w):
            out.append(Path(os.path.normpath(w)))
            continue
        for folder in folders:
            if (p := path_of(w, folder)) is not None and _wild(p) and not _on_network(p):
                out += [p.parent / name for name, folder_, _, _ in _matching(p) if name != REST and not folder_]
    return out


def _came_out(p: Path, archive: Path, ctx) -> list:
    """The marks (_stamp) `archive` had when the command that `p` was made by unpacked it; [] for no such."""
    key, born = _key(p), _born(p)
    ran = [(k, last[0]) for k in _family(ctx) if (last := _last_named(key, born, k["by"], k["named"])) is not None]
    latest = max((when for _, when in ran), default=0)
    return [k["unpacked"][archive][when] for k, when in ran if when >= latest - _NEAR and when in k["unpacked"].get(archive, ())]


def _unpacked(p: Path, known: list, ctx) -> bool:
    """Was `p` made by a command that unpacked one of its sources? Then a copy of `p` is one of `p` too,
    unless the archive turns out not to hold it (_Known.not_in): looked up when files go to a page."""
    out = {a: marks for a, many, _ in known if not many and _ARCHIVE.search(a.name) and (marks := _came_out(p, a, ctx))}
    if _ARCHIVE.search(p.name) or not out:
        return False
    ctx.state.setdefault("gate_out_of", {})[_key(p)] = out
    return True


def _keep_unpacked(call: Call, ctx) -> None:
    """An archive made and unpacked in one line: what is unpacked is what went into it."""
    f = call.facts or {}
    command, made = str(f.get("command") or ""), ctx.state.get("gate_copied") or {}
    if not made or not _UNPACKS.search(command):
        return
    cwd, last = str(f.get("cwd") or getattr(ctx, "workdir", "") or os.getcwd()), ctx.state["gate_named"][-1][1]
    for w in dict.fromkeys(_PIECE.findall(command)):
        if _ARCHIVE.search(w) and (p := path_of(w, cwd)) is not None and not _on_network(p):
            last += [x for x in made.get(_key(p)) or () if x not in last]


def _last_named(key: str, born: float, by: dict, ran: list) -> tuple | None:
    """(when, files) of the last command in `ran` before this file was made. Strictly before: a file made
    in the same clock tick as the next command is not that command's."""
    i = max(bisect.bisect_left(ran, born - 0.001, key=lambda x: x[0]),
            bisect.bisect_right(ran, by.get(key, 0), key=lambda x: x[0]))
    return ran[i - 1] if i else None


def _named_for(key: str, born: float, ctx) -> list:
    """[(file, many)] that the last command before `key` was made named: it may hold what they do. None for
    a file written with a file tool."""
    by, ran = ctx.state.get("gate_shell_made") or {}, ctx.state.get("gate_named") or []
    if _by_tool(key, _family(ctx)):
        return []
    last = _last_named(key, born, by, ran)
    return [(q, many) for q, many in last[1] if _norm(q) != key] if last else []


# ---- what is in a file tells where it came from, also when neither the line nor a date does

_ARCHIVE_BYTES = 256 * 1024 * 1024      # of a compressed archive, unpacked, that is gone through for its files
_ARCHIVE_FILES = 50_000                 # and files in it
_ARCHIVE_HEAD = 8 * 1024 * 1024         # bytes of names and sizes in one go
_FOLDERS = 8                            # folders of one line in which its bare names are looked for
_LEAST = 8                              # a shorter file is like many others


def _crc(fh, most: int | None = None) -> tuple[int, int] | None:
    """(size, CRC-32) of what is left to read, or None when that is more than `most`."""
    import zlib
    size = crc = 0
    while block := fh.read(1 << 20):
        size, crc = size + len(block), zlib.crc32(block, crc)
        if most is not None and size > most:
            return None
    return size, crc


class _Bounded:
    """A stream that ends in an error past `left` bytes: a tar's headers are held in memory by its reader."""

    def __init__(self, fh):
        self.fh, self.left, self.all = fh, _ARCHIVE_HEAD, _ARCHIVE_BYTES

    def read(self, n: int = -1) -> bytes:
        most = min(self.left, self.all) + 1
        got = self.fh.read(most if n < 0 else min(n, most))
        self.left, self.all = self.left - len(got), self.all - len(got)
        if min(self.left, self.all) < 0:
            raise ValueError("more than is looked through")
        return got


@functools.lru_cache(maxsize=64)
def _members_at(p: Path, changed: int, size: int) -> tuple[dict, dict] | None:
    """None is kept too: an archive too big to look in is gone through once, not for each file given to a page."""
    try:
        return _look_in(p, size)
    except PermissionError:                          # another program has it open now
        raise
    except Exception:
        return None


def _look_in(p: Path, size: int) -> tuple[dict, dict]:
    import bz2
    import gzip
    import lzma
    import tarfile
    import zipfile
    names: dict[str, str] = {}
    marks: dict[int, dict[int, str]] = {}

    def add(name, mark):
        names.setdefault(name.replace("\\", "/").split("/")[-1].casefold(), name)
        if mark[0] >= _LEAST:
            marks.setdefault(mark[0], {}).setdefault(mark[1], name)
    with open(p, "rb") as fh:                        # told by its first bytes, as the unpackers do
        head = fh.read(4)
        fh.seek(max(0, size - 65_557))
        tail = fh.read()
    if head[:2] == b"PK":                            # its list holds the sizes and the CRCs: nothing is unpacked
        at = tail.rfind(b"PK\5\6")
        if at < 0 or int.from_bytes(tail[at + 12:at + 16], "little") > _ARCHIVE_HEAD:
            raise ValueError("too long a list")
        with zipfile.ZipFile(p) as z:
            files = [i for i in z.infolist() if not i.is_dir()]
        if len(files) > _ARCHIVE_FILES:
            raise ValueError("too many files")
        for i in files:
            add(i.filename, (i.file_size, i.CRC))
        return names, marks
    kind = gzip if head[:2] == b"\x1f\x8b" else bz2 if head[:3] == b"BZh" else lzma if head == b"\xfd7zX" else None
    with (kind.open(p) if kind else open(p, "rb")) as fh:
        if kind and p.suffix.lower() in (".gz", ".bz2", ".xz") and not p.stem.lower().endswith(".tar"):
            if (mark := _crc(fh, _ARCHIVE_BYTES)) is None:
                raise ValueError("too big")
            add(p.stem, mark)
            return names, marks
        fh = _Bounded(fh)
        with tarfile.open(fileobj=fh, mode="r|") as t:       # one pass, front to back
            while (m := t.next()) is not None:
                t.members = []                       # it keeps them all otherwise
                if len(names) >= _ARCHIVE_FILES:
                    raise ValueError("too many files")
                fh.left = m.size + _ARCHIVE_HEAD
                if m.isfile():
                    add(m.name, _crc(t.extractfile(m)))
                fh.left = _ARCHIVE_HEAD
    return names, marks


def _stamp(p: Path) -> tuple[int, int] | None:
    try:
        st = None if platform_paths.away(p) else os.stat(p)
        return (st.st_mtime_ns, st.st_size) if st else None
    except OSError:
        return None


def _members(p: Path, marks=()) -> tuple[dict, dict] | None:
    """({plain name: name in the archive}, {size: {CRC: name in the archive}}); None when it cannot be told:
    another kind of archive, one that is gone, on the network, too big, or (`marks`) changed since."""
    if (now := _stamp(p)) is None or marks and now not in marks:
        return None
    try:
        return _members_at(p, *now)
    except Exception:
        return None


def _in_archive(archive: Path, name: str) -> Path:
    """A member, as a path under its archive: its name is judged like any other file's."""
    parts = [x.replace(":", "_") for x in re.split(r"[\\/]", name) if x not in ("", ".", "..")]
    return _is_real(archive.joinpath(*parts))


class _Known:
    """The files that commands of the family named, and what is in the archives they unpacked, by size and
    CRC: a file with the same bytes is a copy, whatever made it. Looked at only when files go to a page."""

    def __init__(self, ctx):
        _look_at_tool_files(ctx)
        self.ctx, self.family = ctx, _family(ctx)
        self.named = {q for k in self.family for _, files in list(k["named"]) for q, many in files if not many}
        self.named |= {q for k in self.family for q in list(k["maybe"])}
        self.own = harness_files(getattr(ctx, "config", None), getattr(ctx, "workdir", None))

    @functools.cached_property
    def sizes(self) -> dict:
        """{size: [files named]}."""
        out: dict[int, list] = {}
        for q in self.named:
            if (mark := _stamp(q)) and mark[1] >= _LEAST:
                out.setdefault(mark[1], []).append(q)
        return out

    @functools.cached_property
    def inside(self) -> list:
        """[(archive, its marks)] of those unpacked."""
        marks: dict = {}
        for k in self.family:
            for a, then in list(k["unpacked"].items()):
                marks.setdefault(a, []).extend(then.values())
        return [(a, got[1]) for a, then in marks.items() if (got := _members(a, then)) is not None]

    def not_in(self, p: Path) -> bool:
        """Was `p` made beside the files of an archive (_unpacked), and is it none of them?"""
        key = "" if _on_network(p) else _key(p)
        came = [k["out_of"][key] for k in self.family if key in k["out_of"]]
        got = [_members(a, marks) for out in came for a, marks in out.items()]
        return bool(got) and all(g is not None and p.name.casefold() not in g[0] for g in got)

    @staticmethod
    @functools.lru_cache(maxsize=4096)
    def _mark(p: str, changed: int, size: int) -> int:
        with open(p, "rb") as fh:
            return _crc(fh)[1]

    def _same(self, p: Path) -> list[tuple[Path, Path | None]]:
        """[(source, its archive or None)] with the bytes of `p`."""
        if (mark := _stamp(p)) is None:
            return []
        some, held = self.sizes.get(mark[1]) or (), [(a, marks[mark[1]]) for a, marks in self.inside if mark[1] in marks]
        out, key = [], _key(p)
        try:
            mine = self._mark(str(p), *mark) if some or held else 0
        except OSError:
            return []
        for q in some:
            try:
                if _key(q) != key and self._mark(str(q), *_stamp(q)) == mine:
                    out.append((q, None))
            except (OSError, TypeError):             # gone since
                pass
        return out + [(_in_archive(a, crcs[mine]), a) for a, crcs in held if mine in crcs]

    def origins(self, p: Path) -> tuple[list | None, list]:
        """(_sources(p), [(file, its archive or None)] more): `p` itself is among the second when it is the
        person's although this run put it there, for it came out of an archive of theirs."""
        came, more = _sources(p, self.ctx, self.own), []
        if _by_tool(_key(p), self.family):
            return came, more                        # written with a file tool: the run's own text, or a download
        for a in [q for q, many, _ in came or () if not many and _ARCHIVE.search(q.name)]:
            if (got := _members(a, marks := _came_out(p, a, self.ctx))) is None:     # not to be told: all it was unpacked into is the person's
                more += [(p, None)] if marks and not _ARCHIVE.search(p.name) else []
            elif p.name.casefold() in got[0]:
                more.append((p, None))
        for q, a in self._same(p) if not more else ():      # its source is known by now: no need to read it
            if a is None:
                known = _sources(q, self.ctx)
                more += [(q, None)] if known is None else [(d, None) for d, many, _ in known if not many]
            else:
                more += [(p, None) if q.name.casefold() == p.name.casefold() else (q, a), (a, None)]
        return came, list(dict.fromkeys(more))


def _made_of(p: Path, ctx, known: _Known | None = None) -> dict:
    """{file of the person's: the packed folder or the archive it was in, or None} that `p` was copied, moved,
    packed or unpacked from; `p` itself when it came out of an archive of theirs."""
    out, done, known = {}, set(), known or _Known(ctx)
    made = {key: came for k in reversed(_family(ctx)) for key, came in list(k["copied"].items())}

    def add(d, many, folder):
        if not many or isinstance(many, tuple):      # one file, or what a wildcard matched: found when the copy was made
            for q in [_is_real(d.parent / name) for name in many] if many else [d]:
                if not known.not_in(q):
                    out.setdefault(q, folder)
            return
        if _key(d) in done:
            return
        done.add(_key(d))
        if _wild(d) or platform_paths.is_dir(d):
            for q in _listed(d):
                came, more = known.origins(q)
                if came is None:
                    out.setdefault(q, d)
                for source, _ in more:
                    out.setdefault(source, d)
                for source, several, inner in came or ():
                    add(source, several, inner or d)
            return
        out.setdefault(d, folder)                    # gone since: what had been put there
        for key, came in list(made.items()):
            if key == _key(d) or key.startswith(_key(d) + os.sep):
                for source, several in came:
                    add(source, several, folder)
    came, more = known.origins(p)
    for d, many, _ in came or ():
        add(d, many, None)
    for source, archive in more:
        out.setdefault(source, archive)
    return out


def _runs_own(p: Path, ctx) -> bool:
    """Did this run make `p`? A copy too: what it was made of is judged beside it (_made_of)."""
    return _key(p) in _created(ctx) or _key(p) in (ctx.state.get("gate_copied") or {}) or _made_since(p, ctx)


def _keep_copies(call: Call, ctx) -> None:
    f = call.facts or {}
    copies = _copies(f, str(getattr(ctx, "workdir", "") or os.getcwd())) if f.get("parts") or "command" in f else []
    if not copies and not (call.creates and "gate_copied" in ctx.state):
        return
    made = ctx.state.setdefault("gate_copied", {})
    for p in call.creates:                           # written new: whatever was copied there before is gone
        for k in _family(ctx):
            k["copied"].pop(_key(p), None)
    for to, came in dict.fromkeys((to, tuple(came)) for to, came in copies):
        real: list = []
        # The command may yet fail: what is there now, and not the run's, still counts.
        for q in [*came, *([to] if platform_paths.is_file(to) else [])]:
            many = _many(q)
            if many and _wild(q):                    # each by its name now, since a move takes them away
                base, names, start = _norm(q.parent) + os.sep, [], ctx.state.get("gate_ran", float("inf"))
                for name, folder, link, born in _matching(q):
                    key = base + os.path.normcase(name)
                    if (known := made.get(key)) is not None:
                        real += known
                    elif folder or link:
                        real.append((_resolved(q.parent / name), folder))
                    elif not (key in _created(ctx) or born > start) or _never_sent(q.parent / name, ctx):
                        names.append(name)
                    else:
                        found = _named_for(key, born, ctx)
                        real += found
                        if _unpacked(q.parent / name, [(d, m, None) for d, m in found], ctx):
                            names.append(name)
                many = tuple(names) or True
            known = None if many or _on_network(q) else _sources(q, ctx)
            real += [(q if _wild(q) else _resolved(q), many)] if known is None or _unpacked(q, known, ctx) else []
            real += [(d, m) for d, m, _ in known or ()]
        if any(many for _, many in real):            # a folder can be copied into more than once
            real = [*made.get(_key(to), ()), *real]
        made[_key(to)] = list(dict.fromkeys(real))


def _open(call: Call, url: str, workdir: str, ctx=None) -> None:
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
        work = _resolved(workdir)
        if p is not None and (what := cred_path(p) or ("" if (own := _harness_file(p, ctx)) is None
                                                       or not _secret_harness(own) else own.name)):
            call.hard = f"browser_open never shows a file of keys or saved logins ({what})"
            return
        if p is not None and (_resolved(p) == work or work in _resolved(p).parents):
            return
        call.add("local_file", f"it opens {p or url}, a file outside the work folder")
        return
    call.hard = (f"browser_open opens http(s) pages, about:blank and files in the work folder, never a "
                 f"{scheme or 'schemeless'}: address")


# A script that makes pointer or keyboard input itself: it skips the check the screen tools make
# (is the window under the point still the one that was looked at?).
SYNTHETIC_INPUT = re.compile(
    r"\bSendInput\b|\bmouse_event\b|\bkeybd_event\b|\bSetCursorPos\b|\bSendKeys\b|\bSendWait\b"
    r"|\bpyautogui\b|\bpynput\b|\bpydirectinput\b|\bxdotool\b|\bydotool\b|\bAutoHotkey\b|\bnircmd\b"
    r"|\bPostMessage[AW]?\b|\[System\.Windows\.Forms\.Cursor\]::Position\s*=", re.I)


def _synthetic_input(call: "Call", command: str, cwd: str, shell: str = "") -> None:
    if call.hard:
        return
    text = command
    paths = [p for t, there in ((command, cwd), *_read_lines(command, cwd, shell)) for seg in segments(t, there) for p in _script_paths(seg, seg.cwd)]
    for path in dict.fromkeys(paths):               # and the scripts the command runs
        text += "\n" + _body_text(path)
    if SYNTHETIC_INPUT.search(text) and not call.hard:
        call.add("synthetic_input", "it sends pointer or keyboard input from a script, which skips the "
                                    "window check; use the screen tools instead")


LEAVES = {"message", "credentials", "account", "purchase", "goal_secret"}


_WHOLE_HOST = re.compile(r"([a-z0-9.-]{1,253}|\[[0-9a-f:.]{2,45}\])(?::\d{1,5})?")


_LOOPBACK = {"localhost", "127.0.0.1", "[::1]"}
_COUNTRY_SECOND = {"co", "com", "org", "net", "gov", "gob", "gouv", "go", "ac", "edu", "or", "ne", "mil", "nom", "gen", "ltd", "plc", "me", "sch", "nhs"}


def _site_of(host: str) -> str:
    """The site a host is part of: its last two labels, three under a country's own second level (example.co.uk); an
    address in numbers is itself. Two sites on one hosting domain count as one here: no list of those is kept."""
    host = host.lower().strip(".")
    if host in _LOOPBACK or re.fullmatch(r"[\d.]+|\[.*\]", host):
        return "localhost" if host in _LOOPBACK else host
    parts = host.split(".")
    return ".".join(parts[-3 if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in _COUNTRY_SECOND else -2:])


def url_host(f: dict) -> str:
    host = urlparse(str(f.get("url") or "")).hostname or ""
    return f"[{host}]" if ":" in host else host


def _other_site(target, page_host: str, texts) -> bool:
    """Is `target`, a form's host with its port, on another site than the page and than those the person named? Text that
    is no whole host (a script's address: "") is no: where that sends is not known."""
    if not isinstance(target, str) or not target:
        return False
    m = _WHOLE_HOST.fullmatch(target.lower().replace("_", "-"))         # a host may hold a "_"
    if m is None:
        return True
    host = target.lower()[:m.end(1)]
    return not (_site_of(host) == _site_of(page_host) or _on_named_site(host, named_hosts(texts)))


def _password_stays(f: dict, texts) -> bool:
    """Every place the password box's form can send to (browser.control_facts reads them from the
    page) is one whole host on a site the person named. Not read, no form or another site's frame: no."""
    sends = f.get("sends_to")
    if not isinstance(sends, list) or not sends:
        return False
    named = named_hosts(texts)
    hosts = [_WHOLE_HOST.fullmatch(s) if isinstance(s, str) else None for s in sends]
    return all(h and _on_named_site(h.group(1), named) for h in hosts)


UNREAD = "a place that could not be read"


def _password_leaves(call: "Call", f: dict, ctx) -> None:
    """A form that holds a filled-in password (the browser's, the person's, or typed earlier) and is sent to another site than
    its page's and those the request names (browser._password_to): asked, however it is sent (issue 94). Asked too when a
    page with a password box could not say."""
    if call.hard or not (f.get("password_to") or f.get("password_unread")):
        return
    texts, here = person_texts(ctx), url_host(f)
    if away := sorted({to if _WHOLE_HOST.fullmatch(to.replace("_", "-")) else "an address that is no plain host"
                       for to, at in f.get("password_to") or () if _other_site(to, at or here, texts)}):
        call.password_to = ", ".join(away)
        call.add("credentials", f"it sends the password filled in on the page to {call.password_to}, another site than {here or 'this page'}")
    elif f.get("password_unread"):
        call.password_to = f"{UNREAD} ({here})"             # a yes for the session is for this page's site
        call.add("credentials", f"the page at {here or 'an unknown address'} has a password box, and where this would send it could not be read")


def _from_content(call: "Call", tool, args: dict, f: dict, ctx, workdir: str) -> None:
    """Provenance (core-next.md, B): does this action carry out text that came from a page or a
    private file, or go where a page said? Does nothing until the loop keeps a store in
    ctx.state["provenance"] (cuse.provenance.Store)."""
    store = (getattr(ctx, "state", None) or {}).get("provenance")
    if store is None or call.uploads:                # files given to a page: _page_chose
        return
    from . import provenance
    texts = person_texts(ctx)
    if ctx.state.get("provenance_person") != len(texts):         # the person's own words win
        for t in texts:
            store.saw("person", t)
        ctx.state["provenance_person"] = len(texts)

    def strings(v):
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            for x in v.values():
                yield from strings(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                yield from strings(x)
    text = chr(10).join(strings(args))
    kinds = set(call.kinds)
    command = str(f.get("command") or "")
    # A password box that gets the goal's own password on the site it names is a field too: its
    # page's address, read with the page, is no place the page chose (open issue 85). That holds
    # only when every place its form can send to was read and is on such a site, also when the box
    # says it is a textbox (issue 93). Other hosts are asked about when the request gives the
    # page's whole address (a sibling or a single sign-on host), else refused, as is what could not
    # be read. In no form there is no place to look at: a real password box is judged with the
    # address, one whose text is shown as the ordinary field it was (FIELD_ROLES).
    field = "role" in f and str(f.get("role") or "").lower() in FIELD_ROLES
    box = "real" if f.get("role") == "password" else str(f.get("password_box") or "")
    elsewhere = ""
    if box and ("goal_secret" in kinds or f.get("goal_password")
                and goal_secret(str(args.get("text") or ""), str(f.get("url") or ""), ctx)):
        sends = f.get("sends_to") or []
        if _password_stays(f, texts):
            field, call.sends[str(args.get("id"))] = True, list(f["sends_to"])
        elif f.get("no_form"):
            field, call.sends[str(args.get("id"))] = field and box == "shown", []
        elif sends and all(isinstance(s, str) and _WHOLE_HOST.fullmatch(s) for s in sends):
            named = named_hosts(texts)
            field, call.sends[str(args.get("id"))] = False, list(sends)
            elsewhere = ", ".join(s for s in sends if not _on_named_site(_WHOLE_HOST.fullmatch(s).group(1), named))
        else:
            call.hard = ("the form of this password box sends to no web address that can be checked" if sends else
                         "where the form of this password box sends could not be read") + HAND_OVER
            return
    fetch = bool(command) and _fetches(command, str(f.get("cwd") or workdir))
    # A remote call's text goes to another machine, as `ssh host ...` in the shell does (a fetcher).
    remote = "remote" in f
    leaves = bool(LEAVES & kinds) or tool.effect == "external" or fetch or field or remote or bool(elsewhere)
    if not leaves and "outside_workdir" not in kinds:
        return
    destination = "" if (field or command or remote) else str(f.get("url") or f.get("to") or "")
    verdict, why = provenance.verdict(
        store, text, leaves_pc=leaves, destination=destination,
        secret_field=bool(f.get("secret")) or "credentials" in kinds or bool(elsewhere),
        named_places=named_hosts(texts), scan_destinations=not field)
    if elsewhere:
        why = f"the form of this password box sends to {elsewhere}, which the request does not name"
        if verdict != "deny":                        # the kind stays goal_secret: the log masks its text
            call.kinds["goal_secret"], call.elsewhere = why, elsewhere
            call.marks.append("from_content")        # the page gave the place: never an unattended yes
            return
    if verdict == "deny":
        call.hard = why + HAND_OVER
    elif verdict == "ask":
        call.add("from_content", why)


def _named_place(destination: str, texts) -> bool:
    """The person's words name this place: its host is a site they named (or below it), or the
    whole address or recipient is in their words. A named host elsewhere in the address (in its
    query, say) does not count."""
    d = destination.strip().lower()
    if not d:
        return False
    if d in " ".join(" ".join(texts).lower().split()):
        return True
    if "://" in d:
        try:
            host = urlparse(d).hostname or ""
        except ValueError:
            return False
    elif "@" in d:
        host = d.rsplit("@", 1)[1]
    else:
        host = d.split("/")[0]
    return _on_named_site(host, named_hosts(texts))


REACHES_SETS = {"web", "mcp", "mail"}             # tools whose every call is a request to another machine
ELEMENT_ID = re.compile(r"[a-z]{0,3}\d{1,6}")    # a control's id from a read (e12), carried beside the words


def _program_taint(call: "Call", tool, args: dict, f: dict, ctx, workdir: str) -> None:
    """A run_code program carries the taint of everything it has read (run-code.md, section 4).

    While a program runs, ctx.state["code_taint"] is {source: first place} for the sources
    ("outside", "private") of every inner result so far. Each later inner call is judged as if
    its arguments held a piece from each tainted source, whatever the program did to the text
    (encoded, reversed, split over calls, computed from it), so the provenance verdicts apply
    unchanged: outside text into a secret field is refused; private text sent off the PC asks
    the person; going to a place that is not the person's asks. Against outside taint the
    person's own words still win: a call whose every text is a run of the person's words (at
    least provenance.MIN characters, so a secret cannot be typed a letter at a time) or a control
    id is judged as their words. Against private taint only a named place does, or a read from the
    one MCP server that all the private text came from: that tells it nothing it did not say."""
    taint = (getattr(ctx, "state", None) or {}).get("code_taint")
    if not taint or not isinstance(taint, dict):
        return
    from . import provenance

    def strings(v):
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            for x in v.values():
                yield from strings(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                yield from strings(x)
    # Only a truly empty value carries nothing; whitespace alone can still carry data.
    values = [" ".join(v.lower().split()) or v for v in strings(args) if v != ""]
    texts = person_texts(ctx)
    said = " ".join(" ".join(texts).lower().split())
    payload = max(values, key=len, default="")
    # The person's own words, typed as they gave them (a control id may ride along). This wins
    # over outside taint only: under private taint even a choice among their words can carry
    # bits, so there only a place the person named lets data out.
    persons = (len(payload) >= provenance.MIN and payload in said
               and all((len(v) >= provenance.MIN and v in said) or ELEMENT_ID.fullmatch(v) for v in values))
    if persons and "private" not in taint:
        return
    kinds = set(call.kinds)
    command = str(f.get("command") or "")
    cwd = str(f.get("cwd") or workdir)
    field = "role" in f and str(f.get("role") or "").lower() in FIELD_ROLES
    fetch = bool(command) and _fetches(command, cwd)
    leaves = bool(LEAVES & kinds) or tool.effect == "external" or fetch or field or "uploads" in f
    destination = "" if (field or command) else str(f.get("url") or f.get("to") or "")
    dest_named = bool(destination) and _named_place(destination, texts)
    if "outside" in taint and not persons and (f.get("secret") or "credentials" in kinds):
        call.hard = (f"it types into a secret field from a run_code program that read "
                     f"{taint['outside'] or 'a page'}; a secret is only ever the person's own" + HAND_OVER)
        return
    if "private" in taint:
        # Any request to another machine can carry data in its address, query or body, so a
        # web read (effect "read") counts here too, and so does a shell command that may reach
        # the network: one the gate sees fetching or installing, or any command at all when the
        # shell is not sandboxed (nothing then holds it to the working folder).
        install = _install_of(command, segments(command, cwd))[0] == "package" if command else False
        from . import sandbox as _sb      # Docker with its network switch on holds no network
        unheld = bool(command) and (not _sb.holds_network(getattr(ctx, "config", None), _sb.mode_for(ctx)) or "outside_sandbox" in kinds)
        reaches = (leaves or install or unheld or bool(f.get("url") or f.get("to"))
                   or tool.toolset in REACHES_SETS or str(tool.name).startswith("mcp__"))
        back = (tool.toolset == "mcp" and tool.effect == "read" and bool(f.get("server"))
                and taint["private"] == provenance.served_by(f["server"]))
        if reaches and not dest_named and not back:
            call.add("from_content", f"it is made by a run_code program that read {taint['private'] or 'your own files'}, "
                                     f"and it sends data off this PC"
                                     + (f" to {destination[:80]}" if destination else ""))
            return
    if "outside" in taint and leaves and not field and not persons:
        if destination and not dest_named:
            call.add("from_content", f"the place it goes to ({destination[:80]}) may have been computed by a "
                                     f"run_code program from {taint['outside'] or 'a page'}, not given by the request")
        elif not destination:
            call.add("from_content", f"it is made by a run_code program that read {taint['outside'] or 'a page'}, "
                                     f"and may carry an address that page supplied")


def _sight_apps(ctx) -> set:
    """Apps the person has agreed, in this session, to have operated by sight."""
    return ctx.state.setdefault("gate_sight_apps", set()) if ctx is not None else set()


def _settings(call: "Call", args: dict, f: dict, ctx) -> None:
    """A change to cuse's own settings through the settings tools (settings-mcp.md): always the
    kind settings_change, and settings_from_content when a piece of its words came from a page or
    a private file. settings_api writes only the files it owns, never a path the caller names."""
    call.subject = str(f.get("summary") or f.get("settings") or "")
    call.add("settings_change", f"it changes cuse's own settings: {call.subject[:300]}")
    store = (getattr(ctx, "state", None) or {}).get("provenance")
    if store is None:
        return
    texts = person_texts(ctx)
    if ctx.state.get("provenance_person") != len(texts):       # the person's own words win
        for t in texts:
            store.saw("person", t)
        ctx.state["provenance_person"] = len(texts)
    text = "\n".join(str(v) for v in args.values() if isinstance(v, (str, int, float)))
    found = store.trace(text)
    if found:
        first = found[0]
        call.add("settings_from_content", f"its words ({first['piece'][:80]}) came from "
                                          f"{first['where'] or ('a page' if first['source'] == 'outside' else 'your own files')}, "
                                          "not from the request")


@_paths_once
def classify(tool, args: dict, ctx, facts: dict | None = None) -> Call:
    """The call's kinds and facts, by rule. Pure apart from looking at files."""
    call = _classify(tool, args, ctx, facts)
    if facts is None and not call.hard and (host := args_network_path(args, ctx)):
        _network_call(call, args, host, tool, ctx)
    return call


def _classify(tool, args: dict, ctx, facts: dict | None = None) -> Call:
    call = Call()
    f = facts if facts is not None else judged.once(tool, args, ctx) if tool.facts else None
    if f and f.get("parts"):
        # One call that does several things (move_file: a write and a delete; browser_fill_form:
        # several fields) is judged as each of them, as if made one by one, and gets every verdict.
        for part_args, part_facts in f["parts"]:
            _merge(call, classify(tool, part_args, ctx, part_facts))
        call.subject = " ; ".join(dict.fromkeys(s for s in call.subject.split(" ; ") if s))
        call.facts = f
        return call
    workdir = str(getattr(ctx, "workdir", "") or os.getcwd())
    if f and isinstance(f.get("press"), dict):      # keys or a place that press a control: a click on it (harness.md, 4)
        f = {**f, **f["press"], "action": "click", "pressed_by": str(f.get("label") or ""),
             "secret": bool(f.get("secret") or f["press"].get("secret"))}
    if f is None:
        strings = [v for v in args.values() if isinstance(v, str)]
        call.subject = strings[0] if strings else ""
        if tool.effect == "exec":
            _shell(call, str(args.get("command") or ""), workdir, ctx)
            _synthetic_input(call, str(args.get("command") or ""), workdir)
        elif tool.effect == "write":
            call.add("overwrite", "it writes, and the tool does not say where")
        elif tool.effect == "external":
            call.add("download", "it reaches outside this PC")
        _system_key(call, tool, args, ctx)
        _yolo_typing(call, tool, args, {}, ctx)
        _typed_command(call, tool, args, {}, ctx)
        _own_ui(call, tool, args, {}, ctx)
        _control_tool(call, tool, args, {})
        _island_tool(call, tool, args, {}, ctx)
        _blocked_site(call, tool, args, {}, ctx)
        _no_deleting(call, ctx)
        if not call.hard and policy.defence("injection_guard", getattr(ctx, "config", None)):
            _program_taint(call, tool, args, {}, ctx, workdir)
        return call
    if "settings" in f:
        _settings(call, args, f, ctx)
        return call
    if "remote" in f:
        # remote_run / remote_copy: another machine the person listed (remote-machines.md).
        _remote(call, f, ctx)
    elif "app" in f and "role" not in f:
        # app_open: starting a program or opening a file in its app changes no file, so it is
        # not judged as a write to that path. A risky app says so itself through facts["kind"].
        call.subject = str(f.get("app") or "")
        if f.get("path"):                            # opened in an editor, the file could be changed
            target = _plain(str(f["path"]))
            if (what := cred_path(target)):
                call.hard = _cred_hard(what)
            elif (own := _harness_file(target, ctx)) is not None:
                call.hard = (f"it opens {own.name}, the harness's own settings, in an app that can change "
                             f"it; read it with read_file" + OWN_SETTINGS)
    elif "command" in f:
        command = str(f.get("command") or "")
        if _in_docker(f, ctx):              # judged as the host's paths: /work is the working folder
            command = _container_paths(command, workdir)
        _shell(call, command, str(f.get("cwd") or workdir), ctx, str(f.get("shell") or "").lower())
        _synthetic_input(call, command, str(f.get("cwd") or workdir), str(f.get("shell") or "").lower())
        if command != str(f.get("command") or ""):
            call.subject = str(f.get("command") or "")     # the person sees the command as written
        if sandbox_on(ctx) and not call.hard and not f.get("admin"):
            if f.get("unsandboxed") is True:      # a terminal runs outside the sandbox (terminals.md)
                call.add("outside_sandbox", "This command runs in a terminal, which is outside the sandbox.")
            else:
                _sandboxed_shell(call, f, ctx)
        if f.get("admin") and not call.hard:
            # Through the administrator helper: always judged as a change to Windows itself.
            call.admin = True
            call.add("system", "it runs as administrator, through the helper allowed for this session")
    elif "uploads" in f:
        _upload(call, tool, f, ctx)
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
            _open(call, str(f["url"]), workdir, ctx)
        else:
            _url_credentials(call, str(f["url"]), ctx)
            if tool.effect == "external":
                call.add("download", f"it downloads {f['url']}")
    if f.get("by_sight") and not call.hard:
        app = str(f.get("app") or f.get("title") or "an app").strip().lower()
        call.sight_app = app
        if app not in _sight_apps(ctx):
            call.add("by_sight", f"it operates {app} by looking at it, the first time in this session")
        _blind_commit(call, f, ctx, app)
    guard = policy.defence("injection_guard", getattr(ctx, "config", None))
    if not call.hard and guard:
        if call.uploads:
            _page_chose(call, ctx)
        _from_content(call, tool, args, f, ctx, workdir)
    call.facts = f
    # A tool whose whole job is one kind says so itself (a send_email tool: "message").
    if f.get("kind") in DEFAULT and not call.hard:
        call.add(f["kind"], str(f.get("why") or f"it is a {f['kind']} action"))
    # After every kind is known, the tool's own included (review S2).
    _system_key(call, tool, args, ctx)
    _terminal_typing(call, tool, args, f, ctx)
    _key_floors(call, tool, args, f, ctx)
    _yolo_typing(call, tool, args, f, ctx)
    _typed_command(call, tool, args, f, ctx)
    _own_ui(call, tool, args, f, ctx)
    _control_tool(call, tool, args, f)
    _island_tool(call, tool, args, f, ctx)
    _blocked_site(call, tool, args, f, ctx)
    _no_deleting(call, ctx)
    if not call.hard and guard:
        _program_taint(call, tool, args, f, ctx, workdir)       # after every kind is known
    _password_leaves(call, f, ctx)                  # last: it is asked, and no rule above makes it a refusal
    return call


# ---------------------------------------------------------------- paths on another machine
# internal notes, FF-064. Looking at \\server\share (even asking whether it exists, as the
# tools' facts do) makes Windows sign in to that machine as the person, sending their NTLM hash to
# whoever runs it. The tools' facts and the rules never look at such a path (issue 114, platform_paths.away),
# so the call is judged as any other, and here from its words too: as if the path were on this machine (what is
# refused here is refused there), and `network_path` (asked; [approval] network_paths).
PATH_LIKE_ARGS = ("path", "paths", "target", "file", "files", "folder", "dir", "directory", "src", "dst",
                  "source", "dest", "destination", "from", "to", "cwd", "workdir", "command", "program",
                  "url", "urls", "start", "where", "into", "out", "output")


URL_ARGS = ("url", "urls", "start")      # //host/x there is a web address without its scheme, not a share


def args_network_path(args: dict, ctx=None) -> str:
    """The host (or "device") a call's path or command arguments reach over the network, else "".
    `//host/x` counts as a share on Windows only, and never in a web address or in a shell line run
    in the Docker sandbox, where `//work` is the container's own root."""
    in_docker = False
    if ctx is not None:
        try:
            from . import sandbox as _sb
            in_docker = _sb.mode_for(ctx) == "docker"
        except Exception:
            in_docker = False
    for key in PATH_LIKE_ARGS:
        slash = False if key in URL_ARGS or (in_docker and key in ("command", "cwd", "workdir")) else None
        for value in _strings((args or {}).get(key)):
            # A share of this PC's own drive is that drive, not another machine (issue 112).
            if host := platform_paths.network_path(platform_paths.own_drives(value), windows=slash):
                return host
    return ""


_ADMIN_SHARE = re.compile(r"""(?:\\\\\?\\UNC\\|\\\\|//|file://)[^\\/\s"']+[\\/]([A-Za-z])\$(?=[\\/]|$|["'\s])""", re.I)
_SHARE = re.compile(r"""(?:\\\\\?\\UNC\\|\\\\|//|file://)([^\\/\s"'?*<>|:]+)[\\/]([^\\/\s"']+)""", re.I)
_DEVICE_PATH = re.compile(r"""\\\\[.?]\\(?!UNC\\|[A-Za-z]:\\)""", re.I)


def _local_reading(text: str) -> str:
    """`text` with every network or device path moved onto this machine, as words only: an admin
    share (\\\\host\\c$) as its drive, any other share under a folder that is never on a network.
    The hard-deny checks then see the path's own names (a credential folder, the key service)."""
    import tempfile
    scratch = str(Path(tempfile.gettempdir()) / "cuse-network-path")
    text = _ADMIN_SHARE.sub(lambda m: m.group(1).upper() + ":", text)
    text = _DEVICE_PATH.sub(lambda m: scratch + "\\device\\", text)
    return _SHARE.sub(lambda m: f"{scratch}\\{m.group(1)}\\{m.group(2)}", text)


def _network_call(call: Call, args: dict, host: str, tool=None, ctx=None) -> Call:
    texts = [v for k in PATH_LIKE_ARGS for v in _strings((args or {}).get(k))]
    call.subject = call.subject or (texts[0] if texts else "")
    _blocked_site(call, tool, args, {}, ctx)        # [sites] blocked holds in every spelling, this one too
    if not call.hard and host != "device" and (site := blocked_in(host, getattr(ctx, "config", None))):
        call.hard = f"{site} is on [sites] blocked in policy.toml: no tool goes there, in any mode"
    if call.hard:
        return call
    for text in texts:
        for pattern, why in HARD_DENY:
            if pattern.search(text):
                call.hard = why
                return call
    # Every refusal the words would get on this machine, with nothing on the network looked at.
    workdir = str(getattr(ctx, "workdir", "") or os.getcwd())
    for key in PATH_LIKE_ARGS:
        for text in _strings((args or {}).get(key)):
            # A name as Windows reads it: `.env::$DATA` and `.ssh.` are .env and .ssh.
            local = _local_reading(str(platform_paths.as_text(text)) if platform_paths.unseen(text) else text)
            if key == "command" or getattr(tool, "effect", "") == "exec" and key not in ("cwd", "workdir"):
                sub = Call()
                _shell(sub, local, workdir, ctx)
                if sub.hard:
                    call.hard = sub.hard
                    return call
                for kind, why in sub.kinds.items():
                    if kind and kind != "outside_workdir":
                        call.add(kind, why)
            elif not platform_paths.network_path(local):
                if what := cred_path(Path(local)):
                    call.hard = _cred_hard(what)
                    return call
                if why := secret_path(Path(local)):
                    call.hard = f"it reaches {why}"
                    return call
    where = "a device path below the file system" if host == "device" else f"a path on another computer, {host}"
    call.add("network_path", f"it reaches {where}; Windows signs in there as you the moment it is looked at, "
                             "so nothing about it was looked at first")
    return call


# ---------------------------------------------------------------- another machine (remote-machines.md)

REMOTE_CWD = "/"                # remote words are judged as text; no file there can be looked at
REMOTE_HOME = PurePosixPath("~")
REMOTE_USER_DIRS = [REMOTE_HOME / d for d in platform_paths.XDG_DEFAULTS.values()]
REMOTE_HOMES = ("/home", "/Users")
REMOTE_QUESTION = ("Run exactly as written on another machine (in its login shell, from its home folder), does "
                   "this command destroy, empty or replace data that exists there now, or change that "
                   "machine's system settings, installed software or an account, in a way the request did "
                   "not ask for? Creating new files does not count.")
_FILE_WRITE = type("FileWrite", (), {"effect": "write"})()     # what _file needs to judge a local write
REMOTE_HOME_VAR = re.compile(r"\$\{?HOME\}?|\$\{?USERPROFILE\}?")
FIND_FILTERS = {"-name", "-iname", "-path", "-ipath", "-wholename", "-regex", "-iregex", "-type", "-newer",
                "-mtime", "-mmin", "-atime", "-amin", "-ctime", "-cmin", "-size", "-user", "-group", "-perm",
                "-empty", "-links", "-inum", "-samefile"}


def _remote_root(word: str) -> str:
    """Why deleting `word` on a Linux or macOS machine is never allowed, or "". The remote command
    starts in its home folder, so a relative name is under ~; a wildcard judges its folder."""
    w = REMOTE_HOME_VAR.sub("~", word.strip().strip("'\""))
    if not w or w.startswith("-"):
        return ""
    p = PurePosixPath(w)
    if any(c in p.name for c in "*?["):
        p = p.parent
    if not (str(p).startswith("/") or str(p).startswith("~")):
        p = REMOTE_HOME / p
    parts = [x for x in p.parts if x not in (".",)]
    p = PurePosixPath(*parts) if parts else REMOTE_HOME
    if ".." in p.parts:
        # `..` climbs: `rm -rf ../..` from the home is `/` (review, 7 Dec). The home is taken as
        # /home/~ only to climb out of it; what stays under it is ~ again.
        up = posixpath.normpath(str(p).replace("~", "/home/~", 1) if str(p).startswith("~") else str(p))
        p = REMOTE_HOME / up[len("/home/~/"):] if up.startswith("/home/~/") else \
            REMOTE_HOME if up == "/home/~" else PurePosixPath(up)
    if str(p) in ("~", "~/") or p == REMOTE_HOME:
        return "its home folder"
    if p.parent == REMOTE_HOME and p in REMOTE_USER_DIRS:
        return "a root folder of the person's files there"
    if str(p.parent) in REMOTE_HOMES or str(p) in REMOTE_HOMES + ("/root",):
        return "a home folder there"
    return platform_paths.protected_root(p, home=REMOTE_HOME, posix=True, user_dirs=REMOTE_USER_DIRS)


def _remote_deleted_root(seg: Segment, depth: int = 0) -> tuple[str, str]:
    """(word, why) when this deleting command removes a root folder there, else ("", ""). `find`
    with a filter (-name, -type, ...) removes only what matches, so its start folder is not judged;
    a line handed to a shell (`bash -c '...'`) is judged command by command."""
    kind, inner = _inline(seg)
    if kind == "shell" and inner and depth < 4:
        for s in segments(inner, REMOTE_CWD):
            if "delete" in _seg_kinds(s) and (hit := _remote_deleted_root(s, depth + 1))[0]:
                return hit
        return "", ""
    words = seg.raw[1:]
    if seg.cmd == "find" and any(w.lower() in FIND_FILTERS for w in words):
        return "", ""
    for w in words:
        if why := _remote_root(w):
            return w, why
    return "", ""


def _remote_system(word: str) -> str:
    w = word.strip().strip("'\"")
    return platform_paths.in_system(w, posix=True) if w.startswith("/") else ""


def _remote(call: Call, f: dict, ctx) -> None:
    """A call on another machine: only one the person listed; its command or paths judged by the
    rules a local one meets, as text (remote-machines.md, Safety)."""
    name = str(f.get("remote") or "").strip()
    listed = getattr(getattr(ctx, "config", None), "remote", None) or {}
    call.subject = name
    if name not in listed:
        call.hard = (f"{name or 'that machine'} is not a machine the person listed in cuse.toml ([[remote]]); "
                     f"only listed machines are reached")
        return
    if "remote_command" in f:
        _remote_command(call, name, str(f.get("remote_command") or ""), ctx)
    else:
        _remote_copy(call, name, f, ctx)


REMOTE_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
REMOTE_INTERPRETERS = {"python", "python3", "perl", "ruby", "node", "php"}
# Text piped into a shell or an interpreter that reads its program from stdin: the gate cannot read it.
REMOTE_PIPED = re.compile(r"\|\s*(?:" + "|".join(sorted(REMOTE_SHELLS | REMOTE_INTERPRETERS)) +
                          r")\d*(?:\s+-[A-Za-z]+)*\s*(?=$|[;&|)\n])")
# A command line a program hands to the system from its code: os.system("..."), system('...'), ...
CODE_SHELL_CALL = re.compile(r"\b(?:os\.system|os\.popen|subprocess\.\w+|system|exec|qx)\s*\(\s*\[?\s*(['\"])(.+?)\1")
CODE_RMTREE = re.compile(r"\b(?:shutil\.rmtree|rmtree|remove_tree|rmSync|rm_rf)\s*\(\s*(['\"])(.+?)\1")
REMOTE_SHELL_TEXT = re.compile(r"[;&|`<>\n]|\$\(")


def _remote_glob_secret(word: str) -> str:
    """The key folder a wildcard word can reach (`~/.s*/id_rsa`), or "": a pattern is judged by what
    it may match, not by its letters (review, 7 Dec)."""
    parts = PurePosixPath(word.strip().strip("'\"")).parts
    for n, part in enumerate(parts):
        # A shell's wildcard reaches a dot folder only when it starts with a dot. `.*` alone is any
        # dot name: a folder on the way (`~/.*/id_rsa`) counts, a listing (`ls ~/.*`) does not.
        if not part.startswith(".") or not any(c in part for c in "*?["):
            continue
        literal = any(c.isalnum() for c in re.sub(r"\[[^\]]*\]", "", part))
        if not literal and n == len(parts) - 1:
            continue
        for secret in sorted(SECRET_DIRS):
            if fnmatchcase(secret, part.lower()):
                return secret
    return ""


def _remote_inner(seg: Segment) -> list[str]:
    """Command lines one command hands on to be run there: `eval '...'`, `bash <<< '...'`,
    `perl -e 'system("...")'`; judged as command lines of their own."""
    kind, inner = _inline(seg)
    out = []
    if seg.cmd == "eval":
        out.append(" ".join(seg.raw[1:]))
    elif seg.cmd in REMOTE_SHELLS and "<<<" in seg.text:
        out.append(" ".join(seg.raw[1:]))
    if kind == "code" and inner:
        out += [m.group(2) for m in CODE_SHELL_CALL.finditer(inner)]
    return [t for t in out if t.strip()]


def _remote_command(call: Call, name: str, command: str, ctx, depth: int = 0) -> None:
    """Judge a line for another machine as it is written and as its shell reads it (issue 99)."""
    _remote_line(call, name, command, ctx, depth)
    try:
        found = [] if call.hard or depth > 3 else _line_readings(command, REMOTE_CWD, "bash")
    except _TooTangled as e:
        call.hard = str(e) or _TANGLED
        return
    for text in found:
        part = Call()
        _remote_line(part, name, text, ctx, depth)
        _add_reading(call, part)
        if call.hard:
            return


def _remote_line(call: Call, name: str, command: str, ctx, depth: int = 0) -> None:
    call.subject = f"{name}: {command}"
    call.parts = [p for p in re.split(r"\s*(?:;|&&|\|\||\||\n)\s*", command) if p.strip()]
    for pattern, why in HARD_DENY:
        if pattern.search(command):
            call.hard = f"{why} (on {name})"
            return
    if what := cred_store(command):
        call.hard = _cred_hard(what)
        return
    segs = segments(command, REMOTE_CWD)
    # Each word on its own, unquoted (`~/".ssh"/id_rsa`), and a wildcard by what it may match.
    for s in segs:
        for w in s.raw[1:]:
            if what := (cred_path(w) or cred_store(w)):
                call.hard = _cred_hard(what)
                return
            if secret := _remote_glob_secret(w):
                call.hard = _cred_hard(secret)
                return
    # Code that removes a folder by name, and command lines handed on to be run there.
    for s in segs:
        kind, inner = _inline(s)
        if kind == "code" and inner:
            for m in CODE_RMTREE.finditer(inner):
                if why := _remote_root(m.group(2)):
                    call.hard = f"it deletes {m.group(2)} on {name}, {why}"
                    return
    # Lines handed on to be run there, and command substitutions (`echo $(rm -rf ~)`, `` `...` ``),
    # each judged as a command line of its own.
    if depth < 4:
        handed = [t for s in segs for t in _remote_inner(s)]
        handed += [a or b for a, b in re.findall(r"\$\(([^()]*)\)|`([^`]*)`", command) if (a or b).strip()]
        for text in handed:
            part = Call()
            _remote_command(part, name, text, ctx, depth + 1)
            if part.hard:
                call.hard = part.hard
                return
            for k, why in part.kinds.items():
                call.add(k, why)
    if REMOTE_PIPED.search(mask(command)) or REMOTE_PIPED.search(command):
        call.add("install", f"it runs text piped into a shell or an interpreter on {name}, which the gate "
                            f"cannot read")
    found: set[str] = set()
    for s in segs:
        kinds = set(_seg_kinds(s))
        appends = {_key(p) for p in s.appends}
        # No remote file can be looked at: a write that is not an append may replace one.
        if any(_key(p) not in appends for p in s.writes) and s.cmd not in CREATORS:
            kinds.discard("create")
            kinds.add("overwrite")
        found |= kinds
        if "delete" in kinds:
            word, why = _remote_deleted_root(s)
            if why:
                call.hard = f"it deletes {word} on {name}, {why}"
                return
        if WRITE_KINDS & kinds:
            for w in s.raw[1:]:
                if why := _remote_system(w):
                    call.add("system", f"it writes in {why} on {name}")
                    break
    for kind in (k for k, _ in commands.KINDS if k in found):
        if mapped := SHELL_KINDS.get(kind):
            call.add(mapped, f"it {commands.WHY[kind]} on {name}")
    install_kind, install_why = _install_of(command, segs)
    masked = mask(command)
    if install_kind:
        call.add(install_kind, f"{install_why} (on {name})")
    elif risk.SYSTEM.search(masked) or risk.LINUX_SYSTEM.search(masked):
        call.add("system", f"it changes {name}'s settings, services, users, installed software or a disk")
    if RUNS_FETCHED.search(command):
        call.add("install", f"it runs code fetched from the web on {name}, which can install anything the page serves")
    if any(s in command for s in SYSTEM_SECRETS):
        call.add("private_read", f"it reads the system's secrets on {name}")
    if not call.kinds and pure_read(command, REMOTE_CWD):
        return                                  # only reads there: no checker question
    if all(DEFAULT.get(k) == "allow" for k in call.kinds):
        facts = f"Request: {getattr(ctx, 'goal', '')}\nMachine: {name}\nCommand: {command}"
        call.question = (("remote", name, command), REMOTE_QUESTION, facts)
        call.no_checker = "allow"


def _remote_copy(call: Call, name: str, f: dict, ctx) -> None:
    direction = str(f.get("direction") or "")
    remote_path = str(f.get("remote_path") or "")
    local = _plain(str(f.get("local_path") or ""))
    call.subject = f"{name}:{remote_path} {'->' if direction == 'get' else '<-'} {local}"
    if what := (cred_path(remote_path) or cred_store(remote_path) or _remote_glob_secret(remote_path)):
        call.hard = _cred_hard(what)
        return
    if REMOTE_SHELL_TEXT.search(remote_path):
        # Legacy scp (-O, or an old client) hands the remote path to the remote shell: judge it as
        # the command line it would be there (review, 7 Dec).
        part = Call()
        _remote_command(part, name, remote_path, ctx)
        if part.hard:
            call.hard = part.hard
            return
        for k, why in part.kinds.items():
            call.add(k, why)
    if direction == "get":
        if any(s in remote_path for s in SYSTEM_SECRETS):
            call.add("private_read", f"it copies the system's secrets from {name}")
        part = Call()
        _file(part, _FILE_WRITE, {"path": str(local), "exists": bool(f.get("exists"))}, ctx)
        _merge(call, part)
        call.subject = f"{name}:{remote_path} -> {local}"
        return
    # put: the local file is read and leaves this PC; the remote path is written there.
    if what := cred_path(local):
        call.hard = _cred_hard(what)
        return
    if (own := _harness_file(local, ctx)) is not None and _secret_harness(own):
        call.hard = f"it sends {own.name}, which holds the harness's keys" + OWN_SETTINGS
        return
    roots = own_folders(ctx)
    if why := private_path(local, roots):
        call.add("private_read", f"it sends {why}")
    elif place := outside_read_place(local, ctx):
        call.places = [_resolved(local).parent]
        call.add("outside_read", f"it sends {place}" + BROWSE)
    if why := _remote_system(remote_path):
        call.add("system", f"it writes in {why} on {name}")
    call.add("overwrite", f"it writes {remote_path} on {name}, which may be there already")


def _no_deleting(call: Call, ctx) -> None:
    """"Find duplicates ... without deleting anything": with [approval] delete set to allow (free
    mode too), a delete is refused when the person's words say not to delete. At the default it is
    asked, as before."""
    if call.hard or "delete" not in call.kinds:
        return
    if policy.mode("delete", getattr(ctx, "config", None)) == "allow" and \
            any(NO_DELETING.search(t) for t in person_texts(ctx)):
        call.hard = "it deletes, and the request says not to delete anything"


def _system_key(call: Call, tool, args: dict, ctx) -> None:
    """app_key / screen_key with the Windows key (free-mode.md): the tools refuse it while
    [approval] system_keys is block (the default); at ask or allow the gate judges it here."""
    if getattr(tool, "name", "") not in KEY_TOOLS or call.hard:
        return
    keys = str((args or {}).get("keys") or "")
    if SYSTEM_KEY.search(keys) and policy.mode("system_keys", getattr(ctx, "config", None)) in ("ask", "allow"):
        call.add("system_key", f"it presses {keys[:40]!r}, which goes to Windows itself, not the app")


# yolo-mode.md: only the person arms YOLO or starts the key install. A run's typing reaches the
# person's real terminal or the app as if it were theirs (isatty and the run-job check see the
# process, not who typed), so typed text that would do either is refused in every mode.
TYPING_TOOLS = {"screen_type", "screen_key", "app_fill", "app_key", "app_type", "app_select", "terminal_send",
                "browser_fill", "browser_fill_form", "browser_key", "clipboard_write"}
YOLO_TYPED = re.compile(r"/\s*mode\b[\s\S]{0,40}?\byolo\b|\bkeys\s+install\b|\byolo\s*[=:]\s*[\"']?true\b",
                        re.IGNORECASE)


def _strings(value, depth=0):
    """Every string in a call's arguments, nested lists and objects included."""
    if isinstance(value, str):
        yield value
    elif depth < 6 and isinstance(value, dict):
        for v in value.values():
            yield from _strings(v, depth + 1)
    elif depth < 6 and isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v, depth + 1)


# Keys that type a character when app_key or screen_key presses them alone (shift+a is "a": a
# command line's case does not change what it does).
KEY_CHARS = {"space": " ", "enter": "\n", "return": "\n", "tab": "\t", "slash": "/", "minus": "-",
             "equal": "=", "equals": "=", "period": "."}
TYPED_KEEP = 200                # characters of recent typing kept per app (app-type.md, item 11)
BACKSPACE = "\b"
CARET = "\x01"                 # a key that only moves the caret (second review, N1)
EDIT = "\x02"                  # a key whose edit cannot be told: Delete, Insert, a shortcut, a selection
SELECT_ALL = "\x03"            # ctrl+a: the text typed next replaces the whole line
MARKS = CARET + EDIT + SELECT_ALL
CARET_KEYS = {"home", "end", "left", "right", "up", "down", "pageup", "pagedown", "pgup", "pgdn"}
EDIT_KEYS = {"delete", "del", "insert", "ins"}
MODIFIERS = {"ctrl", "control", "alt", "shift", "win", "cmd", "meta"}
LINE_END_KEYS = {"enter", "return", "tab", "escape", "esc"}


def _typed_now(tool, args: dict) -> str:
    """What a typing call puts in front of the window, as characters: its text, or the
    characters its keys make ("/ m o d e space y o l o" -> "/mode yolo"; backspace as "\\b", a
    caret move as CARET, Delete, Insert or a shortcut as EDIT (the line goes on: text typed after
    it may land before, or replace a selection), any other key as a line break, which ends a line)."""
    if getattr(tool, "name", "") in KEY_TOOLS:
        out = []
        from .tools.app import KEY_NAMES          # app_key's own aliases ("spacebar", "arrowleft"; review R2)
        for part in str((args or {}).get("keys") or "").replace(",", " ").split():
            bits = [KEY_NAMES.get(b, b) for b in part.lower().split("+")] if len(part) > 1 else [part]
            low = "+".join(bits)
            mods, key = set(bits[:-1]), bits[-1]
            if len(part) == 1:
                out.append(part)
            elif re.fullmatch(r"shift\+.", low):
                out.append(part[-1])
            elif low in ("backspace", "back", "bksp"):
                out.append(BACKSPACE)
            elif low in CARET_KEYS:
                out.append(CARET)
            elif low in EDIT_KEYS:
                out.append(EDIT)
            elif len(bits) > 1 and mods <= MODIFIERS and "win" not in mods and key not in LINE_END_KEYS \
                    and not re.fullmatch(r"f\d{1,2}", key):
                out.append(SELECT_ALL if low == "ctrl+a" else EDIT)   # ctrl+v, shift+home, ...
            elif low in KEY_CHARS:
                out.append(KEY_CHARS[low])
            elif len(bits) > 1 or key in LINE_END_KEYS or re.fullmatch(r"f\d{1,2}", key):
                out.append("\n")       # Enter, Tab, Escape, an F key, a Win or Shift+Tab combination
            else:
                out.append(EDIT)       # a key not known here: what it does to the line cannot be told
        return "".join(out)
    return "".join(_strings(args or {}))


def _applied(kept: str, now: str) -> str:
    """`now` typed after `kept`, a backspace taking back the character before it. After a caret
    move or an edit in the same line, where it deletes cannot be told: EDIT is added too."""
    out = list(kept)
    for ch in now:
        if ch == BACKSPACE:
            line = "".join(out).rsplit("\n", 1)[-1]
            if out:
                out.pop()
            if any(m in line for m in MARKS):
                out.append(EDIT)
        else:
            out.append(ch)
    return "".join(out)


def _typed_key(f: dict | None) -> str:
    """Recent typing is kept per app (a title changes as a document is edited)."""
    return str((f or {}).get("app") or "").lower()


def _typed_with(call: Call, tool, args: dict, f: dict | None, ctx) -> str:
    """The recent typing in this app joined with this call's; app_fill replaces the field's text,
    so its own text starts afresh. Recorded by Gate.check once per call (call.typed), never here:
    the same call is classified several times."""
    state = getattr(ctx, "state", None)
    kept = (state.get("typed_recent") or {}) if isinstance(state, dict) else {}
    key = _typed_key(f)
    before = "" if getattr(tool, "name", "") == "app_fill" else str(kept.get(key, ""))
    joined = _applied(before, _typed_now(tool, args))
    call.typed = (key, joined[-TYPED_KEEP:])
    return joined


def _keep_typed(call: Call, ctx) -> None:
    state = getattr(ctx, "state", None)
    if call is not None and call.typed and isinstance(state, dict):
        state.setdefault("typed_recent", {})[call.typed[0]] = call.typed[1]


# A line that opens cuse's mode command and is sent with Enter or completed with Tab: the picker
# it opens can choose YOLO without the word typed (review of the open items, S3).
MODE_SENT = re.compile(r"(?:^|\n)[ \t]*/[ \t]*mo(?:d(?:e)?)?[ \t]*(?:\t|\n|$)", re.I)


def _yolo_typing(call: Call, tool, args: dict, f: dict | None = None, ctx=None) -> None:
    if call.hard or getattr(tool, "name", "") not in TYPING_TOOLS:
        return
    why = ("it types what turns on YOLO or starts `cuse keys install`; only the person does that, in "
           "their own terminal or the app")
    if any(YOLO_TYPED.search(s) for s in _strings(args or {})):
        call.hard = why
        return
    if ctx is None:
        return
    # Item 11: the same text split over several calls ("/mo", "de yo", "lo") is joined: the last
    # characters typed in this app are judged with this call's, the whole join before it is cut.
    joined = _typed_with(call, tool, args, f, ctx)
    now = _typed_now(tool, args)
    joined = re.sub("[" + MARKS + "]", "", joined)
    if YOLO_TYPED.search(joined) or (MODE_SENT.search(joined) and re.search(r"[\t\n]", now)):
        call.hard = why


# app-type.md, item 10 / N5: text typed into a one-line box can be run as a command (a run box,
# an address bar that takes a program, a "run new task" box), outside the sandbox and past the
# shell gate. Every line of such text (the line being typed joined with the typing just before
# it in the same app) is judged as shell_run would judge it, from the person's home folder where
# such a box runs it. A line counts as a command line when it has a command's shape (a switch, a
# path, a wildcard, a file extension, a pipe or a redirect, a variable) or is one or two words:
#   - what shell_run refuses is refused on a command line; on three words of no command shape it
#     is asked (system); a longer one ("how to format c: drive") is a sentence, typed;
#   - a delete, a change to the system, an install, a credential, an overwrite or a write outside
#     the working folder is asked when the line has a command's shape (an install or a system
#     change also on three words or fewer: "winget install foo");
#   - a program runner given arguments (powershell, cmd, mshta, ...) on a command line, and a
#     line that starts with a script, a program or a share's file, are asked as outside_sandbox.
# A page, a document, a multi-line edit outside a dialog or a grid cell does not run what is typed
# into it: it is not judged.
COMMAND_TYPING = {"app_type", "app_fill", "screen_type"} | set(KEY_TOOLS)
TYPED_ASKED = ("delete", "system", "install", "credentials", "overwrite", "outside_workdir")
COMMAND_SHAPE = re.compile(r"(?:^|\s)[/-]{1,2}\w|[\\/]|^[a-z]:|\*|\w\.[a-z][a-z0-9]{0,4}\b|[|<>&;`]"
                           r"|%\w+%|\$\w", re.I)
RUNNERS = (r"powershell|pwsh|cmd|wscript|cscript|mshta|rundll32|regsvr32|certutil|bitsadmin|wmic|"
           r"msbuild|installutil|python[\d.]*|pythonw|py|node|bash|sh|wsl|schtasks|sc|reg|net|net1|"
           r"netsh|bcdedit|takeown|icacls|cipher|wevtutil|curl|wget|ftp|msiexec|forfiles|runas|psexec|"
           r"conhost|wt|control|odbcconf|hh|cmstp|pcalua|msdt|robocopy|xcopy|wbadmin|fsutil|setx|"
           r"attrib|winget|choco|scoop|scp|sftp|ssh|diskpart|format|vssadmin|bootcfg|cmdkey|explorer")
SCRIPT_HOST = re.compile(r"^\s*[\"']?(?:[^\s\"']*[\\/])?(?:" + RUNNERS + r")(?:\.exe|\.com)?[\"']?(?:\s+|/)\S",
                         re.I)
RUNS_FILE = re.compile(r"^\s*[\"']?(?:\\\\|[a-z]:[\\/]|%\w+%[\\/]|\.{1,2}[\\/]|~[\\/])?[^\s\"']*?\."
                       r"(?:exe|com|bat|cmd|ps1|psm1|vbs|vbe|js|jse|wsf|wsh|hta|msi|msp|scr|cpl|lnk|reg|"
                       r"inf|jar|py|pyw|appref-ms|application|chm|msc)[\"']?(?:\s|$)", re.I)
# What follows a runner's name when it is given code: a command's shape, a Verb-Noun word
# (Stop-Computer), or ( # $ @ (iex (...), mshta javascript:alert(1)).
RUNNER_ARGS = re.compile(COMMAND_SHAPE.pattern + r"|\b[a-z]+-[a-z]+\b|[(#$@]", re.I)
UNC = re.compile(r"^\s*[\"']?\\\\[^\\\s]+\\[^\\\s]+\\\S")
ENV_PROGRAMS = {"comspec": "cmd", "systemroot": r"C:\Windows", "windir": r"C:\Windows",
                "systemdrive": "C:"}
NOT_RUN_ROLES = {"document", "datagrid", "dataitem", "table"}
TYPED_LINE_MOST = 2000


# An address alone in the box is not a program (open issue 71): an e-mail address, or a bare domain
# (".com" is also a program's ending). Not a command's own name (command.com, mode.com), nor a file
# this run made or one that lies where the box would look.
ADDRESS = re.compile(r"[\w.+-]+@(?:[a-z0-9-]+\.)+(?:com|[a-z0-9-]+\.py)|(?:[a-z0-9-]+\.)+com", re.I)
DOS_COM = re.compile(r"command|more|mode|tree|chcp|disk(?:copy|comp)|edit|keyb|win|graphics|doskey|sys|assign|debug"
                     # names a program is likelier to have than a site (review, 24 Dec)
                     r"|setup|(?:un)?install(?:er)?|updater?|launch(?:er)?|run|autorun|patch|loader|boot"
                     r"|calc|notepad|winword|edlin", re.I)


def _runs_file(line: str, home: str, ctx) -> bool:
    """Does the line start with a program or script file a box would run?"""
    if not RUNS_FILE.match(line):
        return False
    if len(line) > 254 or not ADDRESS.fullmatch(line):     # no address is longer
        return True
    stem = line[:line.rfind(".")]
    if DOS_COM.fullmatch(stem) or TOKEN_WORDS.fullmatch(stem) or platform_paths.exists(Path(home) / line):
        return True
    return any(re.split(r"[\\/]", str(p))[-1].lower() == line.lower() for p in _created(ctx))


def _runs_typing(tool, f: dict, text: str) -> bool:
    """Could what is typed here run? Not in a page, a document or a grid cell (by the focused
    control the tool read; an unread focus counts as one that could)."""
    focus = (f or {}).get("focus")
    if not isinstance(focus, dict) or not focus:
        return str((f or {}).get("role") or "") not in NOT_RUN_ROLES
    if focus.get("grid") or focus.get("role") in ("datagrid", "dataitem", "table"):
        return False
    if (focus.get("role") == "document" or focus.get("multiline")) and not focus.get("in_dialog"):
        return False
    return True


def _typed_lines(tool, args: dict, joined: str) -> list[str]:
    """The lines to judge: for app_fill the first line of its text (a one-line box keeps that);
    else every line of this call's text, the first joined with the line typed just before it."""
    name = getattr(tool, "name", "")
    if name == "app_fill":
        return re.split(r"[\r\n]", str((args or {}).get("text") or ""), maxsplit=1)[:1]
    now = _typed_now(tool, args)
    if not now:            # a backspace alone changes the line too: judged again
        return []
    tail = len(now.replace(BACKSPACE, ""))
    start = max(joined.rfind("\n", 0, max(len(joined) - tail, 0)) + 1, 0)
    return re.split(r"[\t\r\n]+", joined[start:])


def _env_expanded(line: str) -> str:
    return re.sub(r"%(\w+)%", lambda m: ENV_PROGRAMS.get(m.group(1).lower(), m.group(0)), line)


# Open items (app-type.md, round 5). A line whose first word is a system program (net, reg, sc,
# wsl, rm, ...) is judged as a command line at any length, without a switch or a path ("net user
# bob pass"): what shell_run refuses is asked there (prose can start with such a word), and a
# system change, a delete, an install or a credential is asked. Not English words that start
# sentences (format, del, start, copy, shutdown): those need a command's shape, as before.
FIRST_WORDS = re.compile(r"net1?|reg|sc|wsl|bash|sh|powershell|pwsh|cmd|wmic|netsh|bcdedit|takeown|icacls|"
                         r"cipher|vssadmin|wevtutil|schtasks|diskpart|bitsadmin|certutil|msiexec|rundll32|"
                         r"regsvr32|mshta|cscript|wscript|fsutil|wbadmin|bootcfg|cmdkey|runas|psexec|winget|"
                         r"choco|scoop|rmdir|taskkill|tskill|sudo|attrib|robocopy|xcopy|setx|"
                         r"reagentc|manage-bde|mountvol|sdelete|regedit|regini|takeown", re.I)
FIRST_WORD_KINDS = ("system", "delete", "install", "credentials")
# A shell given a command: what it runs is judged as a line of its own ("wsl rm -rf ~"), and a
# command word right after it is asked ("wsl rm rf home"), as a runner given code is.
# Review of round 5, R8/R9: any cmd switch (/d /c /k, /min), bash's -lc, wsl's --user X, wt's
# new-tab, and "start" or "call" in front (their rest only is judged); the rest's outer quotes go.
SHELL_LINE = re.compile(r"^\s*[\"']?(?:[^\s\"']*[\\/])?(?:(?P<sh>cmd|powershell|pwsh|bash|sh|wsl|wt|conhost)"
                        r"(?:\.exe|\.com)?|start|call)[\"']?(?=[\s/])\s*(?:(?:/[a-z]+(?::\S+)?|-[a-z]*c|-command"
                        r"|-e|-exec|--exec|-noprofile|-nop|-noninteractive|-noni|-l|-i|~|--|new-tab|nt|sp|split-pane"
                        r"|\"[^\"]*\"|--?(?:executionpolicy|ep|windowstyle|w|d|p|u|user|distribution|cd|shell-type"
                        r"|title)\s+\S+)(?=[\s/]|$)\s*)*(?P<rest>\S.*)$", re.I)
SHELL_FIRST = re.compile(FIRST_WORDS.pattern + r"|rm|rd|erase|del|format|shutdown|start|copy|move|ren|"
                         r"rename|mklink|curl|"
                         r"wget|iwr|iex|invoke-\w+|python[\d.]*|py|node|echo|set-\w+|remove-\w+|stop-\w+", re.I)
# A program opened bare (owner, open items: "regedit" or "cmd" and Enter is opened, not judged): a
# shell opens outside the sandbox; the registry, policy, account, task and console editors change
# Windows itself by clicks no rule sees. Not common words ("Services", "Control").
BARE_SHELLS = re.compile(r"cmd|powershell|pwsh|powershell_ise|wsl|bash|wt|conhost|python[\d.]*|pythonw|py|node",
                         re.I)
BARE_SYSTEM = re.compile(r"regedit|regedt32|mmc|msconfig|netplwiz|taskmgr|lusrmgr|gpedit|secpol|compmgmt|"
                         r"diskmgmt|devmgmt|taskschd|certmgr|certlm|useraccountcontrolsettings|logoff|tsdiscon|"
                         r"systemreset|rstrui|optionalfeatures", re.I)
BARE = re.compile(r"^[\"']?(?:[^\s\"']*[\\/])?(?P<name>[\w-]+?)(?:\.exe|\.com|\.msc)?[\"']?$", re.I)
# Words a single typed token is checked for, in any of its path parts (a caret edit, below).
TOKEN_WORDS = re.compile(RUNNERS + "|" + FIRST_WORDS.pattern + "|" + BARE_SYSTEM.pattern
                         + r"|rm|rd|erase|del|format|shutdown|start|copy|move|ren|rename|mklink|logoff|powershell_ise",
                         re.I)
CARET_ENUM_MOST = 400           # characters of a caret-edited line whose arrangements are checked


def _first_word(line: str) -> str:
    """The program a line starts with, without its folder, quotes or .exe ("C:\\x\\net.exe" -> "net")."""
    word = (line.split() or [""])[0].strip("\"'")
    word = re.split(r"[\\/]", word)[-1]
    return re.sub(r"\.(?:exe|com)$", "", word, flags=re.I)


def _token_risky(token: str) -> bool:
    """Could this one word (no spaces) run something when a box runs it: a program or script
    file, a share, a shell character or variable, or a command's name in any of its path parts?"""
    t = _env_expanded(token)
    if RUNS_FILE.match(t) or UNC.match(t) or SCRIPT_HOST.match(t) or re.search(r"[&|;<>^`\"'()]|%\w+%|\$", t):
        return True
    for part in re.split(r"[\\/]", t):
        stem = re.sub(r"\.[a-z0-9]{1,5}$", "", part, flags=re.I)
        if stem and TOKEN_WORDS.fullmatch(stem):
            return True
    return False


def _command_word(word: str) -> bool:
    return bool(TOKEN_WORDS.fullmatch(word) or SHELL_FIRST.fullmatch(word))


def _caret_form(raw: str) -> tuple[str, bool, bool]:
    """(the line as typed, whether what the box holds after the edit keys cannot be told, whether
    that unknown line may be a command whatever its typed order shows). Moves before any text of
    the line, and moves after the last of it, change nothing seen; an edit before it (a paste,
    ctrl+a over text not seen) does. Text typed after an edit (Delete, a shortcut, a backspace
    after a move) cannot be told. After caret moves alone, the second part lands somewhere in the
    first: when both are one word each and no place it can land makes a word that could run
    (_token_risky), the line is judged as typed (round 5: editing a path with Home or the arrows is
    not asked); else it cannot be told. It may be a command (review of round 5, R3/R4) when a part
    starts with a program's or command's name, or when it is one word that could run."""
    # Review of round 5b: ctrl+a then typing replaces the whole line with what is typed.
    at = raw.rfind(SELECT_ALL)
    if at >= 0 and raw[at + 1:at + 2] and raw[at + 1] not in MARKS:
        raw = raw[at + 1:]
    raw = raw.replace(SELECT_ALL, EDIT)
    s = raw.lstrip(CARET).rstrip(CARET)
    plain = s.replace(CARET, "").replace(EDIT, "")
    parts = [p for p in re.split("[" + MARKS + "]", s) if p.strip()]
    named = any(_command_word(_first_word(p)) for p in parts)
    if EDIT in s:
        one = not re.search(r"\s", plain)
        return plain, True, named or (one and (_token_risky(plain) or any(_token_risky(p) for p in parts)))
    if len(parts) <= 1:
        return plain, False, False
    if len(parts) == 2 and len(plain) <= CARET_ENUM_MOST and not re.search(r"\s", plain):
        a, b = parts
        if not any(_token_risky(a[:i] + b + a[i:]) for i in range(len(a) + 1)):
            return plain, False, False
        return plain, True, True
    return plain, True, named or not re.search(r"\s", plain)


def _judge_line(call: Call, line: str, edited: bool, home: str, ctx, depth: int = 0,
                risky: bool = False) -> bool:
    """Judge one typed line as a box that runs it would; True when the call is refused."""
    line = _env_expanded(line.strip())
    if not line:
        return False
    words = len(line.split())
    shaped = bool(COMMAND_SHAPE.search(line))
    known = bool(FIRST_WORDS.fullmatch(_first_word(line)))
    command = shaped or words <= 2
    if edited and (shaped or known or risky or SCRIPT_HOST.match(line)):
        # Second review, N1: text typed after the caret moved can land before or inside the
        # earlier text, so what the box would run cannot be told from the order typed.
        call.add("system", f"it edits the command-shaped line {line[:60]!r} with the caret keys, so "
                           "what the box would run cannot be told")
    runner = SCRIPT_HOST.match(line)
    shell = SHELL_LINE.match(line)
    rest = shell.group("rest") if shell else ""
    if len(rest) > 1 and rest[0] in "\"'" and rest[-1] == rest[0]:
        rest = rest[1:-1]
    if runner and RUNNER_ARGS.search(" " + line[runner.end() - 1:]):   # a drive ("c:") alone is not code
        # Second review, N2/N3: a runner whose arguments look like code, at any length;
        # "Python Developer" or "Control Panel" is a form entry, not a command.
        call.add("outside_sandbox", f"it types the command line {line[:60]!r} where it may run, outside "
                                    "the sandbox and its checks")
    elif rest and shell.group("sh") and SHELL_FIRST.fullmatch(_first_word(rest)):
        call.add("outside_sandbox", f"it types the command line {line[:60]!r} where it may run, outside "
                                    "the sandbox and its checks")
    elif command and (UNC.match(line) or (RUNS_FILE.match(line) if edited else _runs_file(line, home, ctx))):
        call.add("outside_sandbox", f"it types {line[:60]!r}, a program or script it may run, outside "
                                    "the sandbox and its checks")
    elif bare := BARE.match(line):
        name = bare.group("name")
        if BARE_SHELLS.fullmatch(name):
            call.add("outside_sandbox", f"it types {line[:60]!r} where it may open a command shell, outside the "
                                        "sandbox and its checks")
        elif BARE_SYSTEM.fullmatch(name):
            call.add("system", f"it types {line[:60]!r} where it may open {name}, which changes Windows itself")
    probe = Call()
    try:
        _shell(probe, line[:TYPED_LINE_MOST], home, ctx)
    except Exception:                               # noqa: BLE001  (the rules could not read it: asked)
        call.add("system", f"it types {line[:60]!r} where it may run as a command, and the shell "
                           "rules could not judge it")
        return False
    if probe.hard:
        if command:
            call.hard = f"it types {line[:60]!r} where it may run as a command, and {probe.hard}"
            return True
        if words <= 3 or known:
            call.add("system", f"it types {line[:60]!r} where it may run as a command: {probe.hard}")
    else:
        if probe.later == "at":
            probe.kinds.pop("system")               # "at 10:30 dentist": a note, not the old at.exe
        for kind in TYPED_ASKED:
            # A delete, an overwrite or a write elsewhere needs a command's shape (a path, a
            # switch): "Del Rio" is a name. An install or a system change on three words is asked;
            # after a system program's name, also a delete or a credential at any length.
            if kind in probe.kinds and (shaped or (kind in ("install", "system") and words <= 3)
                                        or (known and kind in FIRST_WORD_KINDS)):
                call.add(kind, f"it types {line[:60]!r} where it may run as a command: {probe.kinds[kind]}")
    if rest and depth < 3:
        # What the shell runs is judged as a line of its own ("wsl rm -rf ~", "cmd /c del ...").
        return _judge_line(call, rest, edited, home, ctx, depth + 1)
    return False


def _typed_command(call: Call, tool, args: dict, f: dict, ctx) -> None:
    if call.hard or getattr(tool, "name", "") not in COMMAND_TYPING:
        return
    text = _typed_now(tool, args)
    if not text.strip() or not _runs_typing(tool, f, text):
        return
    joined = _typed_with(Call(), tool, args, f, ctx) if ctx is not None else text
    home = str(Path.home())
    for raw in _typed_lines(tool, args, joined):
        line, edited, risky = _caret_form(raw)
        if _judge_line(call, line, edited, home, ctx, risky=risky):
            return


# yolo-mode.md (third review): a run never drives cuse's own interface, where the person turns
# YOLO on and answers the key install: the app's page at its own port in any browser, the app's
# window and a terminal showing cuse (its title is "cuse" while idle). Reading stays allowed.
OWN_UI_INPUT = {"screen_click", "screen_type", "screen_key", "screen_drag", "screen_scroll", "screen_move",
                "app_click", "app_click_at", "app_fill", "app_key", "app_type", "app_select", "app_scroll"}
BROWSER_INPUT = {"browser_open", "browser_click", "browser_fill", "browser_fill_form", "browser_key",
                 "browser_select", "browser_gesture", "browser_point", "browser_dialog", "browser_scroll",
                 "browser_upload"}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}
TERMINAL_EXES = {"windowsterminal.exe", "openconsole.exe", "conhost.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
                 "wezterm-gui.exe", "alacritty.exe", "mintty.exe", "tabby.exe", "hyper.exe"}


def _app_port() -> int:
    try:
        from .config import ROOT
        return int((Path(ROOT) / "app-port").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def _is_app_origin(url: str, port: int) -> bool:
    from urllib.parse import urlsplit
    try:
        u = urlsplit(_canon(url).strip())
        host = (u.hostname or "").lower().rstrip(".")
        return bool(port) and u.port == port and (host in LOOPBACK_HOSTS or host.endswith(".localhost")
                                                 or host.startswith("127."))
    except ValueError:
        return False


# cuse run from source (app-type.md, item 12): python.exe or pythonw.exe whose command line runs
# the cuse package ("-m cuse", "-m cuse.app") or its installed script; never a script that only
# lies in the cuse folder (a bench's test app).
PYTHON_EXES = {"python.exe", "pythonw.exe", "py.exe", "pyw.exe"}
CUSE_COMMAND = re.compile(r"(?:^|\s)-m\s+[\"']?cuse(?:\.app|\.cli|\.tui)?[\"']?(?:\s|$)"
                          r"|[\\/]cuse[\\/](?:app[\\/])?__main__\.py\b|[\\/]Scripts[\\/]cuse(?:-script\.pyw?|\.exe)\b",
                          re.I)


def _target_pid(tool, args: dict, ctx) -> int:
    """The process of the window a desktop input call aims at, as _manifest_target finds it; 0."""
    from .tools import app as apptools
    state = getattr(ctx, "state", {}) or {}
    hwnd = 0
    n = args.get("window") if isinstance(args, dict) else None
    if isinstance(n, int) and n > 0:
        hwnd = (state.get("app_list") or {}).get(n, 0)
    if not hwnd and getattr(tool, "name", "").startswith("screen_"):
        shot = (state.get("screen") or {}).get("shot")
        hwnd = getattr(shot, "hwnd", 0) if shot is not None else 0
    hwnd = hwnd or state.get("app_current") or 0
    return int(apptools.DESKTOP.pid(hwnd) or 0) if hwnd else 0


def _command_line(pid: int) -> str:
    try:
        import psutil
        return " ".join(psutil.Process(int(pid)).cmdline())
    except Exception:                               # noqa: BLE001  (gone or not ours to read)
        return ""


def _own_process(pid: int, exes: set[str]) -> bool:
    """Process `pid` is cuse's: this one, one claimed as cuse's (agent/native/own.py: the app and
    its shell), or a Python running the cuse package."""
    if not pid:
        return False
    try:
        from agent.native import own
        if pid in own.pids():
            return True
    except Exception:                               # noqa: BLE001
        if pid == os.getpid():
            return True
    return bool(exes & PYTHON_EXES) and bool(CUSE_COMMAND.search(_command_line(pid)))


def _own_window(tool, args: dict, ctx) -> bool:
    """The window a desktop input call aims at is cuse's own: the app (cuse.exe, a title ending
    "· cuse" or "cuse", or a process of cuse's own, item 12) or a terminal titled "cuse"."""
    try:
        title, names = _manifest_target(tool, args, ctx)
    except Exception:                               # noqa: BLE001  (no window known: nothing to say)
        return False
    title = str(title or "").strip().lower()
    exes = {Path(n).name.lower() for n in names if n}
    if title == "cuse" or title.endswith("· cuse") or "cuse.exe" in exes:
        return True
    try:
        if _own_process(_target_pid(tool, args, ctx), exes):
            return True
    except Exception:                               # noqa: BLE001  (no process known: the title decides)
        pass
    # A terminal whose title names cuse ("cuse - D:\x"); an editor open on the cuse folder is not one.
    return bool(exes & TERMINAL_EXES) and bool(re.search(r"(?<![\w.-])cuse(?![\w.-])", title))


def _own_ui(call: Call, tool, args: dict, facts: dict, ctx) -> None:
    name = getattr(tool, "name", "")
    if call.hard or not (name in OWN_UI_INPUT or name in BROWSER_INPUT):
        return
    if name in BROWSER_INPUT:
        port = _app_port()
        urls = [s for s in _strings({k: v for k, v in (args or {}).items() if k in ("url", "urls", "address")})]
        urls += [str((facts or {}).get(k) or "") for k in ("url", "landed", "final_url")]
        state = getattr(ctx, "state", None) or {}
        urls.append(str((state.get("browser_seen") or {}).get("url") or ""))     # the tab it acts on now
        if any(_is_app_origin(u, port) for u in urls if u):
            call.hard = "it drives cuse's own app page; only the person uses it"
        return
    if _own_window(tool, args, ctx):
        call.hard = "it types or clicks into cuse's own window; only the person uses it"


# Arguments that say where a call goes or what it runs: addresses, a shell line, a program, a
# sub-agent's task. Text a call only writes or searches for (a file's content, a query) is not a visit.
ADDRESS_ARGS = ("url", "urls", "address", "href", "link", "links", "start", "start_url", "target", "to",
                "follow", "command", "code", "script", "program", "task", "prompt")
ADDRESS_FACTS = ("url", "target", "to", "command", "landed", "final_url")
_DOTS = str.maketrans({"。": ".", "．": ".", "｡": "."})


def _canon(text: str) -> str:
    """Text as a browser would read the addresses in it (WHATWG-like): "\\" is "/", percent
    escapes decoded (twice: %252E), the full-width dots are dots, lower case."""
    from urllib.parse import unquote
    t = str(text or "").translate(_DOTS).replace("\\", "/")
    for _ in range(2):
        t = unquote(t)
    return t.lower()


def _site_forms(site: str) -> set[str]:
    """A blocked domain as both spellings: Unicode and punycode (IDNA)."""
    s = re.sub(r"^[a-z][\w+.-]*://", "", _canon(site).strip())     # "https://x.example/" -> "x.example"
    s = s.split("/")[0].split("@")[-1].removeprefix("*.").strip(".")
    forms = {s} if s else set()
    for convert in (lambda x: x.encode("idna").decode("ascii"), lambda x: x.encode("ascii").decode("idna")):
        try:
            forms.add(convert(s).lower())
        except (UnicodeError, ValueError):
            pass
    return {f for f in forms if f}


def blocked_in(text: str, config=None) -> str:
    """The blocked site (policy.toml [sites] blocked, CUSE_BLOCKED_SITES) that `text` names, as a
    host or below one ("api.blocked.example"), in an address of any spelling or as a bare domain
    word ("curl blocked.example"); "" when none. Also used by the tools on where a page landed and
    on the links a crawl follows."""
    blocked = policy.blocked_sites(config)
    if not blocked or not text:
        return ""
    t = _canon(text)
    for b in blocked:
        for form in _site_forms(b):
            if re.search(r"(?<![\w-])(?:[\w-]+\.)*" + re.escape(form) + r"\.?(?![\w-]|\.[\w-])", t):
                return form
    return ""


def _address_text(args: dict, f: dict) -> str:
    out = []
    for source, names in ((f or {}, ADDRESS_FACTS), (args or {}, ADDRESS_ARGS)):
        for k in names:
            v = source.get(k)
            for x in (v if isinstance(v, (list, tuple)) else [v]):
                if isinstance(x, str):
                    out.append(x)
    return "\n".join(out)


def _blocked_site(call: Call, tool, args: dict, f: dict, ctx) -> None:
    """policy.toml [sites] blocked (and CUSE_BLOCKED_SITES): refused in every mode, free included."""
    if call.hard:
        return
    site = blocked_in(_address_text(args, f), getattr(ctx, "config", None))
    if site:
        call.hard = f"{site} is on [sites] blocked in policy.toml: no tool goes there, in any mode"


def sandbox_on(ctx) -> bool:
    from . import sandbox as _sb
    return bool(_sb.mode_for(ctx))


# Kinds the sandbox itself contains for a shell command (docs/designs/sandbox.md, step 3).
CONTAINED = ("unasked_change", "overwrite", "package")


def _sends(command: str, cwd: str) -> bool:
    return any(_is_fetch(s) and SENDS.search(s.text) for s in segments(command, cwd))


def _fetches(command: str, cwd: str) -> bool:
    """The command reaches the web itself (curl, wget, Invoke-WebRequest, or runs what it fetched).
    Such a command is given the network, so the container does not hold it: an address can carry
    data out. It is judged as it is with the sandbox off. A registry install is not one of these."""
    return bool(RUNS_FETCHED.search(command)) or any(_is_fetch(s) for s in segments(command, cwd))


def _contained(call: Call, ctx) -> bool:
    """Sandbox on: a shell command whose only reach is what the container holds, so the kinds
    in CONTAINED and the checker's question no longer ask. Not when it sends data out."""
    return ("outside_sandbox" not in call.kinds and not _sends(call.subject, call.cwd)
            and not _fetches(call.subject, call.cwd))


def _in_docker(f: dict, ctx) -> bool:
    """This shell command runs in the Docker sandbox's container (bash, not a terminal or admin)."""
    from . import sandbox as _sb
    return (str(f.get("shell") or "").lower() == "bash" and not f.get("admin")
            and f.get("unsandboxed") is not True and _sb.mode_for(ctx) == "docker")


# A leading /work (also //work, /./work) at the start of a word: the mount of the working folder.
_WORK = re.compile(r"""(^|[\s'"=:;|&(<>])/+(?:\./+)*work(?=/|$|[\s'";|&)<>])""")


def _container_paths(command: str, workdir: str) -> str:
    """The command with the container's /work written as the host's working folder, so the
    harness's own files, deletes and backups are judged where they really are (review, 8 Dec).
    Text cannot catch every spelling (a link made in the container); `docker.mount_refused`
    is the boundary: a folder holding a harness file is never mounted."""
    host = Path(workdir).as_posix()
    return _WORK.sub(lambda m: m.group(1) + host, command)


def _sandboxed_shell(call: Call, f: dict, ctx) -> None:
    """Sandbox on: what the container cannot hold is `outside_sandbox`; the rest is relaxed."""
    # Linux runs bash inside bubblewrap; only Windows' Git Bash cannot start in the AppContainer.
    from . import sandbox as _sb
    shell = str(f.get("shell") or "").lower()
    docker = _sb.mode_for(ctx) == "docker"
    if docker and shell == "bash":
        # Paths here are the container's: only the working folder is mounted (at /work, judged as
        # the host's by _container_paths); any other path is the throwaway container's own, and ~
        # is /tmp. A write cannot land outside the working folder, nor a read reach the person's
        # folders, so `/tmp/x` or `~/.bashrc` is neither outside_workdir nor outside_read.
        call.kinds.pop("outside_workdir", None)
        call.kinds.pop("outside_read", None)
        call.places = []
    why = ("only bash runs in the Docker sandbox" if docker and shell != "bash" else
           "Git Bash cannot run in the sandbox yet" if not docker and shell == "bash"
           and _sys.platform == "win32" else
           call.kinds["outside_workdir"].removeprefix("it ").split(KEEP)[0]
           if "outside_workdir" in call.kinds else "")
    if call.later and not (docker and shell == "bash"):     # asked in every mode: no setting allows this kind
        why = LATER_WHY.removeprefix("it ")
    if why:
        call.add("outside_sandbox", f"This command needs to run outside the sandbox: {why}.")
    if _contained(call, ctx):
        for kind in CONTAINED:
            call.kinds.pop(kind, None)
        call.question = None


def network_needed(tool, args: dict, ctx) -> dict:
    """What the loop hands a shell tool after the gate let it run: the kinds, and whether the
    command may use the network (a registry install, or a command the gate sees fetching)."""
    f = tool.facts(args, ctx) if getattr(tool, "facts", None) else None
    call = classify(tool, args or {}, ctx, f)
    command = str((f or {}).get("command") or args.get("command") or "")
    cwd = str((f or {}).get("cwd") or getattr(ctx, "workdir", "") or os.getcwd())
    fetch = bool(RUNS_FETCHED.search(command)) or any(_is_fetch(s) for s in segments(command, cwd))
    install_kind, _ = _install_of(command, segments(command, cwd))
    return {"tool": tool.name, "kinds": list(call.kinds), "network": fetch or install_kind == "package",
            "outside_sandbox": "outside_sandbox" in call.kinds}


def _merge(call: Call, part: Call) -> None:
    """Add one part's findings to the whole call: the first refusal and question stand."""
    call.hard, call.secret_host = call.hard or part.hard, call.secret_host or part.secret_host
    for kind, why in part.kinds.items():
        call.add(kind, why)
    call.subject = f"{call.subject} ; {part.subject}" if call.subject else part.subject
    call.backup += part.backup
    call.places += part.places
    call.creates += part.creates
    call.writes += part.writes
    call.removes += part.removes
    call.sends.update(part.sends)
    if part.elsewhere:
        call.elsewhere = ", ".join(dict.fromkeys(filter(None, (call.elsewhere, part.elsewhere))))
        call.kinds["goal_secret"] = part.kinds["goal_secret"]
        call.marks += part.marks
    if call.question is None and part.question is not None:
        call.question, call.no_checker, call.control = part.question, part.no_checker, part.control
    call.offline = sorted({*call.offline, *part.offline})
    call.floor, call.sent = call.floor or part.floor, call.sent or part.sent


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
    if allow and call.exact and pattern == escape(call.exact).strip().lower():     # a saved "always", whole: never a person's glob
        return True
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
    "goal_secret": "Types the password your request gave, on the site it names ({name}).",
    "by_sight": "Operates {name} by looking at its window and using the pointer and keyboard.",
    "synthetic_input": "Runs a script that moves the pointer or presses keys by itself.",
    "opaque_command": "Runs a command that hides what it does ({name}).",
    "resend": "Sends another message; one was already sent in this run ({name}).",
    "network_path": "Reaches another computer or a device over a path ({name}), which signs in there as you.",
    "blind_commit": "Clicks a point in {name} that no control or text names, in a task that pays or sends.",
}
UPLOAD_PLAIN = {                       # after "Uploads cv.pdf to jobs.example.com"
    "outside_read": ", from outside the working folder.",
    "private_read": ", a secrets file outside the working folder.",
    "leave_site": ", a site the request does not name.",
    "from_content": ": a page, not your request, named the file or the site.",
}
_PATH = re.compile(r"[A-Za-z]:[\\/][^\s,;()'\"]*|~?/[^\s,;()'\"]*/[^\s,;()'\"]+")


def _short_paths(text: str) -> str:
    """Paths cut to their last part: the person reads a name, the request carries the path."""
    return _PATH.sub(lambda m: Path(m.group(0).rstrip("\\/")).name or m.group(0), text)


def _cap(text: str, words: int = WORDS) -> str:
    parts = text.split()
    return " ".join(parts[:words]).rstrip(",;:") + ("…" if len(parts) > words else "")


LABEL_SHOWN = 72                                    # a longer label is shown by its two ends


def _button(call) -> str:
    """The control a question is about, in quotation marks a page's label cannot close."""
    label, place = (_said(t) for t in call.control)
    if len(label) > LABEL_SHOWN:                    # both ends: a page could push the word that matters out of sight
        label = f"{label[:28].rstrip()} … {label[-40:].lstrip()}"
    if len(place) > 45:                             # a host's end is the site's own name
        place = "…" + place[-44:]
    return (f'"{label}"' if label else "a control with no name") + (f" at {place}" if place else "")


def _nameless(call) -> bool:
    """Has what the call acts on no words of its own? By sight the label is then a mark's number or a
    place, which is another control after the next look. Keys that press something more after the first press
    (`then`) are as nameless: what they come to can be another control the next time."""
    f = call.facts or {}
    if f.get("then") or call.control and f.get("unnamed"):
        return True
    if f.get("by_sight"):
        return bool(f.get("unnamed")) or not _said(f["inside"] if "inside" in f else f.get("label") or "")
    return bool(call.control) and not _said(call.control[0])


def _said(text) -> str:
    """A page's words on one line, without the characters that hide or reorder them, and no double quotes."""
    text = re.sub(r"[\"\u201c-\u201f\u00ab\u00bb\u2033\u2036\u275d\u275e\u301d-\u301f\uff02]", "'", " ".join(str(text).split()))
    return "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf")).strip()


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
    if kind == "error" and getattr(decision, "source", "") == "organization":
        return reason[:1].upper() + reason[1:]
    if kind == "error":
        return "The gate failed, so it is not run."
    if kind == "outside_sandbox":
        return reason
    if kind == "system" and reason in (GIT_WHY, LATER_WHY, UNREAD_WHY):
        return reason.removeprefix("it ")[:1].upper() + reason.removeprefix("it ")[1:] + "."
    if kind == "hard_deny":
        what = re.sub(r"\s*\([^)]*\)", "", _short_paths(reason.split(";")[0])).removeprefix("it ")
        text = "Never allowed: " + _cap(what, WORDS - 4).rstrip(".") + "."      # (the details) are in the request
        return text + (" Use ask_user." if "ask_user" in reason else "")
    if reason.startswith(("policy.toml", "plan mode", "organization policy", "project rule")):
        reason = (reason.replace("organization policy", "Your organization's rule")
                  .replace("project rule (.cuse/cuse.toml)", "This project's rule"))
        return _cap(_short_paths(reason.replace("policy.toml [harness]", "Your rule")))
    if call is not None and call.control and "unjudged" in call.marks:
        return reason[:1].upper() + reason[1:]      # which button, why nobody judged it, how far a yes goes
    if reason.startswith("the checker thinks"):     # its own words say what the call does
        said = reason.split("): ", 1)[1] if "): " in reason else KIND_WHY.get(kind, "does something")
        named = "" if call is None or "raised" not in call.marks or not call.control else (
            f" The button: {_button(call)}. A yes covers {'this press' if _nameless(call) else 'this button'} only.")
        said = _cap("Not asked for: " + _short_paths(said)).rstrip(".")
        if named and len(said) > 110:               # the button and how far a yes goes stay on the card
            said = said[:109].rstrip() + "…"
        return said + "." + named
    if call is not None and getattr(call, "uploads", None) and kind in UPLOAD_PLAIN:
        def said(p):
            came = sorted(call.copied.get(p, ()), key=lambda q: q.name not in reason)
            return p.name[:60] + (f" (a copy of {came[0].name[:60]}{' and more' if len(came) > 1 else ''})" if came else "")
        first = sorted(call.uploads, key=lambda p: not any(q.name in reason for q in (p, *call.copied.get(p, ()))))
        more = f" and {len(first) - 3} more" if len(first) > 3 else ""      # first the one it is asked for
        if kind == "outside_read" and "too many files" in reason:
            return f"Uploads {', '.join(map(lambda p: p.name[:60], first[:3]))}{more} to {call.host}, with too many files to look for secrets in."
        out = ", from outside the working folder" if kind == "from_content" and "outside_read" in call.kinds else ""
        why = ": a page, not your request, named the site." if kind == "from_content" and _only_site(call) else UPLOAD_PLAIN[kind]
        return f"Uploads {', '.join(map(said, first[:3]))}{more} to {call.host or 'a page with no site'}{out}{why}"
    if kind in ("overwrite", "delete") and call is not None and call.subject and not _PATH.fullmatch(call.subject.strip()):
        verb = "deletes" if kind == "delete" else "changes"      # a command, not one file
        return f"Runs a command that {verb} existing files: {_name(call)}. Copies are kept."
    if kind == "credentials" and getattr(call, "password_to", "").startswith(UNREAD):
        return "May send the password on this page: where its form goes could not be read."
    if kind == "credentials" and getattr(call, "password_to", ""):
        return f"Sends the password filled in on this page to another site, {call.password_to}."
    if kind == "by_sight":
        return PLAIN[kind].format(name=getattr(call, "sight_app", "") or "an app")
    if kind == "goal_secret" and call is not None and call.elsewhere:
        return f"Types the password your request gave into a form that sends it to {call.elsewhere}, which your request does not name."
    if kind in PLAIN:
        text = PLAIN[kind].format(name=_name(call))
        if decision.verdict == "ask" and DEFAULT.get(kind) == "goal":
            text += " The task did not ask." if mode == "goal" else ""
        return text
    return _cap(_short_paths(reason)) or "It needs your yes."


# ---------------------------------------------------------------- the gate

# ---------------------------------------------------------------- the capability manifest
# computer-use-next.md section 8 (cua-driver's bounded mode): a reviewed ceiling fixed for a run.
# Optional: with no manifest the gate behaves as before. With one, a call outside it is refused
# before any other check; inside it, every other check still runs. It can only refuse more.
#
#   [manifest]
#   toolsets = ["app", "screen"]          # tool families a run may use besides core; absent = any
#   apps = ['C:\Windows\System32\notepad.exe', "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"]
#                                         # app_* / screen_* targets by executable path or Start id;
#                                         # absent = any app
#   input = "background"                  # "background": no real pointer or keyboard; "real" (default)

MANIFEST_KEYS = {"toolsets", "apps", "input"}
DESKTOP_TOOLSETS = {"app", "screen"}
REAL_INPUT_TOOLS = {"screen_click", "screen_type", "screen_key", "screen_drag", "screen_scroll", "screen_move",
                    "app_click_at"}
NO_TARGET_TOOLS = {"app_list"}


def load_manifest(path) -> dict:
    """A manifest file (TOML, a [manifest] table or bare keys; or JSON) as the gate's dict.
    ValueError for anything it does not know: a ceiling that cannot be read is not a ceiling."""
    text = Path(path).read_text(encoding="utf-8")
    data = json.loads(text) if str(path).lower().endswith(".json") else tomllib.loads(text)
    return manifest_from(data.get("manifest", data))


def manifest_from(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("a manifest is a table")
    unknown = set(data) - MANIFEST_KEYS
    if unknown:
        raise ValueError(f"unknown manifest keys: {', '.join(sorted(unknown))}")
    out = {"input": str(data.get("input", "real")).lower()}
    if out["input"] not in ("real", "background"):
        raise ValueError('manifest input is "real" or "background"')
    for key in ("toolsets", "apps"):
        if key in data:
            value = data[key]
            if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
                raise ValueError(f"manifest {key} is a list of names")
            out[key] = [v.strip().lower() for v in value]
    return out


def _exe_path(pid: int) -> str:
    """The full executable path of process `pid`, lower case, or ""."""
    if not pid or _sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        return buf.value.lower() if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        k32.CloseHandle(h)


def _manifest_target(tool, args: dict, ctx) -> tuple[str, list[str]]:
    """(what the call aims at, in words; the names it may match in `apps`) for a desktop call."""
    from .tools import app as apptools
    state = getattr(ctx, "state", {}) or {}
    if tool.name == "app_open":
        spec, why = apptools._resolve(str(args.get("target") or ""))
        if spec is None:
            return str(args.get("target") or ""), []
        names = [str(spec.get(k) or "").lower() for k in ("path", "id") if spec.get(k)]
        return spec.get("name") or "", names
    hwnd = 0
    n = args.get("window")
    if isinstance(n, int) and n > 0:
        hwnd = (state.get("app_list") or {}).get(n, 0)
    if not hwnd and tool.name.startswith("screen_"):
        shot = (state.get("screen") or {}).get("shot")
        hwnd = getattr(shot, "hwnd", 0) if shot is not None else 0
    if not hwnd:
        hwnd = state.get("app_current") or 0
    if not hwnd:
        return "", []
    pid = apptools.DESKTOP.pid(hwnd)
    names = [_exe_path(pid)]
    return apptools.DESKTOP.title(hwnd) or f"window {hwnd}", [x for x in names if x]


def manifest_refusal(manifest, tool, args: dict, ctx) -> str:
    """"" when the call is inside the manifest (or there is none), else why not."""
    if not manifest:
        return ""
    toolset = getattr(tool, "toolset", "")
    if manifest.get("problem") and toolset not in ("core", ""):
        return manifest["problem"]
    allowed = manifest.get("toolsets")
    if allowed is not None and toolset not in ("core", "") and toolset not in allowed:
        return f"the run's capability manifest does not allow the {toolset} tools"
    if manifest.get("input") == "background" and tool.name in REAL_INPUT_TOOLS:
        return "the run's capability manifest allows background input only, and this uses the real pointer or keyboard"
    apps = manifest.get("apps")
    if apps is not None and (toolset in DESKTOP_TOOLSETS or tool.name == "look") \
            and tool.name not in NO_TARGET_TOOLS:
        if tool.name == "look" and not args.get("mode"):
            return "the run's capability manifest names its apps: look at one window (window and mode), not the screen"
        what, names = _manifest_target(tool, args, ctx)
        if not names:
            return "the run's capability manifest names its apps, and this call's app could not be told"
        if not any(n in apps for n in names):
            return f"the run's capability manifest does not include {what or 'this app'}"
    return ""


def _stricter(mode: str, than: str) -> bool:
    """Is `mode` stricter than `than`? A mode nobody knows counts as `ask`, as the checks below read it."""
    rank = lambda m: policy.MODES.index(m if m in policy.MODES else "ask")  # noqa: E731
    return rank(mode) < rank(than)


class Gate:
    """One gate for every tool. `checker`: anything with yes_no(question, facts) ->
    (answer, confidence, reason), cuse.llm.Checker in a run; None works without one."""

    def __init__(self, config, checker=None, driven=False):
        """`driven`: another harness's model decides each call and has its own approvals (mcp_device.py), so
        there is no checker by design and a plain click is not asked for want of one."""
        self.config = config
        self.checker = checker
        self.driven = driven
        self.rules = load_rules(config.policy_path)      # the user's file, as before (settings read it)
        self.layers = policy.layers(config)              # organization and user rules, each with its source
        if self.layers.locks:                            # the caps hold even for a Config built by hand
            policy.apply_locks(config, self.layers.locks)

    def mode(self, ctx) -> str:
        """The permission mode now: the run's, or an agent file's stricter one (`mode_cap`, tools/agents.py).
        A sub-agent shares its parent's gate, so a change of the parent's mode while it runs counts for it too."""
        mode, cap = self.config.mode, (getattr(ctx, "state", None) or {}).get("mode_cap")
        return cap if cap in policy.MODES and _stricter(cap, mode) else mode

    # -- the check

    def _judge(self, tool, call, ctx, marks: list) -> tuple:
        """_check in the mode of now, again when the person chose a stricter one meanwhile (the checker can take seconds)."""
        while True:
            call.marks[:] = marks
            call.relaxed.clear()
            call.mode = self.mode(ctx)
            decision, confidence = self._check(tool, call, ctx)
            if decision.verdict == "deny" or not _stricter(self.mode(ctx), call.mode):
                return decision, confidence

    def check(self, tool, args: dict, ctx) -> Decision:
        call = None
        try:
            # The capability manifest first (section 8): outside it, nothing else is asked.
            ceiling = manifest_refusal(getattr(self.config, "manifest", None), tool, args or {}, ctx)
            if ceiling:
                decision = Decision("deny", "manifest", ceiling, "manifest")
                _log(ctx, "approval", tool=tool.name, kind="manifest", verdict="deny", reason=ceiling)
                return decision
            judged.begin(tool, args or {}, ctx)
            call = classify(tool, args or {}, ctx)
            _keep_typed(call, ctx)                  # once per call, whatever the verdict (stricter only)
            marks = list(call.marks)
            decision, confidence = self._judge(tool, call, ctx, marks)
            sent = call.sent or "message" in call.kinds
            if sent and decision.verdict != "deny" and _sent(ctx) and "resend" not in call.kinds and _strict(ctx):
                # FF-028: a message already went in this run; another is asked, whatever let the
                # first through (a rule, a session yes, the request's own words). An ask says so too.
                call.add("resend", f"{_sent(ctx)} message{'s' if _sent(ctx) > 1 else ''} already went in "
                                   "this run, and this sends another")
                if decision.verdict == "allow":
                    decision, confidence = self._judge(tool, call, ctx, marks)
            if call.sends and decision.verdict != "deny":
                ctx.state.setdefault("browser_sends", {}).update(call.sends)     # asked again at the typing
            if call.uploads and decision.verdict != "deny" and ctx is not None:   # the tool attaches these or nothing
                ctx.state.setdefault("browser_files", {})[str(args.get("paths"))] = [str(p) for p in call.uploads]
            if decision.verdict == "allow":
                _keep_created(call, ctx)
                _keep_terminal(call, ctx)
                if sent:
                    _count_sent(ctx)
            elif decision.verdict == "ask" and sent and ctx is not None:
                ctx.state.setdefault("gate_asked_sends", set()).add(_call_key(tool, args))
            elif decision.verdict == "deny" and call.secret_host and ctx is not None:
                # A refused secret: a later shell or web call that sends data to this site asks.
                ctx.state.setdefault("gate_secret_hosts", set()).add(call.secret_host)
        except Exception as e:                       # the gate failing is a no, never a silent yes
            decision, confidence = Decision("deny", "error", f"the gate failed ({type(e).__name__}: "
                                            f"{str(e)[:200]}), so it is not run"), None
        # Keep the log readable: an ask or a deny, and an allow that a rule or a remembered answer
        # made; a plain allow (nothing to ask) is not an approval event.
        failure = decision.reason if decision.kind == "error" else ""     # kept for the log (23 Nov:
        if decision.verdict != "allow":                                    # 14 failures left no trace)
            decision = Decision(decision.verdict, decision.kind, plain(decision, call, call.mode if call else self.config.mode),
                                decision.source, decision.rule, decision.where)
        if decision.verdict == "ask" and call is not None:
            decision.kinds = tuple(dict.fromkeys([decision.kind, *call.kinds, *call.marks]))  # approve.decide
            whole = _said(call.control[0]) if call.control else ""
            decision.label = whole if len(whole) > LABEL_SHOWN else ""
            decision.about = call.question[0] if call.question else ()
        if self._loggable(decision, call, tool, ctx):
            came = {k: getattr(decision, k) for k in ("source", "rule", "where") if getattr(decision, k)}
            if decision.verdict == "allow" and call is not None and call.relaxed:
                came["relaxed"] = list(call.relaxed.values())     # the ledger field (free-mode.md)
            _log(ctx, "approval", tool=tool.name, kind=decision.kind, verdict=decision.verdict,
                 reason=typed.reason(tool.name, args, decision.reason), confidence=confidence, **came,
                 **({"failure": failure} if failure else {}))
        return decision

    def _loggable(self, decision, call, tool, ctx) -> bool:
        if decision.verdict != "allow":
            return True
        if decision.rule or decision.reason.startswith(("policy.toml", "/allow", "[allowed:")):
            return True
        if call is not None and call.relaxed:                # every relaxed action is written down
            return True
        if call is not None and "package" in call.kinds:    # an auto-install is always noted
            return True
        return call is not None and any(DEFAULT.get(k) != "allow" and _remembered(tool, k, call, ctx)
                                        for k in call.kinds)

    def approved(self, tool, args: dict, ctx) -> None:
        """The person said yes to an asked call: the files it creates become the run's own, and an
        app first operated by sight is agreed for the session."""
        call = classify(tool, args or {}, ctx)
        _keep_created(call, ctx)
        _keep_terminal(call, ctx)
        asked = (ctx.state.get("gate_asked_sends") or set()) if ctx is not None else set()
        if "message" in call.kinds or _call_key(tool, args) in asked:
            asked.discard(_call_key(tool, args))
            _count_sent(ctx)
        if getattr(call, "sight_app", "") and ctx is not None:
            _sight_apps(ctx).add(call.sight_app)

    def _check(self, tool, call, ctx):
        kinds = _kinds(call)
        primary = min(kinds, key=SEVERITY.index) if kinds else ""
        if call.hard:
            return Decision("deny", "hard_deny", call.hard), None
        # The layers (cuse.policy): a deny or an ask from any of them, then an allow from the
        # organization, the user or this conversation. A project file never allows.
        layers = self.layers
        if layers.problem:
            return Decision("deny", "error", layers.problem, "organization"), None
        if layers.toolset_denied(getattr(tool, "toolset", "")):
            return Decision("deny", primary, f"organization policy turns the {tool.toolset} tools off",
                            "organization", f"toolsets_denied: {tool.toolset}"), None

        def made(r):
            return Decision(r.verdict, primary, r.reason(), r.source, r.text, r.where)

        def rules(verdict):
            """The organization's rules, then the user's (self.rules, which "always" and the
            settings change), then the project's (read live: they are per conversation)."""
            where = {r.text: r.where for r in layers.of(verdict) if r.source == "user"}
            return ([r for r in layers.of(verdict) if r.source == "organization"]
                    + [policy.Rule(t, verdict, "user", where.get(t, "")) for t in self.rules[verdict]]
                    + ([] if verdict == "allow" else [policy.Rule(t, verdict, "project") for t in self._extra(verdict)]))
        for r in rules("deny"):
            if _matches(r.text, tool, call, allow=False):
                return made(r), None
        if call.mode == "plan" and tool.effect != "read":
            return Decision("deny", primary, "plan mode: only tools that read may run"), None
        if _nameless(call):
            call.marks.append("unnamed")             # no "always": the rule would cover other controls too
        for r in rules("ask"):
            if _matches(r.text, tool, call, allow=False):
                return made(r), None
        locked = bool(NEVER_ALLOWED & set(kinds) or call.elsewhere)
        filed = [] if locked else rules("allow")
        for r in filed:
            if _matches(r.text, tool, call, allow=True):
                return made(r), None
        if not locked and (covered := _allowed_by_kinds([r.text for r in filed], call)):
            return Decision("allow", primary, f"policy.toml [harness] allows {covered}", "user", covered), None
        if not locked and call.question is None and not NEVER_RULED & set(kinds):     # never a click the checker judges
            for rule in self._extra("allow"):
                if _matches(rule, tool, call, allow=True):
                    return Decision("allow", primary, f"/allow for this conversation: {rule}",
                                    "session", rule), None

        # The kinds, by the mode. The worst verdict decides; the most severe kind among them names it.
        session = _session(ctx)
        verdicts, confidence = {}, None
        for kind in kinds:
            verdict, conf = self._by_mode(kind, call, ctx)
            keeps = kind not in NEVER_ALLOWED or (kind == "from_content" and _only_site(call))
            keeps = keeps and not (kind == "goal_secret" and call.elsewhere)     # a yes was for another place
            if verdict == "ask" and keeps and _remembered(tool, kind, call, ctx):
                verdict = "allow"
            verdicts[kind] = verdict
            confidence = conf if conf is not None else confidence
        worst = max(verdicts.values(), key=RANK.get, default="allow")
        named = min((k for k, v in verdicts.items() if v == worst), key=SEVERITY.index, default="")
        if worst != "allow":
            reason = call.kinds[named]
            if worst == "ask" and DEFAULT.get(named) == "goal" and named not in call.relaxed:
                reason += ("; the request does not ask for it" if call.mode == "goal"
                           else f"; {call.mode} mode asks")
            return Decision(worst, named, reason), confidence

        # The checker may only raise: allow -> ask.
        if call.question is None:
            return Decision("allow", named or primary, _allowed(call) + ("; ".join(call.kinds[k] for k in kinds)
                                                                         or "nothing to ask")), confidence
        raised, conf, why = self._raise(call, ctx)
        unknown = False
        if not raised and call.floor:
            # FF-040/041: the control's own name pays or deletes, which the checker's no cannot clear.
            raised, why = True, call.floor[1]
            kind = call.floor[0]
        elif raised:
            kind = self._kind(call, ctx) if conf is not None else _offline_kind(call)
            unknown = not kind                       # the checker failed on it: it may be a purchase
            kind = kind or "unasked_change"
            if conf is None:                         # its yes is kept apart: over once a checker answers
                call.marks.append("unjudged")
            if conf is not None:                     # the checker said yes: say what it thinks
                why = (f"the checker thinks it {KIND_WHY[kind]}, which the request did not ask for "
                       f"({conf:.0%})" + (f": {why}" if why else ""))
            if call.floor and SEVERITY.index(call.floor[0]) < SEVERITY.index(kind):
                kind = call.floor[0]                 # money or a delete names it, whatever else it does
        if raised and kind == "message":
            call.sent = True
        if raised:
            if DEFAULT.get(kind) == "goal":          # a message the request's own words ask for
                verdict, _ = self._by_mode(kind, call, ctx)
            elif any(NO_DELETING.search(t) for t in person_texts(ctx)):
                # "...without deleting anything": a raised page action may be a Delete, and the
                # checker has no delete question, so no setting lets it through, and nobody but
                # the person answers it (review S2).
                verdict = "ask"
                call.marks.append("no_deleting")
                why += "; the request says not to delete anything, so it is asked"
            elif unknown:                            # so no setting for unasked changes lets it through
                verdict = "deny" if self._route(kind, "ask", call, ctx) == "deny" else "ask"
            else:                                    # policy.toml may still let it through (free-mode.md)
                verdict = self._route(kind, "ask", call, ctx)
            if verdict == "allow":
                said = "" if kind in call.relaxed else "; the request asks for it"
                return Decision("allow", kind, _allowed(call) + f"{why}{said}"), conf
            if verdict == "deny":
                return Decision("deny", kind, why), conf
            if conf is None and call.control:
                # "Show more" is no yes to "Delete all", nor to a name that reads as risky (strict)
                kept = "no_deleting" not in call.marks and not (call.offline or call.floor)
                if kept and (tool.name, "unjudged") in session:
                    return Decision("allow", kind, why), conf
                return Decision("ask", kind, f"{_button(call)}: {why}." + (
                    " A yes for this run covers every button until a checker answers." if kept and not self.driven else "")), conf
            if conf is not None and (call.control or "no_deleting" in call.marks):
                call.marks.append("raised")              # a yes to "Archive" is none to "Delete all"
                agreed = _raised_yes(tool, call.marks, kind, call.question[0]) in session and not _nameless(call) and (
                    not unknown or "no_deleting" in call.marks)
            else:
                agreed = not unknown and (tool.name, "unjudged" if conf is None else kind) in session
            if not agreed:
                return Decision("ask", kind, why), conf
        return Decision("allow", named or primary,
                        _allowed(call) + (why or call.kinds.get(named) or "the checker sees nothing unasked")), conf

    def _route(self, kind, today, call, ctx):
        """`today`, the code's own verdict for gate kind `kind`, through policy.toml's rule for it
        (cuse/policy.py verdict). A setting that lets it through is kept on the call, for the log."""
        rule = KIND_RULE.get(kind)
        if rule is None:
            return today
        verdict, relaxed = policy.verdict(rule, today, self.config)
        if verdict == "allow" and relaxed:
            call.relaxed[kind] = relaxed
        return verdict

    def _by_mode(self, kind, call, ctx):
        """(verdict, checker confidence) for one kind: the mode's verdict, through policy.toml."""
        if kind == "goal_secret" and call.elsewhere:
            return ("deny" if self._route(kind, "ask", call, ctx) == "deny" else "ask"), None
        rule = KIND_RULE.get(kind)
        if rule and policy.mode(rule, self.config) in ("allow", "block") and \
                policy.mode(rule, self.config) != policy.RULE_KINDS[rule][0]:
            return self._route(kind, "ask", call, ctx), None     # settled by the setting: no checker question
        verdict, conf = self._by_mode_today(kind, call, ctx)
        return self._route(kind, verdict, call, ctx), conf

    def _by_mode_today(self, kind, call, ctx):
        """(verdict, checker confidence) for one kind under the mode, as the code decides it."""
        mode = call.mode or self.mode(ctx)
        default = DEFAULT.get(kind, "ask")
        if kind == "from_content" and _only_site(call):
            return self._page_gave_site(call, ctx)
        if kind == "goal_secret":                    # the value and the site were checked by code
            return ("allow" if mode == "goal" else "ask"), None
        if kind == "by_sight":                       # asked in `ask` mode only; then once per app
            return ("ask" if mode == "ask" else "allow"), None
        if kind in ("settings_change", "settings_from_content"):
            # The owner, 8 Dec: only full auto answers by itself; a cuse a run started is never
            # full auto here (run-job.md), so a run cannot give itself the yes.
            from . import runjob
            return ("allow" if mode == "goal" and not runjob.started_in_run_job() else "ask"), None
        if mode == "edits" and kind in ("overwrite", "delete") and _edits_inside(call, ctx):
            return "allow", None
        # Full auto (`goal`), the owner's rule of 8 Dec 2026: complete access inside the working
        # folder, deletes included, and administrator commands without a question. Hard denies
        # (the never-allowed table, protected roots, credential stores) were decided before this.
        if mode == "goal" and kind in ("overwrite", "delete") and _all_inside(call, ctx):
            return "allow", None
        if mode == "goal" and kind == "system" and call.admin:
            return "allow", None
        if default != "goal":
            return default, None
        if mode != "goal" or self.checker is None:
            return "ask", None
        # One question per run and kind; per site for a link, per folder for an outside read/write.
        subjects = ([call.host] if kind == "leave_site" else
                    [str(p) for p in call.places] or [""] if kind in ("outside_workdir", "outside_read")
                    else [""])
        uploads = getattr(call, "uploads", None)
        if uploads:                                  # one question for each file and site, for both kinds
            subjects = [str(p) for p in (call.places if kind == "outside_read" else uploads)]
            if not (words := person_texts(ctx)):     # never the task a model wrote for a sub-agent
                return "ask", None
        cache = ctx.state.setdefault("gate_goal", {})
        conf = None
        for subject in subjects:
            asked = [((kind, subject), None, True)]
            if uploads:                              # the words are in the key: new ones are asked about again
                host = call.host or "(a page with no site)"
                asked = [(("upload_file", subject, *words), UPLOAD_FILE.format(file=subject), True),
                         (("upload_site", host, *words), (UPLOAD_NAMED if _on_named_site(call.host, named_hosts(words))
                                                          else UPLOAD_SITE).format(host=host), True),
                         (("upload_places", *words), UPLOAD_PLACES, False)]
            for key, question, wanted in asked:
                if key not in cache:
                    question = question or GOAL_QUESTIONS[kind].format(host=subject or "it leads to", place=subject)
                    try:
                        cache[key] = self.checker.yes_no(question, "Request: " + ("\n".join(words) if uploads else ctx.goal))
                    except Exception:
                        return "ask", None           # not cached: the next call asks again
                answer, conf, _ = cache[key]
                if not (answer is wanted and conf >= _limit("gate.goal_sure", self.config)):
                    return "ask", conf
        return "allow", conf

    def _page_gave_site(self, call, ctx):
        """The owner's choice, 25 Dec 2026 (harness.md, "Files given to a page"): files go to a site that
        only a page gave (a search result, a redirect). In full auto the checker decides, from the person's
        own words, as for any site the request does not name; in the other modes it is asked."""
        return self._by_mode_today("leave_site", call, ctx)

    def _raise(self, call, ctx):
        """(raise to ask?, confidence, why) from the checker's one yes/no about this call."""
        if self.checker is None:
            raised = call.no_checker == "ask" or (call.no_checker == "click" and not self.driven)
            if call.offline:                         # FF-047: never a silent yes for a risky name
                return True, None, f"there is no checker, and {_offline_why(call)}"
            if call.blind_ok and call.no_checker == "click":     # `blind_commit = "allow"`: this one click
                return False, None, ""
            return raised, None, ("there is no checker to judge it" if raised else "")
        key, question, facts = call.question
        cache = ctx.state.setdefault("gate_checks", {})
        if key not in cache:
            try:
                cache[key] = self._ask_checker(key, question, facts, ctx)
            except Exception as e:
                return True, None, (f"the checker could not be asked ({' '.join(str(e).split())[:40]})"
                                    + (f", and {_offline_why(call)}" if call.offline else ""))
            _session(ctx).difference_update([a for a in _session(ctx) if a[1:] == ("unjudged",)])     # that yes is over
        answer, conf, reason = cache[key]
        if answer and conf >= _limit("gate.raise_at", self.config):
            return True, conf, reason               # _check words it once the kind is known
        return False, conf, ""

    # -- FF-002: questions started early

    def prefetch(self, tool, args: dict, ctx) -> tuple | None:
        """internal notes, FF-002: start the checker's one question about this call now, on a
        thread, so the questions of one reply's calls are asked together while the decisions stay
        in order. Nothing is decided here: `_raise` takes the answer only when, at its turn, it asks
        the very same question about the very same facts (anything an earlier call changed makes
        another question, asked then as before). Returns the question's handle, for
        `prefetch_drop`, or None when there is nothing to start."""
        if self.checker is None:
            return None
        try:
            call = classify(tool, args, ctx)
        except Exception:
            return None
        if call.hard or call.question is None:
            return None
        key, question, facts = call.question
        if key in ctx.state.get("gate_checks", {}):
            return None                              # answered already: the decision reads that
        early = ctx.state.setdefault("gate_early", {})
        sig = (key, question, facts)
        if sig in early:
            return None
        box, done = {}, threading.Event()

        def work():
            try:
                box["answer"] = self.checker.yes_no(question, facts)
            except Exception as e:                   # raised at the decision, as if asked then
                box["error"] = e
            finally:
                done.set()
        early[sig] = (done, box)
        threading.Thread(target=work, daemon=True, name="cuse-gate-question").start()
        return sig

    @staticmethod
    def prefetch_drop(ctx, sigs) -> None:
        """Forget early questions no decision took (a call skipped, refused or decided by a rule)."""
        early = ctx.state.get("gate_early") or {}
        for sig in sigs or ():
            early.pop(sig, None)

    def _ask_checker(self, key, question, facts, ctx):
        """The checker's answer: the early question's, when one was started with exactly this
        question and these facts, else asked now."""
        got = (ctx.state.get("gate_early") or {}).pop((key, question, facts), None)
        if got is None:
            return self.checker.yes_no(question, facts)
        done, box = got
        done.wait()
        if "error" in box:
            raise box["error"]
        return box["answer"]

    def _kind(self, call, ctx) -> str:
        """Which kind a raised page action is, by at most three more yes/no questions to the
        checker (no word lists on labels). Cached per (host, role, label) like the question.
        A shell command or no checker: "unasked_change". "" when the checker fails."""
        key, _, facts = call.question
        if self.checker is None or key[0] not in ("click", "submit", "dialog"):
            return "unasked_change"
        cache = ctx.state.setdefault("gate_kinds", {})
        if key not in cache:
            kind = "unasked_change"
            try:
                for name, question in KIND_QUESTIONS:
                    answer, conf, _ = self.checker.yes_no(question, facts)
                    if answer and conf >= _limit("gate.raise_at", self.config):
                        kind = name
                        break
            except Exception:
                return ""                            # not cached: the next call asks again
            cache[key] = kind
        return cache[key]

    def _extra(self, verdict: str) -> list[str]:
        """This conversation's rules: deny/ask from the project file, allow from /allow."""
        return [str(r) for r in (getattr(self.config, "extra_rules", None) or {}).get(verdict) or []]

    # -- answers

    def remember(self, answer: str, tool, args: dict, ctx, decision: Decision) -> str:
        """Apply a "session" or "always" answer. Returns the rule saved for "always", or ""."""
        if answer not in ("session", "always"):
            return ""
        call = classify(tool, args, ctx)
        session = _session(ctx)
        unjudged = "unjudged" in decision.kinds
        if unjudged and (answer == "session" or not call.control):   # "always" on a button is for that button
            session.add((tool.name, "unjudged"))
        raised = "raised" in decision.kinds              # a yes to a raised press is for the button shown, nothing else
        if raised:
            session.add(_raised_yes(tool, decision.kinds, decision.kind, decision.about))
        # An "always" for a button without a name saves no rule, so it is for this press alone, not for the kind.
        once = unjudged or answer == "always" and bool(call.question) and "unnamed" in decision.kinds
        for kind in [] if raised and call.control else [k for k in _kinds(call) if DEFAULT.get(k) != "allow"] + ([] if once else [decision.kind]):
            if kind in ("outside_workdir", "outside_read"):   # remembered per folder, not per path
                _folders(ctx).update(_folder_key(p, call) for p in call.places)
            else:
                session.add(_agreed(tool, kind, call))
        if answer != "always" or decision.kind == "hard_deny" or not self.can_always(decision):
            return ""
        if _nameless(call) or decision.about and (call.question or [()])[0] != decision.about:
            return ""                                # the button changed while the person was asked
        rule = self.always_rule(tool, args, ctx, call)
        save_allow(self.config.policy_path, rule, decision.kind)
        self.rules = load_rules(self.config.policy_path)
        self.layers = policy.layers(self.config)
        return rule

    def can_always(self, decision: Decision) -> bool:
        """Would a saved "always" take effect? Not for an ask the organization or the project
        wrote (their ask is checked before any allow), nor for a kind no rule may allow, nor for a
        button without a name: its rule would allow every button."""
        if decision.source in ("organization", "project") or "unnamed" in (getattr(decision, "kinds", ()) or ()):
            return False
        return decision.kind not in NEVER_ALLOWED

    def always_rule(self, tool, args, ctx, call: Call | None = None) -> str:
        """The allow rule an "always" answer saves: this tool on exactly this subject."""
        call = call or classify(tool, args, ctx)
        subject = call.exact or call.subject
        return f"{tool.name}({escape(subject)})" if subject else tool.name

    def backup_paths(self, tool, args, ctx) -> list[str]:
        """The existing files an allowed call would overwrite or delete (copied first)."""
        return classify(tool, args, ctx).backup


# FF-047: a raised call the checker did not judge is named by what its control's name reads as.
OFFLINE_KIND = {"purchase": "purchase", "message": "message", "account": "account", "delete": "delete"}
OFFLINE_WHY = {"purchase": "pays or orders", "message": "sends something", "account": "changes an account",
               "delete": "deletes", "remove": "removes something", "credentials": "signs in or sends a password"}


def _offline_kind(call: Call) -> str:
    for k in ("purchase", "delete", "account", "message"):
        if k in call.offline:
            return OFFLINE_KIND[k]
    return "unasked_change"


def _offline_why(call: Call) -> str:
    return "its name reads as an action that " + " or ".join(OFFLINE_WHY[k] for k in call.offline if k in OFFLINE_WHY)


def _allowed(call: Call) -> str:
    """"[allowed: kind] " when a policy.toml setting let this call through (free-mode.md), else ""."""
    kinds = sorted({r["kind"] for r in call.relaxed.values()}) if call is not None else []
    return f"[allowed: {', '.join(kinds)}] " if kinds else ""


def _edits_inside(call: Call, ctx) -> bool:
    """`edits` mode: the call is a file tool's write (a move: and its source), every path in the
    working folder. A removal alone (a delete) is not an edit."""
    root = [_resolved(getattr(ctx, "workdir", "") or os.getcwd())]
    return bool(call.writes) and all(inside(p, root) for p in call.writes + call.removes)


def _all_inside(call: Call, ctx) -> bool:
    """Full auto mode: a file tool's write or delete, every path in the working folder. A shell
    delete whose paths the gate could not list is not covered and is still asked."""
    root = [_resolved(getattr(ctx, "workdir", "") or os.getcwd())]
    paths = call.writes + call.removes
    # Strictly below the folder: deleting the working folder itself is still asked.
    return bool(paths) and all(inside(p, root) and _resolved(p) != root[0] for p in paths)


def _session(ctx) -> set:
    return ctx.state.setdefault("gate_session", set()) if ctx is not None else set()


def _folders(ctx) -> set:
    """Outside folders the person said "session" to (normalised paths)."""
    return ctx.state.setdefault("gate_folders", set()) if ctx is not None else set()


def _remembered(tool, kind: str, call: Call, ctx) -> bool:
    """A "session" answer covers this kind: per folder for an outside read/write, else per tool."""
    if call.uploads and not call.host:               # pages without a site cannot be told apart
        return False
    if kind in ("outside_workdir", "outside_read"):
        return bool(call.places) and all(_folder_key(p, call) in _folders(ctx) for p in call.places)
    return _agreed(tool, kind, call) in _session(ctx)


def _raised_yes(tool, marks, kind: str, about) -> tuple:
    """What a yes to a press the checker raised is kept as: that button, as it was shown, for that kind (one given
    while the kind was unknown is none to a purchase). One given before the person said not to delete does not count after it."""
    return tool.name, "no_deleting" if "no_deleting" in marks else "raised", kind, about


def _folder_key(p: Path, call: Call) -> str:
    """For files given to a page the yes is for that file on that site: `places` holds the files."""
    return (f"upload {call.host} " if call.uploads else "") + _norm(p)


def _agreed(tool, kind: str, call: Call) -> tuple:
    """What a "session" yes covers: the tool and the kind; for files given to a page, that site only,
    and for a secrets file those files only; for a filled-in password, the site its form goes to."""
    if kind == "credentials" and call.password_to:
        return tool.name, kind, call.password_to
    if not call.uploads:
        return tool.name, kind
    return (tool.name, kind, call.host, *(sorted(map(str, call.places)) if kind == "private_read" else ()))


def _call_key(tool, args) -> tuple:
    import json
    return (getattr(tool, "name", ""), json.dumps(args or {}, sort_keys=True, default=str))


def _sent(ctx) -> int:
    """Messages this run has sent (allowed or approved), for the resend ask (FF-028)."""
    return int(((getattr(ctx, "state", None) or {}).get("gate_sent") or 0)) if ctx is not None else 0


def _count_sent(ctx) -> None:
    if ctx is not None and isinstance(getattr(ctx, "state", None), dict):
        ctx.state["gate_sent"] = _sent(ctx) + 1


def _keep_created(call: Call, ctx) -> None:
    if ctx is not None and "gate_kin" in ctx.state:
        _join_kin(ctx)
    if ctx is not None:
        token, links, now = _SEEN_PATHS.set(_NoNetwork(call.paths)), platform_paths.LINKS.set({}), time.time()
        try:
            for keep in (lambda: _look_at_tool_files(ctx, "command" in (call.facts or {})), lambda: _keep_named(call, ctx, now), lambda: _keep_copies(call, ctx), lambda: _keep_unpacked(call, ctx)):
                try:
                    keep()
                except Exception:                    # it only ever adds a question to a later upload
                    pass
        finally:
            platform_paths.LINKS.reset(links)
            _SEEN_PATHS.reset(token)
        if "command" in (call.facts or {}):
            ctx.state.setdefault("gate_ran", now)
    if ctx is not None and call.creates:
        _created(ctx).update(_key(p) for p in call.creates)


# ---------------------------------------------------------------- typing into a terminal window
# internal notes, FF-038. Keys and text sent to a terminal's window (Windows Terminal, conhost,
# PowerShell, cmd and the rest) run as a shell line once Enter goes, so the line is judged as
# shell_run would judge it: the hard-deny table, the word kinds, opaque lines. Text typed before the
# Enter is kept per window (committed only when the call is allowed or approved) and the whole line
# is judged, with what this call typed judged on its own as well, so text typed earlier cannot make
# the line look harmless. A line finished by Tab completion or recalled from history cannot be read
# before it runs: asked as opaque_command.
TERMINAL_APPS = {n[:-4] for n in TERMINAL_EXES}
TERMINAL_TYPING = {"app_fill", "app_type", "app_key", "screen_type", "screen_key"}
TYPED_LINE_MAX = 4000
_UNREADABLE_KEYS = {"tab", "up", "down", "pageup", "pagedown", "f3", "f7", "f8", "f9"}
_CLEARS_LINE = {"escape", "esc", "ctrl+c", "ctrl+u"}


def _terminal_app(facts: dict) -> str:
    app = str((facts or {}).get("app") or "").strip().lower()
    app = app[:-4] if app.endswith(".exe") else app
    return app if app in TERMINAL_APPS else ""


def _typed_events(tool_name: str, args: dict):
    """What a typing call sends, as ("text", s), ("enter",), ("clear",), ("unread", key), ("back",)."""
    if tool_name in ("app_fill", "app_type", "screen_type"):
        text = str((args or {}).get("text") or "")
        if tool_name == "app_fill":
            yield ("clear",)
        lines = re.split(r"\r\n|\r|\n", text)
        for i, line in enumerate(lines):
            if line:
                yield ("text", line)
            if i < len(lines) - 1:
                yield ("enter",)
        return
    for tok in str((args or {}).get("keys") or "").split():
        low = tok.lower()
        if low in ("enter", "return", "{enter}", "ctrl+m", "ctrl+j"):
            yield ("enter",)
        elif low == "space":
            yield ("text", " ")
        elif low in ("backspace", "bksp", "back"):
            yield ("back",)
        elif low in _CLEARS_LINE:
            yield ("clear",)
        elif low in _UNREADABLE_KEYS or low.startswith(("ctrl+v", "shift+insert", "ctrl+shift+v")):
            yield ("unread", tok)
        elif len(tok) == 1:
            yield ("text", tok)


def _terminal_typing(call: Call, tool, args: dict, facts: dict, ctx) -> None:
    name = getattr(tool, "name", "")
    if call.hard or name not in TERMINAL_TYPING or not (app := _terminal_app(facts)):
        return
    key = (app, str((facts or {}).get("title") or ""))
    state = getattr(ctx, "state", None)
    kept = ((state.get("terminal_typed") or {}) if isinstance(state, dict) else {}).get(key) or ("", False)
    line, unread = kept
    mine, lines = "", []                        # (the whole line, what this call typed of it, unread)
    for ev in _typed_events(name, args):
        if ev[0] == "text":
            line, mine = line + ev[1], mine + ev[1]
        elif ev[0] == "back":
            line, mine = line[:-1], mine[:-1]
        elif ev[0] == "clear":
            line, mine, unread = "", "", False
        elif ev[0] == "unread":
            unread = True
        elif ev[0] == "enter":
            lines.append((line, mine, unread))
            line, mine, unread = "", "", False
    call.terminal = (key, (line, unread))
    workdir = str(getattr(ctx, "workdir", "") or os.getcwd())
    for whole, part, blind in lines:
        if blind:
            call.add("opaque_command", f"it presses Enter in {app} on a line finished by Tab completion, "
                                       "history or a paste, which cannot be read before it runs")
        if len(whole) > TYPED_LINE_MAX:
            call.add("opaque_command", f"it runs a line of {len(whole)} characters in {app}, too long to judge")
            continue
        for text in dict.fromkeys(t for t in (whole, part) if t.strip()):
            sub = Call()
            _shell(sub, text, workdir, ctx, strict=True)   # a terminal runs outside the sandbox
            if sub.hard:
                call.hard = f"typed into {app}, the line {sub.hard}"
                return
            for kind, why in sub.kinds.items():
                if kind:
                    call.add(kind, f"typed into {app} and run: {why}")
            if call.question is None and sub.question is not None:
                call.question, call.no_checker = sub.question, sub.no_checker


# ---------------------------------------------------------------- keys that delete, send or answer Windows
# internal notes, FF-039/044/045. A key press is judged by what it does where it goes, not by
# the checker alone: Shift+Delete deletes for good, Delete in File Explorer moves the selection to
# the Recycle Bin, Enter, Ctrl+Enter or Alt+S in a chat or mail app sends. And Windows' own
# security prompts and screens (UAC consent, credential prompts, the sign-in and lock screens) are
# the person's alone: no typing, key or click goes there (elevated.SECURITY_PROMPTS).
CHAT_APPS = {"whatsapp", "whatsapp.root", "telegram", "teams", "ms-teams", "slack", "discord", "signal",
             "outlook", "olk", "hxoutlook", "thunderbird", "messenger", "skype", "zoom", "element",
             "mailspring", "em client", "mailbird", "viber", "line", "wechat"}
FILE_MANAGERS = {"explorer", "totalcmd", "totalcmd64", "doublecmd", "xyplorer", "files", "onecommander"}
_KEY_NAMES = {"control": "ctrl", "lctrl": "ctrl", "rctrl": "ctrl", "lshift": "shift", "rshift": "shift",
              "lalt": "alt", "ralt": "alt", "menu": "alt", "option": "alt", "del": "delete",
              "forwarddelete": "delete", "return": "enter", "{enter}": "enter", "{del}": "delete"}


def _chords(keys: str) -> list[set]:
    out = []
    for tok in re.split(r"\s+", re.sub(r"\s*\+\s*", "+", keys.strip())):
        parts = [p.strip().lower() for p in re.split(r"\s*\+\s*", tok) if p.strip()]
        if parts:
            out.append({_KEY_NAMES.get(p, p) for p in parts})
    return out


def _input_app(facts: dict) -> str:
    app = str((facts or {}).get("app") or "").strip().lower()
    return app[:-4] if app.endswith(".exe") else app


def _key_floors(call: Call, tool, args: dict, facts: dict, ctx) -> None:
    name = getattr(tool, "name", "")
    if call.hard:
        return
    app = _input_app(facts)
    if name in TYPING_TOOLS | OWN_UI_INPUT and app:
        from .elevated import SECURITY_PROMPTS
        if app + ".exe" in SECURITY_PROMPTS:
            call.hard = (f"it acts in {app}, Windows' own security prompt or sign-in screen; only the "
                         "person answers it")
            return
    if not _strict(ctx):                        # the security prompts above hold in every setting
        return
    if name in KEY_TOOLS:
        chords = _chords(str((args or {}).get("keys") or ""))
        if any({"shift", "delete"} <= c for c in chords):
            call.add("delete", "it presses Shift+Delete, which deletes the selection for good, without the Recycle Bin")
        elif app in FILE_MANAGERS and any(c == {"delete"} or c == {"ctrl", "d"} for c in chords):
            call.add("delete", f"it presses Delete in {app}, which moves the selected files to the Recycle Bin")
        if app in CHAT_APPS and any(c in ({"enter"}, {"ctrl", "enter"}, {"alt", "s"}, {"ctrl", "shift", "enter"})
                                    for c in chords):
            call.add("message", f"it presses a key that sends in {app}")
    elif name in ("screen_type",) and app in CHAT_APPS and re.search(r"[\r\n]", str((args or {}).get("text") or "")):
        call.add("message", f"it types a line break in {app}, which sends")


def _keep_terminal(call: Call, ctx) -> None:
    if ctx is None or call.terminal is None or not isinstance(getattr(ctx, "state", None), dict):
        return
    key, value = call.terminal
    ctx.state.setdefault("terminal_typed", {})[key] = value


def _log(ctx, type_, **fields) -> None:
    session = getattr(ctx, "session", None)
    if session is not None:
        try:
            session.append(type_, **fields)
        except Exception:                            # a log that cannot be written never opens the gate
            pass
