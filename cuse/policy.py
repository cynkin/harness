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
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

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
