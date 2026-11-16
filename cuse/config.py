"""cuse.toml: which model plays which role, the providers, and the run limits."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

CODE = Path(__file__).resolve().parents[1]     # where the package lives


def home() -> Path:
    """The folder that holds cuse.toml, policy.toml, keys.dat, runs/, memory/ and skills/.

    CUSE_HOME when set; a git checkout with its cuse.toml keeps using the repo; an installed
    copy uses %APPDATA%\\cuse (the desktop app writes its defaults there on first use)."""
    if os.getenv("CUSE_HOME"):
        return Path(os.environ["CUSE_HOME"]).expanduser().resolve()
    if (CODE / "cuse.toml").exists() and (CODE / ".git").exists():
        return CODE
    base = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "cuse"


ROOT = home()                                   # every path below resolves from the home
load_dotenv(ROOT / ".env")

DEFAULT_LIMITS = {
    "steps": 60, "seconds": 900, "tokens": 2_000_000,
    "result_chars": 6000, "context_tokens": 60_000, "approval_seconds": 300,
    "step_tokens": 4000,
}
DEFAULT_TOOLSETS = ["core", "browser", "app", "shell", "files", "web", "system", "agents", "memory", "mcp"]


@dataclass
class Config:
    models: dict[str, list[str]] = field(default_factory=dict)     # role -> ["provider:model", ...]
    providers: dict[str, dict] = field(default_factory=dict)       # name -> {url, key_env, kind, ...}
    limits: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_LIMITS))
    toolsets: list[str] = field(default_factory=lambda: list(DEFAULT_TOOLSETS))
    mode: str = "ask"                                              # ask | goal | plan
    memory: bool = True                                            # read memory/MEMORY.md at run start
    browser: dict = field(default_factory=dict)                    # how the browser is reached
    hooks: list[dict] = field(default_factory=list)                # [[hooks]] as read; cuse.hooks checks them
    mcp: dict[str, dict] = field(default_factory=dict)             # [mcp.<name>] as read; cuse.mcp checks them
    profiles: dict[str, dict] = field(default_factory=dict)        # [profiles."pattern"]: llm.profile reads them
    policy_path: Path = ROOT / "policy.toml"
    root: Path = ROOT

    def chain(self, role: str) -> list[str]:
        """The models of a role, in the order they are tried."""
        return list(self.models.get(role) or self.models.get("driver") or [])

    def limit(self, name: str) -> int:
        return int(self.limits.get(name, DEFAULT_LIMITS[name]))

    def driver_provider(self) -> dict:
        """The settings of the provider of the driver chain's first model ({} if none)."""
        chain = self.chain("driver")
        return dict(self.providers.get(chain[0].split(":", 1)[0]) or {}) if chain else {}


def load(path: Path | None = None) -> Config:
    path = Path(path or os.getenv("CUSE_CONFIG") or ROOT / "cuse.toml")
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    cfg = Config()
    cfg.models = {role: list(spec.get("chain", [])) for role, spec in (data.get("models") or {}).items()}
    cfg.providers = dict(data.get("providers") or {})
    cfg.limits.update(data.get("limits") or {})
    cfg.toolsets = list(data.get("toolsets", DEFAULT_TOOLSETS))
    cfg.mode = data.get("mode", "ask")
    cfg.memory = bool(data.get("memory", True))
    cfg.browser = dict(data.get("browser") or {})
    hooks = data.get("hooks") or []
    cfg.hooks = list(hooks) if isinstance(hooks, list) else [hooks]     # a bad shape is reported at run start
    mcp = data.get("mcp") or {}
    cfg.mcp = dict(mcp) if isinstance(mcp, dict) else {}
    profiles = data.get("profiles") or {}
    cfg.profiles = {k: dict(v) for k, v in profiles.items() if isinstance(v, dict)} if isinstance(profiles, dict) else {}
    return cfg
