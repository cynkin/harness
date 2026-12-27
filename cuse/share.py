"""/share: a session's page, with keys and personal paths taken out, as a secret gist on the
owner's own GitHub account, after the owner says yes (docs/designs/share.md)."""
from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
from pathlib import Path

KEY_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD", re.I)
KEY_SHAPES = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"(?i)(?<=bearer )[A-Za-z0-9._~+/\-]{16,}=*"),
]
KEY_GONE = "[key removed]"
USERS_DIR = re.compile(r"(?i)\b[A-Z]:(?:\\\\|\\|/)+Users(?:\\\\|\\|/)+[^\\/\s\"'<>&:]+")
UNIX_HOME = re.compile(r"(?<![\w.])/(?:home|Users)/[^/\s\"'<>&:]+")


def known_keys(config=None) -> list[str]:
    """Key values cuse can see: environment variables named like keys, the keys cuse holds, and
    each provider's stored key. Longest first."""
    found = {v for k, v in os.environ.items() if KEY_NAME.search(k) and v and len(v) >= 8}
    try:
        from . import keylock
        found |= {v for v in keylock._HELD.values() if v and len(v) >= 8}
    except Exception:
        pass
    try:
        from .llm import _stored_key
        for name in (getattr(config, "providers", None) or {}):
            v = _stored_key(name)
            if v and len(v) >= 8:
                found.add(v)
    except Exception:
        pass
    return sorted(found, key=len, reverse=True)


def _spellings(path: str) -> list[str]:
    """A path as text can hold it: as is, with / , with \\\\ (JSON), with &#x27; style escapes."""
    p = str(path).rstrip("\\/")
    out = {p, p.replace("\\", "/"), p.replace("\\", "\\\\"), p.replace("/", "\\")}
    return sorted((s for s in out if s), key=len, reverse=True)


def clean(text: str, config=None, *, home: str | None = None, user: str | None = None,
          keys: list[str] | None = None) -> tuple[str, dict]:
    """`text` with keys and personal paths taken out: (text, {"keys": n, "paths": n})."""
    counts = {"keys": 0, "paths": 0}
    for value in (known_keys(config) if keys is None else keys):
        n = text.count(value)
        if n:
            text, counts["keys"] = text.replace(value, KEY_GONE), counts["keys"] + n
    for shape in KEY_SHAPES:
        text, n = shape.subn(KEY_GONE, text)
        counts["keys"] += n
    home = str(Path.home()) if home is None else home
    for spelled in _spellings(home):
        pat = re.compile(re.escape(spelled), re.I if os.name == "nt" else 0)
        text, n = pat.subn("~", text)
        counts["paths"] += n
    for pat in (USERS_DIR, UNIX_HOME):
        text, n = pat.subn("~", text)
        counts["paths"] += n
    user = getpass.getuser() if user is None else user
    if user and len(user) >= 3:
        text, n = re.subn(rf"(?<![\w-]){re.escape(user)}(?![\w-])", "<user>", text,
                          flags=re.I if os.name == "nt" else 0)
        counts["paths"] += n
    return text, counts


def page(session, config, result_chars: int = 4000) -> tuple[str, dict]:
    from . import export
    return clean(export.html(session, result_chars), config)


def write_clean(session, config, out: Path, result_chars: int = 4000) -> dict:
    text, counts = page(session, config, result_chars)
    out.write_text(text, encoding="utf-8")
    return {**counts, "path": str(out), "bytes": out.stat().st_size}


def gh_exe() -> str | None:
    return shutil.which("gh")


def gist_command(path: Path, sid: str, exe: str = "gh") -> list[str]:
    """A secret gist: `gh gist create` without --public."""
    return [exe, "gist", "create", str(path), "--desc", f"cuse session {sid}"]


def upload(path: Path, sid: str) -> tuple[bool, str]:
    """(True, the gist's address) or (False, why)."""
    exe = gh_exe()
    if not exe:
        return False, "the GitHub command line (gh) is not installed: https://cli.github.com, then `gh auth login`"
    r = subprocess.run(gist_command(path, sid, exe), capture_output=True, text=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or f"gh exit {r.returncode}").strip()[:400]
    url = next((w for w in (r.stdout or "").split() if w.startswith("https://")), "")
    return (True, url) if url else (False, "gh printed no address: " + (r.stdout or "").strip()[:200])


def summary(info: dict) -> str:
    return (f"{info['path']} ({info['bytes']:,} bytes): {info['keys']} keys and {info['paths']} personal "
            f"paths taken out.")


QUESTION = ("Upload this page as a secret gist on your GitHub account (anyone with the link can open it)? [y/N] ")


def full_auto(config) -> bool:
    """Only full auto gives the y by itself (the owner, 8 Dec). Full auto is the mode the owner set: the home cuse.toml (a harness file no
    run may write), `--mode goal`, or /mode in the terminal view, never a value a run can set.
    A cuse a run started is never full auto here, and the caller still needs a real terminal."""
    from . import runjob
    return getattr(config, "mode", "") == "goal" and not runjob.started_in_run_job()
