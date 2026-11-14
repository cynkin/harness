"""cuse.toml: which model plays which role, the providers, and the run limits."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

DEFAULT_LIMITS = {
    "steps": 60, "seconds": 900, "tokens": 2_000_000,
    "result_chars": 6000, "context_tokens": 60_000, "approval_seconds": 300,
}
DEFAULT_TOOLSETS = ["core", "browser", "app", "shell", "files", "web", "system", "agents", "memory"]


@dataclass
class Config:
    models: dict[str, list[str]] = field(default_factory=dict)     # role -> ["provider:model", ...]
    providers: dict[str, dict] = field(default_factory=dict)       # name -> {url, key_env, kind, ...}
    limits: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_LIMITS))
    toolsets: list[str] = field(default_factory=lambda: list(DEFAULT_TOOLSETS))
    mode: str = "ask"                                              # ask | goal | plan
    memory: bool = True                                            # read memory/MEMORY.md at run start
    browser: dict = field(default_factory=dict)                    # how the browser is reached
    policy_path: Path = ROOT / "policy.toml"
    root: Path = ROOT

    def chain(self, role: str) -> list[str]:
        """The models of a role, in the order they are tried."""
        return list(self.models.get(role) or self.models.get("driver") or [])

    def limit(self, name: str) -> int:
        return int(self.limits.get(name, DEFAULT_LIMITS[name]))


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
    return cfg
