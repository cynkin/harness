"""The locked request: checks in the design's order, then the call with the key added here, the
answer streamed back with the key's bytes replaced by [key]."""
from __future__ import annotations

import base64
import json
import re
from urllib.parse import unquote, urlsplit

from .vault import origin

REDACTED = b"[key]"
TOKEN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+\Z")          # an RFC 7230 token
ALLOWED_HEADERS = {h.lower() for h in (
    "Content-Type", "Accept", "Accept-Encoding", "User-Agent", "OpenAI-Beta", "OpenAI-Organization",
    "OpenAI-Project", "HTTP-Referer", "X-Title", "anthropic-version", "anthropic-beta",
    "TypeSafe-Danger-Zone-Images")}          # Jev: the request carries pictures or box questions
# Response headers dropped: ones that echo the request, and ones that no longer fit a changed body.
DROP_RESPONSE = {"authorization", "proxy-authorization", "cookie", "content-length", "content-encoding",
                 "transfer-encoding", "connection"}
DEFAULTS = {"keys.max_body_mb": 32, "keys.timeout_seconds": 600, "keys.max_streams": 16,
            "keys.idle_frame_seconds": 120}
CLAMPS = {"keys.max_body_mb": (1, 256), "keys.timeout_seconds": (5, 3600), "keys.max_streams": (1, 64),
          "keys.idle_frame_seconds": (5, 600)}


def load_limits(raw: dict | None) -> dict:
    """The defaults, with each value in `raw` taken only when it is a number within its clamp."""
    out = dict(DEFAULTS)
    for name, (lo, hi) in CLAMPS.items():
        try:
            v = int((raw or {})[name])
        except (KeyError, TypeError, ValueError):
            continue
        out[name] = max(lo, min(hi, v))
    return out


def body_size(req: dict) -> int:
    """Bytes of the body the request asks to send."""
    if req.get("json") is not None:
        return len(json.dumps(req["json"]).encode("utf-8"))
    if req.get("body_b64"):
        return len(req["body_b64"]) * 3 // 4
    multi = req.get("multipart")
    if isinstance(multi, dict):
        total = sum(len(str(v)) for v in (multi.get("fields") or {}).values())
        for f in (multi.get("files") or {}).values():
            total += len((f or {}).get("content_b64", "")) * 3 // 4
        return total
    return 0


def check_call(vault, req: dict, limits: dict) -> str:
    """An error string, or "" when the call may go. Never holds or shows the key."""
    provider = str(req.get("provider") or "")
    if not provider or not vault.has(provider):
        return f"{provider or 'that provider'}: the key service has no key for it."
    url = str(req.get("url") or "")
    if any(ord(c) < 0x21 or ord(c) == 0x7F or c == "\\" or (ord(c) > 0x7F and c.isspace()) for c in url):
        return f"{provider}: this request's address holds a control, space or backslash character."
    where = origin(url)
    ok = vault.origins(provider)
    if not where or where not in ok:
        tied = ", ".join(sorted(ok)) or "no address yet"
        return f"{provider}: its key is tied to {tied}; this request points at {where or url!r}."
    try:
        parts = urlsplit(url)
    except ValueError:
        return f"{provider}: this request's address cannot be read."
    if parts.username is not None or parts.password is not None or parts.fragment:
        return f"{provider}: this request's address carries credentials or a fragment."
    allowed = vault.paths(provider)
    if parts.path not in allowed:
        return (f"{provider}: its key may only go to the paths {', '.join(allowed) or 'none yet'}; "
                f"this request uses {parts.path or '/'}.")
    if any(unquote(seg) in (".", "..") for seg in parts.path.split("/")):
        return f"{provider}: this request's path has an encoded dot segment."
    # What `requests` will really send must be the very address that was checked.
    try:
        import requests
        sent = requests.Request("GET", url).prepare()
    except Exception:
        return f"{provider}: this request's address cannot be read."
    if sent.path_url.split("?", 1)[0] != parts.path or origin(sent.url) != where:
        return f"{provider}: this request's address is not sent as written."
    if str(req.get("method") or "POST").upper() not in ("GET", "POST"):
        return f"{provider}: only GET and POST go through the key service."
    headers = req.get("headers") or {}
    if not isinstance(headers, dict):
        return f"{provider}: the headers are not a mapping."
    for name, value in headers.items():
        if not isinstance(name, str) or not TOKEN.match(name):
            return f"{provider}: the header name {str(name)[:40]!r} is not a valid header name."
        if name.lower() not in ALLOWED_HEADERS:
            return (f"{provider}: the request passes a {name} header; the key service sends only "
                    f"{', '.join(sorted(ALLOWED_HEADERS))} and adds its own Authorization.")
        if any(c in str(value) for c in "\r\n\0"):
            return f"{provider}: the {name} header holds a line break or NUL."
    cap = int(limits.get("keys.max_body_mb", DEFAULTS["keys.max_body_mb"])) * 1024 * 1024
    if body_size(req) > cap:
        return f"{provider}: the body is over the limit of {cap // (1024 * 1024)} MB."
    return ""


class Redactor:
    """Replaces the key's bytes with [key] in a stream, including a key split across chunks."""

    def __init__(self, key: str):
        self.key = key.encode("utf-8")
        self.tail = b""

    def feed(self, chunk: bytes) -> bytes:
        if not self.key:
            return chunk
        buf = (self.tail + chunk).replace(self.key, REDACTED)
        keep = len(self.key) - 1
        if keep <= 0 or len(buf) <= keep:
            self.tail, out = (buf, b"") if keep > 0 else (b"", buf)
            return out
        self.tail = buf[-keep:]
        return buf[:-keep]

    def flush(self) -> bytes:
        out, self.tail = self.tail, b""
        return out

    def text(self, value: str) -> str:
        return value.replace(self.key.decode("utf-8"), REDACTED.decode()) if self.key else value


def _build(req: dict) -> dict:
    kw: dict = {}
    if req.get("json") is not None:
        kw["json"] = req["json"]
    elif req.get("body_b64"):
        kw["data"] = base64.b64decode(req["body_b64"])
    elif isinstance(req.get("multipart"), dict):
        multi = req["multipart"]
        kw["data"] = dict(multi.get("fields") or {})
        kw["files"] = {name: (f.get("filename", name), base64.b64decode(f.get("content_b64", "")),
                              f.get("content_type", "application/octet-stream"))
                       for name, f in (multi.get("files") or {}).items()}
    return kw


def clamp_timeout(asked, limits: dict) -> tuple[float, float]:
    """The client's (connect, read) timeout: connect within [1, 30], read within
    [5, keys.timeout_seconds]. Absent or unreadable: (10, keys.timeout_seconds)."""
    top = float(limits.get("keys.timeout_seconds", DEFAULTS["keys.timeout_seconds"]))
    try:
        if isinstance(asked, (int, float)) and not isinstance(asked, bool):
            asked = (asked, asked)
        connect, read = float(asked[0]), float(asked[1])
        if connect != connect or read != read:
            raise ValueError
    except (TypeError, ValueError, IndexError, KeyError):
        return 10.0, top
    return max(1.0, min(30.0, connect)), max(5.0, min(top, read))


def do_call(vault, req: dict, limits: dict, out, session=None) -> None:
    """Make the request and send frames through `out(dict)`: status+headers, chunks, then end or
    error. `session` stands in for the requests module in tests. The key is in no error text."""
    import certifi
    import requests
    if session is None:             # no proxy, CA bundle or .netrc from any environment
        session = requests.Session()
        session.trust_env = False
    provider = str(req["provider"])
    key = vault.secret(provider)
    red = Redactor(key)
    timeout = clamp_timeout(req.get("timeout"), limits)
    resp = None
    try:
        headers = {str(k): str(v) for k, v in (req.get("headers") or {}).items()}
        headers["Authorization"] = f"Bearer {key}"
        resp = session.request(
            str(req.get("method") or "POST").upper(), req["url"], headers=headers, proxies={"http": None, "https": None},
            verify=certifi.where(), allow_redirects=False, stream=True,
            timeout=timeout, **_build(req))
        shown = {k: red.text(str(v)) for k, v in resp.headers.items() if k.lower() not in DROP_RESPONSE}
        out({"status": resp.status_code, "headers": shown})
        for chunk in resp.iter_content(chunk_size=8192):
            safe = red.feed(chunk or b"")
            if safe:
                out({"chunk_b64": base64.b64encode(safe).decode("ascii")})
        rest = red.flush()
        if rest:
            out({"chunk_b64": base64.b64encode(rest).decode("ascii")})
        out({"end": True})
    except Exception as e:
        out({"error": f"{provider}: the request failed ({type(e).__name__}): {red.text(str(e))[:300]}"})
    finally:
        close = getattr(resp, "close", None)
        if close:
            close()
