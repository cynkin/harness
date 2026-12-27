"""The terminal's update notice (docs/designs/packages.md, "Updates for the command").

The desktop app checks latest.json and shows a banner or, for a required update, a blocking screen
(cuse/app/updates.py). The `cuse` command installed with pip or uv is a copy of its own that the
app's updater never touches, so it reads the same manifest at start and says the same things:

- a newer release: one line on stderr, with the command that updates this copy;
- a required one (critical, or this version below min_version): the same line, and no new task
  starts, as in the app (subcommands such as `cuse doctor` still work).

Only an installed copy checks: the build writes VERSION beside cuse-server.exe (desktop/build.ps1,
packaging/build_wheel.py); a checkout has none and never reaches the network for this. The answer
is kept for updates.every (3 hours) in <root>/update-check.json, so a start costs no request most
of the time; offline, the last answer stands, and with none the command runs.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .app import updates

TIMEOUT = 3.0               # seconds: a start never waits long for the manifest


def _fetch(url: str) -> dict:
    """updates.fetch with a short timeout: an offline start waits TIMEOUT seconds at most."""
    if not url.startswith(("http://", "https://")):
        return updates.fetch(url)
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "cuse-updater"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.load(r)


def version() -> str:
    """This copy's version: CUSE_APP_VERSION, else the VERSION file of the build, else ""."""
    if os.getenv("CUSE_APP_VERSION"):
        return os.environ["CUSE_APP_VERSION"].strip()
    exe = Path(sys.executable).resolve()
    for d in (exe.parent, exe.parent.parent):
        f = d / "VERSION"
        try:
            return f.read_text(encoding="utf-8").strip()
        except OSError:
            continue
    return ""


def how() -> str:
    """The command that updates this copy."""
    parts = [p.lower() for p in Path(sys.executable).resolve().parts]
    if "cuse_cli" in parts:                 # the pip/uv wheel: cuse_cli/bin/cuse-server.exe
        return "run uv tool upgrade cuse-cli (or pip install -U cuse-cli)"
    return "open the cuse app and press Update (or run winget upgrade Cynkin.Cuse)"


def _cache(root: Path) -> Path:
    return Path(root) / "update-check.json"


def status(root: Path, now: float | None = None, fetcher=_fetch) -> dict | None:
    """decide() for this copy, or None when it does not check (a checkout, the tests)."""
    current = version()
    if not current and not os.getenv("CUSE_UPDATE_URL"):
        return None
    now = time.time() if now is None else now
    cache = _cache(root)
    try:
        kept = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    manifest = kept.get("manifest")
    at = kept.get("at")
    if at is None or now - float(at) > updates._limit("updates.every", updates.EVERY):
        try:
            manifest = fetcher(updates.manifest_url())
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"at": now, "manifest": manifest}), encoding="utf-8")
        except Exception:  # noqa: BLE001  (offline, no release yet: the last answer stands)
            pass
    return updates.decide(current or "0.0.0", manifest if isinstance(manifest, dict) else None)


def at_start(root: Path, out=None, fetcher=_fetch) -> str:
    """Say what there is to say on stderr; return why no task may start ("" when it may)."""
    out = out or sys.stderr
    try:
        s = status(root, fetcher=fetcher)
    except Exception:  # noqa: BLE001  (a broken check never stops the command)
        return ""
    if not s or not s["newer"] and not s["required"]:
        return ""
    if s["required"]:
        why = f"{s['reason']} {how().capitalize()}; no new task starts until then."
        print(f"cuse: {why}", file=out)
        return why
    print(f"cuse {s['latest']} is available: {how()}.", file=out)
    return ""
