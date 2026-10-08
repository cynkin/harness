"""What the investigator keeps from Agent Y, a hosted model: secrets and the
person's details in the evidence, and the files that only hold secrets."""
import re
from pathlib import Path

from .. import profile

# key = value where the key names a secret: the value goes, the key stays, so
# Agent Y still learns that the setting is there.
NAMED = re.compile(r"(?i)(\b[\w.-]*(?:key|token|secret|passw(?:or)?d|pwd|auth|cookie|session|credential)"
                   r"[\w.-]*\"?\s*[:=]\s*)(\"?)([^\s\"',;]{4,})")
# Secrets by their shape, wherever they are.
SHAPES = re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|"
                    r"xox[abpr]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|"
                    r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,})")
BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{12,}")
URL_USER = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")

# Files that are nothing but secrets: not read at all.
NEVER_NAMES = {"login data", "cookies", "web data", "local state", "key4.db", "logins.json",
               "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "known_hosts", "ntuser.dat",
               "sam", "security", "system", "passwords.json", "profile.json"}
NEVER_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".kdbx", ".keystore", ".jks", ".ppk", ".gpg"}
NEVER_PARTS = {".ssh", ".gnupg", "credentials", "protect", "vault"}


def refused(path):
    """Why `path` is never read, or None."""
    p = Path(path)
    name = p.name.lower()
    if name in NEVER_NAMES or p.suffix.lower() in NEVER_SUFFIXES:
        return f"{p.name} holds only secrets or private data, so it is never read"
    if NEVER_PARTS & {part.lower() for part in p.parts[:-1]}:
        return "files in a folder of keys or credentials are never read"
    return None


def env_file(text):
    """A .env file: every value goes, the names stay."""
    return re.sub(r"(?m)^(\s*(?:export\s+)?[\w.-]+\s*=\s*).+$", r"\1<redacted>", text)


def text(s, path=None):
    """`s` with secrets and the person's details replaced."""
    if not s:
        return s
    if path is not None and Path(path).name.lower().startswith(".env"):
        s = env_file(s)
    # The token after "Bearer" first: as a key's value, only "Bearer" went.
    s = BEARER.sub(lambda m: f"{m.group(1)} <redacted>", s)
    s = NAMED.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", s)
    s = SHAPES.sub("<redacted>", s)
    s = URL_USER.sub(r"\1<redacted>@", s)
    return profile.mask(s)


def deep(obj):
    """`text` over every string in a JSON-like value."""
    if isinstance(obj, str):
        return text(obj)
    if isinstance(obj, dict):
        return {k: deep(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [deep(v) for v in obj]
    return obj
