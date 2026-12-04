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

from . import held, platform_paths, policy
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
}
# The gate's kinds -> policy.toml's rule kinds (cuse/policy.py RULE_KINDS, free-mode.md). A kind not
# here is a defence and keeps its verdict in every mode: secret, private_read, credentials,
# from_content, outside_sandbox.
KIND_RULE = {"purchase": "purchase", "message": "message", "delete": "delete", "account": "account",
             "system": "system", "overwrite": "files", "install": "install", "download": "download",
             "leave_site": "off_site", "outside_workdir": "real_folders", "outside_read": "real_folders",
             "local_file": "local_files", "unasked_change": "unasked", "by_sight": "by_sight",
             "synthetic_input": "script_input", "goal_secret": "password", "goal_card": "secrets",
             "system_key": "system_keys"}
# "Find duplicates ... without deleting anything": a delete a setting would allow is refused.
NO_DELETING = commands.NO_DELETING
SYSTEM_KEY = re.compile(r"(?:^|[\s+,])(?:win|windows|lwin|rwin|cmd|super|meta)(?=$|[\s+,])", re.I)
KEY_TOOLS = ("app_key", "screen_key")
KINDS = ("purchase", "message", "delete", "overwrite", "account", "install", "system", "leave_site",
         "download", "local_file", "outside_workdir", "outside_read", "private_read", "credentials",
         "package")
# Which kind names the decision when a call is several (a shell line that deletes and copies).
SEVERITY = ["secret", "goal_card", "goal_secret", "outside_sandbox", "system", "install", "credentials", "delete", "purchase", "account",
            "private_read", "from_content", "unasked_change", "synthetic_input", "system_key", "message", "outside_workdir", "outside_read",
            "overwrite", "local_file", "by_sight", "leave_site", "download", "package", "create", "read", ""]
RANK = {"allow": 0, "ask": 1, "deny": 2}
# Kinds a rule this conversation adds (/allow) never allows; they stay asked or refused.
NEVER_RULED = {"purchase", "credentials", "secret", "account", "system", "outside_sandbox", "from_content"}
# Kinds no rule at all allows (policy.toml, /allow, a remembered answer): asked every time.
NEVER_ALLOWED = {"outside_sandbox", "from_content"}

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
HARNESS_NAMES = ("cuse.toml", "policy.toml", "keys.dat", ".env", "trust.toml", "schedules.toml", "plugins.lock", "vault.dat", "mcp-pins.json", "mcp-oauth.dat", "devices.dat", "channels.dat",
                 "keys.tmp", "vault.tmp", "mcp-oauth.tmp", "devices.tmp", "channels.tmp")   # .tmp: each store's file while it is rewritten
HARNESS_SECRET = {"keys.dat", ".env", "vault.dat", "mcp-oauth.dat", "devices.dat", "channels.dat",   # devices.dat: the phone remote's keys
                  "keys.tmp", "vault.tmp", "mcp-oauth.tmp", "devices.tmp", "channels.tmp"}
INDEX_NAMES = ("index.db", "index.db-wal", "index.db-shm", "index.db-journal")
OWN_SETTINGS = "; they are the person's to edit, never a run's"


def _home(config) -> Path:
    root = getattr(config, "root", None)
    if root:
        return Path(root)
    from .config import ROOT
    return Path(ROOT)


def hook_scripts(config) -> list[Path]:
    """The files the hooks in cuse.toml run (`[[hooks]] run = "python hooks/check.py"`): every word
    of a hook's command that is a file, or has a file's extension, from the home folder."""
    root = _home(config)
    hooks = list(getattr(config, "hooks", None) or [])      # as loaded, and as the file says now
    for p in {root / "cuse.toml", Path(os.environ.get("CUSE_CONFIG") or root / "cuse.toml")}:
        try:
            found = tomllib.loads(p.read_text(encoding="utf-8")).get("hooks") or []
            hooks += found if isinstance(found, list) else [found]
        except (OSError, ValueError):
            pass
    out = []
    for h in hooks or ():
        run = h.get("run") if isinstance(h, dict) else getattr(h, "run", "")
        for m in WORD.finditer(str(run or "")):
            w = next((g for g in (m.group("sq"), m.group("dq"), m.group("bare")) if g), "")
            if not w or w.startswith("-"):
                continue
            p = Path(os.path.expandvars(w))
            p = p if p.is_absolute() else root / p
            if Path(w).suffix or p.is_file():
                out.append(p)
    return out


def harness_files(config) -> dict[str, Path]:
    """{normalised path: path} of the files no run may change."""
    root = _home(config)
    files = [root / n for n in HARNESS_NAMES] + [root / "runs" / "sessions" / n for n in INDEX_NAMES]
    if pol := getattr(config, "policy_path", None):
        files.append(Path(pol))
    if env := os.environ.get("CUSE_CONFIG"):
        files.append(Path(env))
    files += hook_scripts(config)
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
        rel = os.path.relpath(p, cwd).lower()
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


def _harness_file(p: Path, ctx) -> Path | None:
    files = harness_files(getattr(ctx, "config", None))
    return files.get(_key(p))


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
    r"|Net\.WebClient|Net\.Http\.HttpClient|HttpWebRequest|\.Upload(?:String|Values|Data|File)"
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


FIND_DELETES = re.compile(r"(?<!\S)-delete\b|(?<!\S)-exec(?:dir)?\s+(?:\S*/)?(?:rm|shred|unlink)\b")


def segments(command: str, cwd: str) -> list[Segment]:
    """Each command of the line with what it writes and deletes, following cd between them."""
    out = []
    for text in _split(command):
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
        seg.raw = words
        for w in words + targets:
            if (p := path_of(w, cwd)) is not None:
                seg.words.append(p)
        seg.writes = [p for t in targets if not commands.NULL_DEVICE.match(t) and (p := path_of(t, cwd))]
        seg.appends = [p for t in appended if not commands.NULL_DEVICE.match(t) and (p := path_of(t, cwd))]
        params, at = WRITERS.get(cmd, ((), None))
        named, positional = _args(words[1:], params, cmd in CMD_STYLE)
        if cmd in CHANGE_DIR:
            if (there := path_of(named.get("-path") or (positional or [""])[0], cwd)) is not None:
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
            found.add("overwrite" if (p.exists() or "*" in p.name) else "create")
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


def _harness_shell(segs: list[Segment], ctx) -> str:
    """Why a shell line touches the harness's own files (gaps item 9), or "": a write, move or
    delete of one; a command other than a plain read that names one; a read of its keys."""
    files = harness_files(getattr(ctx, "config", None))
    for s in segs:
        hit = [p for p in s.writes + s.deletes if _key(p) in files]
        if hit:
            return f"it changes {hit[0].name}, the harness's own settings" + OWN_SETTINGS
        named = [p for k, p in files.items()
                 if any(_key(w) == k for w in s.words) or _rel_mention(s.text, p, s.cwd)]
        if s.cmd not in PURE_READERS:
            for sp in _script_paths(s, s.cwd):     # a script it runs that names one and writes
                body = _script_text(sp)
                named += [p for p in files.values() if _rel_mention(body, p, s.cwd)
                          and (_secret_harness(p) or CHANGES_CODE.search(body))]
        if not named:
            continue
        if s.cmd in PURE_READERS:
            if secret := [p for p in named if _secret_harness(p)]:
                return f"it reads {secret[0].name}, which holds the harness's keys" + OWN_SETTINGS
            continue
        return (f"it names {named[0].name}, the harness's own settings, in a command that may change "
                f"it; read it with read_file" + OWN_SETTINGS)
    return ""


def _named_by_person(p: Path, ctx) -> bool:
    """Does the goal (or a note from the person) name this file, by its name?"""
    name = Path(p).name
    if not name or "*" in name:
        return False
    pattern = re.compile(rf"(?<![\w.\-]){re.escape(name)}(?![\w\-])", re.I)
    return any(pattern.search(t) for t in person_texts(ctx))


def _script_text(p: Path) -> str:
    try:
        return Path(p).read_text(encoding="utf-8", errors="ignore")[:_limit("gate.script_chars")]   # None: all
    except OSError:
        return ""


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
    writes: list = field(default_factory=list)       # paths a file tool writes (for `edits` mode)
    removes: list = field(default_factory=list)      # paths a file tool removes (a move's source)
    relaxed: dict = field(default_factory=dict)      # gate kind -> {kind, mode, by}: a setting let it through
    marks: list = field(default_factory=list)        # defence marks an ask carries (policy.DEFENCE_KINDS)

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
    try:
        return p.resolve(strict=False)
    except (OSError, ValueError):
        return p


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
    for s in segs:                              # a relative name, run from inside a profile folder
        if what := next((w for p in s.words if (w := cred_path(p))), ""):
            call.hard = _cred_hard(what)
            return
    # A script this run wrote, then runs, is scanned too: a credential grab written through a shell
    # redirect is caught at run time, not only when a file tool writes it.
    for s in segs:
        for sp in _script_paths(s, cwd):
            if what := cred_store(_script_text(sp)):
                call.hard = f"the script {sp.name} it runs reaches a credential store ({what})" + SECRET_MOVE
                return
    if why := _harness_shell(segs, ctx):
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
    rest_kinds = lambda attr: {k for s in segs if not getattr(s, attr) for k in _seg_kinds(s)}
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
    elif _changes_system(command, cwd):
        call.add("system", "it changes Windows' settings, installed software or the disk" if os.name == "nt"
                 else "it changes the system's settings, services, users, installed software or a disk")
    if RUNS_FETCHED.search(command):
        call.add("install", "it runs code fetched from the web, which can install anything the page serves")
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
                read_places.append(_resolved(p) if _resolved(p).is_dir() else _resolved(p).parent)
    if read_places:
        call.places = list(dict.fromkeys(call.places + read_places))
    _shell_credentials(call, segs, ctx)
    call.creates = [p for s in segs for p in s.writes if not p.exists() and "*" not in p.name]
    if {"overwrite", "delete"} & set(call.kinds):
        call.backup = [str(Path(cwd, w).resolve()) for w in there
                       if Path(cwd, w).is_file() and _key(Path(cwd, w)) not in created]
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
        call.no_checker, call.checker_down = "allow", "ask"


def _file(call: Call, tool, f: dict, ctx, args: dict | None = None) -> None:
    p = Path(f.get("path") or "")
    call.subject = str(p)
    roots = own_folders(ctx)
    if what := cred_path(p):                         # read or write, the path is a credential store
        call.hard = _cred_hard(what)
        return
    reads = tool.effect == "read" and not f.get("deletes")
    if (own := _harness_file(p, ctx)) is not None:   # the harness's settings, keys, hooks, index
        if not reads:
            call.hard = f"it changes {own.name}, the harness's own settings" + OWN_SETTINGS
            return
        if _secret_harness(own):
            call.hard = f"it reads {own.name}, which holds the harness's keys" + OWN_SETTINGS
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
            call.places = [_resolved(p) if _resolved(p).is_dir() else _resolved(p).parent]
            call.add("outside_read", f"it reads {place}" + BROWSE)
        return
    exists = bool(f.get("exists", p.exists()))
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
    if not inside(p, roots):
        call.places = [_resolved(p).parent]
        call.add("outside_workdir", f"it writes {p}, outside the working folder" + KEEP)
    if os.name != "nt":
        if why := platform_paths.in_system(p):
            call.add("system", f"the file is in {why}")
    elif any(d == p or d in p.parents for d in risk.SYSTEM_DIRS):
        call.add("system", "the file is in a Windows or program folder")
    if exists and p.is_file() and not mine:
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
        if held.embedded(text, ctx):                # review R1: never inside longer text, any mode
            call.hard, call.secret_host = HELD_ALONE, host
            return
        if _held_card(text, url, call, ctx, label, host):
            return
        if is_card(text):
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
    if action == "click" and role.lower() not in FIELD_ROLES:
        what = f"Pressing {role} \"{label}\"" + (f", which submits the form {form}" if submits else "")
        if isinstance(f.get("checked"), bool):      # a toggle: say which way it goes
            what += f" (it is {'on' if f['checked'] else 'off'} now, so this turns it {'off' if f['checked'] else 'on'})"
        key = ("click", host or str(f.get("app") or ""), role, label, f.get("checked"))
    elif submits:
        what = f"Submitting the form {form} by pressing Enter in {role or 'the field'} \"{label}\""
        key = ("submit", host, role, form or label)
    else:
        return
    call.question = (key, CLICK_QUESTION, f"Request: {goal}\nPage: {page}\nAction: {what}")
    # No checker, or none answers: a call that submits a form is asked; the rest go ahead.
    call.no_checker = call.checker_down = "ask" if submits else "allow"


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
        work = Path(workdir).resolve()
        if p is not None and (what := cred_path(p) or ("" if (own := _harness_file(p, ctx)) is None
                                                       or not _secret_harness(own) else own.name)):
            call.hard = f"browser_open never shows a file of keys or saved logins ({what})"
            return
        if p is not None and (p.resolve() == work or work in p.resolve().parents):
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


def _synthetic_input(call: "Call", command: str, cwd: str) -> None:
    text = command
    for seg in segments(command, cwd):              # and the scripts the command runs
        for path in _script_paths(seg, cwd):
            text += "\n" + _script_text(path)
    if SYNTHETIC_INPUT.search(text) and not call.hard:
        call.add("synthetic_input", "it sends pointer or keyboard input from a script, which skips the "
                                    "window check; use the screen tools instead")


LEAVES = {"message", "credentials", "account", "purchase", "goal_secret"}


def _from_content(call: "Call", tool, args: dict, f: dict, ctx, workdir: str) -> None:
    """Provenance (core-next.md, B): does this action carry out text that came from a page or a
    private file, or go where a page said? Does nothing until the loop keeps a store in
    ctx.state["provenance"] (cuse.provenance.Store)."""
    store = (getattr(ctx, "state", None) or {}).get("provenance")
    if store is None:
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
    field = "role" in f and str(f.get("role") or "").lower() in FIELD_ROLES
    fetch = bool(command) and _fetches(command, str(f.get("cwd") or workdir))
    leaves = bool(LEAVES & kinds) or tool.effect == "external" or fetch or field
    if not leaves and "outside_workdir" not in kinds:
        return
    destination = "" if (field or command) else str(f.get("url") or f.get("to") or "")
    verdict, why = provenance.verdict(
        store, text, leaves_pc=leaves, destination=destination,
        secret_field=bool(f.get("secret")) or "credentials" in kinds,
        named_places=named_hosts(texts), scan_destinations=not field)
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
    id is judged as their words. Against private taint only a named place does."""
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
    leaves = bool(LEAVES & kinds) or tool.effect == "external" or fetch or field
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
        unheld = bool(command) and (not sandbox_on(ctx) or "outside_sandbox" in kinds)
        reaches = (leaves or install or unheld or bool(f.get("url") or f.get("to"))
                   or tool.toolset in REACHES_SETS or str(tool.name).startswith("mcp__"))
        if reaches and not dest_named:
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


def classify(tool, args: dict, ctx, facts: dict | None = None) -> Call:
    """The call's kinds and facts, by rule. Pure apart from looking at files."""
    call = Call()
    f = facts if facts is not None else tool.facts(args, ctx) if tool.facts else None
    if f and f.get("parts"):
        # One call that does several things (move_file: a write and a delete; browser_fill_form:
        # several fields) is judged as each of them, as if made one by one, and gets every verdict.
        for part_args, part_facts in f["parts"]:
            _merge(call, classify(tool, part_args, ctx, part_facts))
        call.subject = " ; ".join(dict.fromkeys(s for s in call.subject.split(" ; ") if s))
        return call
    workdir = str(getattr(ctx, "workdir", "") or os.getcwd())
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
        _blocked_site(call, tool, args, {}, ctx)
        _no_deleting(call, ctx)
        if not call.hard and policy.defence("injection_guard", getattr(ctx, "config", None)):
            _program_taint(call, tool, args, {}, ctx, workdir)
        return call
    if "app" in f and "role" not in f:
        # app_open: starting a program or opening a file in its app changes no file, so it is
        # not judged as a write to that path. A risky app says so itself through facts["kind"].
        call.subject = str(f.get("app") or "")
        if f.get("path"):                            # opened in an editor, the file could be changed
            target = Path(str(f["path"]))
            if (what := cred_path(target)):
                call.hard = _cred_hard(what)
            elif (own := _harness_file(target, ctx)) is not None:
                call.hard = (f"it opens {own.name}, the harness's own settings, in an app that can change "
                             f"it; read it with read_file" + OWN_SETTINGS)
    elif "command" in f:
        _shell(call, str(f.get("command") or ""), str(f.get("cwd") or workdir), ctx)
        _synthetic_input(call, str(f.get("command") or ""), str(f.get("cwd") or workdir))
        if sandbox_on(ctx) and not call.hard and not f.get("admin"):
            _sandboxed_shell(call, f, ctx)
        if f.get("admin") and not call.hard:
            # Through the administrator helper: always judged as a change to Windows itself.
            call.add("system", "it runs as administrator, through the helper allowed for this session")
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
    guard = policy.defence("injection_guard", getattr(ctx, "config", None))
    if not call.hard and guard:
        _from_content(call, tool, args, f, ctx, workdir)
    # A tool whose whole job is one kind says so itself (a send_email tool: "message").
    if f.get("kind") in DEFAULT and not call.hard:
        call.add(f["kind"], str(f.get("why") or f"it is a {f['kind']} action"))
    # After every kind is known, the tool's own included (review S2).
    _system_key(call, tool, args, ctx)
    _blocked_site(call, tool, args, f, ctx)
    _no_deleting(call, ctx)
    if not call.hard and guard:
        _program_taint(call, tool, args, f, ctx, workdir)       # after every kind is known
    return call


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
    return (getattr(getattr(ctx, "config", None), "sandbox", None) or {}).get("shell") == "on"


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


def _sandboxed_shell(call: Call, f: dict, ctx) -> None:
    """Sandbox on: what the container cannot hold is `outside_sandbox`; the rest is relaxed."""
    why = ("Git Bash cannot run in the sandbox yet" if str(f.get("shell") or "").lower() == "bash" else
           call.kinds["outside_workdir"].removeprefix("it ").split(KEEP)[0]
           if "outside_workdir" in call.kinds else "")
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
    if call.question is None and part.question is not None:
        call.question, call.no_checker, call.checker_down = part.question, part.no_checker, part.checker_down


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
    "goal_secret": "Types the password your request gave, on the site it names ({name}).",
    "by_sight": "Operates {name} by looking at its window and using the pointer and keyboard.",
    "synthetic_input": "Runs a script that moves the pointer or presses keys by itself.",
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
    if kind == "error" and getattr(decision, "source", "") == "organization":
        return reason[:1].upper() + reason[1:]
    if kind == "error":
        return "The gate failed, so it is not run."
    if kind == "outside_sandbox":
        return reason
    if kind == "hard_deny":
        what = re.sub(r"\s*\([^)]*\)", "", _short_paths(reason.split(";")[0])).removeprefix("it ")
        text = "Never allowed: " + _cap(what, WORDS - 4).rstrip(".") + "."      # (the details) are in the request
        return text + (" Use ask_user." if "ask_user" in reason else "")
    if reason.startswith(("policy.toml", "plan mode", "organization policy", "project rule")):
        reason = (reason.replace("organization policy", "Your organization's rule")
                  .replace("project rule (.cuse/cuse.toml)", "This project's rule"))
        return _cap(_short_paths(reason.replace("policy.toml [harness]", "Your rule")))
    if reason.startswith("the checker thinks"):     # its own words say what the call does
        said = reason.split("): ", 1)[1] if "): " in reason else KIND_WHY.get(kind, "does something")
        return _cap("Not asked for: " + _short_paths(said)) + "."
    if kind in ("overwrite", "delete") and call is not None and call.subject and not _PATH.fullmatch(call.subject.strip()):
        verb = "deletes" if kind == "delete" else "changes"      # a command, not one file
        return f"Runs a command that {verb} existing files: {_name(call)}. Copies are kept."
    if kind == "by_sight":
        return PLAIN[kind].format(name=getattr(call, "sight_app", "") or "an app")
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


class Gate:
    """One gate for every tool. `checker`: anything with yes_no(question, facts) ->
    (answer, confidence, reason), cuse.llm.Checker in a run; None works without one."""

    def __init__(self, config, checker=None):
        self.config = config
        self.checker = checker
        self.rules = load_rules(config.policy_path)      # the user's file, as before (settings read it)
        self.layers = policy.layers(config)              # organization and user rules, each with its source
        if self.layers.locks:                            # the caps hold even for a Config built by hand
            policy.apply_locks(config, self.layers.locks)

    # -- the check

    def check(self, tool, args: dict, ctx) -> Decision:
        call = None
        try:
            # The capability manifest first (section 8): outside it, nothing else is asked.
            ceiling = manifest_refusal(getattr(self.config, "manifest", None), tool, args or {}, ctx)
            if ceiling:
                decision = Decision("deny", "manifest", ceiling, "manifest")
                _log(ctx, "approval", tool=tool.name, kind="manifest", verdict="deny", reason=ceiling)
                return decision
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
        failure = decision.reason if decision.kind == "error" else ""     # kept for the log (23 Nov:
        if decision.verdict != "allow":                                    # 14 failures left no trace)
            decision = Decision(decision.verdict, decision.kind, plain(decision, call, self.config.mode),
                                decision.source, decision.rule, decision.where)
        if decision.verdict == "ask" and call is not None:
            decision.kinds = tuple(dict.fromkeys([decision.kind, *call.kinds, *call.marks]))  # approve.decide
        if self._loggable(decision, call, tool, ctx):
            came = {k: getattr(decision, k) for k in ("source", "rule", "where") if getattr(decision, k)}
            if decision.verdict == "allow" and call is not None and call.relaxed:
                came["relaxed"] = list(call.relaxed.values())     # the ledger field (free-mode.md)
            _log(ctx, "approval", tool=tool.name, kind=decision.kind, verdict=decision.verdict,
                 reason=decision.reason, confidence=confidence, **came,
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
        if self.config.mode == "plan" and tool.effect != "read":
            return Decision("deny", primary, "plan mode: only tools that read may run"), None
        for r in rules("ask"):
            if _matches(r.text, tool, call, allow=False):
                return made(r), None
        locked = bool(NEVER_ALLOWED & set(kinds))
        filed = [] if locked else rules("allow")
        for r in filed:
            if _matches(r.text, tool, call, allow=True):
                return made(r), None
        if not locked and (covered := _allowed_by_kinds([r.text for r in filed], call)):
            return Decision("allow", primary, f"policy.toml [harness] allows {covered}", "user", covered), None
        if call.question is None and not NEVER_RULED & set(kinds):     # never a click the checker judges
            for rule in self._extra("allow"):
                if _matches(rule, tool, call, allow=True):
                    return Decision("allow", primary, f"/allow for this conversation: {rule}",
                                    "session", rule), None

        # The kinds, by the mode. The worst verdict decides; the most severe kind among them names it.
        session = _session(ctx)
        verdicts, confidence = {}, None
        for kind in kinds:
            verdict, conf = self._by_mode(kind, call, ctx)
            if verdict == "ask" and kind not in NEVER_ALLOWED and _remembered(tool, kind, call, ctx):
                verdict = "allow"
            verdicts[kind] = verdict
            confidence = conf if conf is not None else confidence
        worst = max(verdicts.values(), key=RANK.get, default="allow")
        named = min((k for k, v in verdicts.items() if v == worst), key=SEVERITY.index, default="")
        if worst != "allow":
            reason = call.kinds[named]
            if worst == "ask" and DEFAULT.get(named) == "goal" and named not in call.relaxed:
                reason += ("; the request does not ask for it" if self.config.mode == "goal"
                           else f"; {self.config.mode} mode asks")
            return Decision(worst, named, reason), confidence

        # The checker may only raise: allow -> ask.
        if call.question is None:
            return Decision("allow", named or primary, _allowed(call) + ("; ".join(call.kinds[k] for k in kinds)
                                                                         or "nothing to ask")), confidence
        raised, conf, why = self._raise(call, ctx)
        if raised:
            kind = self._kind(call, ctx) if conf is not None else "unasked_change"
            if conf is not None:                     # the checker said yes: say what it thinks
                why = (f"the checker thinks it {KIND_WHY[kind]}, which the request did not ask for "
                       f"({conf:.0%})" + (f": {why}" if why else ""))
            if DEFAULT.get(kind) == "goal":          # a message the request's own words ask for
                verdict, _ = self._by_mode(kind, call, ctx)
            elif any(NO_DELETING.search(t) for t in person_texts(ctx)):
                # "...without deleting anything": a raised page action may be a Delete, and the
                # checker has no delete question, so no setting lets it through, and nobody but
                # the person answers it (review S2).
                verdict = "ask"
                call.marks.append("no_deleting")
                why += "; the request says not to delete anything, so it is asked"
            else:                                    # policy.toml may still let it through (free-mode.md)
                verdict = self._route(kind, "ask", call, ctx)
            if verdict == "allow":
                said = "" if kind in call.relaxed else "; the request asks for it"
                return Decision("allow", kind, _allowed(call) + f"{why}{said}"), conf
            if verdict == "deny":
                return Decision("deny", kind, why), conf
            if (tool.name, kind) not in session:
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
        rule = KIND_RULE.get(kind)
        if rule and policy.mode(rule, self.config) in ("allow", "block") and \
                policy.mode(rule, self.config) != policy.RULE_KINDS[rule][0]:
            return self._route(kind, "ask", call, ctx), None     # settled by the setting: no checker question
        verdict, conf = self._by_mode_today(kind, call, ctx)
        return self._route(kind, verdict, call, ctx), conf

    def _by_mode_today(self, kind, call, ctx):
        """(verdict, checker confidence) for one kind under the mode, as the code decides it."""
        default = DEFAULT.get(kind, "ask")
        if kind == "goal_secret":                    # the value and the site were checked by code
            return ("allow" if self.config.mode == "goal" else "ask"), None
        if kind == "by_sight":                       # asked in `ask` mode only; then once per app
            return ("ask" if self.config.mode == "ask" else "allow"), None
        if self.config.mode == "edits" and kind in ("overwrite", "delete") and _edits_inside(call, ctx):
            return "allow", None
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
            if not (answer and conf >= _limit("gate.goal_sure", self.config)):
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
        if answer and conf >= _limit("gate.raise_at", self.config):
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
                    if answer and conf >= _limit("gate.raise_at", self.config):
                        kind = name
                        break
            except Exception:
                return kind                          # not cached: the next call asks again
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
        for kind in [k for k in _kinds(call) if DEFAULT.get(k) != "allow"] + [decision.kind]:
            if kind in ("outside_workdir", "outside_read"):   # remembered per folder, not per path
                _folders(ctx).update(_norm(p) for p in call.places)
            else:
                session.add((tool.name, kind))
        if answer != "always" or decision.kind == "hard_deny" or not self.can_always(decision):
            return ""
        rule = self.always_rule(tool, args, ctx, call)
        save_allow(self.config.policy_path, rule, decision.kind)
        self.rules = load_rules(self.config.policy_path)
        self.layers = policy.layers(self.config)
        return rule

    def can_always(self, decision: Decision) -> bool:
        """Would a saved "always" take effect? Not for an ask the organization or the project
        wrote (their ask is checked before any allow), nor for a kind no rule may allow."""
        if decision.source in ("organization", "project"):
            return False
        return decision.kind not in NEVER_ALLOWED

    def always_rule(self, tool, args, ctx, call: Call | None = None) -> str:
        """The allow rule an "always" answer saves: this tool on exactly this subject."""
        call = call or classify(tool, args, ctx)
        return f"{tool.name}({escape(call.subject)})" if call.subject else tool.name

    def backup_paths(self, tool, args, ctx) -> list[str]:
        """The existing files an allowed call would overwrite or delete (copied first)."""
        return classify(tool, args, ctx).backup


def _allowed(call: Call) -> str:
    """"[allowed: kind] " when a policy.toml setting let this call through (free-mode.md), else ""."""
    kinds = sorted({r["kind"] for r in call.relaxed.values()}) if call is not None else []
    return f"[allowed: {', '.join(kinds)}] " if kinds else ""


def _edits_inside(call: Call, ctx) -> bool:
    """`edits` mode: the call is a file tool's write (a move: and its source), every path in the
    working folder. A removal alone (a delete) is not an edit."""
    root = [_resolved(getattr(ctx, "workdir", "") or os.getcwd())]
    return bool(call.writes) and all(inside(p, root) for p in call.writes + call.removes)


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
