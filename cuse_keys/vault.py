"""The keys and where each may go: {provider: {"key", "origins": [...], "paths": [...]}}.

`protect` / `unprotect` are injected: the real ones are DPAPI in the current scope (under the
service account, the service's own); tests pass identity functions. Nothing here returns a key
except `export` (the caller checks that the client is elevated) and `secret` (used by send.py)."""
from __future__ import annotations

import ctypes
import json
import os
import threading
from ctypes import wintypes
from urllib.parse import urlsplit

# Paths per provider kind: data, so install can fill and the owner can add (cuse key allow --path).
PATHS = {
    "openai": ["/chat/completions", "/v1/chat/completions", "/models"],
    "ollama": ["/api/chat", "/api/tags"],
}


def default_paths(kind: str) -> list[str]:
    return list(PATHS.get(kind, ()))


def origin(url: str) -> str:
    """`scheme://host[:port]`, lower case, the default port left out (as cuse/keylock.py does)."""
    try:
        parts = urlsplit(str(url or "").strip())
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return ""
    if not parts.scheme or not host:
        return ""
    default = {"https": 443, "http": 80}.get(parts.scheme.lower())
    return f"{parts.scheme.lower()}://{host}" + (f":{port}" if port and port != default else "")


def clean_path(path: str) -> str:
    p = str(path or "").strip()
    if not p.startswith("/") or any(c in p for c in "?#\\") or "/../" in p + "/" or "/./" in p + "/":
        raise ValueError(f"not a usable path: {p!r}")
    return p


class Vault:
    def __init__(self, path, protect, unprotect):
        self.path, self._protect, self._unprotect = str(path), protect, unprotect
        self._lock = threading.RLock()

    def _load(self) -> dict:
        try:
            with open(self.path, "rb") as f:
                raw = f.read()
        except FileNotFoundError:
            return {}
        data = json.loads(self._unprotect(raw).decode("utf-8"))
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict) -> None:
        raw = self._protect(json.dumps(data, sort_keys=True).encode("utf-8"))
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(tmp, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def has(self, provider: str) -> bool:
        with self._lock:
            return bool(self._load().get(provider, {}).get("key"))

    def origins(self, provider: str) -> list[str]:
        with self._lock:
            return list(self._load().get(provider, {}).get("origins", []))

    def paths(self, provider: str) -> list[str]:
        with self._lock:
            return list(self._load().get(provider, {}).get("paths", []))

    def list(self) -> list[dict]:
        """Names and origins of the providers that have a key. Never a key."""
        with self._lock:
            return [{"provider": p, "origins": list(e.get("origins", []))}
                    for p, e in sorted(self._load().items()) if e.get("key")]

    def set(self, provider: str, key: str, origin_url: str = "", paths=None, kind: str = "openai") -> None:
        """Store a key. Replaces the key; keeps the paths already there unless `paths` is given."""
        if not provider or not isinstance(key, str) or not key:
            raise ValueError("a provider and a key are needed")
        where = origin(origin_url) if origin_url else ""
        if origin_url and not where:
            raise ValueError("that address is not usable")
        with self._lock:
            data = self._load()
            old = data.get(provider, {})
            keep = [clean_path(p) for p in (paths if paths is not None else (old.get("paths") or default_paths(kind)))]
            data[provider] = {"key": key, "origins": [where] if where else list(old.get("origins", [])),
                              "paths": keep}
            self._save(data)

    def allow(self, provider: str, origin_url: str = "", path: str = "") -> None:
        with self._lock:
            data = self._load()
            if provider not in data:
                raise ValueError(f"{provider}: no key is stored")
            entry = data[provider]
            if origin_url:
                where = origin(origin_url)
                if not where:
                    raise ValueError("that address is not usable")
                if where not in entry["origins"]:
                    entry["origins"].append(where)
            if path:
                p = clean_path(path)
                if p not in entry["paths"]:
                    entry["paths"].append(p)
            self._save(data)

    def delete(self, provider: str) -> None:
        with self._lock:
            data = self._load()
            if data.pop(provider, None) is None:
                raise ValueError(f"{provider}: no key is stored")
            self._save(data)

    def export(self, provider: str) -> str:
        """The key itself. Only for an elevated client: the caller checks."""
        return self.secret(provider)

    def secret(self, provider: str) -> str:
        with self._lock:
            key = self._load().get(provider, {}).get("key")
        if not key:
            raise ValueError(f"{provider}: no key is stored")
        return key


# ---------------------------------------------------------------- DPAPI, current scope

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(fn_name: str, data: bytes) -> bytes:
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    fn = getattr(crypt32, fn_name)
    ok = fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out))    # 1 = UI_FORBIDDEN
    if not ok:
        raise OSError(f"{fn_name} failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def dpapi_protect(data: bytes) -> bytes:
    return _dpapi("CryptProtectData", data)


def dpapi_unprotect(data: bytes) -> bytes:
    return _dpapi("CryptUnprotectData", data)
