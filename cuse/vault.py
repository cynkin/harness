"""The vault and the checks of sign_in (docs/designs/bridge.md, section 4, tick A).

The person keeps sign-ins here: a site, a user name, a password, and perhaps the secret of a
code generator. Only the person adds one (Settings). The harness types a secret into the page
itself; nothing in this module ever hands a secret to a model, a log or a tool result. The
functions a tool may call return either "typed" facts without the secret, or the secret to
the device layer only (`secret_for`, which the browser tool calls after every check passed).

The checks are the point. A password is typed only when:
  * the tick is on, in a visible session of the main agent at the PC;
  * the page's top-level address is the entry's own site, exactly, over https;
  * the form sits in the top page or in a frame of that same site;
  * the field is a password field (or, for the user name, a text field).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import struct
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from .replacing import replace

FILE = "vault.dat"
_lock = threading.Lock()
LOOPBACK = {"localhost", "127.0.0.1", "::1"}       # http is allowed here only, for fixtures
USER_FIELDS = {"text", "email", "tel", "username", ""}
CODE_FIELDS = {"text", "tel", "number", "password", "one-time-code", ""}


class Refused(ValueError):
    """A check failed. The message is safe to show to the model: it never holds a secret."""


# ---------------------------------------------------------------- sites

def site(url: str) -> tuple[str, str, int]:
    """(scheme, host, port) of an address, in the one form addresses are compared in.
    Raises Refused for anything that is not a plain https address (or http on this PC)."""
    try:
        parts = urlsplit(str(url).strip())
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port
    except ValueError:
        raise Refused("the address cannot be read") from None
    scheme = parts.scheme.lower()
    if not host:
        raise Refused("the address has no site in it")
    try:
        host = host.encode("idna").decode("ascii")      # look-alike letters become xn--...
    except UnicodeError:
        raise Refused("the site's name is not a valid name") from None
    if scheme == "http" and host in LOOPBACK:
        return scheme, host, port or 80
    if scheme != "https":
        raise Refused("the page is not on https")
    return scheme, host, port or 443


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def same_site(entry: dict, url: str) -> bool:
    """Is `url` the entry's own site? Exactly the same scheme, host and port; a subdomain only
    when the entry says so, and never for an address given as numbers."""
    try:
        want, got = site(entry["origin"]), site(url)
    except (Refused, KeyError):
        return False
    if want == got:
        return True
    if not entry.get("subdomains") or _is_ip(want[1]) or _is_ip(got[1]):
        return False
    return want[0] == got[0] and want[2] == got[2] and got[1].endswith("." + want[1])


# ---------------------------------------------------------------- when it may be used at all

def may_use(state: dict, depth: int = 0, locks: dict | None = None, browser: str = "") -> str:
    """"" when tick A applies to this run, else the reason it does not, in plain words."""
    if (locks or {}).get("security_auto") is False:
        return "your organization does not allow sign-ins to be handled by the agent"
    if not state.get("security_auto"):
        return 'the person has not ticked "Handle sign-ins and codes in this session"'
    if depth:
        return "only the main agent may sign in, not a sub-agent"
    for key, said in (("scheduled", "a scheduled run"), ("remote", "a session driven from another device")):
        if state.get(key):
            return f"{said} never signs in"
    if browser == "headless" or not state.get("visible"):
        return "sign-ins are only done in a visible browser"
    return ""


def check_form(entry: dict, top_url: str, frame_url: str, field_type: str, what: str = "password") -> None:
    """Raise Refused unless this field, on this page, may receive the entry's `what`
    (password | user | code)."""
    if not same_site(entry, top_url):
        try:
            where = site(top_url)[1]
        except Refused as e:
            raise Refused(f"nothing was typed: {e}") from None
        raise Refused(f"nothing was typed: this page is on {where}, and the saved sign-in is for "
                      f"{site(entry['origin'])[1]}")
    if frame_url and not same_site(entry, frame_url):
        raise Refused("nothing was typed: the form is inside a frame from another site")
    kind = str(field_type or "").lower()
    if what == "password" and kind != "password":
        raise Refused("nothing was typed: the field is not a password field")
    if what == "user" and kind not in USER_FIELDS:
        raise Refused("nothing was typed: the field is not a text field")
    if what == "code" and kind not in CODE_FIELDS:
        raise Refused("nothing was typed: the field does not take a code")


# ---------------------------------------------------------------- the store

def _crypt(data: bytes, protect: bool) -> bytes:
    from .app.store import _crypt as dpapi
    return dpapi(data, protect)


def _path(root) -> Path:
    return Path(root) / FILE


def _read(root) -> list[dict]:
    path = _path(root)
    if os.name != "nt" or not path.is_file():
        return []
    try:
        data = json.loads(_crypt(path.read_bytes(), protect=False).decode("utf-8"))
    except Exception:                               # another user's file, or damaged: no entries
        return []
    return [e for e in data if isinstance(e, dict) and e.get("id") and e.get("origin")]


def _write(root, items: list[dict]) -> None:
    if os.name != "nt":
        raise OSError("The vault needs Windows.")
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_crypt(json.dumps(items).encode("utf-8"), protect=True))
    replace(tmp, path)


def add(root, origin: str, user: str, password: str, totp: str = "", subdomains: bool = False) -> dict:
    """Keep a sign-in. Called only from the person's own Settings page."""
    scheme, host, port = site(origin)               # Refused when it is not a site that may be kept
    user, password, totp = str(user).strip(), str(password), "".join(str(totp).split()).upper()
    if not user or not password:
        raise ValueError("A sign-in needs a user name and a password.")
    if totp:
        _key(totp)                                  # ValueError when it is not a generator's secret
    default = (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
    entry = {"id": secrets.token_hex(4), "origin": f"{scheme}://{host}" + ("" if default else f":{port}"),
             "user": user, "password": password, "totp": totp, "subdomains": bool(subdomains),
             "added": time.strftime("%Y-%m-%d")}
    with _lock:
        _write(root, _read(root) + [entry])
    return public(entry)


def remove(root, id: str) -> bool:
    with _lock:
        items = _read(root)
        kept = [e for e in items if e["id"] != id]
        if len(kept) != len(items):
            _write(root, kept)
    return len(kept) != len(items)


def mask_user(user: str) -> str:
    """Enough to tell two accounts apart, not enough to be the account: "l...@gmail.com"."""
    name, at, domain = str(user).partition("@")
    return (name[:1] + "..." if name else "...") + (at + domain if at else "")


def public(entry: dict) -> dict:
    """An entry as the person's Settings page may show it: no password, no generator secret."""
    return {"id": entry["id"], "origin": entry["origin"], "user": entry["user"],
            "has_code": bool(entry.get("totp")), "subdomains": bool(entry.get("subdomains")),
            "added": entry.get("added", "")}


def listing(root) -> list[dict]:
    return [public(e) for e in _read(root)]


def for_model(entry: dict) -> dict:
    """What a tool result may say about an entry: the site and a masked user name."""
    return {"site": site(entry["origin"])[1], "user": mask_user(entry["user"]), "has_code": bool(entry.get("totp"))}


def find(root, url: str, user: str = "") -> dict | None:
    """The entry whose site `url` is (the one for `user` when several). Holds the secrets: for
    the sign-in tool only, never for a result."""
    found = [e for e in _read(root) if same_site(e, url)]
    exact = [e for e in found if site(e["origin"]) == site(url)] or found
    if user:
        exact = [e for e in exact if e["user"].lower() == user.lower() or mask_user(e["user"]) == user]
    return exact[0] if len(exact) == 1 else None


def choices(root, url: str) -> list[dict]:
    """The entries for this site as the model may see them (to pick a user when there are several)."""
    try:
        return [for_model(e) for e in _read(root) if same_site(e, url)]
    except Refused:
        return []


def secret_for(entry: dict, what: str, top_url: str, frame_url: str, field_type: str,
               state: dict, depth: int = 0, locks: dict | None = None, browser: str = "") -> str:
    """The text to type, for the device layer and nobody else, after every check. Refused otherwise."""
    why = may_use(state, depth, locks, browser)
    if why:
        raise Refused("nothing was typed: " + why)
    check_form(entry, top_url, frame_url, field_type, what)
    if what == "password":
        return entry["password"]
    if what == "user":
        return entry["user"]
    if what == "code":
        if not entry.get("totp"):
            raise Refused("nothing was typed: no code generator is saved for this sign-in")
        return code(entry["totp"])
    raise Refused("nothing was typed: unknown kind of field")


# ---------------------------------------------------------------- the code generator (RFC 6238)

def _key(secret: str) -> bytes:
    text = "".join(str(secret).split()).upper().rstrip("=")
    try:
        key = base64.b32decode(text + "=" * (-len(text) % 8))
    except Exception:
        raise ValueError("That is not a code generator's secret (letters A-Z and digits 2-7).") from None
    if len(key) < 10:
        raise ValueError("That secret is too short to be a code generator's.")
    return key


def code(secret: str, at: float | None = None, digits: int = 6, step: int = 30) -> str:
    counter = int((time.time() if at is None else at) // step)
    mac = hmac.new(_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    pos = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[pos:pos + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** digits).zfill(digits)


# ---------------------------------------------------------------- MCP sign-ins (OAuth tokens)
#
# The tokens an MCP server's OAuth sign-in gave (internal notes, 7). Kept apart from the
# person's site sign-ins, encrypted the same way, under the server's name and the exact URL it
# was signed in for: a token is never sent to another address, and a changed URL means signing
# in again. Only `cuse mcp login` (the person's own command) writes a sign-in; a run reads one
# and may write back a refreshed token. Nothing here returns a token to a model, a log or a tool.

OAUTH_FILE = "mcp-oauth.dat"


def _oauth_read(root) -> dict:
    path = Path(root) / OAUTH_FILE
    if os.name != "nt" or not path.is_file():
        return {}
    try:
        data = json.loads(_crypt(path.read_bytes(), protect=False).decode("utf-8"))
    except Exception:                               # another user's file, or damaged: none
        return {}
    return data if isinstance(data, dict) else {}


def _oauth_write(root, data: dict) -> None:
    if os.name != "nt":
        raise OSError("MCP sign-ins are kept only on Windows (DPAPI).")
    path = Path(root) / OAUTH_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_crypt(json.dumps(data).encode("utf-8"), protect=True))
    replace(tmp, path)


def _oauth_key(server: str, url: str) -> str:
    return f"{server}\n{str(url).strip()}"


def oauth_tokens(root, server: str, url: str) -> dict | None:
    """The sign-in of `server` at exactly `url`, or None. Holds the tokens: for cuse.mcp only."""
    got = _oauth_read(root).get(_oauth_key(server, url))
    return dict(got) if isinstance(got, dict) and got.get("access_token") else None


def keep_oauth(root, server: str, url: str, tokens: dict) -> None:
    with _lock:
        data = _oauth_read(root)
        data[_oauth_key(server, url)] = dict(tokens)
        _oauth_write(root, data)


def forget_oauth(root, server: str) -> int:
    """Remove every sign-in of `server` (at any URL). How many went."""
    with _lock:
        data = _oauth_read(root)
        gone = [k for k in data if k.split("\n", 1)[0] == server]
        for k in gone:
            data.pop(k)
        if gone:
            _oauth_write(root, data)
    return len(gone)
