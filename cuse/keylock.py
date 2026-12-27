"""The key lock (docs/designs/key-lock.md): a run never touches the API keys.

1. `hold` moves the key variables out of `os.environ`, so no child process (a run's shell, an app
   it opens, a nested cuse) inherits them; `env_key` reads them for cuse itself.
2. `check` lets a key go only to its built-in address or one the person tied it to (key-ties.json).
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

# Variables a provider may not name as its key: holding them would break every child process.
SYSTEM_VARS = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "HOME", "USERPROFILE",
               "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "SYSTEMDRIVE", "USERNAME",
               "COMPUTERNAME", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "LANG", "SHELL", "USER", "PWD",
               "CUSE_HOME", "CUSE_CONFIG", "CUSE_POLICY"}
# Built-in providers whose key variable is not <PROVIDER>_API_KEY (Models.dev's names).
EXTRA_VARS = {"google": ("GEMINI_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY", "GOOGLE_API_KEY"),
              "togetherai": ("TOGETHER_API_KEY",), "fireworks-ai": ("FIREWORKS_API_KEY",),
              "jev": ("TYPESAFE_API_KEY",)}
_HELD: dict[str, str] = {}


class KeyLocked(Exception):
    """The key is not sent: the address is not the one it is tied to."""


def builtin_vars() -> dict[str, str]:
    """Key variable -> built-in provider."""
    out = {}
    for pid in builtin_origins():
        out[var_name(pid)] = pid
        for var in EXTRA_VARS.get(pid, ()):
            out[var] = pid
    return out


def hold(names=()) -> None:
    """Move cuse's model keys out of the environment into this process: the built-in providers'
    variables and every provider's key_env (not other programs' keys: a run's own tools may need
    those). Called when cuse.config loads and again with cuse.toml's names."""
    wanted = {str(n).upper() for n in names if n} | set(builtin_vars())
    wanted -= SYSTEM_VARS
    for name in list(os.environ):
        if name.upper() in wanted:
            value = os.environ.pop(name)
            if value:
                _HELD[name] = value


def env_key(name: str) -> str | None:
    """A key from the environment: set now (a test, or the person), else held at start."""
    if not name:
        return None
    return os.environ.get(name) or _HELD.get(name) or None


def origin(url: str) -> str:
    """`scheme://host[:port]`, lower case, the default port left out."""
    parts = urlsplit(str(url or "").strip())
    host = (parts.hostname or "").lower()
    if not parts.scheme or not host:
        return ""
    port = parts.port
    default = {"https": 443, "http": 80}.get(parts.scheme.lower())
    return f"{parts.scheme.lower()}://{host}" + (f":{port}" if port and port != default else "")


def builtin_origins() -> dict[str, str]:
    """Provider name -> its built-in address, from constants in the code (never from cuse.toml or
    the downloaded catalog, which a run could change)."""
    from .catalog import KNOWN_URLS
    from .config import BUILTIN_PROVIDERS
    out = {pid: origin(url) for pid, url in KNOWN_URLS.items()}
    out.update({pid: origin(p.get("url", "")) for pid, p in BUILTIN_PROVIDERS.items()})
    return {k: v for k, v in out.items() if v}


def var_name(provider: str) -> str:
    return f"{provider.upper().replace('-', '_').replace('.', '_')}_API_KEY"


def builtin_for(source: str) -> set[str]:
    """The built-in addresses of a key: `source` is a provider name (a stored key) or `$VAR`."""
    builtins = builtin_origins()
    if not source.startswith("$"):
        return {builtins[source]} if source in builtins else set()
    pid = builtin_vars().get(source[1:].upper())
    return {builtins[pid]} if pid else set()


def allowed(source: str, root=None) -> set[str]:
    """Where the key may go: its built-in address and the one the person recorded."""
    from .app import store
    found = builtin_for(source)
    try:
        tied = store.tied_origin(source, root)
    except Exception:
        tied = None
    if tied:
        found.add(tied)
    return found


def check(spec: str, provider: str, source: str, url: str, root=None) -> None:
    """Raise KeyLocked unless the key from `source` may go to `url`."""
    where = origin(url)
    ok = allowed(source, root)
    if where and where in ok:
        return
    tied = ", ".join(sorted(ok)) or "no address yet"
    raise KeyLocked(f"{spec}: its key is tied to {tied}; this provider points at {where or url!r}. "
                    f'If you set that address yourself, run "cuse key allow {provider}" in a terminal.')


def tie_on_save(provider: str, url: str | None, root=None) -> None:
    """Saving a key ties it to the provider's address; a built-in provider only ever to its own."""
    from .app import store
    builtins = builtin_origins()
    where = builtins.get(provider) or ("" if "{" in str(url or "") else origin(url or ""))
    if where:
        store.tie(provider, where, root)
