"""cuse.toml: which model plays which role, the providers, and the run limits."""
from __future__ import annotations

import os
import re
from cuse.compat import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from . import control_program, keylock, monitor, runjob

CODE = Path(__file__).resolve().parents[1]     # where the package lives


def home() -> Path:
    """The folder that holds cuse.toml, policy.toml, keys.dat, runs/, memory/ and skills/.

    CUSE_HOME when set; a git checkout with its cuse.toml keeps using the repo; an installed
    copy uses %APPDATA%\\cuse (the desktop app writes its defaults there on first use); off
    Windows, $XDG_CONFIG_HOME/cuse or ~/.config/cuse."""
    if chosen := runjob.trusted_env("CUSE_HOME"):          # never in a cuse a run started (run-job.md)
        return Path(chosen).expanduser().resolve()
    if (CODE / "cuse.toml").exists() and (CODE / ".git").exists():
        return CODE
    if os.name != "nt":
        return Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "cuse"
    base = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "cuse"


ROOT = home()                                   # every path below resolves from the home
# [sandbox] shell's default: on for Windows, where the AppContainer and job are built and the
# attack list holds (internal notes); off elsewhere until that platform's sandbox is
# reviewed (docs/designs/sandbox.md). Tests set it off (tests/conftest.py).
SANDBOX_SHELL = "on" if os.name == "nt" else "off"
OVERRIDES = "overrides"             # <home>/overrides/: CUSE_CONFIG / CUSE_POLICY files; no run writes there
ANY_OVERRIDE = False                # tests' conftest.py: CUSE_CONFIG / CUSE_POLICY from any folder
_said_override: set[str] = set()


def override_file(name: str, default: Path) -> Path:
    """The file CUSE_CONFIG or CUSE_POLICY names, when it may be used, else `default` (run-job.md).
    Used: the home's own file, or one in <home>/overrides/, which the gate keeps every run from
    writing. Never in a cuse a run started (runjob). Any other path is ignored, said once."""
    value = runjob.trusted_env(name)
    if not value:
        return default
    p = Path(value).expanduser()
    if ANY_OVERRIDE:
        return p
    try:
        r, base = p.resolve(), (ROOT / OVERRIDES).resolve()
    except OSError:
        r, base = None, None
    if r is not None and (r == default.resolve() or base in r.parents):
        return p
    if name not in _said_override:
        _said_override.add(name)
        import sys
        print(f"cuse: {name}={value} is ignored: an override file must be in {ROOT / OVERRIDES} "
              "(run-job.md)", file=sys.stderr)
    return default
load_dotenv(ROOT / ".env")

# Providers every install knows, even when its cuse.toml predates them (Settings then shows them
# and takes their key). A [providers.<name>] in cuse.toml replaces the built-in one.
BUILTIN_PROVIDERS = {
    "jev": {"kind": "jev", "url": "https://api.typesafe.ai/v1/systemone", "key_env": "JEV_API_KEY", "timeout": 20},
}
keylock.hold()          # the keys leave os.environ: no child process inherits them (key-lock.md)

DEFAULT_LIMITS = {
    "steps": 0, "seconds": 0, "tokens": 2_000_000,          # 0 = off (looser-limits.md)
    "result_chars": 40_000, "context_tokens": 256_000, "approval_seconds": 300,
    "step_tokens": 16_000, "tasks": 20,
    "run_code": 1, "code_calls": 200, "code_seconds": 300,  # run-code.md: on for large models with the sandbox
    "driver_images": 1,     # computer-use-next.md 2: screenshots to a driver whose profile has vision = true
    "review": 0,            # verification.md: 1 = acceptance list and review of finish; off by default from 24 Nov
                            # (bench: off 21/21 at 55% of the cost, on 18/21; internal notes 0)
    "parallel": 1,          # internal notes 4: 0 = only parallel_safe tools run together
    "bot_checks": 1,       # no effect in this edition: checks go to the person
}
DEFAULT_LIMIT_BY = "cost"
# The run budgets free mode turns off when cuse.toml does not write them; the dollar cap stays
# (the owner, 24 Nov: the one guard). docs/designs/free-mode.md.
FREE_LIMITS = ("steps", "seconds", "tokens")
DEFAULT_COST = 2.00                             # USD per run, when [limits] cost is not written
# Values every older app wrote into cuse.toml as its defaults: load maps them to the new default
# (a different number is the person's own choice and stays). Only the [limits] table, never profiles.
OLD_LIMIT_DEFAULTS = {"steps": {60: 0}, "seconds": {900: 0}, "result_chars": {6000: 40_000},
                      "step_tokens": {4000: 16_000}, "context_tokens": {60_000: 256_000, 128_000: 256_000}}
LIMIT_BY = ("tokens", "cost", "both")           # [limits] limit_by: what caps a run's spend; both = first hit
DEFAULT_TOOLSETS = ["core", "browser", "app", "shell", "files", "web", "system", "agents", "memory", "mcp",
                    "screen"]
OPTIONAL_TOOLSETS = ["artifacts", "media", "documents", "terminal", "settings"]               # known, but off until a person turns them on
KNOWN_TOOLSETS = DEFAULT_TOOLSETS + OPTIONAL_TOOLSETS
# The permission modes, strictest first: a project file may only move a run to the left.
MODES = ("plan", "ask", "edits", "goal")
EFFORTS = ("off", "low", "medium", "high")      # how hard a role's model thinks (conversation.md 3)
PROJECT_FILE = Path(".cuse") / "cuse.toml"


@dataclass
class Config:
    models: dict[str, list[str]] = field(default_factory=dict)     # role -> ["provider:model", ...]
    providers: dict[str, dict] = field(default_factory=dict)       # name -> {url, key_env, kind, ...}
    limits: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_LIMITS))
    toolsets: list[str] = field(default_factory=lambda: list(DEFAULT_TOOLSETS))
    mode: str = "ask"                                              # one of MODES
    yolo: bool = False                     # yolo-mode.md: full auto + the key install answers itself; home file only
    # Rules this conversation adds to policy.toml: "deny"/"ask" from the project file, "allow"
    # from /allow (never from a file). The gate reads them; they are never saved.
    extra_rules: dict[str, list[str]] = field(default_factory=lambda: {"deny": [], "ask": [], "allow": []})
    ignored: list[str] = field(default_factory=list)               # project-file keys that would widen
    memory: bool = True                                            # read memory/MEMORY.md at run start
    skills_propose: bool = False   # [skills] propose (default true when cuse.toml is read; a bare Config() never calls a model)
    skill_hubs: list[str] = field(default_factory=list)   # [skills] hubs: https git URLs or local folders
    pricing: dict = field(default_factory=dict)    # [pricing."<model>"]: the price calendar (pricing.py)
    browser: dict = field(default_factory=dict)                    # how the browser is reached
    hooks: list[dict] = field(default_factory=list)                # [[hooks]] as read; cuse.hooks checks them
    mcp: dict[str, dict] = field(default_factory=dict)             # [mcp.<name>] as read; cuse.mcp checks them
    control: dict = field(default_factory=dict)       # [control] use (control_program.py); home file only
    monitor: dict = field(default_factory=dict)       # [monitor] use, access, program (monitor.py): watch-mon's tools; home file only
    # Servers a trusted plugin brought in: {name: the entry's canonical text}. Set only by
    # plugins.apply, never read from a file; a remote one of these needs no second yes (mcp.remote_state).
    mcp_plugin: dict[str, str] = field(default_factory=dict)
    profiles: dict[str, dict] = field(default_factory=dict)        # [profiles."pattern"]: llm.profile reads them
    sandbox: dict = field(default_factory=lambda: {"shell": SANDBOX_SHELL})  # [sandbox]: shell = "on" | "off" | "docker"
    review: dict = field(default_factory=lambda: {"fork": True})   # [review]: fork = false keeps the fresh reviewer
    effort: dict[str, str] = field(default_factory=dict)          # role -> off|low|medium|high (conversation.md 3)
    # [screen] send = "window" | "never" (bridge.md 1): with "never" no screen image goes to a model.
    # passwords = "censored" | "uncensored": password fields are blacked out in pictures, or left as they are (no search, faster)
    screen: dict = field(default_factory=lambda: {"send": "window"})
    # [desktop] handover = "on" | "off", handover_key (core-next.md, C1): pause while the person
    # uses the PC; one key hands it back. A project file may only turn it on, never off.
    desktop: dict = field(default_factory=lambda: {"handover": "off", "handover_key": "alt+x", "browser_takeover": "ctrl+alt+pause"})
    # [island] use = "on", the default, | "off" (island.md): the island at the top of the screen while a task runs, and Alt+X.
    island: dict = field(default_factory=lambda: {"use": "on"})
    # Chosen for this one task (island.md, 4): True works out of sight and sends no real input, False works on the
    # screen with the real pointer and keys first, None (not chosen) is as the settings say. Never read from a file.
    headless: bool | None = None
    # [driver] jev = "off" | "exec" | "co" (speed-screen.md 13): Jev as part of the driver; off by default.
    # [driver] allowed = ["provider:model", "provider:*", "*"]: models a cuse_run_start caller may name
    # beside the ones in [models] (mcp_server.driver_refused, FF-049); home file only.
    driver: dict = field(default_factory=lambda: {"jev": "off"})
    # What the working folder's .cuse/cuse.toml would run (docs/designs/platform.md, section 0).
    # Trusted content only, and kept apart from `hooks` and `mcp`: whoever runs it must run it
    # inside the sandbox. `untrusted` is what waits for the person: {kind, status, commands, value}.
    project_hooks: list[dict] = field(default_factory=list)
    project_mcp: dict[str, dict] = field(default_factory=dict)
    untrusted: list[dict] = field(default_factory=list)
    profile: dict = field(default_factory=dict)                    # the run profile applied: {name, sha256, level, path}
    # [manifest] (computer-use-next.md 8): a reviewed capability ceiling fixed for the run, or None
    # for today's behaviour. cuse.gate.manifest_from reads it; the gate refuses what lies outside.
    manifest: dict | None = None
    # CUSE_POLICY names another file; agent/policy.py reads the same one (free-mode.md, review N3).
    policy_path: Path = field(default_factory=lambda: override_file("CUSE_POLICY", ROOT / "policy.toml"))
    root: Path = ROOT
    # [ui] layout: the app's saved panel layout as JSON text (app-v4.md, job 5); None when unset.
    ui_layout: str | None = None
    # [[remote]] (remote-machines.md): machines the agent may reach over SSH, {name: entry}, and
    # what was left out of the file and why. Only the home file lists them.
    remote: dict[str, dict] = field(default_factory=dict)
    remote_problems: list[str] = field(default_factory=list)
    adaptive: dict = field(default_factory=dict)  # home only, all switches default off

    def choose_headless(self, headless: bool | None) -> None:
        """The person's choice for this task (island.md, 4), over the browser and desktop settings."""
        self.headless = headless
        if headless:
            self.browser = {**(self.browser or {}), "use": "headless"}
        elif headless is False:
            if (self.browser or {}).get("use") == "headless":
                self.browser = {**self.browser, "use": "own"}
            self.desktop = {**(self.desktop or {}), "own": "off"}

    def chain(self, role: str) -> list[str]:
        """The models of a role, in the order they are tried."""
        return list(self.models.get(role) or self.models.get("driver") or [])

    def limit(self, name: str):
        """[limits] `name` through the catalogue (cuse/limits.py): floors and ceilings applied,
        0 for an off limit set to 0. A whole number for whole-number limits."""
        from . import limits as catalogue
        return catalogue.value(self, name)

    def limit_by(self) -> str:
        """[limits] limit_by: "cost" (default), "tokens" or "both" (whichever is hit first);
        "cost" and "both" need [limits] cost (USD) above 0, else tokens."""
        by = str(self.limits.get("limit_by", DEFAULT_LIMIT_BY)).lower()
        return by if by in ("cost", "both") and self.cost_cap() > 0 else "tokens"

    def cost_cap(self) -> float:
        """[limits] cost: the most a run may spend, in USD; 2.00 when unset, 0 when written as 0."""
        try:
            return max(0.0, float(self.limits.get("cost", DEFAULT_COST)))
        except (TypeError, ValueError):
            return 0.0

    def tool_loading(self) -> str:
        """[limits] tool_loading: "auto" (default), "lazy" or "all" (local-harness.md section 3)."""
        value = str(self.limits.get("tool_loading", "auto")).lower()
        return value if value in ("auto", "lazy", "all") else "auto"

    def effort_of(self, role: str) -> str | None:
        """[models.<role>] effort: "off" | "low" | "medium" | "high", or None for the
        provider's own default (nothing written, or "default")."""
        value = str((getattr(self, "effort", None) or {}).get(role) or "").lower()
        return value if value in EFFORTS else None

    def driver_provider(self) -> dict:
        """The settings of the provider of the driver chain's first model ({} if none)."""
        chain = self.chain("driver")
        return dict(self.providers.get(chain[0].split(":", 1)[0]) or {}) if chain else {}


def load(path: Path | None = None, workdir: Path | None = None) -> Config:
    """The home cuse.toml; then, with `workdir`, <workdir>/.cuse/cuse.toml, which may only narrow."""
    cfg = _load_home(path)
    try:
        from . import plugins
        cfg.ignored.extend(plugins.apply(cfg))
    except Exception as e:  # noqa: BLE001  (a broken plugin store must not stop cuse)
        cfg.ignored.append(f"plugins ({type(e).__name__}: {e})")
    project = Path(workdir) / PROJECT_FILE if workdir else None
    if project and project.is_file():
        try:
            data = tomllib.loads(project.read_text(encoding="utf-8"))
            _project_trust(cfg, data, Path(workdir))
            narrow(cfg, data)
        except (OSError, ValueError) as e:
            cfg.ignored.append(f"the whole file ({type(e).__name__})")
    return cfg


def _project_trust(cfg: Config, data: dict, workdir: Path) -> None:
    """Take [[hooks]] and [mcp.*] out of a project file's `data`. What the person has trusted, to
    the character, goes to cfg.project_hooks / cfg.project_mcp; the rest waits in cfg.untrusted."""
    from . import policy, trust
    try:
        _, locks = policy.read_org()
    except policy.PolicyError:
        locks = {"project_trust": False}            # a broken organization file trusts nothing
    for key, kind, shape in (("hooks", "project-hooks", list), ("mcp", "project-mcp", dict)):
        value = data.pop(key, None)
        if not value:
            continue
        try:
            state = trust.status(cfg.root, workdir, kind, value, locks) if isinstance(value, shape) else "changed"
        except ValueError:
            state = "changed"
        if state == "trusted":
            if kind == "project-hooks":
                cfg.project_hooks = [dict(h) for h in value if isinstance(h, dict)]
            else:
                cfg.project_mcp = {k: dict(v) for k, v in value.items() if isinstance(v, dict)}
        else:
            cfg.untrusted.append({"kind": kind, "status": state, "value": value,
                                  "commands": trust.commands(kind, value)})


def untrusted_line(cfg: Config) -> str:
    """One line at run start on what the project file carries that is off, and why."""
    said = {"new": "not trusted yet", "changed": "changed since you trusted it",
            "locked": "not allowed by your organization"}
    parts = [f"{u['kind'].removeprefix('project-')} ({said.get(u['status'], u['status'])})"
             for u in getattr(cfg, "untrusted", None) or []]
    if not parts:
        return ""
    return f"{PROJECT_FILE.as_posix()} has content that is off: " + "; ".join(parts) + ". `cuse trust` shows it."


def narrow(cfg: Config, data: dict) -> None:
    """Apply a project file (content from the working folder, so never trusted to widen): it may
    remove tool sets, pick a stricter mode, lower limits, turn memory off and add deny and ask
    rules. Every other key, and any value that would widen, is left out and named in cfg.ignored."""
    for key, value in data.items():
        if key == "toolsets" and isinstance(value, list):
            cfg.ignored += [f"toolsets {v!r} (not on in the home file)" for v in value if v not in cfg.toolsets]
            cfg.toolsets = [t for t in cfg.toolsets if t in value or t == "core"]
        elif key == "mode" and value in MODES and MODES.index(value) <= MODES.index(cfg.mode if cfg.mode in MODES else "ask"):
            cfg.mode = cfg.project_mode = value         # project_mode: the widest a going run may be set to
        elif key == "limits" and isinstance(value, dict):
            for name, n in value.items():
                if name in DEFAULT_LIMITS and isinstance(n, int) and not isinstance(n, bool) and n > 0 and (cfg.limit(name) == 0 or n <= cfg.limit(name)):
                    cfg.limits[name] = n
                else:
                    cfg.ignored.append(f"limits.{name} = {n!r}")
        elif key == "memory" and value is False:
            cfg.memory = False
        elif key == "desktop" and isinstance(value, dict) and set(value) == {"handover"} and value["handover"] == "on":
            cfg.desktop = {**(getattr(cfg, "desktop", None) or {}), "handover": "on"}      # only ever safer
        elif key == "screen" and isinstance(value, dict) and value and all((k, v) in (("send", "never"), ("passwords", "censored")) for k, v in value.items()):
            cfg.screen = {**(getattr(cfg, "screen", None) or {}), **value}      # only ever narrower
        elif key == "harness" and isinstance(value, dict):
            for verdict, rules in value.items():
                if verdict in ("deny", "ask") and isinstance(rules, list):
                    cfg.extra_rules.setdefault(verdict, []).extend(str(r) for r in rules)
                else:
                    cfg.ignored.append(f"harness.{verdict}")
        elif key in ("hooks", "mcp", "models", "providers", "profiles") and isinstance(value, dict):
            cfg.ignored += [f"{key}.{name}" for name in value] or [key]
        else:
            cfg.ignored.append(f"{key} = {value!r}" if isinstance(value, (str, int, bool)) else key)


REMOTE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
REMOTE_KEYS = ("name", "host", "user", "port", "identity", "known_hosts", "note")


def remote_hosts(value) -> tuple[dict[str, dict], list[str]]:
    """[[remote]] entries -> ({name: entry}, problems). An entry needs a name (letters, digits,
    . _ -) and a host; a name used twice keeps the first. Unknown keys are dropped and named.
    A host or user that starts with "-" is refused, so it can never become an ssh option."""
    out: dict[str, dict] = {}
    problems: list[str] = []
    if value is None:
        return out, problems
    entries = value if isinstance(value, list) else [value]
    for n, raw in enumerate(entries, 1):
        if not isinstance(raw, dict):
            problems.append(f"remote entry {n} is not a table")
            continue
        name, host = str(raw.get("name") or "").strip(), str(raw.get("host") or "").strip()
        user = str(raw.get("user") or "").strip()
        if not REMOTE_NAME.match(name):
            problems.append(f"remote entry {n} has no usable name (letters, digits, . _ -)")
            continue
        if not host or host.startswith("-") or user.startswith("-") or any(c.isspace() for c in host + user):
            problems.append(f"remote {name!r} has no usable host or user")
            continue
        if name in out:
            problems.append(f"remote {name!r} is listed twice; the first is kept")
            continue
        port = raw.get("port")
        if port is not None and not (isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536):
            problems.append(f"remote {name!r} has a port that is not a number from 1 to 65535")
            continue
        extra = sorted(set(raw) - set(REMOTE_KEYS))
        if extra:
            problems.append(f"remote {name!r}: unknown keys left out: {', '.join(extra)}")
        entry = {"name": name, "host": host}
        if user:
            entry["user"] = user
        if port is not None:
            entry["port"] = port
        for key in ("identity", "known_hosts", "note"):
            if str(raw.get(key) or "").strip():
                entry[key] = str(raw[key]).strip()
        out[name] = entry
    return out, problems


def ignored_line(cfg: Config) -> str:
    """The one line said at run start when the project file tried to widen anything."""
    ignored = getattr(cfg, "ignored", None)
    if not ignored:
        return ""
    return f"{PROJECT_FILE.as_posix()} may only narrow the home settings; ignored: " + "; ".join(ignored)


def home_file() -> Path:
    """The home cuse.toml this cuse reads (an allowed CUSE_CONFIG override, else <home>/cuse.toml).
    One place, so what /mode yolo writes is what the loader reads (yolo-mode.md)."""
    return Path(override_file("CUSE_CONFIG", ROOT / "cuse.toml"))


def _load_home(path: Path | None = None) -> Config:
    path = Path(path or home_file())
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    cfg = Config()
    adaptive = data.get("adaptive")
    if isinstance(adaptive, dict):
        cfg.adaptive = {k: True for k in ("routing", "procedures", "strategies", "verification")
                        if adaptive.get(k) is True}
        preferred = adaptive.get("prefer")
        if isinstance(preferred, list):
            cfg.adaptive["prefer"] = [x for x in preferred[:32] if isinstance(x, str)]
    cfg.models = {role: list(spec.get("chain", [])) for role, spec in (data.get("models") or {}).items()}
    cfg.effort = {role: str(spec["effort"]).lower() for role, spec in (data.get("models") or {}).items()
                  if isinstance(spec, dict) and str(spec.get("effort") or "").lower() in EFFORTS}
    cfg.providers = dict(data.get("providers") or {})
    if data.get("manifest") is not None:
        from .gate import manifest_from
        try:
            cfg.manifest = manifest_from(data["manifest"])
        except ValueError as e:
            # A ceiling that cannot be read is not dropped: everything but the core tools is refused.
            cfg.manifest = {"problem": f"cuse.toml's [manifest] cannot be read ({e})", "input": "background",
                            "toolsets": []}
    for name, spec in BUILTIN_PROVIDERS.items():      # a cuse.toml written before a provider existed
        cfg.providers.setdefault(name, dict(spec))   # still offers it; the file's own entry wins
    keylock.hold(p.get("key_env") for p in cfg.providers.values() if isinstance(p, dict))
    from .limits import flatten
    cfg.limits.update(flatten(data.get("limits")) if isinstance(data.get("limits"), dict) else {})
    for name, table in OLD_LIMIT_DEFAULTS.items():    # old app-written defaults -> new defaults (24 Nov)
        value = cfg.limits.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value in table:
            cfg.limits[name] = table[value]
    try:                                              # free mode lifts the run budgets (free-mode.md)
        from . import policy
        policy.migrate(cfg.policy_path)               # once: old [approval] default lines stop pinning
        if policy.settings(cfg.policy_path).free:
            written = flatten(data.get("limits")) if isinstance(data.get("limits"), dict) else {}
            for name in FREE_LIMITS:
                if name not in written:
                    cfg.limits[name] = 0
    except Exception:  # noqa: BLE001  (an unreadable policy keeps the limits)
        pass
    cfg.toolsets = list(data.get("toolsets", DEFAULT_TOOLSETS))
    cfg.mode = data.get("mode", "ask")
    cfg.yolo = data.get("yolo") is True and cfg.mode == "goal"     # yolo-mode.md: never from a project file
    cfg.memory = bool(data.get("memory", True))
    skills_cfg = data.get("skills") or {}
    cfg.skills_propose = bool(skills_cfg.get("propose", True)) if isinstance(skills_cfg, dict) else True
    hubs = skills_cfg.get("hubs") if isinstance(skills_cfg, dict) else None
    cfg.skill_hubs = [h for h in hubs if isinstance(h, str) and h.strip()] if isinstance(hubs, list) else []
    cfg.browser = dict(data.get("browser") or {})
    pricing = data.get("pricing")
    cfg.pricing = {m: dict(v) for m, v in pricing.items() if isinstance(v, dict)} if isinstance(pricing, dict) else {}
    ui = data.get("ui")
    cfg.ui_layout = ui.get("layout") if isinstance(ui, dict) and isinstance(ui.get("layout"), str) else None
    hooks = data.get("hooks") or []
    cfg.hooks = list(hooks) if isinstance(hooks, list) else [hooks]     # a bad shape is reported at run start
    mcp = data.get("mcp") or {}
    cfg.mcp = dict(mcp) if isinstance(mcp, dict) else {}
    cfg.control = {"use": control_program.use(data.get("control"))}
    cfg.monitor = dict(data["monitor"]) if isinstance(data.get("monitor"), dict) else {}
    watch = monitor.entry(cfg.monitor)
    if watch:
        cfg.mcp.setdefault(monitor.NAME, watch)     # a person's own [mcp.monitor] wins
    cfg.remote, cfg.remote_problems = remote_hosts(data.get("remote"))
    profiles = data.get("profiles") or {}
    cfg.profiles = {k: dict(v) for k, v in profiles.items() if isinstance(v, dict)} if isinstance(profiles, dict) else {}
    sandbox = data.get("sandbox") or {}
    cfg.sandbox = {"shell": SANDBOX_SHELL, **(dict(sandbox) if isinstance(sandbox, dict) else {})}
    rv = data.get("review") or {}
    cfg.review = {"fork": True, **(dict(rv) if isinstance(rv, dict) else {})}
    screen = data.get("screen") or {}
    cfg.screen = {"send": "window", **(dict(screen) if isinstance(screen, dict) else {})}
    desktop = data.get("desktop") or {}
    cfg.desktop = {"handover": "off", "handover_key": "alt+x", "browser_takeover": "ctrl+alt+pause", **control_program.chosen(cfg.control),
                   **(dict(desktop) if isinstance(desktop, dict) else {})}
    shown = data.get("island") or {}
    cfg.island = {"use": "on", **(dict(shown) if isinstance(shown, dict) else {})}
    drv = data.get("driver") or {}
    cfg.driver = {"jev": "off", **(dict(drv) if isinstance(drv, dict) else {})}
    return cfg
