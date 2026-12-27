"""The home folder: settings (cuse.toml), the gate's rules (policy.toml) and keys (keys.dat).

Where the home is: cuse.config.home() (CUSE_HOME, else the repo in a checkout, else
%APPDATA%\\cuse). A new home gets a default cuse.toml and policy.toml on first use.

Keys are a JSON map provider -> key, encrypted with Windows DPAPI for the current user, so
only this Windows account can read them. No function here returns a key except get_key, which
only cuse.llm calls; nothing the server answers carries one.

Settings are written by editing the file in place: only the `key = value` lines the app owns
are replaced (or added at the end of their table), so comments and everything else stay.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import threading
from cuse.compat import tomllib
from ctypes import wintypes
from pathlib import Path

from .. import config as config_module
from .. import limits as catalogue
from .. import control_program, monitor
from ..replacing import replace

_lock = threading.Lock()
KEYS_FILE = "keys.dat"
NAME = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")      # a provider or role name

DEFAULT_TOML = """\
# cuse's settings, written by the desktop app. Comments and lines you add are kept.

mode = "ask"            # plan (read-only) | ask | edits (files in the working folder freely) | goal
memory = true           # read memory/MEMORY.md into the first message

# Each role is a chain, tried in order: "provider:model".
[models.driver]
chain = ["deepseek:deepseek-flash"]

[models.strong]
chain = ["deepseek:deepseek-v4-pro"]

[models.helper]
chain = ["deepseek:deepseek-flash"]

[models.checker]
chain = ["jev:jev-latest", "deepseek:deepseek-flash"]   # Jev answers in 0.3 s (Flash 0.7-1 s); no Jev key: Flash

[providers.jev]
kind = "jev"
url = "https://api.typesafe.ai/v1/systemone"
key_env = "JEV_API_KEY"
timeout = 20

[providers.deepseek]
kind = "openai"
url = "https://api.deepseek.com"
key_env = "DEEPSEEK_API_KEY"
timeout = 120
effort_style = "thinking"

[providers.ollama]
kind = "ollama"
url = "http://localhost:11434"
key_env = ""
timeout = 300

[limits]
steps = 0
seconds = 0
tokens = 2000000
result_chars = 40000
context_tokens = 256000
step_tokens = 16000
approval_seconds = 300
limit_by = "cost"
cost = 2.0

[browser]
use = "own"             # own | everyday | headless
"""

DEFAULT_POLICY = """\
[harness]
# The gate's rules (docs/designs/harness.md, "The gate"): deny, then ask, then allow; the first
# match wins and an allow never beats a deny. A rule is a kind ("purchase", "delete"...), a tool
# ("browser_click") or a tool(glob) ("shell_run(git status*)"). "Always" answers are appended
# below as [[harness.allowed]].
deny = []
ask = []
allow = []
"""


def home() -> Path:
    return config_module.ROOT


def bundled_skills() -> Path | None:
    """The skills a built app ships (`defaults/skills` beside the server), or None in a checkout,
    where the home is the repository and its skills are already there."""
    import sys
    if not getattr(sys, "frozen", False):
        return None
    base = Path(getattr(sys, "_MEIPASS", "") or Path(sys.executable).resolve().parent)
    folder = base / "defaults" / "skills"
    return folder if folder.is_dir() else None


def seed_skills(root: Path | None = None, bundled: Path | None = None) -> bool:
    """Copy the shipped skills into a home that has no skills folder yet. Never touches an
    existing one. True when it copied."""
    import shutil
    source = bundled if bundled is not None else bundled_skills()
    target = Path(root or home()) / "skills"
    if source is None or not source.is_dir() or target.exists():
        return False
    try:
        shutil.copytree(source, target)
    except OSError:
        return False
    return True


def ensure_home(root: Path | None = None) -> Path:
    """Make the home and write the defaults a new home lacks: cuse.toml, policy.toml (from the
    text below, never a copy of the repository's own files) and, in a built app, the shipped
    skills. Existing files are never touched."""
    root = Path(root or home())
    root.mkdir(parents=True, exist_ok=True)
    for name, text in (("cuse.toml", DEFAULT_TOML), ("policy.toml", DEFAULT_POLICY)):
        if not (root / name).exists():
            (root / name).write_text(text, encoding="utf-8")
    seed_skills(root)
    return root


# ---------------------------------------------------------------- DPAPI

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _crypt(data: bytes, protect: bool) -> bytes:
    """CryptProtectData / CryptUnprotectData, current-user scope, never showing a prompt."""
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in, blob_out = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out))  # UI_FORBIDDEN
    if not ok:
        raise OSError("Windows could not " + ("protect" if protect else "unprotect") + " the keys file")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _keys_path(root: Path | None) -> Path:
    return Path(root or home()) / KEYS_FILE


def _read_keys(root: Path | None = None) -> dict[str, str]:
    path = _keys_path(root)
    if os.name != "nt" or not path.is_file():     # DPAPI is Windows': elsewhere keys come from the env
        return {}
    try:
        return dict(json.loads(_crypt(path.read_bytes(), protect=False).decode("utf-8")))
    except Exception:                   # another user's file, or damaged: no keys, and no detail
        return {}


def _write_keys(keys: dict[str, str], root: Path | None = None) -> None:
    if os.name != "nt":
        raise OSError("Stored keys need Windows; on this system set the provider's key variable "
                      "in the environment or in .env.")
    path = _keys_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_crypt(json.dumps(keys).encode("utf-8"), protect=True))
    replace(tmp, path)


def set_key(provider: str, key: str, root: Path | None = None, url: str | None = None) -> None:
    """Store the key and tie it to the provider's address (key-lock.md): cuse sends it nowhere else."""
    if not NAME.match(provider or ""):
        raise ValueError("A provider name is letters, digits, dots, dashes and underscores.")
    key = str(key or "").strip()
    if not key or len(key) > 4096 or any(c.isspace() for c in key):
        raise ValueError("The key is empty or not a single line of text.")
    with _lock:
        keys = _read_keys(root)
        keys[provider] = key
        _write_keys(keys, root)
    from .. import keylock
    keylock.tie_on_save(provider, url, root)


TIES_FILE = "key-ties.json"     # key -> the one address it may go to (key-lock.md); a harness file


def _read_ties(root: Path | None) -> dict[str, str]:
    try:
        data = json.loads((Path(root or home()) / TIES_FILE).read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def tie(source: str, origin: str, root: Path | None = None) -> None:
    """Record that the key from `source` (a provider name, or `$VAR`) may go to `origin`. Only the
    person's own actions call this: saving a key, and `cuse key allow` in a terminal."""
    if not origin or not (NAME.match(source or "") or re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", source or "")):
        raise ValueError("not a provider or variable name")
    with _lock:
        ties = _read_ties(root)
        ties[source] = origin
        path = Path(root or home()) / TIES_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(ties, indent=1), encoding="utf-8")
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        replace(tmp, path)


def untie(source: str, root: Path | None = None) -> None:
    with _lock:
        ties = _read_ties(root)
        if ties.pop(source, None) is not None:
            (Path(root or home()) / TIES_FILE).write_text(json.dumps(ties, indent=1), encoding="utf-8")


def tied_origin(source: str, root: Path | None = None) -> str | None:
    return _read_ties(root).get(source) or None


def delete_key(provider: str, root: Path | None = None) -> bool:
    with _lock:
        keys = _read_keys(root)
        found = keys.pop(provider, None) is not None
        if found:
            _write_keys(keys, root)
    untie(provider, root)
    return found


def has_key(provider: str, root: Path | None = None) -> bool:
    return bool(_read_keys(root).get(provider))


def get_key(provider: str, root: Path | None = None) -> str | None:
    """The stored key, for cuse.llm only. Never put its value in an answer, a log or an error."""
    return _read_keys(root).get(provider) or None


def provider_has_key(name: str, settings: dict, root: Path | None = None) -> bool:
    """A key from the environment or the store."""
    from .. import keylock
    env = settings.get("key_env") or ""
    if (env and keylock.env_key(env)) or has_key(name, root):
        return True
    try:
        from .. import keybroker
        return bool(keybroker.available() and keybroker.has(name))
    except Exception:
        return False


# ---------------------------------------------------------------- editing TOML in place

_HEADER = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")


def _value(v) -> str:
    """A TOML value from a str, bool, int, float or a list of them (JSON's spelling suits)."""
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    if isinstance(v, (bool, int, float, str)):
        return json.dumps(v, ensure_ascii=False)
    raise ValueError(f"cannot write {type(v).__name__} to cuse.toml")


def _sections(lines: list[str]) -> list[tuple[str, int, int]]:
    """(table name, first line, end line) for the top level ("") and every table header."""
    out, name, start = [], "", 0
    for i, line in enumerate(lines):
        m = _HEADER.match(line)
        if m:
            out.append((name, start, i))
            name, start = ("[[" if line.strip().startswith("[[") else "") + m.group(1), i + 1
    out.append((name, start, len(lines)))
    return out


def _key(key: str) -> str:
    """A TOML key: bare when it can be, else quoted ("files.read_lines" stays one key, not a table)."""
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key)


def _key_pattern(key: str):
    """The line that sets `key`, written bare, quoted, or (a dotted key typed by hand) unquoted."""
    return re.compile(rf"^\s*(?:{re.escape(key)}|{re.escape(json.dumps(key))}|'{re.escape(key)}')\s*=")


def set_value(text: str, table: str, key: str, value) -> str:
    """`text` with `key = value` in [table] ("" = the top level). The line's own comment stays;
    a missing key goes after the table's last line; a missing table is added at the end."""
    lines = text.splitlines()
    new = f"{_key(key)} = {_value(value)}"
    pattern = _key_pattern(key)
    for name, lo, hi in _sections(lines):
        if name != table:
            continue
        for i in range(lo, hi):
            if pattern.match(lines[i]):
                comment = re.search(r"(\s+#[^\"\]]*)$", lines[i])
                lines[i] = new + (comment.group(1) if comment else "")
                return "\n".join(lines) + "\n"
        at = hi
        while at > lo and not lines[at - 1].strip():
            at -= 1
        if table == "" and at == lo:
            at = 0
        lines.insert(at, new)
        return "\n".join(lines) + "\n"
    return text.rstrip("\n") + f"\n\n[{table}]\n{new}\n"


def remove_value(text: str, table: str, key: str) -> str:
    """`text` without `key = ...` in [table]; unchanged when it is not there."""
    lines = text.splitlines()
    pattern = _key_pattern(key)
    for name, lo, hi in _sections(lines):
        if name != table:
            continue
        for i in range(lo, hi):
            if pattern.match(lines[i]):
                del lines[i]
                return "\n".join(lines) + "\n"
    return text


def _save_toml(path: Path, text: str) -> None:
    tomllib.loads(text)                 # never write a file that does not parse
    data = text.encode("utf-8")         # a value that cannot be written fails here, file untouched
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    replace(tmp, path)               # whole or not at all (profiles-app.md review)


# ---------------------------------------------------------------- settings

MODES = config_module.MODES
BROWSER_USE = ("own", "everyday", "headless")
BROWSER_PROGRAM = ("auto", "chrome", "edge")          # auto: Chrome, else Edge (browser-setup.md)
PROVIDER_FIELDS = {"kind": str, "url": str, "key_env": str, "timeout": (int, float), "num_ctx": int,
                   "prompt_cache_key": bool, "warm": bool}


def _takeover_keys(desk: dict, cfg) -> list[tuple]:
    """The edits for the two take-over keys a settings body names. ValueError for a key that cannot be one."""
    from agent import presence
    chosen = {}
    for name in ("handover_key", "browser_takeover"):
        if name in desk:
            try:
                chosen[name] = presence.choose_key(str(desk[name]))
            except ValueError as e:
                raise ValueError(f"desktop.{name}: {e}") from None
    if chosen.get("handover_key") == "alt+s":
        raise ValueError("desktop.handover_key: Alt S is Stop command in the island; pick another key")
    both = {**(cfg.desktop or {}), **chosen}
    if chosen and presence.same(str(both.get("handover_key")), str(both.get("browser_takeover"))):
        raise ValueError(f"desktop.{next(iter(chosen))}: the same key cannot interrupt cuse and take over its browser")
    return [("desktop", name, key) for name, key in chosen.items()]


def settings(cfg) -> dict:
    from .. import llm                  # here: llm reads keys from this module
    return {"mode": cfg.mode, "yolo": bool(getattr(cfg, "yolo", False)), "toolsets": list(cfg.toolsets), "limits": {**cfg.limits, "limit_by": cfg.limit_by(), "cost": cfg.cost_cap()},
            "browser": dict(cfg.browser), "memory": cfg.memory, "desktop": dict(cfg.desktop),
            "screen": {"passwords": "uncensored" if str((cfg.screen or {}).get("passwords")).lower() == "uncensored" else "censored"},
            "sandbox": {"shell": str((cfg.sandbox or {}).get("shell") or "off")},
            "control": {"use": _on_off(getattr(cfg, "control", None))},
            "monitor": {"use": _on_off(getattr(cfg, "monitor", None)), "access": monitor.level(getattr(cfg, "monitor", None))},
            "models": {role: list(chain) for role, chain in cfg.models.items()},
            # Chosen models whose cost cannot be counted: the cost limit does not hold them.
            "unpriced": sorted({m for chain in cfg.models.values() for m in chain if llm.unpriced(m, cfg)}),
            "effort": {role: cfg.effort_of(role) for role in ("driver", "strong", "checker", "helper")},
            "ui": {"layout": _ui_layout(cfg)}}


def _on_off(table) -> str:
    return "on" if isinstance(table, dict) and table.get("use") == "on" else "off"


LAYOUT_MAX = 20_000                     # characters of JSON: a panel layout, not a data store


def _ui_layout(cfg):
    """[ui] layout (the workspace engine's saved panels) as an object, or None."""
    try:
        layout = json.loads(getattr(cfg, "ui_layout", None) or "null")
    except ValueError:
        return None
    return layout if isinstance(layout, dict) else None


def _check_settings(body: dict, cfg, home_mode: str | None = None) -> list[tuple[str, str, object]]:
    """(table, key, value) edits for a settings body; ValueError says what is wrong."""
    edits = []
    if "mode" in body:
        if body["mode"] not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        edits.append(("", "mode", body["mode"]))
    if "yolo" in body:                  # yolo-mode.md: full auto + the key install answers itself
        if not isinstance(body["yolo"], bool):
            raise ValueError("yolo must be true or false")
        # Against the file's own mode, never the run's (a session may be goal while the file says ask).
        mode = body.get("mode", home_mode if home_mode is not None else "ask")
        if body["yolo"] and mode != "goal":
            raise ValueError("YOLO is full auto plus one more yes: it needs mode goal")
        edits.append(("", "yolo", True if body["yolo"] else None))     # off: the line goes
    elif "mode" in body:
        edits.append(("", "yolo", None))        # any mode choice without yolo: true ends YOLO (a leftover line too)
    if "memory" in body:
        if not isinstance(body["memory"], bool):
            raise ValueError("memory must be true or false")
        edits.append(("", "memory", body["memory"]))
    if "toolsets" in body:
        sets = body["toolsets"]
        known = set(config_module.KNOWN_TOOLSETS)
        if not isinstance(sets, list) or not all(isinstance(s, str) and s in known for s in sets):
            raise ValueError(f"toolsets must be a list drawn from {', '.join(sorted(known))}")
        edits.append(("", "toolsets", sorted(set(sets) | {"core"}, key=config_module.KNOWN_TOOLSETS.index)))
    for name, value in (body.get("limits") or {}).items():
        if name == "limit_by":
            if value not in config_module.LIMIT_BY:
                raise ValueError(f"limits.limit_by must be one of {', '.join(config_module.LIMIT_BY)}")
            edits.append(("limits", name, value))
            continue
        if name == "cost":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError("limits.cost: a number of US dollars above 0")
            edits.append(("limits", name, float(value)))
            continue
        if name in config_module.DEFAULT_LIMITS:     # the run limits: as before (looser-limits.md)
            can_be_off = name in ("steps", "seconds", "tokens", "run_code", "bot_checks", "driver_images", "review", "parallel")   # 0 = off
            if not isinstance(value, int) or isinstance(value, bool) or value < 0 or (value == 0 and not can_be_off):
                raise ValueError(f"limits.{name}: a known limit with a whole number above 0"
                                 + (" (0 = no limit)" if can_be_off else ""))
            edits.append(("limits", name, value))
            continue
        edits.append(("limits", name, catalogue.check(name, value)))   # every other catalogue key (limits.md)
    for name, value in (body.get("browser") or {}).items():
        if name == "use" and value not in BROWSER_USE:
            raise ValueError(f"browser.use must be one of {', '.join(BROWSER_USE)}")
        if name == "program" and value not in BROWSER_PROGRAM:
            raise ValueError(f"browser.program must be one of {', '.join(BROWSER_PROGRAM)}")
        if not NAME.match(name) or not isinstance(value, (str, bool, int)):
            raise ValueError(f"browser.{name}: a plain value")
        edits.append(("browser", name, value))
    for name, fields in (body.get("providers") or {}).items():
        if not NAME.match(name) or not isinstance(fields, dict):
            raise ValueError(f"providers.{name}: a name and its fields")
        for key, value in fields.items():
            kind = PROVIDER_FIELDS.get(key)
            if kind is None or not isinstance(value, kind) or isinstance(value, bool):
                raise ValueError(f"providers.{name}.{key}: one of {', '.join(PROVIDER_FIELDS)}, as text or a number")
            edits.append((f"providers.{name}", key, value))
    providers = set(cfg.providers) | set(body.get("providers") or {})
    for role, chain in (body.get("models") or {}).items():
        if not NAME.match(role) or not isinstance(chain, list) or not all(isinstance(m, str) for m in chain):
            raise ValueError(f"models.{role}: a list of \"provider:model\"")
        for spec in chain:
            provider, _, model = spec.partition(":")
            if provider not in providers or not model:
                raise ValueError(f"models.{role}: {spec!r} names no known provider")
        edits.append((f"models.{role}", "chain", chain))
    for role, level in (body.get("effort") or {}).items():
        # "default" stays written but means the provider's own (config.effort_of reads it as None).
        if not NAME.match(role) or level not in config_module.EFFORTS + ("default",):
            raise ValueError(f"effort.{role}: one of {', '.join(config_module.EFFORTS)} or default")
        edits.append((f"models.{role}", "effort", level))
    if "desktop" in body:
        desk = body["desktop"] if isinstance(body["desktop"], dict) else None
        if desk is None or set(desk) - {"handover", "handover_key", "browser_takeover", "own"}:
            raise ValueError("desktop takes handover (on/off), handover_key, browser_takeover and own (on/off)")
        if "own" in desk:
            if desk["own"] not in ("on", "off"):
                raise ValueError("desktop.own is on or off")
            edits.append(("desktop", "own", desk["own"]))
        if "handover" in desk:
            if desk["handover"] not in ("on", "off"):
                raise ValueError("desktop.handover is on or off")
            edits.append(("desktop", "handover", desk["handover"]))
        edits += _takeover_keys(desk, cfg)
    if "screen" in body:
        shown = body["screen"] if isinstance(body["screen"], dict) else None
        if shown is None or set(shown) != {"passwords"} or shown["passwords"] not in ("censored", "uncensored"):
            raise ValueError("screen takes passwords: censored or uncensored")
        edits.append(("screen", "passwords", shown["passwords"]))
    if "sandbox" in body:
        # docs/designs/sandbox.md: on | off | docker; the default is Windows-specific, so the
        # person's own choice is written out. A null removes the line (back to the default).
        sand = body["sandbox"] if isinstance(body["sandbox"], dict) else None
        if sand is None or set(sand) - {"shell"}:
            raise ValueError("sandbox takes shell: on, off or docker")
        if "shell" in sand:
            if sand["shell"] is None:
                edits.append(("sandbox", "shell", None))
            else:
                shell = str(sand["shell"] or "").lower()
                if shell not in ("on", "off", "docker"):
                    raise ValueError("sandbox.shell is on, off or docker")
                edits.append(("sandbox", "shell", shell))
    if "control" in body:               # the programs a person installs apart (internal notes, internal notes)
        if body["control"] not in ({"use": "on"}, {"use": "off"}):
            raise ValueError("control takes use: on or off")
        if body["control"]["use"] == "on" and not control_program.installed():
            raise ValueError("control is not installed on this PC, so it cannot be turned on")
        edits.append(("control", "use", body["control"]["use"]))
    if "monitor" in body:
        watch = body["monitor"] if isinstance(body["monitor"], dict) else {}
        if not watch or set(watch) - {"use", "access"} or watch.get("use", "on") not in ("on", "off") or watch.get("access", "full") not in monitor.ACCESS:
            raise ValueError(f"monitor takes use (on or off) and access ({', '.join(monitor.ACCESS)})")
        table = getattr(cfg, "monitor", None) or {}
        if watch.get("use") == "on" and _on_off(table) == "off" and monitor.level(table) == "full":
            watch = {"access": "activity", **watch}         # turning it on never brings back a "full" from before
        edits += [("monitor", key, value) for key, value in watch.items()]
    if "ui" in body:
        ui = body["ui"] if isinstance(body["ui"], dict) else None
        if ui is None or set(ui) - {"layout"}:
            raise ValueError("ui takes layout (an object, or null to forget it)")
        if "layout" in ui:
            layout = ui["layout"]
            if layout is None:
                edits.append(("ui", "layout", None))      # None: the line leaves [ui]
            elif not isinstance(layout, dict):
                raise ValueError("ui.layout is an object or null")
            else:
                text = json.dumps(layout, separators=(",", ":"))
                if len(text) > LAYOUT_MAX:
                    raise ValueError(f"ui.layout is too large (over {LAYOUT_MAX} characters)")
                edits.append(("ui", "layout", text))
    return edits


def _file_mode(path: Path) -> str:
    """The mode the file itself says ("ask" when it says none); unreadable counts as ask."""
    try:
        return str(tomllib.loads(path.read_text(encoding="utf-8")).get("mode", "ask")) if path.exists() else "ask"
    except (OSError, ValueError):
        return "ask"


def save_settings(body: dict, cfg, path: Path | None = None, prompt=None) -> None:
    """Apply a settings body to cuse.toml, in place. Nothing is written when any part is wrong."""
    if not isinstance(body, dict):
        raise ValueError("settings must be an object")
    path = Path(path or Path(cfg.root) / "cuse.toml")
    edits = _check_settings(body, cfg, _file_mode(path))
    if body.get("yolo") is True:
        # yolo-mode.md: YOLO turns on only after the person passes the Windows prompt, shown from
        # this process; nothing in a body says it passed. Off needs no prompt.
        from .. import keys_install
        why = (prompt or keys_install.windows_prompt)()
        if why:
            raise ValueError(f"YOLO stays off: {why}")
    with _lock:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        for table, key, value in edits:
            text = remove_value(text, table, key) if value is None else set_value(text, table, key, value)
        _save_toml(path, text)


def save_limits(body: dict, cfg, path: Path | None = None) -> None:
    """PUT /api/limits: {key: value} for catalogue keys, validated against the catalogue (floors,
    ceilings, 0 only where it means off or the built-in maximum); null resets a key to its default
    (its line leaves [limits]). Nothing is written when any key is wrong."""
    if not isinstance(body, dict):
        raise ValueError("limits must be an object of {key: value}")
    path = Path(path or Path(cfg.root) / "cuse.toml")
    resets = [k for k, v in body.items() if v is None]
    for k in resets:
        if k not in catalogue.CATALOG:
            raise ValueError(f"limits.{k} is not a limit cuse knows")
    unknown = [k for k in body if k not in catalogue.CATALOG]
    if unknown:
        raise ValueError(f"limits.{unknown[0]} is not a limit cuse knows")
    edits = _check_settings({"limits": {k: v for k, v in body.items() if v is not None}}, cfg)
    with _lock:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        for k in resets:
            text = remove_value(text, "limits", k)
        for table, key, value in edits:
            text = set_value(text, table, key, value)
        _save_toml(path, text)


# ---------------------------------------------------------------- the gate's rules

def policy(path: Path) -> dict:
    """{deny, ask, allow}; allow includes the "always" answers kept as [[harness.allowed]]."""
    from ..gate import load_rules
    return load_rules(path)


def rule_problem(rule: str) -> str:
    """Why the gate would never match this rule, with the way to write it, or "". A tool of an MCP server
    or one whose module could not load here is not refused: only what no tool can be called."""
    from .. import gate
    from ..tools import registry
    how = ('Write a kind of action ("purchase") or a tool, with a pattern in brackets if you want one: '
           '"shell_run(Remove-Item *)", "browser_*(*mybank.com*)".')
    found = gate.RULE.match(rule)
    if rule in gate.DEFAULT or (found and (re.search(r"[*?]|__", found[1]) or registry.get(found[1].lower()) or registry.failed)):
        return ""
    return f"The rule \u201c{rule}\u201d would never match anything. {how}"


def save_policy(path: Path, body: dict) -> None:
    """Write [harness] deny/ask/allow in place. An "always" answer left out of `allow` is
    removed (its [[harness.allowed]] block goes); one still there stays where it is."""
    rules = {}
    for verdict in ("deny", "ask", "allow"):
        value = body.get(verdict, [])
        if not isinstance(value, list) or not all(isinstance(r, str) and r.strip() for r in value):
            raise ValueError(f"{verdict} must be a list of rules")
        rules[verdict] = [r.strip() for r in value]
    path = Path(path)
    before = policy(path) if path.exists() else {}
    for verdict, items in rules.items():        # an old one that never matched may stay, or go
        for rule in items:
            if rule not in before.get(verdict, ()) and (problem := rule_problem(rule)):
                raise ValueError(problem)
    with _lock:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        lines, kept, saved = text.splitlines(), [], set()
        for name, lo, hi in reversed(_sections(lines)):
            if name != "[[harness.allowed":
                continue
            try:
                rule = str(tomllib.loads("\n".join(lines[lo:hi])).get("rule", ""))
            except tomllib.TOMLDecodeError:
                continue
            if rule in rules["allow"]:
                saved.add(rule)
            else:
                del lines[lo - 1:hi]                 # the header line and its block
        text = "\n".join(lines) + "\n"
        text = set_value(text, "harness", "deny", rules["deny"])
        text = set_value(text, "harness", "ask", rules["ask"])
        text = set_value(text, "harness", "allow", [r for r in rules["allow"] if r not in saved])
        _save_toml(path, text)
