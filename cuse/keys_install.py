"""Install, uninstall and status of the key service (docs/designs/key-broker.md, section 4).

    cuse keys install | uninstall | status        and        cuse key set | allow | delete

Everything that decides something is a pure function: `plan`, `plan_text`, `paths_for`,
`strip_env_lines`, `copy_list`, `commands`, `migrate`, `run_migration`, the elevated-client check
(`accept_elevated`). The Win32 parts (ShellExecute "runas", the result pipe, token elevation) are
ctypes at the bottom and are exercised only by the live install.

How a change reaches the service: the service accepts `set`, `allow`, `delete` and `export` only
from a process whose token is elevated (the UAC click). So the terminal process, which is not,
starts an elevated copy of this module with ShellExecute "runas" and talks to it over a pipe with
a random name:
  * install / uninstall: the elevated child does the work and sends progress and one result frame.
    No key ever crosses that pipe.
  * a single change (`change`): the PARENT sends the one frame (it may hold a key the person typed)
    after checking that the client on the pipe has an elevated token; the child forwards it to the
    service and sends the answer back.
Nothing here prints, logs or keeps a key. The parent never decrypts anything and never reads a
.env value; only the elevated step does, and only for the names in the plan it was started with
(its digest is passed on the command line, so a plan changed in between is refused).
"""
from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import keybroker
from .replacing import replace
from cuse_keys.wire import read_frame, write_frame

SERVICE = "cuse-keys"
ACCOUNT = r"NT SERVICE\cuse-keys"
ADMINS = "*S-1-5-32-544"                      # the Administrators group, as the owner of both folders
PACKAGES = ("requests", "certifi", "urllib3", "idna", "charset_normalizer")
MEDIA_PATHS = ("/v1/tools/tts", "/v1/tools/asr", "/v1/tools/ocr")   # the paths cuse/tools/media.py calls
MEDIA_HOST = "api.deepseek.com"              # media.HOST: the provider whose URL has this host has media
CHANGES = ("set", "allow", "delete")           # what `change` and the elevated change step take: never "export"
BOM = bytes([0xEF, 0xBB, 0xBF])
UAC_WAIT = 120                               # seconds the person has to answer the Windows prompt
INSTALL_WAIT = 900                           # seconds the elevated install may go without a word
CHANGE_WAIT = 60


class InstallError(Exception):
    """A step failed; the message is safe to show (never a key)."""


# ---------------------------------------------------------------- where things live

def program_files_dir() -> Path:
    """The service's program folder, from the known-folder API (never from the environment, which a
    same-user process could have changed before this ran elevated)."""
    from cuse_keys.service import program_files_dir as _program_files_dir
    return own_folder(_program_files_dir())


def data_dir() -> Path:
    from cuse_keys.service import data_dir as _data_dir
    return own_folder(_data_dir())


def own_folder(path) -> Path:
    """Every folder install takes over (ownership, a replaced ACL) and uninstall deletes must be the
    service's own: absolute, named cuse-keys, below a folder that is itself below a drive. Anything
    else (Program Files itself, a drive, a relative path) stops here, before any elevated step."""
    p = Path(path)
    if not p.is_absolute() or p.name.lower() != SERVICE or len(p.parts) < 3 or ".." in p.parts:
        raise InstallError(f"{p} is not the key service's own folder; nothing was changed")
    return p


# ---------------------------------------------------------------- paths per provider

def _is_ollama(spec: dict) -> bool:
    return (spec or {}).get("kind") == "ollama" or ":11434" in str((spec or {}).get("url") or "")


def kind_of(spec: dict) -> str:
    return "ollama" if _is_ollama(spec) else "openai"


def paths_for(spec: dict) -> list[str]:
    """The request paths cuse uses for a provider (the vault's path list): its URL's base path plus
    `/chat/completions` and `/models`; for ollama `/api/chat` and `/api/tags` (no base); for Jev
    its URL's own path, which is the whole call (docs.typesafe.ai/api/system-one); for the
    provider media.py uses, media's own paths exactly as `_call` builds them (the URL with a
    trailing /v1 taken off, then the path constant)."""
    spec = spec or {}
    if _is_ollama(spec):
        return ["/api/chat", "/api/tags"]
    url = str(spec.get("url") or "")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return []
    base = parts.path.rstrip("/")
    if spec.get("kind") == "jev":
        return [base] if base else []
    out = [base + "/chat/completions", base + "/models"]
    if host == MEDIA_HOST:
        stripped = re.sub(r"/v1$", "", base)
        out += [stripped + p for p in MEDIA_PATHS]
    seen, unique = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    return unique


# ---------------------------------------------------------------- .env lines (names only)

_ASSIGN = re.compile(rb"^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_.\-]*)[ \t]*=")


def _quote_state(rest: bytes, open_quote: bytes | None = None) -> bytes | None:
    """After the text `rest` (what follows `=`, or a continuation line), the quote still open, if any."""
    if open_quote is None:
        rest = rest.lstrip(b" \t")
        if rest[:1] not in (b'"', b"'"):
            return None
        open_quote, rest = rest[:1], rest[1:]
    i = 0
    while i < len(rest):
        c = rest[i:i + 1]
        if c == b"\\" and open_quote == b'"':
            i += 2
            continue
        if c == open_quote:
            return None
        i += 1
    return open_quote


def env_lines(data: bytes):
    """(name or None, line) for each line of a .env file; a name's line includes any continuation
    lines of a quoted multi-line value. Names only: nothing here reads a value."""
    lines = data.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        line = lines[i]
        skip = len(BOM) if i == 0 and line.startswith(BOM) else 0     # a UTF-8 BOM stays in the line's bytes
        m = _ASSIGN.match(line[skip:])
        if not m:
            yield None, line
            i += 1
            continue
        block = [line]
        q = _quote_state(line[skip + m.end():])
        j = i
        while q is not None and j + 1 < len(lines):
            j += 1
            block.append(lines[j])
            q = _quote_state(lines[j], q)
        if q is not None:                           # the quote never closes: only this line is the value's, the rest are other lines
            block, j = [line], i
        yield m.group(1).decode("ascii"), b"".join(block)
        i = j + 1


def env_names(data: bytes) -> list[str]:
    return [n for n, _ in env_lines(data) if n]


def strip_env_lines(data: bytes, names) -> bytes:
    """`data` without the lines that assign any of `names` (case-insensitive, whole names only, an
    `export ` prefix allowed). Every other byte stays: line endings, order, comments, a missing
    trailing newline."""
    wanted = {str(n).upper() for n in names}
    return b"".join(line for name, line in env_lines(data) if not (name and name.upper() in wanted))


def env_values(data: bytes, names) -> dict[str, str]:
    """Only the values of `names` (upper-cased keys), parsed the way cuse's own load_dotenv does.
    Called only in the elevated step."""
    from dotenv import dotenv_values
    wanted = {str(n).upper() for n in names}
    got = dotenv_values(stream=io.StringIO(data.decode("utf-8-sig")))
    return {k.upper(): v for k, v in got.items() if k.upper() in wanted and v}


def safe_strip(old: bytes, names) -> tuple[bytes | None, list[str]]:
    """(new bytes, []) when `old` without the lines of `names` still holds every other name and every
    other parsed value exactly as before; else (None, the names to remove by hand). Reads values only
    to compare them, in memory, and never keeps or shows one."""
    from dotenv import dotenv_values
    wanted = {str(n).upper() for n in names}
    removed = sorted({n for n in env_names(old) if n.upper() in wanted})
    new = strip_env_lines(old, names)
    try:
        want_names = set(env_names(old)) - set(removed)
        ok = set(env_names(new)) == want_names

        def parsed(data: bytes) -> dict:
            got = dotenv_values(stream=io.StringIO(data.decode("utf-8-sig")))
            return {k: v for k, v in got.items() if k.upper() not in wanted}
        ok = ok and parsed(new) == parsed(old)
    except Exception:                               # noqa: BLE001  (a value could not be parsed: do not guess)
        ok = False
    return (new, []) if ok else (None, removed or sorted(wanted))


def env_file_names(root) -> list[str]:
    try:
        return env_names(Path(root, ".env").read_bytes())
    except OSError:
        return []


# ---------------------------------------------------------------- the plan

@dataclasses.dataclass
class Item:
    provider: str
    kind: str
    origins: list
    paths: list
    from_store: bool
    env_vars: list


@dataclasses.dataclass
class Plan:
    root: str
    items: list
    env_names: list                 # the .env names that go (those of moved providers)
    skipped: list                   # (what, why)
    kept_stored: list               # keys.dat names that are not model providers (MCP servers): they stay
    env_only: list = dataclasses.field(default_factory=list)   # key variables in the Windows environment, not in .env
    local: list = dataclasses.field(default_factory=list)      # Items tied to a local or plain-http address (moved only after their own yes)
    local_ok: bool = False                                     # the owner said yes to moving `local`: they are in `items` too

    @property
    def stored_moved(self) -> list:
        return [i.provider for i in self.items if i.from_store]


def _stored_names(root) -> list[str]:
    """Names of the stored keys. keys.dat is one DPAPI blob, so reading the names reads the file as
    the owner; the values are dropped at once and never leave this function."""
    from .app import store
    return sorted(k for k, v in store._read_keys(Path(root)).items() if v)


def env_only_names(cfg, root, *, environ=None, names_in_env=None, builtin_vars=None) -> list[str]:
    """Names (never values) of cuse model-key variables that are set in the process environment (setx,
    System Properties) and are not lines of .env: the key service cannot move those."""
    from . import keylock
    environ = os.environ if environ is None else environ
    bvars = (builtin_vars or keylock.builtin_vars)()
    known = {n.upper() for n in bvars}
    for spec in (getattr(cfg, "providers", None) or {}).values():
        if isinstance(spec, dict) and spec.get("key_env"):
            known.add(str(spec["key_env"]).upper())
    known -= set(keylock.SYSTEM_VARS)
    in_env = {n.upper() for n in (names_in_env or env_file_names)(Path(root))}
    return sorted(k for k in environ if k.upper() in known and k.upper() not in in_env and environ.get(k))


def env_only_lines(names) -> list[str]:
    return [f"{n} is in your Windows environment, not .env: the key service cannot move it; a run's code could "
            f'read it. Remove it with: setx {n} "" or System Properties.' for n in names]


def is_local(origin: str, resolve=None) -> bool:
    """A local or plain-http address (the owner, 8 Dec): whatever answers on it gets
    the key, and a run's code can take a local port while the real program is down. http, localhost
    and *.localhost, a loopback, private, shared (100.64/10) or link-local address, or a bare name with
    no dot. With `resolve` (a name -> addresses function), a name that resolves to any such address
    is local too (localtest.me, 127.0.0.1.nip.io); a name that does not resolve counts as local (asked, not guessed)."""
    import ipaddress
    parts = urlsplit(str(origin or ""))
    if parts.scheme.lower() != "https":
        return True
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(".localhost") or "." not in host and ":" not in host:
        return True
    try:
        return _local_ip(ipaddress.ip_address(host))
    except ValueError:
        pass
    if not resolve:
        return False
    try:
        found = list(resolve(host))
    except Exception:                               # noqa: BLE001
        found = []
    if not found:                                   # no answer (offline, a VPN-only name): ask, do not guess
        return True
    for a in found:
        try:
            if _local_ip(ipaddress.ip_address(str(a).split("%")[0])):
                return True
        except ValueError:
            continue
    return False


def _local_ip(ip) -> bool:
    import ipaddress
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    shared = ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified or ip.is_reserved or shared


def resolve_host(host: str) -> list[str]:
    """The addresses a name resolves to now (install only; tests pass their own)."""
    import socket
    return sorted({info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})


def plan(cfg, root=None, *, stored_names=None, names_in_env=None, builtin_origins=None, builtin_vars=None,
         tied=None, environ=None, local_ok: bool = False, resolve=None) -> Plan:
    """What an install would move, by name. Providers with a stored key or a key variable in .env,
    and for each its origins (the built-in address, and the ones the owner tied it to) and paths.
    A provider with any local origin (`is_local`) is in `local`, and in `items` only with `local_ok`."""
    from . import keylock
    from .app import store
    root = Path(root or cfg.root)
    builtins = (builtin_origins or keylock.builtin_origins)()
    bvars = (builtin_vars or keylock.builtin_vars)()
    tied = tied or (lambda source: store.tied_origin(source, root))
    stored = set((stored_names or _stored_names)(root))
    in_env = {n.upper(): n for n in (names_in_env or env_file_names)(root)}
    providers = dict(getattr(cfg, "providers", None) or {})
    items, skipped, used_vars, local = [], [], set(), []
    for name in sorted(providers):
        spec = providers[name] if isinstance(providers[name], dict) else {}
        env = str(spec.get("key_env") or "")
        names = ([env.upper()] if env else []) + sorted(v for v, p in bvars.items() if p == name and v != env.upper())
        names = [n for n in names if n not in keylock.SYSTEM_VARS]
        env_here = [in_env[n] for n in names if n in in_env]
        has_store = name in stored
        if not has_store and not env_here:
            continue
        if spec.get("kind") == "jev":
            skipped.append((name, "its key is not used for model calls through the key service; it stays where it is"))
            continue
        origins = []
        for where in [builtins.get(name), tied(name)] + [tied("$" + v) for v in env_here]:
            if where and where not in origins:
                origins.append(where)
        if not origins:
            skipped.append((name, f'no address it may be sent to (run "cuse key allow {name}" first); it stays where it is'))
            continue
        item = Item(name, kind_of(spec), origins, paths_for(spec), has_store, env_here)
        if any(is_local(o, resolve) for o in origins):
            local.append(item)
            if not local_ok:
                used_vars.update(v.upper() for v in env_here)   # not "of no provider": it is held back, by name
                skipped.append((name, f"tied to a local or plain-http address ({', '.join(o for o in origins if is_local(o, resolve))}); "
                                      "you said no to moving it; it stays where it is"))
                continue
        used_vars.update(v.upper() for v in env_here)
        items.append(item)
    moved_env = sorted({v for i in items for v in i.env_vars})
    for upper, actual in sorted(in_env.items()):
        if (upper in bvars or any(upper == str((s or {}).get("key_env") or "").upper() for s in providers.values()
                                  if isinstance(s, dict))) and upper not in used_vars and upper not in keylock.SYSTEM_VARS:
            skipped.append((actual, "a key variable of no provider that can move; it stays in .env"))
    kept = sorted(n for n in stored if n not in providers)
    skipped.extend((n, "not a model provider (an MCP server's key); it stays in keys.dat") for n in kept)
    only = env_only_names(cfg, root, environ=environ, names_in_env=names_in_env, builtin_vars=builtin_vars)
    return Plan(str(root), items, moved_env, skipped, kept, only, local, local_ok)


def without_local(p: Plan) -> Plan:
    """The plan that was shown, less its local-address keys (the owner said no to them). Made from
    the shown plan, not by reading ties, keys.dat and .env again, so nothing that changed while the
    owner read the plan is moved unseen: the elevated step re-plans and refuses if its digest differs."""
    held = {i.provider for i in p.local}
    items = [i for i in p.items if i.provider not in held]
    skipped = list(p.skipped) + [
        (i.provider, f"tied to a local or plain-http address ({', '.join(i.origins)}); "
                     "you said no to moving it; it stays where it is") for i in p.local]
    return dataclasses.replace(p, items=items, env_names=sorted({v for i in items for v in i.env_vars}),
                               skipped=skipped, local_ok=False)


def local_text(p: Plan) -> str:
    """The second question's words: each local-address key and its address, never a value."""
    out = ["These keys are tied to a local or plain-http address. The service sends a key to whatever answers there:",
           "if the program on that port is not running, a run's code could take the port and catch the key."]
    for i in p.local:
        out.append(f"  {i.provider}: {', '.join(i.origins)}")
    return "\n".join(out)


def plan_text(p: Plan) -> str:
    """What install will do, in words. Provider and variable names and addresses; never a value."""
    pf, pd = program_files_dir(), data_dir()
    out = ["cuse keys install will:",
           f"  1. download Python {PYTHON_VERSION} (python.org) and {len(PACKAGES)} libraries (PyPI), check each against",
           f"     its pinned sha256, and put them with the key service code in {pf}",
           "     (only administrators can change it)",
           f'  2. make the Windows service "{SERVICE}", running as {ACCOUNT}, and start it',
           f"     (its data goes in {pd})"]
    n = len(p.items)
    if n:
        out.append(f"  3. move {n} key{'s' if n != 1 else ''} into the service, by name:")
        for i in p.items:
            held = any(i.provider == j.provider for j in p.local)
            out.append(f"       {i.provider}: sent only to {', '.join(i.origins)}"
                       + (" (a local or plain-http address: asked about on its own next)" if held else ""))
            out.append(f"         on the paths {', '.join(i.paths)}")
    else:
        out.append("  3. move no keys (none is stored or in .env)")
    if p.env_names:
        out.append(f"  4. remove {len(p.env_names)} line{'s' if len(p.env_names) != 1 else ''} from "
                   f"{Path(p.root) / '.env'}: {', '.join(p.env_names)}")
        out.append("     (every other line stays as it is; a copy is kept as .env.before-keys: delete it yourself once you have checked)")
    else:
        out.append("  4. remove no lines from .env")
    if p.stored_moved:
        out.append(f"  5. delete {Path(p.root) / 'keys.dat'} (or, if it holds other keys, rewrite it without these)")
    for what, why in p.skipped:
        out.append(f"  not moved: {what}: {why}")
    out.extend(env_only_lines(p.env_only))
    out.append("Windows asks once to allow this (the UAC prompt). Nothing is changed before you answer it.")
    return "\n".join(out)


def plan_digest(p: Plan) -> str:
    body = json.dumps({"items": [dataclasses.asdict(i) for i in p.items], "env": sorted(p.env_names),
                       "local_ok": bool(p.local_ok)}, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- copy list and commands

def package_dir(name: str) -> Path:
    spec = importlib.util.find_spec(name)
    where = list(getattr(spec, "submodule_search_locations", None) or []) if spec else []
    if not where:
        raise InstallError(f"the package {name} was not found in this Python")
    return Path(where[0])


# ---------------------------------------------------------------- the service's Python: downloaded, pinned
# The owner's choice, 8 Dec 2026. python.org's embeddable zip and the five libraries'
# pure wheels from PyPI, each checked against the sha256 and size pinned here before anything is
# unpacked. Nothing comes from the owner's Python folder or the venv; no RECORD file is trusted.
# Changing a version here means a reinstall (cuse keys install), behind the UAC prompt.

PYTHON_VERSION = "3.14.7"
PYTHON_TAG = "python314"                     # the zip's stdlib archive and ._pth file are named after it
EMBED = {                                    # machine -> (url, sha256, size), from python.org's release files
    "amd64": ("https://www.python.org/ftp/python/3.14.7/python-3.14.7-embed-amd64.zip",
              "d297e5ff019966817ad8502465176139f2d3d840fa4ed84b13bed399a6ab1f15", 12673227),
    "arm64": ("https://www.python.org/ftp/python/3.14.7/python-3.14.7-embed-arm64.zip",
              "f6773983c8959d4281e48c4540cb0bdd23e42391e4e951ce17e7ceb52658f21c", 11980260),
}
_PYPI = "https://files.pythonhosted.org/packages/"
WHEELS = {                                   # package -> (url, sha256, size), from PyPI's JSON for each release
    "requests": (_PYPI + "a0/f4/c67b0b3f1b9245e8d266f0f112c500d50e5b4e83cb6f3b71b6528104182a/requests-2.34.2-py3-none-any.whl",
                 "2a0d60c172f83ac6ab31e4554906c0f3b3588d37b5cb939b1c061f4907e278e0", 73075),
    "certifi": (_PYPI + "6d/39/5eec3296860b94ac20bb8ed807725b88f6adfab3f343df592afd975f5f86/certifi-2026.11.20-py3-none-any.whl",
                "7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f", 127913),
    "urllib3": (_PYPI + "92/9d/c4e665119135114480843e7ab388fa94d8480650450e6f8e26b70d323a4c/urllib3-2.8.0-py3-none-any.whl",
                "0cf3cae568d36aa9576b28dfb35f11328f1cb974ca7647d9475ebb86c75ac6e3", 135717),
    "idna": (_PYPI + "58/a2/bb081bab032533a855d44de1d56f8e8426114ff1ba5d1f07a438a0a654f8/idna-3.20-py3-none-any.whl",
             "ab7ae7122974553370f0bdb919e1a960b2cd1bc1ef0276416d896db81c14582c", 69583),
    "charset_normalizer": (_PYPI + "d2/0d/07ab8eb9b7015274353eac2add4067bde1ab1b51912bbae505392905eedd/charset_normalizer-3.5.3-py3-none-any.whl",
                           "96e268b0cbda016ac519513294fcd17032264085b600abaac58b93049477e132", 68878),
}


def machine() -> str:
    """amd64 or arm64: which embeddable zip this PC runs. The native machine, not this Python's
    (an x64 Python under emulation on ARM still gets the ARM zip only if Windows says so)."""
    import platform
    m = (os.environ.get("PROCESSOR_ARCHITEW6432") or platform.machine() or "").lower()
    return "arm64" if m in ("arm64", "aarch64") else "amd64"


def pth_text() -> str:
    """The ._pth file install writes: only the stdlib zip, the program folder and site-packages.
    A ._pth also puts Python in isolated mode (no PYTHONPATH, no user site)."""
    return f"{PYTHON_TAG}.zip\n.\nsite-packages\n"


TRIES = 6           # a stalled download is resumed (Range) this many times in all


def _http_get(url: str, cap: int, session=None) -> bytes:
    """The file in memory. A slow link can stall a large download part way (seen 9 Dec: python.org's
    12.7 MB zip dropped after two minutes), so a broken transfer is resumed from where it stopped
    with a Range request, up to TRIES times. fetch() checks size and sha256 on the whole result."""
    import requests
    s = session or requests
    name = url.rsplit("/", 1)[-1]
    buf = bytearray()
    for attempt in range(TRIES):
        headers = {"Range": f"bytes={len(buf)}-"} if buf else {}
        try:
            with s.get(url, stream=True, timeout=60, allow_redirects=False, headers=headers) as r:
                if buf and r.status_code == 200:    # the server ignored Range: start again
                    buf = bytearray()
                elif r.status_code not in (200, 206):
                    raise InstallError(f"could not download {name} (HTTP {r.status_code})")
                for chunk in r.iter_content(65536):
                    buf += chunk
                    if len(buf) > cap:
                        raise InstallError(f"{name} is larger than its pinned size; install stopped")
            return bytes(buf)
        except InstallError:
            raise
        except Exception:                           # noqa: BLE001  a dropped or stalled transfer
            if attempt == TRIES - 1:
                raise
            print(f"  {name}: the download broke at {len(buf) // 1024} KB; resuming", flush=True)
    return bytes(buf)


def fetch(url: str, sha256: str, size: int, get=None) -> bytes:
    """Download into memory and check the pinned size and sha256. Nothing touches the disk before
    the check, so there is no file a same-user process could swap in between."""
    name = url.rsplit("/", 1)[-1]
    try:
        data = (get or _http_get)(url, size)
    except InstallError:
        raise
    except Exception:                               # noqa: BLE001  (no detail: a proxy error can be long)
        raise InstallError(f"could not download {name} (no network?); nothing was changed") from None
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha256:
        raise InstallError(f"{name} does not match its pinned sha256; install stopped, nothing unpacked")
    return data


def _members(zf, keep=None):
    """The zip's file entries, refusing any that would land outside the folder (an absolute path,
    a drive, or ..). `keep` limits them to names whose first part is in it."""
    out = []
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        parts = name.split("/")
        if name.startswith("/") or any(":" in x for x in parts) or ".." in parts:
            raise InstallError(f"{name}: a path outside the folder, in a pinned download; install stopped")
        if info.is_dir() or (keep is not None and parts[0] not in keep):
            continue
        out.append((info, parts))
    return out


def downloads(get=None, arch=None) -> dict:
    """Every pinned download, checked: {"python": bytes, "<package>": bytes}. Raises before any is
    unpacked if one fails, so a failed install leaves the old service as it was."""
    url, sha, size = EMBED[arch or machine()]
    out = {"python": fetch(url, sha, size, get)}
    for name in PACKAGES:
        out[name] = fetch(*WHEELS[name], get=get)
    return out


def unpack_python(got: dict, py: Path, cuse_keys_dir=None) -> None:
    """Write the private Python into `py`: the embeddable zip whole, its ._pth replaced by
    `pth_text()`, the five packages (their top folder only, no dist-info) and cuse_keys from this
    checkout into `py\\site-packages`."""
    import zipfile
    py = Path(py)
    py.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(got["python"])) as zf:
        for info, parts in _members(zf):
            dst = py.joinpath(*parts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(zf.read(info))
    (py / f"{PYTHON_TAG}._pth").write_text(pth_text(), encoding="ascii")
    site = py / "site-packages"
    for name in PACKAGES:
        with zipfile.ZipFile(io.BytesIO(got[name])) as zf:
            members = _members(zf, keep={name})
            if not members:
                raise InstallError(f"the {name} wheel has no {name} folder; install stopped")
            for info, parts in members:
                dst = site.joinpath(*parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(zf.read(info))
    src = Path(cuse_keys_dir) if cuse_keys_dir else package_dir("cuse_keys")
    shutil.copytree(src, site / "cuse_keys", ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)


def commands(pf, pd, update: bool = False) -> list[list[str]]:
    """The icacls and sc calls, in order, as argument lists: ownership of each folder goes to the
    Administrators group before the grants (a folder a user owned could be re-permissioned by that
    user). The data folder's steps come after `sc create` (the service's account exists only then)."""
    pf, pd = str(own_folder(pf)), str(own_folder(pd))
    exe = str(Path(pf) / "python" / "python.exe")
    return [
        ["icacls", pf, "/setowner", ADMINS, "/T", "/C"],
        ["icacls", pf, "/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
         "*S-1-5-32-545:(OI)(CI)RX"],
        ["sc", "config" if update else "create", SERVICE, "binPath=", f'"{exe}" -I -m cuse_keys.service',
         "obj=", ACCOUNT, "start=", "auto", "DisplayName=", "cuse key service"],
        ["sc", "description", SERVICE, "Holds cuse's API keys and makes the model calls with them. "
         "Only administrators can change it."],
        # A crash (out of memory, say) restarts it: 5 s, 5 s, then 60 s; the count resets after a day.
        ["sc", "failure", SERVICE, "reset=", "86400", "actions=", "restart/5000/restart/5000/restart/60000"],
        ["icacls", pd, "/setowner", ADMINS, "/T", "/C"],
        ["icacls", pd, "/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
         f"{ACCOUNT}:(OI)(CI)M"],
    ]


REPARSE = 0x400                                  # FILE_ATTRIBUTE_REPARSE_POINT: a junction or a symbolic link


def plain_dir(path) -> None:
    """InstallError unless `path` is a real folder, not a junction or link (checked with lstat, so
    the link itself is judged, never its target)."""
    import stat
    try:
        st = os.lstat(path)
    except OSError:
        raise InstallError(f"{path} is gone; install stopped") from None
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & REPARSE) or not stat.S_ISDIR(st.st_mode):
        raise InstallError(f"{path} is a junction, a link or not a folder; install stopped and changed nothing there")


def lock_command(pd) -> list[str]:
    """The data folder's first ACL, set the moment it is made: Administrators and SYSTEM only, no
    inheritance, and no /T (it is empty). The service's own grant comes after `sc create`."""
    return ["icacls", str(own_folder(pd)), "/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F",
            "*S-1-5-18:(OI)(CI)F"]


def prepare_data_dir(pd, update: bool, run=None) -> None:
    """The data folder, before anything is written in it or any /T grant runs on it. ProgramData
    lets users make folders, so on a first install a same-user process could put a junction where
    the folder goes (to System32, say) and have icacls rewrite that ACL. So: what was there goes
    (a junction is refused, never followed), the folder is made new with exist_ok=False (a folder
    or junction raced in makes this fail), locked to Administrators and SYSTEM at once, and must
    be empty and still a plain folder afterwards. An update keeps the folder the last install made
    and locked, after the same plain-folder check."""
    run = run or _run
    pd = own_folder(pd)
    if update:
        plain_dir(pd)
        return
    if os.path.lexists(pd):                         # made before there was a service: the user's, or planted
        plain_dir(pd)
        shutil.rmtree(pd, ignore_errors=True)
        if os.path.lexists(pd):
            raise InstallError(f"{pd} exists from before this install and could not be removed: remove it and run again")
    try:
        pd.mkdir(parents=False, exist_ok=False)
    except FileExistsError:
        raise InstallError(f"{pd} appeared while install was running; nothing was changed there") from None
    plain_dir(pd)
    run(lock_command(pd))
    plain_dir(pd)
    if any(os.scandir(pd)):
        raise InstallError(f"something was put in {pd} while install was making it; install stopped")


def run_commands(cmds, pd, run=None) -> None:
    """The icacls and sc calls, each icacls on the data folder only after it is checked again to be
    a plain folder (never a junction swapped in)."""
    run = run or _run
    for cmd in cmds:
        if cmd[0] == "icacls" and cmd[1] == str(pd):
            plain_dir(pd)
        run(cmd)


def start_command() -> list[str]:
    return ["sc", "start", SERVICE]


def stop_command() -> list[str]:
    return ["sc", "stop", SERVICE]


def delete_command() -> list[str]:
    return ["sc", "delete", SERVICE]


def limits_for(cfg) -> tuple[dict, bool]:
    """limits.json: cuse's `[limits] keys.*` when the catalogue has them, else cuse_keys' defaults.
    The bool says whether the catalogue had them."""
    from cuse_keys.send import DEFAULTS
    from . import limits
    out, found = {}, False
    for key, default in DEFAULTS.items():
        if key in limits.CATALOG:
            out[key], found = limits.value(cfg, key), True
        else:
            out[key] = default
    return out, found


# ---------------------------------------------------------------- migration (pure given injected calls)

def set_frame(provider: str, key: str, spec: dict, origin: str) -> dict:
    return {"do": "set", "provider": provider, "key": key, "origin": origin, "paths": paths_for(spec),
            "kind": kind_of(spec)}


def secrets_for(p: Plan, stored: dict, values: dict) -> tuple[dict, list]:
    """provider -> key, and the providers whose key could not be found. A .env value wins over the
    stored one, as it does when cuse runs (llm._key_and_source)."""
    found, missing = {}, []
    for i in p.items:
        key = ""
        for var in i.env_vars:
            key = (values.get(var.upper()) or "").strip()
            if key:
                break
        if not key and i.from_store:
            key = str(stored.get(i.provider) or "").strip()
        if key:
            found[i.provider] = key
        else:
            missing.append(i.provider)
    return found, missing


def _safe(text: str, keys) -> str:
    text = str(text)
    for k in keys:
        if k:
            text = text.replace(k, "[key]")
    return text[:200]


def migrate(p: Plan, keys: dict, send_change, has) -> dict:
    """One `set` per provider (first origin), `allow` for the rest, then `has` for each. Stops at the
    first failure: {"ok": False, "failed": provider, "error": why}. Nothing is deleted here."""
    secret = list(keys.values())
    for i in p.items:
        frame = {"do": "set", "provider": i.provider, "key": keys[i.provider], "origin": i.origins[0],
                 "paths": i.paths, "kind": i.kind}
        try:
            ans = send_change(frame)
        except Exception as e:                      # noqa: BLE001  (the kind only: never a message that might hold a key)
            return {"ok": False, "failed": i.provider, "error": f"the key service did not take it ({type(e).__name__})"}
        if not isinstance(ans, dict) or not ans.get("ok"):
            why = _safe(ans.get("error"), secret) if isinstance(ans, dict) and ans.get("error") else "no confirmation"
            return {"ok": False, "failed": i.provider, "error": f"set: {why}"}
        for where in i.origins[1:]:
            try:
                ans = send_change({"do": "allow", "provider": i.provider, "origin": where})
            except Exception as e:                  # noqa: BLE001
                return {"ok": False, "failed": i.provider, "error": f"allow {where} ({type(e).__name__})"}
            if not isinstance(ans, dict) or not ans.get("ok"):
                return {"ok": False, "failed": i.provider, "error": f"allow {where}: {_safe(ans.get('error') if isinstance(ans, dict) else '', secret) or 'no confirmation'}"}
    for i in p.items:
        try:
            confirmed = bool(has(i.provider))
        except Exception as e:                      # noqa: BLE001
            return {"ok": False, "failed": i.provider, "error": f"has ({type(e).__name__})"}
        if not confirmed:
            return {"ok": False, "failed": i.provider, "error": "the key service does not hold it"}
    return {"ok": True, "moved": [i.provider for i in p.items]}


def _read_stored(root):
    from .app import store
    return store._read_keys(Path(root))


def _write_stored(keys, root):
    from .app import store
    store._write_keys(keys, Path(root))


def run_migration(p: Plan, root, send_change, has, *, read_keys=None, write_keys=None) -> dict:
    """The migration of section 4, step 3 and 4. Only when EVERY key is confirmed by the service does
    it touch a file, in this order: copy .env to .env.before-keys; write .env without the plan's
    lines (only when the rewrite checks out; the copy stays, for the owner to delete); then remove the moved keys from keys.dat (deleting the file when
    nothing else is in it). Any failure earlier deletes nothing."""
    root = Path(root)
    env_path, keys_path, backup = root / ".env", root / "keys.dat", root / ".env.before-keys"
    read_keys = read_keys or _read_stored
    write_keys = write_keys or _write_stored
    try:
        env_bytes = env_path.read_bytes() if env_path.is_file() else b""
        values = env_values(env_bytes, p.env_names) if p.env_names else {}
        stored = read_keys(root) if p.stored_moved else {}
    except (OSError, ValueError) as e:
        return {"ok": False, "failed": "", "error": f"the key files could not be read ({type(e).__name__})"}
    keys, missing = secrets_for(p, stored, values)
    if missing:
        return {"ok": False, "failed": missing[0], "error": "its key could not be read from keys.dat or .env"}
    moved = migrate(p, keys, send_change, has)
    if not moved["ok"]:
        return moved
    notes = []
    try:
        removed = 0
        if p.env_names and env_bytes:
            new, by_hand = safe_strip(env_bytes, p.env_names)
            if new is None:                          # the rewrite would change something else: write nothing
                notes.append("the .env could not be rewritten safely; remove these lines by hand: " + ", ".join(by_hand))
            else:
                shutil.copyfile(env_path, backup)
                removed = len(env_bytes.splitlines()) - len(new.splitlines())
                tmp = root / ".env.cuse-tmp"
                tmp.write_bytes(new)
                replace(tmp, env_path)
                notes.append(f"a copy of the old .env (with the keys in it) is at {backup}: delete it yourself "
                             "once you have checked that cuse still works")
        keys_file = "none"
        if p.stored_moved and keys_path.exists():
            rest = {k: v for k, v in stored.items() if k not in p.stored_moved}
            if rest:
                write_keys(rest, root)
                keys_file = "rewritten"
            else:
                keys_path.unlink()
                keys_file = "deleted"
    except (OSError, InstallError) as e:
        return {"ok": False, "failed": "", "error": f"the keys are in the service, but cleaning up failed "
                f"({type(e).__name__}); nothing else was deleted. A copy of .env may be at .env.before-keys"}
    return {"ok": True, "moved": moved["moved"], "env_lines_removed": removed, "keys_file": keys_file, "notes": notes}


# ---------------------------------------------------------------- UAC and status (pure parts)

def uac_policy(read=None) -> dict:
    """EnableLUA and ConsentPromptBehaviorAdmin from the registry; None when unreadable."""
    def _winreg(name):
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System") as k:
            return winreg.QueryValueEx(k, name)[0]
    read = read or _winreg
    out = {}
    for name in ("EnableLUA", "ConsentPromptBehaviorAdmin", "PromptOnSecureDesktop"):
        try:
            out[name] = int(read(name))
        except Exception:                           # noqa: BLE001
            out[name] = None
    return out


def uac_warning(policy: dict) -> str:
    """"" when the Windows prompt is on, else what is lost."""
    if policy.get("EnableLUA") == 0:
        return "User Account Control is off on this PC (EnableLUA = 0)"
    if policy.get("ConsentPromptBehaviorAdmin") == 0:
        return "administrators are elevated without a prompt on this PC (ConsentPromptBehaviorAdmin = 0)"
    return ""


def status_text(info: dict) -> str:
    out = [f"key service: {'installed' if info['installed'] else 'not installed'}"
           + (", " + ("running" if info["running"] else "not running") if info["installed"] else "")]
    if info.get("problem"):
        out.append(f"problem: {info['problem']}")
    if info["running"]:
        v = info.get("version") or "?"
        out.append(f"version: service {v}, this cuse {info['expected']}")
        if v != info["expected"]:
            out.append("the service is out of date: run cuse keys install to update")
        provs = info.get("providers") or []
        if provs:
            out.append("keys held:")
            for pr in provs:
                out.append(f"  {pr.get('provider')}: {', '.join(pr.get('origins') or []) or 'no address'}")
        else:
            out.append("keys held: none")
    elif info["installed"]:
        out.append("start it: services.msc, cuse-keys")
    why = uac_warning(info.get("uac") or {})
    if why:
        out.append(f"warning: {why}; the change step is silent here")
    out.extend(env_only_lines(info.get("env_only") or []))
    return "\n".join(out)


def _env_only_now() -> list:
    try:
        from . import config
        cfg = config.load()
        return env_only_names(cfg, cfg.root)
    except Exception:                               # noqa: BLE001
        return []


def status_info(*, installed=None, available=None, version=None, listing=None, policy=None, env_only=None) -> dict:
    import cuse_keys
    installed = (installed or keybroker.installed)()
    info = {"installed": installed, "running": False, "expected": cuse_keys.VERSION, "uac": (policy or uac_policy)(),
            "env_only": list((env_only or _env_only_now)())}
    if installed:
        try:
            info["running"] = bool((available or keybroker.available)())
        except Exception:                           # noqa: BLE001
            info["running"] = False
        if not info["running"]:
            try:
                info["problem"] = keybroker.problem()
            except Exception:                       # noqa: BLE001
                pass
    if info["running"]:
        try:
            info["version"] = (version or keybroker.version)()
            info["providers"] = list((listing or keybroker.list)())
        except Exception as e:                      # noqa: BLE001
            info["problem"] = f"the service answered badly ({type(e).__name__})"
    return info


def status(say=print) -> int:
    info = status_info()
    say(status_text(info))
    return 0 if info["installed"] and info["running"] else 1


# ---------------------------------------------------------------- the pipe: pure framing and the elevated-client check

def pack(obj: dict) -> bytes:
    buf = io.BytesIO()
    write_frame(buf, obj)
    return buf.getvalue()


def unpack(data: bytes) -> dict:
    return read_frame(io.BytesIO(data))


def accept_elevated(listener, seconds: float, *, expected_pid: int, client_pid=None, is_elevated=None,
                    exited=None, parent_pid=None):
    """The one connection on `listener` whose client process is the elevated process WE launched
    (`expected_pid`, from the handle ShellExecuteEx gave back, or a direct child of it: a venv's
    python.exe starts the real interpreter), or None when none came in `seconds` or `exited()` says
    the launched process is gone (the prompt was declined). Any other client is closed and the wait goes
    on: same-user code cannot take the elevated step's place, and nothing is sent to it.
    `is_elevated(pid)`, when given, is only an extra check on top of the pid match."""
    client_pid = client_pid or _client_pid
    parent_pid = parent_pid or _parent_pid
    expired, done = threading.Event(), threading.Event()

    def timer():
        end = time.monotonic() + seconds
        while not done.wait(0.2):
            if time.monotonic() >= end or (exited is not None and exited()):
                expired.set()
                try:
                    _poke(listener.address)         # wakes accept() once
                except Exception:                   # noqa: BLE001
                    pass
                return
    threading.Thread(target=timer, daemon=True).start()
    try:
        while not expired.is_set():
            try:
                conn = listener.accept()
            except Exception:                       # noqa: BLE001
                return None
            if expired.is_set():
                _close(conn)
                return None
            pid = client_pid(conn)
            ours = bool(pid) and bool(expected_pid) and (pid == expected_pid or parent_pid(pid) == expected_pid)
            if ours and (is_elevated is None or is_elevated(pid)):
                return conn
            _close(conn)
        return None
    finally:
        done.set()


def _close(conn) -> None:
    try:
        conn.close()
    except Exception:                               # noqa: BLE001
        pass


def converse(args: list[str], *, frame=None, say=print, accept_wait=UAC_WAIT, wait=INSTALL_WAIT, runas=None,
             open_listener=None, client_pid=None, is_elevated=None, parent_pid=None) -> dict:
    """Start the elevated copy with `args` (after `-m cuse.keys_install <mode> <pipe> <parent pid>`
    ... already in `args`, with the pipe name as `{pipe}`), serve its random pipe, and return its
    result frame. `runas` returns the launched process (`.pid`, `.exited()`, `.close()`) or None.
    Only a client that IS that process is accepted. With `frame`, send that one frame to it and read
    the answer."""
    pipe = rf"\\.\pipe\cuse-keys-install-{secrets.token_hex(12)}"
    exe, lead = _elevated_program(_action_of(args, frame))
    argline = subprocess.list2cmdline(lead + [a.replace("{pipe}", pipe) for a in args])
    runas = runas or _shell_runas
    open_listener = open_listener or _open_listener
    with open_listener(pipe) as listener:               # the name is ours before the child can look for it
        launched = runas(exe, argline, str(Path(__file__).resolve().parent.parent))
        if not launched:
            return {"ok": False, "error": "the Windows prompt was declined or could not be shown; nothing was changed"}
        try:
            conn = accept_elevated(listener, accept_wait, expected_pid=getattr(launched, "pid", 0),
                                   client_pid=client_pid, is_elevated=is_elevated, exited=launched.exited,
                                   parent_pid=parent_pid)
            if conn is None:
                if launched.exited():
                    return {"ok": False, "error": "the Windows prompt was declined (the elevated step ended); nothing was changed"}
                return {"ok": False, "error": "no elevated step answered (the prompt was not accepted in time); nothing was changed"}
            try:
                if frame is not None:
                    conn.send_bytes(pack(frame))
                while True:
                    if not conn.poll(wait):
                        return {"ok": False, "error": "the elevated step did not answer in time"}
                    try:
                        msg = unpack(conn.recv_bytes())
                    except (EOFError, OSError, ValueError):
                        return {"ok": False, "error": "the elevated step ended without an answer"}
                    if "step" in msg and len(msg) == 1:
                        say(str(msg["step"]))
                        continue
                    return msg
            finally:
                _close(conn)
        finally:
            launched.close()


# ---------------------------------------------------------------- the terminal commands

def _tty() -> bool:
    return bool(sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty())


def _yes(question: str, ask=input) -> bool:
    return str(ask(question)).strip().lower() in ("y", "yes")


YOLO_PROMPT_EVERY = 600                     # seconds: one Windows prompt for YOLO per 10 minutes
YOLO_PURPOSE = '"cuse: turn on YOLO mode"'  # in the prompt's "Show more details" command line
YOLO_ASKED = "yolo-asked"                   # <home>/yolo-asked: when the last prompt was shown (a harness file)


def _exit_code(got, seconds: float = 15.0):
    """The elevated child's exit code once it has ended, None while it still runs at the limit."""
    import ctypes
    from ctypes import wintypes
    for _ in range(int(seconds / 0.05)):
        if got.exited():
            break
        time.sleep(0.05)
    else:
        return None
    code = wintypes.DWORD(0)
    if not ctypes.windll.kernel32.GetExitCodeProcess(ctypes.c_void_p(got.handle), ctypes.byref(code)):
        return None
    return None if code.value == 259 else int(code.value)          # 259: STILL_ACTIVE


def _drop_stamp(stamp: Path, t: float) -> None:
    """The time of a prompt that is over, removed; one a later prompt wrote stays, as that one may still be open."""
    try:
        if stamp.read_text(encoding="ascii").strip() == f"{t:.0f}":
            stamp.unlink()
    except (OSError, ValueError):               # it holds the next prompt back for a while, no more
        pass


def windows_prompt(*, policy=None, launch=None, elevated=None, wait=None, home=None, now=None,
                   purpose: str = YOLO_PURPOSE, asked: str = YOLO_ASKED, every: int = YOLO_PROMPT_EVERY,
                   action: str = "yolo", only_open: bool = False) -> str:
    """yolo-mode.md: "" once the person has just passed a UAC prompt on the secure desktop, which
    no run's input tool can reach; otherwise why not. It runs in the caller's own process (the
    app server, or the terminal cuse), so no body or file can say it passed. The elevated program
    is this Python doing nothing; its command line names the purpose. Only a real exit with code 0
    counts: a cancel, a child still running at the limit or any other code is a no. One prompt per
    YOLO_PROMPT_EVERY seconds, so a run that keeps raising it cannot wear the person down.
    `purpose`, `asked` and `every` let another use (a key or a sign-in when Windows Hello is not set
    up, answer_guard) name itself in the prompt and keep its own pace. `only_open`: a prompt the
    person answered or cancelled does not hold the next one back, only one still open does."""
    if os.name != "nt":
        return "the Windows prompt exists only on Windows"
    if (elevated or (lambda: process_elevated(os.getpid())))():
        return "this cuse runs as administrator, so Windows would not ask: start it as yourself"
    pol = (policy or uac_policy)()
    why = uac_warning(pol) or ("the Windows prompt is not on the secure desktop here (PromptOnSecureDesktop = 0)"
                               if pol.get("PromptOnSecureDesktop") == 0 else "")
    if why:
        return f"{why}, so no prompt could show it is you"
    if home is None:
        from .config import ROOT as home
    stamp = Path(home) / asked
    t = float(now() if now else time.time())
    try:
        last = float(stamp.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        last = 0.0
    if 0 <= t - last < every:
        span = f"{every // 60} minutes" if every >= 120 else f"{every} seconds"
        return f"Windows asked less than {span} ago; try again later"
    try:
        stamp.write_text(f"{t:.0f}", encoding="ascii")
    except OSError as e:
        return f"the time of this prompt could not be kept ({e}), so it is not shown"
    exe, args = _prompt_program(purpose, action)
    got = (launch or _shell_runas)(exe, args)
    if got is None:
        err = getattr(launch or _shell_runas, "last_error", ERROR_CANCELLED)
        if err != ERROR_CANCELLED:              # not shown at all: it does not count against the pace
            try:
                stamp.unlink()
            except OSError:
                pass
            return f"the Windows prompt could not be shown (Windows error {err})"
        if only_open:
            _drop_stamp(stamp, t)
        return "the Windows prompt was cancelled"
    try:
        code = (wait or _exit_code)(got)
    finally:
        got.close()
    if only_open and code is not None:
        _drop_stamp(stamp, t)
    if code != 0:
        return "the Windows prompt did not finish" if code is None else f"the prompted program ended with {code}"
    return ""


def yolo_on(cfg, full_auto=None) -> bool:
    """yolo-mode.md: the home cuse.toml says `mode = "goal"` and `yolo = true` (config reads it
    from there only), and this cuse is full auto: not one a run started."""
    if getattr(cfg, "yolo", False) is not True:
        return False
    if full_auto is None:
        from .share import full_auto
    return bool(full_auto(cfg))


SOURCE_FILES = ("__init__.py", "service.py", "send.py", "vault.py", "wire.py")


def missing_source(find=None) -> str:
    """"" when the cuse_keys .py files are there to copy into Program Files; else what is missing.
    A compiled build (Nuitka, PyInstaller) has none, and a service copied from it would not start."""
    try:
        folder = (find or package_dir)("cuse_keys")
    except InstallError:
        return "no cuse_keys package"
    gone = [n for n in SOURCE_FILES if not (Path(folder) / n).is_file()]
    return ", ".join(gone)


def install(cfg=None, *, ask=input, say=print, tty=None, run=None, policy=None, full_auto=None) -> int:
    """`cuse keys install`: terminal only. Show the plan, ask, relaunch elevated, report."""
    if not (_tty() if tty is None else tty):
        say("cuse keys install needs a terminal: it asks you before it changes anything.")
        return 2
    if os.name != "nt":
        say("The key service is for Windows; on this system keys stay in the environment or .env.")
        return 1
    missing = missing_source()
    if missing:
        say(f"cuse keys install needs the cuse_keys source files, and this cuse has none ({missing}): "
            "it is a compiled build. Install the key service from a cuse source checkout.")
        return 1
    if cfg is None:
        from . import config
        cfg = config.load()
    p = plan(cfg, local_ok=True, resolve=resolve_host)                  # shown whole; local-address keys are marked and asked about next
    say(plan_text(p))
    why = uac_warning((policy or uac_policy)())
    if why:
        say(f"Warning: {why}. The Windows prompt that makes this safe is silent here, so a program running as "
            "you with an administrator token could change the keys without you seeing it.")
        if not _yes("Install anyway? [y/N] ", ask):
            say("Nothing changed.")
            return 1
    yolo = yolo_on(cfg, full_auto)

    def agree(question: str) -> bool:
        """In YOLO the plan's and the local-address question answer themselves; the plan stays on screen."""
        if yolo:
            say(question + "YOLO: yes")
            return True
        return _yes(question, ask)
    if not agree("Go ahead? [y/N] "):
        say("Nothing changed.")
        return 1
    local_ok = False
    if p.local:
        say(local_text(p))
        local_ok = agree("Move these too? [y/N] ")
        if not local_ok:
            say("They stay where they are; the rest is installed.")
    if not local_ok:
        p = without_local(p)                        # from the plan shown, never a new read of the files
    from cuse_keys.service import current_sid
    args = ["--elevated-install", "{pipe}", str(os.getpid()), current_sid(), str(p.root), plan_digest(p),
            "1" if local_ok else "0"]
    result = (run or converse)(args, say=say)
    return _report(result, say)


def _report(result: dict, say) -> int:
    if result.get("ok"):
        for line in result.get("notes") or []:
            say(line)
        say(result.get("message") or "Done.")
        return 0
    failed = f" ({result['failed']})" if result.get("failed") else ""
    say(f"Failed{failed}: {result.get('error') or 'unknown'}")
    for line in result.get("notes") or []:
        say(line)
    return 1


def uninstall_text(providers: list) -> str:
    out = ["cuse keys uninstall will:",
           f"  1. read each key back from the service (an export, which only an elevated client may ask for) and write",
           "     it into keys.dat, encrypted for your Windows account, one address per key",
           f"  2. stop and delete the service {SERVICE}",
           f"  3. remove {program_files_dir()} and {data_dir()}"]
    if providers:
        out.append("     keys: " + ", ".join(str(p.get("provider")) for p in providers))
    else:
        out.append("     (the service holds no keys)")
    out.append("Windows asks once (the UAC prompt). The keys are on disk in your account's keys.dat afterwards.")
    return "\n".join(out)


def uninstall(cfg=None, *, ask=input, say=print, tty=None, run=None, listing=None) -> int:
    if not (_tty() if tty is None else tty):
        say("cuse keys uninstall needs a terminal: it asks you before it changes anything.")
        return 2
    if os.name != "nt":
        say("The key service is for Windows.")
        return 1
    if cfg is None:
        from . import config
        cfg = config.load()
    try:
        providers = list((listing or keybroker.list)())
    except Exception:                               # noqa: BLE001
        providers = []
    say(uninstall_text(providers))
    if not _yes("Go ahead? [y/N] ", ask):
        say("Nothing changed.")
        return 1
    from cuse_keys.service import current_sid
    args = ["--elevated-uninstall", "{pipe}", str(os.getpid()), current_sid(), str(cfg.root)]
    return _report((run or converse)(args, say=say), say)


def change(frame: dict, *, say=print, run=None) -> dict:
    """One set / allow / delete through the service, behind one UAC prompt. The frame (which may hold
    a key) is sent by THIS process, and only to a client with an elevated token. Returns the
    service's answer ({"ok": true} or {"error": ..})."""
    if not isinstance(frame, dict) or frame.get("do") not in CHANGES:
        return {"error": "not a change the key service takes"}
    from cuse_keys.service import current_sid
    args = ["--elevated-change", "{pipe}", str(os.getpid()), current_sid()]
    got = (run or converse)(args, frame=frame, say=say, wait=CHANGE_WAIT)
    if "error" in got or got.get("ok") is False:
        return {"error": str(got.get("error") or "the change was not made")}
    return got


# ---------------------------------------------------------------- the copied packages and the admin marker

def clear_stale_marker(path=None, *, alive=None) -> bool:
    """Remove the admin-helper marker when the process that wrote it is gone (a crash left it, and a
    marker refuses every change). A marker with a live pid, or one that cannot be read, stays."""
    from cuse_keys import service
    path = Path(path) if path else service.marker_path()
    if not path.exists() or not service.stale_marker(path, alive or service.pid_alive):
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


# ---------------------------------------------------------------- the elevated steps

class _Channel:
    """The elevated child's end of the pipe to its parent."""

    def __init__(self, conn):
        self.conn = conn

    def step(self, text: str) -> None:
        self.conn.send_bytes(pack({"step": text}))

    def result(self, obj: dict) -> None:
        self.conn.send_bytes(pack(obj))


def _run(cmd: list[str], *, allow=(0,)) -> str:
    done = subprocess.run(cmd, capture_output=True, text=True, creationflags=0x08000000)
    if done.returncode not in allow:
        tail = (done.stdout or done.stderr or "").strip().splitlines()
        raise InstallError(f"{cmd[0]} {cmd[1] if len(cmd) > 1 else ''} failed ({done.returncode}): {(tail[-1] if tail else '')[:160]}")
    return done.stdout or ""


def process_image(pid: int) -> str:
    """The full path of a process's program (QueryFullProcessImageNameW), "" when it cannot be read."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.LPWSTR,
                                            ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(len(buf))
        return buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        k.CloseHandle(h)


def is_service_image(image: str, pf=None) -> bool:
    """True only for a program inside `<Program Files>\\cuse-keys\\python\\` (the service's own)."""
    if not image:
        return False
    base = os.path.normcase(str(Path(pf or program_files_dir()) / "python")) + os.sep
    return os.path.normcase(os.path.normpath(image)).startswith(base)


def _wait_stopped(timeout: float = 30.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        out = subprocess.run(["sc", "query", SERVICE], capture_output=True, text=True, creationflags=0x08000000)
        if "STOPPED" in out.stdout or out.returncode == 1060:
            return
        time.sleep(0.5)
    pid = keybroker._scm_service_pid()              # a service that never reported RUNNING ignores stop (0aee859's)
    if pid and is_service_image(process_image(pid)):    # never a reused pid: only our own python.exe
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=0x08000000)
        end = time.monotonic() + 15
        while time.monotonic() < end:
            out = subprocess.run(["sc", "query", SERVICE], capture_output=True, text=True, creationflags=0x08000000)
            if "STOPPED" in out.stdout:
                return
            time.sleep(0.5)
    raise InstallError("the service did not stop in time")


IN_USE_SECONDS = 20.0                           # how long to wait for files of a service that was just stopped


def _until_free(act, path) -> None:
    """`act`, tried again while files are in use: Windows says STOPPED a moment before the service's
    process has ended and let go of them (issue 143)."""
    end = time.monotonic() + IN_USE_SECONDS
    while True:
        try:
            return act()
        except PermissionError as e:
            if time.monotonic() >= end:
                raise InstallError(f"{e.filename or path} is still in use") from None
            time.sleep(0.25)


def remove_folder(folder) -> bool:
    """Delete a folder of a service that was just stopped; False when something of it is left."""
    folder = Path(folder)
    try:
        if folder.exists():
            _until_free(lambda: shutil.rmtree(folder), folder)
    except (InstallError, OSError):
        shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def _stop_service() -> None:
    _run(stop_command(), allow=(0, 1052, 1062))   # 1052: stuck START_PENDING; _wait_stopped ends it by pid
    _wait_stopped()


def set_access(path, service: bool) -> None:
    """Who may use a folder of the key service, whole and in one step: it belongs to Administrators (an
    owner could grant itself all again); Administrators and SYSTEM fully, besides them the service (its data) or users to read (its program). icacls /grant:r replaces only
    the accounts it names, so a grant that someone else had put there stayed."""
    import ctypes
    from ctypes import wintypes
    a, k = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    path = own_folder(path)
    plain_dir(path)
    third = f"0x1301bf;;;{keybroker.sid_text(keybroker._service_sid())}" if service else "0x1200a9;;;BU"
    sddl = f"O:BAD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;{third})"
    sd, owner, dacl = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    there, default = wintypes.BOOL(), wintypes.BOOL()
    a.GetSecurityDescriptorOwner.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)]
    k.LocalFree.argtypes = [ctypes.c_void_p]
    a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    a.GetSecurityDescriptorDacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
                                            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)]
    a.SetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, *[ctypes.c_void_p] * 4]
    a.SetNamedSecurityInfoW.restype = wintypes.DWORD
    try:
        if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None) or \
                not a.GetSecurityDescriptorOwner(sd, ctypes.byref(owner), ctypes.byref(default)) or \
                not a.GetSecurityDescriptorDacl(sd, ctypes.byref(there), ctypes.byref(dacl), ctypes.byref(default)):
            raise InstallError(f"the permissions of {path} could not be made (error {ctypes.get_last_error()})")
        # a file (1): its owner (1) and its DACL (4), cut off from the folder above (0x80000000)
        if error := a.SetNamedSecurityInfoW(str(path), 1, 0x80000005, owner, None, dacl, None):
            raise InstallError(f"the permissions of {path} could not be set (error {error})")
    finally:
        if sd:
            k.LocalFree(sd)


def own_new_files():
    """Returns what sets it back.

    What this elevated process makes from now on belongs to Administrators, not to the person's account:
    an owner may rewrite a file's permissions, so any program of theirs could change what the service runs."""
    import ctypes
    from ctypes import wintypes
    a, k = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.LocalFree.argtypes = [ctypes.c_void_p]
    a.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    a.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    a.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    a.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD)]
    before, size = ctypes.create_string_buffer(256), wintypes.DWORD()       # a TOKEN_OWNER: a pointer, then the SID it points to

    def on_token(act) -> None:
        token = wintypes.HANDLE()
        try:
            if not (a.OpenProcessToken(k.GetCurrentProcess(), 0x0080 | 0x0008, ctypes.byref(token))  # ADJUST_DEFAULT, QUERY
                    and act(token)):
                raise InstallError(f"the owner of new files could not be set (error {ctypes.get_last_error()})")
        finally:
            if token:
                k.CloseHandle(token)

    def to_administrators(token) -> bool:
        sid = ctypes.c_void_p()
        try:
            return bool(a.GetTokenInformation(token, 4, before, len(before), ctypes.byref(size))      # TokenOwner
                        and a.ConvertStringSidToSidW("S-1-5-32-544", ctypes.byref(sid))
                        and a.SetTokenInformation(token, 4, ctypes.byref(sid), ctypes.sizeof(sid)))
        finally:
            if sid:
                k.LocalFree(sid)
    on_token(to_administrators)
    return lambda: on_token(lambda token: a.SetTokenInformation(token, 4, before, ctypes.sizeof(ctypes.c_void_p)))


# An update's folders: `python` is what the service runs; `python.new` is being unpacked; `python.bad` failed;
# `python.old` is the version before, kept until the new one has answered, so while it exists it is the
# good one; `python.done` is an old version no longer needed.

def undo_unfinished(pf: Path) -> None:
    """An earlier update was cut off before its new version answered: the old one comes back first."""
    if (pf / "python.old").exists():
        if said := _put_back(pf):
            raise InstallError(f"an earlier update was cut off. {said}")


def put_in_place(pf: Path, unpack, finish, update: bool, step=lambda text: None):
    """The new program folder in place of the old one, then `finish()` (permissions, the service, its
    first answer), whose value is returned. The new files are unpacked beside the old ones while the old
    service still runs. If anything fails after that, an update puts the old folder back and starts it."""
    live, new, old, done, bad = (pf / f"python{x}" for x in ("", ".new", ".old", ".done", ".bad"))
    pf.mkdir(parents=True, exist_ok=True)
    try:
        for left in (new, done, bad) if update else (new, done, bad, old, live):
            if not remove_folder(left):
                raise InstallError(f"{left}, left by an earlier install, could not be removed")
        unpack(new)
    except Exception as e:
        remove_folder(new)
        if not update:
            raise
        raise InstallError(f"{_said(e)}. {_unchanged()}") from None
    had = live.exists()
    try:
        if update:
            step("stopping the old service")
            _stop_service()
        if had:
            _until_free(lambda: os.rename(live, old), live)
        _until_free(lambda: os.rename(new, live), new)   # a virus scanner may be reading it
        got = finish()
    except Exception as e:
        if not update:
            raise
        if not had:
            raise InstallError(f"{_said(e)}. There was no old version to put back: run cuse keys install again") from None
        step("that failed; putting the old service back")
        raise InstallError(f"{_said(e)}. {_put_back(pf) or 'The old key service was put back and is running'}") from None
    if had:
        try:
            _until_free(lambda: os.rename(old, done), old)
            remove_folder(done)                     # what stays of it goes at the next install
        except (InstallError, OSError):             # it stays "the good one": the next install starts from it
            pass
    return got


def _start_old() -> str:
    """Start the service unless it runs. "" when it answers, else what the person is told."""
    try:
        _run(start_command(), allow=(0, 1056))
        _wait_answering()
        return ""
    except Exception as e:                          # noqa: BLE001
        return f"The key service is not running ({_said(e)[:120]}): run cuse keys install again"


def _unchanged() -> str:
    return _start_old() or "Nothing was changed: the old key service is running"


def _put_back(pf: Path) -> str:
    """The old folder in its place again, and started. "" when it answers, else what the person is told."""
    live, new, old, bad = (pf / f"python{x}" for x in ("", ".new", ".old", ".bad"))
    try:
        if old.exists():
            if live.exists() and not remove_folder(bad):        # before the stop: its name is needed
                return _start_old() or (f"{bad} is in use, so the version before could not be put back; the "
                                        "one that is there is running. Run cuse keys install again")
            _stop_service()                         # the new one may be up without answering
            if live.exists():
                _until_free(lambda: os.rename(live, bad), live)
            _until_free(lambda: os.rename(old, live), old)
    except Exception as e:                          # noqa: BLE001
        return (f"The old version could not be put back ({_said(e)[:120]}) and the key service is probably "
                "not running: run cuse keys install again")
    said = _start_old()
    remove_folder(new)
    remove_folder(bad)
    return said


def _said(e: Exception) -> str:
    if isinstance(e, InstallError):
        return str(e).rstrip(".")
    where = getattr(e, "filename", None)
    return f"{type(e).__name__}: {getattr(e, 'strerror', None) or 'unknown'}{f' ({where})' if where else ''}"


def _wait_answering(timeout: float = 20.0) -> str:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        keybroker._reset()
        try:
            return keybroker.version()
        except Exception:                           # noqa: BLE001
            time.sleep(0.5)
    raise InstallError("the service did not answer within 20 seconds (see services.msc, cuse-keys)")


def _check_start(sid: str) -> None:
    from . import elevated
    from cuse_keys.service import current_sid
    if not elevated._is_admin():
        raise InstallError("this step is not running as an administrator")
    if current_sid() != sid:
        raise InstallError("the administrator account is not the account that started this: "
                           "approve the prompt as yourself")


def elevated_install(chan: _Channel, sid: str, root: str, digest: str, *, local_ok: bool = False) -> dict:
    """The elevated half of `cuse keys install` (runs as an administrator, never in tests). The
    digest covers `local_ok`, so a flag changed on the command line does not match the plan shown."""
    import cuse_keys
    from . import config
    _check_start(sid)
    cfg = config.load()
    p = plan(cfg, root, local_ok=local_ok, resolve=resolve_host)
    if plan_digest(p) != digest:
        raise InstallError("the plan changed after you were shown it; run cuse keys install again")
    pf, pd = program_files_dir(), data_dir()
    update = keybroker.installed()
    notes = []
    clear_stale_marker()
    owner_back = own_new_files()
    if update:
        undo_unfinished(pf)
    chan.step(f"downloading Python {PYTHON_VERSION} (python.org) and {len(PACKAGES)} libraries (PyPI), "
              "and checking each against its pinned sha256")
    if missing_source():
        raise InstallError(f"the cuse_keys source files are missing ({missing_source()}); nothing was changed")
    try:
        got = downloads()                           # before anything is stopped: a failed download changes nothing
    except Exception as e:
        if not update:
            raise
        raise InstallError(f"{_said(e)}. {_unchanged()}") from None
    chan.step(f"unpacking the private Python and the service code into {pf}")

    def step(text: str) -> None:
        """Progress from the stop on: a window closed by then must not cut the update off halfway."""
        try:
            chan.step(text)
        except (OSError, EOFError):
            pass

    def finish() -> str:
        prepare_data_dir(pd, update)
        step("setting permissions and making the service")
        run_commands(commands(pf, pd, update=update), pd)
        set_access(pd, True)                        # not sooner: a new service's account exists only now
        _run(["icacls", str(pf / "python"), "/reset", "/T", "/C"])      # only what it inherits: nobody's own grants
        for f in os.scandir(pd):
            if f.is_file(follow_symlinks=False):
                _run(["icacls", f.path, "/reset"])
        (pd / "owner-sid.txt").write_text(sid, encoding="ascii")
        lim, from_catalogue = limits_for(cfg)
        (pd / "limits.json").write_text(json.dumps(lim, sort_keys=True), encoding="utf-8")
        if not from_catalogue:
            notes.append("limits.json holds the key service's own defaults: cuse's limits have no keys.* entries yet")
        step("starting the service")
        _run(start_command(), allow=(0, 1056))
        return _wait_answering()
    def unpack(folder: Path) -> None:
        set_access(pf, False)                       # before there is anything in it to change
        unpack_python(got, folder)
    version = put_in_place(pf, unpack, finish, update, step)
    try:
        owner_back()                                # keys.dat and .env stay the person's own files
    except InstallError as e:
        raise InstallError(f"{_said(e)}. The new key service is running; no keys were moved: run cuse keys install again") from None
    if version != cuse_keys.VERSION:
        notes.append(f"the service answers version {version}, this cuse expects {cuse_keys.VERSION}")
    if p.items or p.env_names:
        chan.step(f"moving {len(p.items)} key(s) into the service")
        done = run_migration(p, root, keybroker.send_change, keybroker.has)
        if not done["ok"]:
            return {"ok": False, "failed": done.get("failed", ""), "error": done["error"], "notes": notes +
                    ["The service is installed and running. Nothing was deleted: keys.dat and .env are as they were."]}
        notes.append(f"moved: {', '.join(done['moved']) or 'none'}; .env lines removed: {done['env_lines_removed']}; "
                     f"keys.dat: {done['keys_file']}")
        notes.extend(done.get("notes") or [])
    return {"ok": True, "message": "The key service is installed and running.", "notes": notes}


def elevated_uninstall(chan: _Channel, sid: str, root: str) -> dict:
    from .app import store
    _check_start(sid)
    root_path = Path(root)
    clear_stale_marker()
    chan.step("reading the keys back from the service")
    for item in list(keybroker.list()):
        provider = str(item.get("provider"))
        origins = item.get("origins") or []
        ans = keybroker.send_change({"do": "export", "provider": provider})
        key = ans.get("key") if isinstance(ans, dict) else None
        if not key:
            return {"ok": False, "failed": provider, "error": "the service did not export it; nothing was deleted"}
        try:
            store.set_key(provider, key, root_path, url=origins[0] if origins else None)
            readable = store.get_key(provider, root_path) == key
        except Exception as e:                      # noqa: BLE001
            return {"ok": False, "failed": provider, "error": f"keys.dat could not take it ({type(e).__name__}); nothing was deleted"}
        if not readable:
            return {"ok": False, "failed": provider, "error": "keys.dat does not read back; nothing was deleted"}
        for where in origins[1:]:
            try:
                store.tie(provider, where, root_path)       # one address per key in keys.dat: the last one tied stays
            except Exception:                           # noqa: BLE001
                pass
    chan.step("stopping and deleting the service")
    _stop_service()
    _run(delete_command(), allow=(0, 1060))
    left = []
    for folder in (program_files_dir(), data_dir()):
        if not remove_folder(folder):
            left.append(str(folder))
    notes = [f"could not remove {x}" for x in left]
    return {"ok": True, "message": "The key service is removed; your keys are in keys.dat again.", "notes": notes}


def elevated_change(conn, parent: int, sid: str, *, server_pid=None) -> dict:
    """The elevated half of one change: take the frame from the parent, forward it, answer."""
    _check_start(sid)
    if (server_pid or _server_pid)(conn) != parent:
        raise InstallError("the pipe is not served by the process that started this")
    frame = unpack(conn.recv_bytes())
    if frame.get("do") not in CHANGES:
        return {"error": "not a change the key service takes"}
    return keybroker.send_change(frame)


# ---------------------------------------------------------------- Win32 (ctypes), live-tested only

class _Launched:
    """The elevated process ShellExecuteEx started: its pid, and whether it has ended."""

    def __init__(self, handle, pid: int):
        self.handle, self.pid = handle, pid

    def exited(self) -> bool:
        import ctypes
        return ctypes.windll.kernel32.WaitForSingleObject(ctypes.c_void_p(self.handle), 0) == 0

    def close(self) -> None:
        import ctypes
        if self.handle:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = None


ERROR_CANCELLED = 1223                      # the person said no to the UAC prompt


def _running_exe() -> str:
    """The path of this process's own program (GetModuleFileNameW), not sys.executable: a Nuitka
    build names a python.exe beside itself there that does not exist."""
    import ctypes
    buf = ctypes.create_unicode_buffer(32768)
    n = ctypes.WinDLL("kernel32").GetModuleFileNameW(None, buf, len(buf))
    return buf.value if n else sys.executable


# The programs a built cuse's UAC prompts run, one per action (desktop/confirm, copied under these
# names into the server folder by packaging/build_server_nuitka.ps1). Unsigned, Windows names the
# program in the prompt by its file name, so the name says what the person is allowing.
CONFIRM = {
    "key": "cuse - Save an API key",
    "key-delete": "cuse - Remove an API key",
    "key-allow": "cuse - Change the key service",
    "sign-in": "cuse - Add a sign-in",
    "yolo": "cuse - Turn on YOLO mode",
    "high": "cuse - Allow a high-risk action",
    "keys-setup": "cuse - Set up the key service",
    "keys-remove": "cuse - Remove the key service",
}


def _action_of(args: list[str], frame) -> str:
    """The CONFIRM action of a key-service step, from its mode and (for a change) its frame."""
    mode = args[0] if args else ""
    if mode == "--elevated-install":
        return "keys-setup"
    if mode == "--elevated-uninstall":
        return "keys-remove"
    do = (frame or {}).get("do") if isinstance(frame, dict) else None
    return {"set": "key", "delete": "key-delete"}.get(do, "key-allow")


def _confirm_program(action: str) -> str | None:
    """The named program for `action` beside this built cuse, None when it is not there (a dev
    build, an older install): the caller runs cuse-server.exe itself then."""
    name = CONFIRM.get(action)
    if not name or not getattr(sys, "frozen", False):
        return None
    path = Path(_running_exe()).with_name(f"{name}.exe")
    return str(path) if path.is_file() else None


def _elevated_program(action: str = "key-allow") -> tuple[str, list[str]]:
    """(program, leading arguments) for the elevated step (main below): `python -m cuse.keys_install`,
    or in a built cuse --keys-install, run by the action's named program (which runs cuse-server.exe
    beside it) or the server itself (packaging/server_entry.py); a Nuitka build's sys.executable
    names a python.exe that does not exist."""
    if getattr(sys, "frozen", False):
        return _confirm_program(action) or _running_exe(), ["--keys-install"]
    return sys.executable, ["-m", "cuse.keys_install"]


def _prompt_program(purpose: str, action: str = "yolo") -> tuple[str, str]:
    """(program, arguments) a UAC prompt runs: Python doing nothing, or in a built cuse the action's
    named program (or the server itself) with --uac-ok, which ends at once with 0. `purpose` rides
    in the command line the prompt shows under "Show more details"."""
    if getattr(sys, "frozen", False):
        return _confirm_program(action) or _running_exe(), f"--uac-ok {purpose}"
    return sys.executable, f"-I -c pass {purpose}"


def _shell_runas(exe: str, args: str, cwd: str | None = None):
    """ShellExecuteExW "runas" with SEE_MASK_NOCLOSEPROCESS: a _Launched (pid and handle) or None when
    the prompt was declined or could not be shown."""
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040                         # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb, info.lpFile, info.lpParameters, info.lpDirectory, info.nShow = "runas", exe, args, cwd, 0
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    _shell_runas.last_error = 0
    if not shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        _shell_runas.last_error = ctypes.get_last_error() or ERROR_CANCELLED
        return None
    k = ctypes.windll.kernel32
    k.GetProcessId.argtypes = [wintypes.HANDLE]
    pid = int(k.GetProcessId(info.hProcess))
    if not pid:
        k.CloseHandle(info.hProcess)
        return None
    return _Launched(info.hProcess, pid)


def _parent_pid(pid: int) -> int:
    """The parent of process `pid` (toolhelp snapshot), 0 when unknown."""
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
    k = ctypes.windll.kernel32
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return 0
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = k.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(entry))
        while ok:
            if entry.th32ProcessID == pid:
                return int(entry.th32ParentProcessID)
            ok = k.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(entry))
        return 0
    finally:
        k.CloseHandle(ctypes.c_void_p(snap))


def _client_pid(conn) -> int:
    from . import elevated
    return elevated._client_pid(conn)


def _server_pid(conn) -> int:
    import ctypes
    pid = ctypes.c_ulong(0)
    ok = ctypes.windll.kernel32.GetNamedPipeServerProcessId(ctypes.c_void_p(conn.fileno()), ctypes.byref(pid))
    return pid.value if ok else 0


def process_elevated(pid: int) -> bool:
    """True only when TokenElevation says so. A token that cannot be opened (access denied included)
    is NOT taken as elevated: it proves nothing. Only an extra check; who the client is comes from the
    pid of the process we launched."""
    import ctypes
    k, a = ctypes.windll.kernel32, ctypes.windll.advapi32
    k.OpenProcess.restype = ctypes.c_void_p
    proc = k.OpenProcess(0x1000, False, pid)
    if not proc:
        return False
    try:
        token = ctypes.c_void_p()
        if not a.OpenProcessToken(ctypes.c_void_p(proc), 0x0008, ctypes.byref(token)):
            return False
        try:
            value, size = ctypes.c_uint32(), ctypes.c_uint32()
            if not a.GetTokenInformation(token, 20, ctypes.byref(value), 4, ctypes.byref(size)):
                return False
            return bool(value.value)
        finally:
            k.CloseHandle(token)
    finally:
        k.CloseHandle(ctypes.c_void_p(proc))


def _poke(address) -> None:
    from multiprocessing.connection import Client
    Client(address=address, family="AF_PIPE")


class _open_listener:
    """A Listener on the random pipe with the owner-only DACL elevated.py uses, alive for the whole
    conversation. No key handshake: the pipe carries no key to the parent, and the parent checks the
    client's token before it sends anything."""

    def __init__(self, pipe: str):
        self.pipe = pipe

    def __enter__(self):
        from multiprocessing.connection import Listener
        from . import elevated
        self._sec = elevated.user_pipe_security()
        self._sec.__enter__()
        self._l = Listener(address=self.pipe, family="AF_PIPE")
        return self._l

    def __exit__(self, *exc):
        try:
            self._l.close()
        finally:
            self._sec.__exit__(*exc)
        return False


# ---------------------------------------------------------------- entry point of the elevated copy

def main(argv: list[str]) -> int:
    from multiprocessing.connection import Client
    if not argv or argv[0] not in ("--elevated-install", "--elevated-uninstall", "--elevated-change"):
        print("cuse keys install | uninstall | status", file=sys.stderr)
        return 2
    mode, pipe, parent, sid = argv[0], argv[1], int(argv[2]), argv[3]
    if mode != "--elevated-change":
        os.environ["CUSE_HOME"] = argv[4]               # the home the parent had, before cuse.config is imported
    conn = None
    for _ in range(100):
        try:
            conn = Client(address=pipe, family="AF_PIPE")
            break
        except (OSError, FileNotFoundError):
            time.sleep(0.1)
    if conn is None:
        return 3
    chan = _Channel(conn)
    try:
        if _server_pid(conn) != parent:
            return 4                                    # not the process that started us: say nothing
        if mode == "--elevated-change":
            chan.result(elevated_change(conn, parent, sid))
        elif mode == "--elevated-install":
            chan.result(elevated_install(chan, sid, argv[4], argv[5], local_ok=len(argv) > 6 and argv[6] == "1"))
        else:
            chan.result(elevated_uninstall(chan, sid, argv[4]))
        return 0
    except Exception as e:                              # noqa: BLE001
        text = str(e) if isinstance(e, InstallError) else f"{type(e).__name__}"
        try:
            chan.result({"ok": False, "error": text[:600]})
        except Exception:                               # noqa: BLE001
            pass
        return 1
    finally:
        _close(conn)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
