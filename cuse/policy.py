"""The layers of policy (docs/designs/platform.md, section 2): organization, user, project, session.

The gate asks this module for its rules. Each rule knows which layer it came from and where it
is written, so an approval can say why it was asked. The merge is the safety property:

  * a deny or an ask counts from every layer;
  * an allow counts only from the organization, the user and the session, never from a project;
  * nothing a lower layer says makes the result more permissive than the layers above allow.

The organization file is only ever read. A file that is there but cannot be understood stops
every call (fail closed): a half-read lock is worse than none.
"""
from __future__ import annotations

import json
import os
import re
import time
from cuse.compat import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .replacing import replace
from .session import log_lines

MODES = ("plan", "ask", "edits", "goal")            # as cuse.config.MODES, strictest first
SOURCES = ("organization", "user", "project", "session")
VERDICTS = ("deny", "ask", "allow")
# Which layers may say which verdict. A project file is content from a repository.
MAY = {"deny": set(SOURCES), "ask": set(SOURCES), "allow": {"organization", "user", "session"}}

WHOSE = {"organization": "organization policy", "user": "policy.toml [harness]",
         "project": "project rule (.cuse/cuse.toml)", "session": "/allow for this conversation"}
SAYS = {"deny": "denies it", "ask": "asks first", "allow": "allows it"}

LOCKS = {                                           # key -> (type check, what it must be)
    "mode_max": (lambda v: v in MODES, "one of " + ", ".join(MODES)),
    "toolsets_denied": (lambda v: _strings(v), "a list of tool set names"),
    "sandbox_shell": (lambda v: v in ("on", "off"), '"on" or "off"'),
    "providers_allowed": (lambda v: _strings(v), "a list of provider names"),
    "mcp_servers_allowed": (lambda v: _strings(v), "a list of server names"),
    "plugins_allowed": (lambda v: _strings(v), "a list of plugin names"),
    "project_trust": (lambda v: isinstance(v, bool), "true or false"),
    "remote": (lambda v: isinstance(v, bool), "true or false"),
    "security_auto": (lambda v: isinstance(v, bool), "true or false"),
    "admin_helper": (lambda v: isinstance(v, bool), "true or false"),
    "bot_checks": (lambda v: isinstance(v, bool), "true or false"),
    "free_mode": (lambda v: isinstance(v, bool), "true or false"),     # false: the free preset stays off
}


class PolicyError(ValueError):
    """The organization file is there and wrong. The message names the file and the line."""


@dataclass(frozen=True)
class Rule:
    text: str
    verdict: str                    # deny | ask | allow
    source: str                     # one of SOURCES
    where: str = ""                 # "file:line", or "" when it is not in a file

    def reason(self) -> str:
        return f"{WHOSE[self.source]} {SAYS[self.verdict]}: {self.text}"


@dataclass
class Layers:
    rules: dict[str, list[Rule]] = field(default_factory=lambda: {v: [] for v in VERDICTS})
    locks: dict = field(default_factory=dict)
    problem: str = ""               # not empty: nothing may run, and this is why

    def of(self, verdict: str) -> list[Rule]:
        return self.rules[verdict]

    def texts(self, verdict: str, source: str | None = None) -> list[str]:
        return [r.text for r in self.rules[verdict] if source is None or r.source == source]

    def add(self, rule: Rule) -> bool:
        """Keep `rule` if its layer may say its verdict. False when it was left out."""
        if rule.verdict not in VERDICTS or rule.source not in MAY.get(rule.verdict, ()):
            return False
        self.rules[rule.verdict].append(rule)
        return True

    def mode(self, wanted: str) -> str:
        """`wanted`, or the organization's strictest allowed mode when `wanted` is beyond it."""
        cap = self.locks.get("mode_max")
        if wanted not in MODES:
            wanted = "ask"
        if cap in MODES and MODES.index(wanted) > MODES.index(cap):
            return cap
        return wanted

    def toolset_denied(self, toolset: str) -> bool:
        return toolset != "core" and toolset in (self.locks.get("toolsets_denied") or ())


def org_path() -> Path:
    """Where an administrator puts the organization's policy. Not settable from the environment:
    a variable is the person's (or a child process's) to change, and this file is not theirs."""
    if os.name == "nt":
        return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "cuse" / "policy.toml"
    return Path("/etc/cuse/policy.toml")


def _strings(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _line(text: str, rule: str) -> int:
    """The line a rule is written on (its text as a TOML string), or 0."""
    for quoted in (json.dumps(rule, ensure_ascii=False), "'" + rule + "'"):
        at = text.find(quoted)
        if at >= 0:
            return text.count("\n", 0, at) + 1
    return 0


def _rules_of(path: Path, text: str, data: dict, source: str) -> list[Rule]:
    h = data.get("harness") or {}
    out = []
    for verdict in VERDICTS:
        for r in h.get(verdict) or []:
            n = _line(text, str(r))
            out.append(Rule(str(r), verdict, source, f"{path}:{n}" if n else str(path)))
    for e in h.get("allowed") or []:                # the saved "always" answers
        if isinstance(e, dict) and e.get("rule"):
            n = _line(text, str(e["rule"]))
            out.append(Rule(str(e["rule"]), "allow", source, f"{path}:{n}" if n else str(path)))
    return out


def read_org(path: Path | None = None) -> tuple[list[Rule], dict]:
    """(rules, locks) of the organization file; ([], {}) when there is none. PolicyError when it
    is there and cannot be read, parsed or does not fit the schema."""
    path = Path(path or org_path())
    if not path.exists():
        return [], {}
    try:
        text = path.read_text(encoding="utf-8")
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise PolicyError(f"{path}: {e}") from None
    except OSError as e:
        raise PolicyError(f"{path} cannot be read ({type(e).__name__})") from None

    def at(word: str) -> str:
        for n, line in enumerate(text.splitlines(), 1):
            if word in line:
                return f"{path}:{n}"
        return str(path)

    for key in data:
        if key not in ("harness", "locks"):
            raise PolicyError(f"{at(key)}: unknown table or key {key!r}; only [harness] and [locks] are known")
    h = data.get("harness") or {}
    if not isinstance(h, dict):
        raise PolicyError(f"{at('harness')}: [harness] must be a table")
    for key, value in h.items():
        if key not in VERDICTS:
            raise PolicyError(f"{at(key)}: unknown key harness.{key}; known: deny, ask, allow")
        if not _strings(value):
            raise PolicyError(f"{at(key)}: harness.{key} must be a list of rules in quotation marks")
    locks = data.get("locks") or {}
    if not isinstance(locks, dict):
        raise PolicyError(f"{at('locks')}: [locks] must be a table")
    for key, value in locks.items():
        if key not in LOCKS:
            raise PolicyError(f"{at(key)}: unknown lock {key!r}; known: {', '.join(LOCKS)}")
        ok, must = LOCKS[key]
        if not ok(value):
            raise PolicyError(f"{at(key)}: locks.{key} must be {must}")
    return _rules_of(path, text, data, "organization"), dict(locks)


def layers(config, org: Path | None = None) -> Layers:
    """The organization's and the user's rules, each with its layer, and the locks."""
    out = Layers()
    try:
        rules, out.locks = read_org(org)
    except PolicyError as e:
        out.problem = f"the organization's policy file is not valid, so nothing is run: {e}"
        return out
    for r in rules:
        out.add(r)
    user = Path(config.policy_path)
    if user.exists():
        text = user.read_text(encoding="utf-8")
        for r in _rules_of(user, text, tomllib.loads(text), "user"):
            out.add(r)
    # The project's deny/ask rules and /allow live in config.extra_rules and can grow during a
    # conversation: the gate reads them at each check (Gate._check).
    return out


def apply_locks(config, locks: dict) -> list[str]:
    """Narrow `config` to the organization's locks. Returns what was changed, in plain words."""
    said = []
    cap = locks.get("mode_max")
    if cap in MODES and (config.mode not in MODES or MODES.index(config.mode) > MODES.index(cap)):
        said.append(f"mode {config.mode} is not allowed here; running in {cap}")
        config.mode = cap
    denied = set(locks.get("toolsets_denied") or ()) - {"core"}
    if denied & set(config.toolsets):
        said.append("tool sets turned off by your organization: " + ", ".join(sorted(denied & set(config.toolsets))))
        config.toolsets = [t for t in config.toolsets if t not in denied]
    if locks.get("sandbox_shell") == "on" and (config.sandbox or {}).get("shell") != "on":
        config.sandbox = {**(config.sandbox or {}), "shell": "on"}
        said.append("the shell sandbox is on by your organization's policy")
    allowed = locks.get("providers_allowed")
    if allowed is not None:
        gone = [n for n in config.providers if n not in allowed]
        for n in gone:
            del config.providers[n]
        for role, chain in list(config.models.items()):
            config.models[role] = [m for m in chain if m.split(":", 1)[0] in allowed]
        if gone:
            said.append("providers not allowed here: " + ", ".join(gone))
    servers = locks.get("mcp_servers_allowed")
    if servers is not None:
        gone = [n for n in config.mcp if n not in servers]
        for n in gone:
            del config.mcp[n]
        if gone:
            said.append("MCP servers not allowed here: " + ", ".join(gone))
    return said


def mode_refusal(now: str, mode: str) -> str:
    """Why the organization's policy does not let a run in mode `now` go to `mode`, or "". A stricter mode
    is always let. For a change while a run goes: its start is narrowed by its gate (apply_locks)."""
    if now in MODES and MODES.index(mode) <= MODES.index(now):
        return ""
    try:
        cap = read_org()[1].get("mode_max")
    except PolicyError as e:
        return f"Your organization's policy file cannot be read, so no wider mode is taken: {e}"
    if cap in MODES and MODES.index(mode) > MODES.index(cap):
        return f"Your organization's policy allows no wider mode than {cap!r}."
    return ""


def provenance(decision) -> str:
    """One line for the approval prompt on where the deciding rule came from, or ""."""
    source, rule = getattr(decision, "source", ""), getattr(decision, "rule", "")
    if not source or not rule:
        return ""
    whose = {"organization": "set by your organization", "user": "in your policy",
             "project": "in this project's .cuse/cuse.toml", "session": "from /allow in this conversation"}[source]
    verb = {"deny": "Refused", "ask": "Asked", "allow": "Allowed"}.get(decision.verdict, "Decided")
    where = getattr(decision, "where", "")
    return f"{verb} because of the rule `{rule}` {whose}" + (f" ({where})" if where and source != "session" else "") + "."


ADMIN_PRINCIPALS = ("BUILTIN\\Administrators", "NT AUTHORITY\\SYSTEM", "NT SERVICE\\TrustedInstaller",
                    "CREATOR OWNER")


def org_writers(path: Path | None = None) -> list[str] | None:
    """Who besides administrators may change the organization file (a rule anyone can rewrite
    is no rule). [] when only administrators may; None when there is no file or it cannot be
    read. Windows only; elsewhere None."""
    import subprocess
    import sys
    path = Path(path or org_path())
    if sys.platform != "win32" or not path.exists():
        return None
    try:
        out = subprocess.run(["icacls", str(path)], capture_output=True, text=True, timeout=10,
                             creationflags=0x08000000).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    writers = []
    for line in out.splitlines():
        line = line.replace(str(path), "").strip()
        who, _, rights = line.partition(":")
        if not rights or who in ADMIN_PRINCIPALS:
            continue
        if any(f"({r})" in rights for r in ("F", "M", "W")) or "WD" in rights or "AD" in rights:
            writers.append(who)
    return writers


# ---------------------------------------------------------------- the rule settings (free-mode.md)
#
# policy.toml's `mode` line, [approval], [defences] and [run]: what each hard-coded rule of the
# harness decides. Every gate keeps its own detector and asks verdict(kind, today) for the
# decision. A kind at its default returns `today` unchanged, so the defaults cannot drift.

RULE_MODES = ("allow", "goal", "ask", "block")
# kind -> (default, what it covers). The default is what the code did before free mode.
RULE_KINDS = {
    "purchase": ("ask", "Purchases: buy, pay, checkout, place order"),
    "message": ("goal", "Messages: send, submit, post, publish"),
    "delete": ("ask", "Deleting files, and shell deletes"),
    "account": ("ask", "Account and security changes: passwords, 2FA, sign out, revoke"),
    "system": ("ask", "Shell: changes to Windows, scheduled tasks, closing programs"),
    "files": ("goal", "Changing, moving or renaming files that exist"),
    "risky_apps": ("ask", "Opening an app on [apps] ask_before_opening"),
    "apps": ("allow", "Opening any other app"),
    "install": ("ask", "Installing machine-wide software (libraries from a registry are always allowed)"),
    "download": ("goal", "Downloading a file from the web"),
    "off_site": ("goal", "Following a link to a site the request did not name"),
    "real_folders": ("goal", "Reading or writing your own folders outside the work folder"),
    "local_files": ("ask", "Opening a file outside the work folder in the browser"),
    "unasked": ("ask", "A click or command the checker thinks the request did not ask for (consent boxes too)"),
    "by_sight": ("goal", "The first action in an app operated by looking at it"),
    "script_input": ("ask", "A script that moves the pointer or presses keys itself"),
    "password": ("goal", "Typing a password or code you gave in the request, on the site it names"),
    "secrets": ("block", "Typing card details you gave in the request, on the site it names"),
    "captcha": ("ask", "CAPTCHAs and bot checks: always handed to you in this edition"),
    "system_keys": ("block", "Keys with the Windows key (Ctrl+Alt+Del is never sent)"),
    "foreign_tabs": ("block", "Listing, switching to and closing tabs and windows the run did not open"),
    # settings-mcp.md, the owner 8 Dec: asked in every mode but full auto
    "settings_change": ("ask", "Changing cuse's own settings through the settings tools (schedules, plugins, limits)"),
    # internal notes, FF-037: what cannot be read before it runs is asked
    "opaque_shell": ("ask", "Shell lines that hide what they run: encoded PowerShell, Invoke-Expression, escape tricks"),
    # internal notes, FF-028: a model that did not see its message go sends it again
    "resend": ("ask", "Another message after one was already sent in this run"),
    # internal notes, FF-064: looking at \\server\share signs in there as the person
    "network_paths": ("ask", "Paths on another computer (\\\\server\\share) or device paths, judged unread"),
    # internal notes, FF-029 (strict only): a click by sight that may be Send or Pay
    "blind_commit": ("ask", "A click by sight on a point nothing names, in a task that pays or sends (strict only)"),
}
DEFENCES = {"strip_addressed": True, "injection_guard": True}
UNATTENDED = ("refuse", "allow")
# Kinds an unattended yes never covers, in any mode: the secret and injection defences.
DEFENCE_KINDS = {"secret", "private_read", "credentials", "from_content", "outside_sandbox", "hard_deny",
                 "manifest", "error",
                 "goal_card",       # card details: a person answers, never the unattended yes (review N1)
                 "no_deleting"}     # a raised action while the request says not to delete (review S2)


@dataclass(frozen=True)
class Settings:
    free: bool = False              # the preset is on
    free_by: str = ""               # "policy.toml" | "bench" (FREE_SWITCH) | "" (off)
    refused: str = ""               # why a requested free mode is off (the organization), or ""
    modes: dict = field(default_factory=dict)        # kind -> mode
    source: dict = field(default_factory=dict)       # kind -> "default" | "free" | "policy.toml"
    defences: dict = field(default_factory=lambda: dict(DEFENCES))
    defences_by: dict = field(default_factory=dict)  # defence -> "default" | "policy.toml" | "CUSE_GUARD"
    unattended: str = "refuse"
    unattended_by: str = "default"
    problems: tuple = ()            # values that could not be used (the default was kept)
    blocked_sites: tuple = ()       # [sites] blocked and CUSE_BLOCKED_SITES: refused in every mode
    strict: bool = False            # policy.toml's `strict = true`: freefall's stricter asks (STRICT_KINDS)

    def mode(self, kind: str) -> str:
        return self.modes.get(kind, RULE_KINDS.get(kind, ("ask", ""))[0])

    def relaxed(self) -> list[str]:
        """The kinds set looser than their default: `allow` over anything else. `goal` on a kind
        whose default is not goal is not looser: verdict() treats it as today (review N4)."""
        return [k for k, (d, _) in RULE_KINDS.items() if self.mode(k) == "allow" and d != "allow"]

    def lines(self) -> list[str]:
        """Plain lines for run start and doctor; [] when nothing is relaxed or off."""
        out = []
        if self.free:
            out.append(f"Free mode is on ({self.free_by}): every rule is allow unless policy.toml says otherwise.")
        elif self.refused:
            out.append(self.refused)
        relaxed = self.relaxed()
        if relaxed:
            out.append("Relaxed: " + ", ".join(f"{k} = {self.mode(k)}" for k in relaxed) + ".")
        off = [d for d, on in self.defences.items() if not on]
        if off:
            out.append("Defences off: " + ", ".join(off) + ".")
        elif self.free:
            out.append("Defences on: " + ", ".join(self.defences) + ".")
        if self.strict:
            out.append("Strict rules are on (policy.toml): risky control names, key presses, hidden shell lines and second messages ask.")
        if self.unattended == "allow":
            out.append("Unattended runs say yes to every question except secrets and page-driven sends.")
        return out


_cache: dict = {}


def _read_file(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        return {"__problem__": f"{path.name} cannot be read ({type(e).__name__}: {str(e)[:120]}); the defaults are used"}


# The bench's --policy-free (run-job.md): free mode from this process's memory, which no run can
# reach. CUSE_FREE is not read any more: free mode is policy.toml's `mode = "free"`, the person's.
FREE_SWITCH = False


def settings(path=None, org: Path | None = None) -> Settings:
    """The rule settings of policy.toml at `path` (config.policy_path; the home's when None),
    with the free preset and the organization's lock applied. Cached by the file's time and the
    variables it reads. A file that cannot be read gives the defaults."""
    if path is None:
        from .config import ROOT, override_file
        path = override_file("CUSE_POLICY", ROOT / "policy.toml")
    path = Path(path)
    def stamp_of(p):
        """The file's time and size (two writes in one clock tick differ in size), or None."""
        try:
            st = Path(p).stat()
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None
    stamp, org_stamp = stamp_of(path), stamp_of(org or org_path())
    key = (str(path), stamp, FREE_SWITCH, os.getenv("CUSE_GUARD"), os.getenv("CUSE_POLICY_PIN"), os.getenv("CUSE_BLOCKED_SITES"), str(org), org_stamp)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    data = _read_file(path) if stamp is not None else {}
    got = from_data(data, org=org)
    if len(_cache) > 32:
        _cache.clear()
    _cache[key] = got
    return got


def from_data(data: dict, org: Path | None = None, env: dict | None = None) -> Settings:
    env = os.environ if env is None else env
    data = dict(data)
    problems = [data.pop("__problem__")] if "__problem__" in data else []
    if env.get("CUSE_POLICY_PIN") == "default":
        # The bench pins the defaults (review N5): only [sites] blocked is read, CUSE_FREE is not.
        data = {k: v for k, v in data.items() if k == "sites"}
        env = {k: v for k, v in env.items() if k not in ("CUSE_FREE", "CUSE_GUARD")}
    wanted = ""
    if str(data.get("mode", "default")).lower() == "free":
        wanted = "policy.toml"
    elif "mode" in data and str(data.get("mode")).lower() != "default":
        problems.append(f"mode = {data.get('mode')!r} (use \"default\" or \"free\")")
    if FREE_SWITCH and env.get("CUSE_POLICY_PIN") != "default":
        wanted = wanted or "bench"
    refused = ""
    if wanted:
        try:
            locks = read_org(org)[1]
        except PolicyError:
            locks = {"free_mode": False}           # a broken organization file allows nothing more
        if locks.get("free_mode") is False:
            refused = "Free mode was asked for, but your organization's policy keeps it off."
            wanted = ""
    free = bool(wanted)
    modes, source = {}, {}
    for kind, (default, _) in RULE_KINDS.items():
        modes[kind], source[kind] = ("allow", "free") if free else (default, "default")
    written = data.get("approval") if isinstance(data.get("approval"), dict) else {}
    for kind, value in written.items():
        if kind not in RULE_KINDS:
            continue                               # agent/policy.py's own, or a typo: not a rule here
        value = str(value).lower()
        if value in RULE_MODES:
            modes[kind], source[kind] = value, "policy.toml"
        else:
            problems.append(f"[approval] {kind} = {value!r} (one of {', '.join(RULE_MODES)})")
    defences, defences_by = dict(DEFENCES), {d: "default" for d in DEFENCES}
    table = data.get("defences") if isinstance(data.get("defences"), dict) else {}
    for name, value in table.items():
        if name not in DEFENCES:
            problems.append(f"[defences] {name} (known: {', '.join(DEFENCES)})")
        elif isinstance(value, bool):
            defences[name], defences_by[name] = value, "policy.toml"
        else:
            problems.append(f"[defences] {name} must be true or false; it stays on")
    # CUSE_GUARD=1 turns the guard on whatever the file says. It never turns it off: the old engine
    # used CUSE_GUARD=0 for a guard that is gone, and a stale line must not switch off this one.
    guard = env.get("CUSE_GUARD")
    if guard == "1":
        defences["injection_guard"], defences_by["injection_guard"] = True, "CUSE_GUARD"
    elif guard == "0":
        problems.append("CUSE_GUARD=0 is ignored: turn the guard off with [defences] injection_guard = false")
    unattended, unattended_by = ("allow", "free") if free else ("refuse", "default")
    run_table = data.get("run") if isinstance(data.get("run"), dict) else {}
    if "unattended" in run_table:
        value = str(run_table["unattended"]).lower()
        if value in UNATTENDED:
            unattended, unattended_by = value, "policy.toml"
        else:
            problems.append(f"[run] unattended = {run_table['unattended']!r} (\"refuse\" or \"allow\")")
    sites = data.get("sites") if isinstance(data.get("sites"), dict) else {}
    listed = sites.get("blocked") if isinstance(sites.get("blocked"), list) else []
    blocked = tuple(dict.fromkeys(s.strip().lower().removeprefix("www.") for s in
                                  [*map(str, listed), *str(env.get("CUSE_BLOCKED_SITES") or "").split(",")]
                                  if s.strip()))
    strict = data.get("strict", False)
    if not isinstance(strict, bool):
        problems.append(f"strict = {strict!r} (true or false); the strict rules stay off")
        strict = False
    return Settings(free, wanted, refused, modes, source, defences, defences_by, unattended,
                    unattended_by, tuple(problems), blocked, strict)


def _of(config_or_path):
    if config_or_path is None or isinstance(config_or_path, (str, Path)):
        return settings(config_or_path)
    return settings(getattr(config_or_path, "policy_path", None))


def mode(kind: str, config=None) -> str:
    """The mode of rule kind `kind` ("allow", "goal", "ask" or "block")."""
    return _of(config).mode(kind)


def written(kind: str, config=None) -> str:
    """The mode policy.toml itself writes for rule kind `kind`, "" when it says nothing (a default, or free mode)."""
    got = _of(config)
    return got.mode(kind) if got.source.get(kind) == "policy.toml" else ""


def strict(config=None) -> bool:
    """policy.toml's `strict = true` (internal notes, "Strict rules"): the asks ported from
    freefall that only make a run ask more (control names that pay or delete, keys that delete or
    send, shell lines that hide what they run, a second message, a click by sight on an unnamed
    point in a task that pays or sends). Off by default, so a run keeps
    its freedom. What keeps a run inside its sandbox is never behind it: the hard-deny table on what
    a hidden or typed line runs, Windows' security prompts, lines typed into a terminal window
    (which runs outside the shell sandbox), and paths on another computer."""
    return bool(_of(config).strict)


def blocked_sites(config=None) -> tuple:
    return _of(config).blocked_sites


def defence(name: str, config=None) -> bool:
    """Is defence `name` on? Unknown names are on."""
    return bool(_of(config).defences.get(name, True))


def verdict(kind: str, today: str, config=None) -> tuple[str, dict]:
    """The decision for rule kind `kind`, given `today` ("allow" | "ask" | "deny"), what the
    gate's own code decided. Returns (verdict, relaxed): `relaxed` names the kind, its mode and who
    set it when a setting let through what `today` did not; {} otherwise.

    The kind's default: today. allow: allow. block: deny. ask: ask, or deny when today denies.
    goal on a kind whose default is not goal: today (money, deletes, installs and accounts are
    never the goal's to allow)."""
    got = _of(config)
    if kind not in RULE_KINDS:
        return today, {}
    m, default = got.mode(kind), RULE_KINDS[kind][0]
    if m == default or m == "goal":
        return today, {}
    if m == "block":
        return "deny", {}
    if m == "ask":
        return ("deny" if today == "deny" else "ask"), {}
    if today == "allow":
        return "allow", {}
    return "allow", relaxed_note(kind, got)


def relaxed_note(kind: str, got: Settings | None = None) -> dict:
    got = got or settings()
    src = got.source.get(kind, "default")
    return {"kind": kind, "mode": got.mode(kind), "by": f"free mode ({got.free_by})" if src == "free" else src}


def unattended_yes(config=None) -> bool:
    """[run] unattended = "allow": an ask nobody can answer is a yes (never for a defence kind)."""
    return _of(config).unattended == "allow"


def relaxed_actions(sessions: Path, limit: int = 0) -> list[dict]:
    """Every approval event a relaxed rule let through (free-mode.md, the ledger field), newest
    session first: {session, seq, tool, kind, reason, relaxed}. `limit` sessions (0: all)."""
    sessions = Path(sessions)
    out = []
    if not sessions.is_dir():
        return out
    dirs = sorted((d for d in sessions.iterdir() if (d / "events.jsonl").is_file()), reverse=True)
    for d in dirs[:limit or None]:
        try:
            lines = log_lines((d / "events.jsonl").read_text(encoding="utf-8"))
        except OSError:
            continue
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "approval" and e.get("relaxed") and e.get("answer", "once") != "no":
                out.append({"session": d.name, "seq": e.get("seq"), "tool": e.get("tool"), "kind": e.get("kind"),
                            "reason": e.get("reason", ""), "relaxed": e["relaxed"]})
    return out


def read_org_safe(org: Path | None = None) -> dict:
    """The organization's locks; a file that cannot be read locks free mode off."""
    try:
        return dict(read_org(org)[1])
    except PolicyError:
        return {"free_mode": False}


# ---------------------------------------------------------------- the one-time upgrade (review S5)

# What the old engine's panel wrote into [approval] as its defaults (agent/policy.py before 4 Dec).
# Since free mode, [approval] drives the harness gate too, and a written key wins over the free
# preset: a line that only repeated an old default would pin its kind in free mode.
OLD_APPROVAL_DEFAULTS = {"purchase": "ask", "message": "goal", "delete": "ask", "account": "ask",
                         "risky_apps": "ask", "apps": "allow", "system": "ask", "files": "goal"}
_MODE_LINE = re.compile(r'^mode[ \t]*=', re.M)
_APPROVAL_LINE = re.compile(r'^([A-Za-z_]+)[ \t]*=[ \t]*"([^"\n]*)"[ \t]*(?:#.*)?$')


def migrate(path) -> list[str]:
    """Once per file, for a policy.toml written before free mode (it has no top-level `mode`
    line): comment out each [approval] line that repeats an old default, and add
    `mode = "default"` with a note, which also marks the file as done. A line with any other
    value is kept (it is the person's choice, and doctor names it). Returns the lines commented
    out. A file that has a mode line is never touched."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    first = re.search(r"^\[", text, re.M)
    head = text[:first.start()] if first else text
    if _MODE_LINE.search(head):
        return []
    lines, table, done = text.splitlines(keepends=True), "", []
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("["):
            table = s.strip("[] \t").split("]")[0].strip()
            continue
        m = _APPROVAL_LINE.match(s) if table == "approval" else None
        if m and OLD_APPROVAL_DEFAULTS.get(m.group(1)) == m.group(2).strip().lower():
            lines[i] = "# " + line
            done.append(s)
    body = "".join(lines)
    first = re.search(r"^\[", body, re.M)
    at = first.start() if first else len(body)
    note = ("# The free-mode update (4 Dec 2026) added the line below"
            + (f" and commented out {len(done)} [approval] line(s) that repeated the old defaults"
               if done else "") + ": docs/designs/free-mode.md.\n")
    body = body[:at] + note + 'mode = "default"   # default | free\n\n' + body[at:]
    # Two processes may start at once (the app and a terminal run; review R5): one takes a lock
    # file, the file is read again under it and written only if unchanged, then replaced whole.
    lock = path.with_name(path.name + ".migrating")
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime > 60:
            lock.unlink()                       # left by a process that died midway
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return []                               # another process is migrating it
    try:
        os.close(fd)
        if path.read_text(encoding="utf-8") != text:
            return []                           # changed since it was read: the next start looks again
        temp = path.with_name(f"{path.name}.{os.getpid()}.new")
        temp.write_text(body, encoding="utf-8")
        replace(temp, path)
    except OSError:
        return []
    finally:
        try:
            lock.unlink()
        except OSError:
            pass
    _cache.clear()
    return done
