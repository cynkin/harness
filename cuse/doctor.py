"""`cuse doctor --security`: read-only checks of how this copy is set up (next-features.md 8).

Each check is a small function that reads files, folder permissions or the process list and
returns findings. Nothing here writes, calls a model, or reaches past loopback.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from cuse.compat import tomllib
from dataclasses import dataclass
from pathlib import Path

DANGEROUS = ("purchase", "credentials", "secret", "delete", "system", "account")
SCRIPT_EXT = (".py", ".ps1", ".js", ".bat", ".cmd", ".sh", ".exe", ".mjs", ".ts")
WRITE_RIGHTS = re.compile(r"\((?:[^)]*,)?(F|M|W|WD|AD|GA|GW)(?:,[^)]*)?\)")
# Who may write a folder without it being a finding: the owner (added at run time) and these.
TRUSTED = ("nt authority\\system", "builtin\\administrators", "creator owner",
           "nt service\\trustedinstaller", "administrators", "system")


@dataclass
class Finding:
    severity: str       # high | medium | low
    what: str
    fix: str


def _toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, tomllib.TOMLDecodeError):
        return {}


# ---- 1. an allow rule that covers a dangerous kind -----------------------------------------------

def allow_rules(config) -> list[Finding]:
    from .gate import load_rules
    try:
        rules = load_rules(Path(config.policy_path))["allow"]
    except (OSError, tomllib.TOMLDecodeError):
        return []
    out = []
    for rule in rules:
        r = rule.strip()
        if r in DANGEROUS or r == "*":
            out.append(Finding("high", f"policy.toml allows every '{r}' call without asking",
                               f"remove '{r}' from [harness] allow in {config.policy_path}"))
    return out


# ---- 2. mode left on goal -------------------------------------------------------------------------

def goal_mode(config) -> list[Finding]:
    if _toml(Path(config.root) / "cuse.toml").get("mode") == "goal":
        return [Finding("medium", "cuse.toml sets mode = \"goal\": the goal's words approve most actions",
                        "set mode = \"ask\" in cuse.toml and pass --mode goal per run when wanted")]
    return []


# ---- 2b. free mode and relaxed rules (docs/designs/free-mode.md): loud, every time ----------------

def free_mode(config) -> list[Finding]:
    """Free mode on, each relaxed rule, each defence off, and values the file has wrong."""
    from . import policy
    try:
        got = policy.settings(getattr(config, "policy_path", None))
    except Exception as e:  # noqa: BLE001
        return [Finding("medium", f"policy.toml's rules could not be read ({type(e).__name__})",
                        "check policy.toml")]
    out = []
    path = getattr(config, "policy_path", "policy.toml")
    if got.free:
        out.append(Finding("high", f"free mode is on ({got.free_by}): every rule is allow unless policy.toml "
                                   f"writes it otherwise, and unattended runs say yes",
                           f'set mode = "default" in {path}'))
    elif got.refused:
        out.append(Finding("low", got.refused, "nothing to do: the organization decides"))
    if os.environ.get("CUSE_FREE"):
        out.append(Finding("low", "CUSE_FREE is set, but cuse no longer reads it: free mode is only "
                                  "policy.toml's mode = \"free\" (run-job.md)", "remove CUSE_FREE from .env"))
    for kind in got.relaxed():
        # A written allow on one of the old engine's kinds may predate free mode: the old panel
        # wrote it for the old engine, and since 4 Dec it opens the harness gate too (review R5).
        old = got.source.get(kind) == "policy.toml" and kind in policy.OLD_APPROVAL_DEFAULTS
        out.append(Finding("high" if old or kind in DANGEROUS or kind in ("secrets", "password") else "medium",
                           f"[approval] {kind} = {got.mode(kind)} ({got.source.get(kind)}): "
                           f"{policy.RULE_KINDS[kind][1].lower()} goes ahead unasked"
                           + ("; a line the old engine's panel may have written, which since 4 Dec "
                              "decides the harness gate too" if old else ""),
                           f"set {kind} = \"{policy.RULE_KINDS[kind][0]}\" in [approval] of {path}"))
    pinned = [k for k, src in got.source.items() if src == "policy.toml" and k not in got.relaxed()]
    if pinned:      # review S5: lines the old panel may have written now decide the harness gate
        out.append(Finding("low", f"[approval] writes {', '.join(f'{k} = {got.mode(k)}' for k in pinned)}: since "
                                  "4 Dec these lines decide the harness gate too, and in free mode they win "
                                  "over the preset",
                           f"keep them if you meant them; otherwise delete them from [approval] of {path}"))
    for name, on in got.defences.items():
        if not on:
            out.append(Finding("high", f"the injection defence {name} is off ({got.defences_by.get(name)}): "
                                       "a web page can give the agent orders",
                               f"set {name} = true in [defences] of {path}"))
    if got.unattended == "allow":
        out.append(Finding("high", f"[run] unattended = allow ({got.unattended_by}): a question nobody can "
                                   "answer is a yes", f'set unattended = "refuse" in [run] of {path}'))
    for p in got.problems:
        out.append(Finding("low", f"policy.toml: {p}; the default is used", f"correct it in {path}"))
    return out


# ---- 3. a model key in a plain file on an installed copy -----------------------------------------

def plain_keys(config) -> list[Finding]:
    root = Path(config.root)
    if (root / ".git").exists():
        return []
    names = {str(p.get("key_env")) for p in (config.providers or {}).values() if isinstance(p, dict) and p.get("key_env")}
    out = []
    env = root / ".env"
    if env.exists():
        try:
            lines = env.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            key, _, value = line.partition("=")
            key = key.strip().removeprefix("export ").strip()
            if value.strip().strip("'\"") and (key in names or re.search(r"(API_)?KEY$|TOKEN$", key)):
                out.append(Finding("high", f".env holds a model key in plain text ({key})",
                                   "move the key into keys.dat with the app's Keys page, then delete it from .env"))
    for name, p in (_toml(root / "cuse.toml").get("providers") or {}).items():
        if isinstance(p, dict) and any(k in p and str(p[k]).strip() for k in ("key", "api_key", "token")):
            out.append(Finding("high", f"cuse.toml holds a model key in plain text (providers.{name})",
                               "remove the key from cuse.toml and store it with the app's Keys page"))
    return out


# ---- 4. a cuse browser with its debugging port open past loopback ---------------------------------

def _browser_lines() -> list[str]:
    try:
        if sys.platform == "win32":
            cmd = ["powershell", "-NoProfile", "-Command",
                   "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' or Name='msedge.exe'\" "
                   "| ForEach-Object { $_.CommandLine }"]
        else:
            cmd = ["ps", "-eo", "args"]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [l for l in res.stdout.splitlines() if re.search(r"chrom|msedge", l, re.I)]


def _flag(line: str, name: str) -> str:
    m = re.search(rf"--{name}=(\"[^\"]*\"|\S+)", line)
    return m.group(1).strip('"') if m else ""


def _loopback(addr: str) -> bool:
    if addr.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(addr.strip("[]")).is_loopback
    except ValueError:
        return False


def debug_port(config, lines: list[str] | None = None) -> list[Finding]:
    root = str(Path(config.root).resolve()).lower()
    out = []
    for line in _browser_lines() if lines is None else lines:
        data = _flag(line, "user-data-dir")
        ours = data and (data.lower().startswith(root) or Path(data).name.lower().startswith("cuse-"))
        addr = _flag(line, "remote-debugging-address")
        if ours and addr and not _loopback(addr):
            out.append(Finding("high", f"a cuse browser listens for debugging on {addr} ({data})",
                               "close that browser; cuse starts it on 127.0.0.1 only"))
    return out


# ---- 5. an unseeded cuse profile folder ----------------------------------------------------------

def _seeded(folder: Path) -> bool:
    try:
        state = json.loads((folder / "Local State").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return "os_password_blank" in (state.get("password_manager") or {})


def _cuse_dirs(base: Path, depth: int) -> list[Path]:
    found, level = [], [base]
    for _ in range(depth):
        nxt = []
        for d in level:
            try:
                kids = [k for k in d.iterdir() if k.is_dir() and not k.is_symlink()]
            except OSError:
                continue
            for k in kids:
                if k.name.lower().startswith("cuse-"):
                    found.append(k)
                elif k.name not in (".git", ".venv", "node_modules"):
                    nxt.append(k)
        level = nxt
    return found


def unseeded_profiles(config, temp: Path | None = None) -> list[Finding]:
    """Only the names cuse gives a browser profile are profiles. The sandbox, MCP, hook and
    run_code temp folders (`cuse-sbx-*`, `cuse-mcp-*`, `cuse-hook-*`, `cuse-code`) are `cuse-*`
    and often empty, and were reported as unseeded profiles (9 Dec)."""
    from agent.web import hidden
    prefixes = (hidden.PREFIX, "cuse-profile-")      # the hidden browser, and older profile names
    folders = _cuse_dirs(Path(config.root), 3) + _cuse_dirs(Path(temp or tempfile.gettempdir()), 1)
    return [Finding("medium", f"browser profile folder {f} is not seeded: starting it counts as a failed Windows sign-in",
                    "delete the folder, or start it only through agent.web.hidden.seed_profile")
            for f in folders if f.name.lower().startswith(prefixes) and _profile(f) and not _seeded(f)]


def _profile(folder: Path) -> bool:
    """A browser profile folder: empty (about to be used), or holding Default or Local State.
    A build output named cuse-server is not one."""
    try:
        names = {p.name for p in folder.iterdir()}
    except OSError:
        return False
    return not names or bool(names & {"Default", "Local State"})


# ---- 6. a hook or MCP command in a folder others can write ----------------------------------------

def _owner() -> str:
    return (os.getenv("USERNAME") or os.getenv("USER") or "").lower()


def others_can_write(folder: Path) -> bool:
    """Can a user other than the owner and the administrators write `folder`?"""
    return bool(other_writers(folder))


def other_writers(folder: Path, icacls: str | None = None) -> list[str]:
    """Who besides the owner and the administrators may write `folder` (lower-case names as
    icacls gives them; off Windows "group" / "others"). `icacls`: its output, for tests."""
    if sys.platform != "win32" and icacls is None:
        try:
            mode = folder.stat().st_mode
        except OSError:
            return []
        return [w for w, bit in (("group", stat.S_IWGRP), ("others", stat.S_IWOTH)) if mode & bit]
    if icacls is None:
        try:
            icacls = subprocess.run(["icacls", str(folder)], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.TimeoutExpired):
            return []
    text = icacls.replace(str(folder), "", 1)
    me = _owner()
    out: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if ":" not in line or line.lower().startswith("successfully"):
            continue
        who, _, rights = line.rpartition(":")
        who = who.strip().lower()
        if who in TRUSTED or who.endswith("\\" + me) or who == me or "(deny)" in rights.lower():
            continue
        if "(io)" in rights.lower():        # inherit-only: applies to children, not the folder
            continue
        if WRITE_RIGHTS.search(rights) and who not in out:
            out.append(who)
    return out


# Built-in groups that hold every signed-in account: writing through them needs a second account.
BUILTIN_GROUPS = ("nt authority\\authenticated users", "builtin\\users", "users", "authenticated users")


def real_users() -> int | None:
    """Enabled local accounts that are not built in (relative id 1000 and up), by Get-LocalUser
    (read-only). None when it cannot be told (not Windows, PowerShell missing or failing)."""
    if sys.platform != "win32":
        return None
    cmd = ["powershell", "-NoProfile", "-Command",
           "Get-LocalUser | Where-Object Enabled | ForEach-Object { $_.SID.Value }"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    rids = [line.strip().rsplit("-", 1)[-1] for line in res.stdout.splitlines() if line.strip()]
    return sum(1 for r in rids if r.isdigit() and int(r) >= 1000)


def _command_paths(command, args, cwd: Path) -> list[Path]:
    if isinstance(command, list):
        parts = [str(c) for c in command]
    else:
        try:
            parts = shlex.split(str(command), posix=sys.platform != "win32")
        except ValueError:
            parts = str(command).split()
    parts = [p.strip('"') for p in parts] + [str(a) for a in args or []]
    out = []
    for i, part in enumerate(parts):
        if i and not part.lower().endswith(SCRIPT_EXT):
            continue
        p = Path(part)
        if not p.is_absolute():
            p = cwd / p if (cwd / p).exists() else Path(shutil.which(part) or "") if i == 0 else cwd / p
        if str(p) not in ("", ".") and p.exists():
            out.append(p.resolve())
    return out


def writable_commands(config) -> list[Finding]:
    root = Path(config.root)
    items = [(f"hook '{h.get('run')}'", h.get("run"), [], root) for h in config.hooks or [] if isinstance(h, dict) and h.get("run")]
    items += [(f"MCP server '{n}'", e.get("command"), e.get("args"), root)
              for n, e in (config.mcp or {}).items() if isinstance(e, dict) and e.get("command")]
    out = []
    for label, command, args, cwd in items:
        for p in _command_paths(command, args, cwd):
            if others_can_write(p.parent):
                out.append(Finding("high", f"{label} runs {p}, in a folder other users can write",
                                   f"move it to a folder only you can write, or remove their write access to {p.parent}"))
                break
    return out


# ---- 7. --yes in a schedule -----------------------------------------------------------------------

def schedule_yes(config) -> list[Finding]:
    root = Path(config.root)
    if not (root / "schedules.toml").exists():
        return []
    files = [root / "schedules.toml"] + sorted((root / "schedules").glob("*")) if (root / "schedules").is_dir() else [root / "schedules.toml"]
    out = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "--yes" in text or re.search(r"^\s*yes\s*=\s*true", text, re.M):
            out.append(Finding("high", f"{f.name} runs a goal with --yes: every approval is answered yes unattended",
                               f"remove --yes from {f}; scheduled runs refuse whatever needs a yes"))
    try:                                         # the same file cuse/schedule.py writes
        from .schedule import load
        for s in load(root):
            if s.get("mode") == "goal":
                out.append(Finding("high", f"schedule {s.get('id')} in schedules.toml is set to goal mode: "
                                           "an unattended run would take its goal's words as the yes",
                                   f"set mode = \"ask\" (or plan, edits) for {s.get('id')} in {root / 'schedules.toml'}"))
    except (OSError, ValueError):
        pass
    return out


# ---- 8. the home folder writable by others --------------------------------------------------------

def home_writable(config, writers: list[str] | None = None, users: int | None = -1) -> list[Finding]:
    """High, unless the only other writers are the built-in groups of signed-in accounts and this
    PC has one real account: then nobody else can sign in to use that access (low)."""
    root = Path(config.root)
    if not root.exists():
        return []
    writers = other_writers(root) if writers is None else writers
    if not writers:
        return []
    fix = f"remove write access for other users on {root} (icacls / chmod go-w)"
    if all(w in BUILTIN_GROUPS for w in writers) and (real_users() if users == -1 else users) == 1:
        return [Finding("low", f"the home folder {root} can be written by every signed-in account "
                               f"({', '.join(writers)}); this PC has one account, so it matters only if "
                               f"someone else uses the PC", fix)]
    return [Finding("high", f"the home folder {root} can be written by other users of this PC", fix)]


def failed_tool_modules() -> dict[str, str]:
    """Tool modules that could not load on this system, {module: reason} (off Windows: the app
    toolset, which needs uiautomation). Their tools are simply not offered."""
    from .tools import registry
    registry.load()
    return dict(registry.failed)


def missing_tools(config) -> list[Finding]:
    return [Finding("low", f"the tools of {module} are not offered here: {reason}",
                    "install what it needs, or ignore this if the tools are not wanted on this system")
            for module, reason in sorted(failed_tool_modules().items())]


def shell_sandbox(config) -> list[Finding]:
    """`[sandbox] shell` left off on a platform that has one: every shell command runs as the
    person, held only by the gate (docs/designs/sandbox.md). Read-only: whether it can actually
    start is the `cuse doctor` row's job, which may make the profile."""
    if sys.platform != "win32" and not sys.platform.startswith("linux"):
        return []                        # no shell sandbox on this system at all
    shell = str((getattr(config, "sandbox", None) or {}).get("shell") or "off").lower()
    if shell not in ("", "off"):
        return []
    return [Finding("low", "the shell sandbox is off: shell_run and bash_run run as you, held only by the gate",
                    "set [sandbox] shell = \"on\" in cuse.toml, or choose it in Settings › Permissions")]


def security(config, *, temp: Path | None = None, browser_lines: list[str] | None = None) -> list[Finding]:
    """Every security finding, worst first. Read-only."""
    out = (allow_rules(config) + free_mode(config) + goal_mode(config) + plain_keys(config) + debug_port(config, browser_lines)
           + unseeded_profiles(config, temp) + writable_commands(config) + schedule_yes(config)
           + home_writable(config) + shell_sandbox(config) + missing_tools(config))

    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda f: order[f.severity])
