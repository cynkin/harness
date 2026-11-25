"""Remote updates (docs/designs/distribution.md, "Updates").

The server reads the update manifest the release script publishes with each release and says
whether this version may still run tasks. The desktop shell installs updates (Tauri updater);
this module only decides and enforces: an old window cannot skip the update screen, because the
server itself refuses to start runs while an update is required.

The manifest is the Tauri updater's latest.json with two more fields:
    {"version": "0.1.2", "notes": "...", "pub_date": "...",
     "platforms": {"windows-x86_64": {"url": "...", "signature": "..."}},
     "critical": false, "min_version": "0.1.0"}
Required when the running version is below min_version, or a newer release is critical.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request

URL = "https://updates.cynkin.in/cuse/latest.json"   # the same file the shell's updater reads
EVERY = 3 * 3600          # seconds between checks (updates.every in Settings › Limits)
TIMEOUT = 10              # updates.timeout


def _limit(key: str, default):
    """[limits] `key` (cuse/limits.py) when the current config sets it, else `default`."""
    from .. import limits
    cfg = limits.current()
    table = getattr(cfg, "limits", None)
    if isinstance(table, dict) and key in table:
        got = limits.get(cfg, key)
        return default if got is None else got
    return default


def manifest_url() -> str:
    """CUSE_UPDATE_URL (a fake manifest for tests and live checks), else the published one."""
    return os.getenv("CUSE_UPDATE_URL") or URL


def parse(v: str) -> tuple:
    out = []
    for part in str(v or "0").lstrip("v").split("-")[0].split("."):
        try:
            out.append(int(part))
        except ValueError:
            out.append(0)
    return tuple(out + [0] * (3 - len(out)))


def decide(current: str, manifest: dict | None) -> dict:
    """What the app shows: nothing, a banner (newer), or the blocking screen (required)."""
    base = {"current": current, "latest": current, "newer": False, "required": False, "critical": False,
            "notes": "", "reason": ""}
    if not manifest:
        return base
    latest = str(manifest.get("version") or current)
    newer = parse(latest) > parse(current)
    critical = bool(manifest.get("critical")) and newer
    below_min = bool(manifest.get("min_version")) and parse(current) < parse(manifest["min_version"])
    reason = ""
    if below_min:
        reason = f"cuse {current} is no longer supported; {manifest['min_version']} or later is needed."
    elif critical:
        reason = f"cuse {latest} is a critical update."
    return {**base, "latest": latest, "newer": newer, "critical": critical, "required": below_min or critical,
            "notes": str(manifest.get("notes") or ""), "reason": reason}


def fetch(url: str) -> dict:
    """The manifest from an https URL, or from a local file (a path or file:///path) for checks."""
    if not url.startswith(("http://", "https://")):
        path = url[len("file:///"):] if url.startswith("file:///") else url
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    req = urllib.request.Request(url, headers={"User-Agent": "cuse-updater"})
    with urllib.request.urlopen(req, timeout=_limit("updates.timeout", TIMEOUT)) as r:
        return json.load(r)


class Updates:
    """The last manifest read, refreshed every few hours or on request. A failed read keeps the
    last known answer (an offline PC is not locked out by a missing manifest)."""

    def __init__(self, version: str, fetcher=fetch):
        self.version, self.fetcher = version, fetcher
        self.manifest, self.at, self.error = None, 0.0, ""
        self.lock = threading.Lock()

    @staticmethod
    def enabled() -> bool:
        """Only the installed app checks (the shell sets CUSE_APP_VERSION), or a run told where a
        manifest is; a checkout and the tests never reach the network for this."""
        return bool(os.getenv("CUSE_APP_VERSION") or os.getenv("CUSE_UPDATE_URL"))

    def status(self, refresh: bool = False) -> dict:
        if not self.enabled():
            return {**decide(self.version, None), "error": "", "enabled": False}
        with self.lock:
            if refresh or time.time() - self.at > _limit("updates.every", EVERY):
                self.at = time.time()
                try:
                    self.manifest = self.fetcher(manifest_url())
                    self.error = ""
                except Exception as e:  # offline, no release yet: keep the last answer
                    self.error = str(e)[:200]
            return {**decide(self.version, self.manifest), "error": self.error, "enabled": True}

    def blocked(self) -> str:
        """The reason runs may not start, or ""."""
        s = self.status()
        return s["reason"] if s["required"] else ""
