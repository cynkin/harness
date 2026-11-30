"""The remote listener: a paired phone watches and answers runs (docs/designs/mobile.md, steps 1
and 2; the phone password of docs/designs/reach.md, section 1).

A second HTTP server, off by default, apart from the desktop one. What it guards, in order:
  - it binds only to 127.0.0.1 (for `tailscale serve`, which gives it HTTPS) or to this PC's own
    address on its Tailscale adapter (100.64.0.0/10); never 0.0.0.0, a LAN address or IPv6;
  - it serves the PWA's files (mobile/, no data in them) and two POST routes, /r/pair and /r/api,
    and nothing else: no desktop route, no settings, keys, rules, hooks or MCP;
  - every /r/ body is a crypto_box (seal.py) between the PC's key and the device's key, with the
    device id in X-Cuse-Device. A missing or unknown id, a locked device, a box that does not open,
    a stale or replayed message: the connection is closed with no response at all. Five boxes
    from a device that do not open lock it until it is paired again;
  - the operation is inside the sealed body, checked against the device's level
    (watch < answer < start); start, resume and follow-up take only their own fields (FIELDS):
    a goal runs in `ask` mode, marked from_phone, in a folder picked by index from the PC's list
    with tool sets from the PC's list, never with a tick or plan mode off (start_goal, shared
    with the Telegram channel);
  - approvals of a risky kind (devices.RISKY, PASSWORD_TOO, and any kind ranked above a risky
    one in gate.SEVERITY, since a decision names only its most severe kind) are answered yes only
    "once" and only with the device's phone password proof; "always" is never accepted; "no" is
    always accepted. Arguments of secret-carrying decisions are not shown on the phone;
  - each message's time must be later than the last one taken from that device (kept in
    devices.dat); at most CONNECTIONS connections at once; Origin, when sent, must be its own;
  - each wait checks the device every half second, so removing it at the PC cuts it off at once.
Every remote action is logged with the device's name (devices.log).
"""
from __future__ import annotations

import ipaddress
import json
import math
import mimetypes
import re
import socket
import socketserver
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import devices as devices_module
from . import seal
from . import tunnel as tunnel_module
from .devices import RISKY, Devices, b64, fingerprint, log, unb64
from .devices import _limit

MOBILE = Path(__file__).resolve().parents[2] / "mobile"
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):            # the frozen server
    MOBILE = Path(sys._MEIPASS) / "mobile"
PAIR_CAP = 2 * 1024             # a pairing claim's box
BODY_CAP = 32 * 1024            # any other box (a note is cut at TEXT_CAP characters)
CONNECTIONS = 8                 # remote connections handled at once; more are closed at once
SEEN_CAP = 20_000               # box nonces remembered in all (each also has a time that must rise)
PASSWORD_TOO = {"from_content", "private_read", "outside_read"}     # not risky kinds, but asked with the password too
SECRET_DECISIONS = {"goal_secret", "secret", "credentials"}         # their arguments are not shown on the phone
SHOWN_ARGS = {"url", "label", "ref", "selector", "field", "app", "site", "host", "path", "name", "title", "window"}
WAIT_SECONDS = 25.0
CHECK_EVERY = 0.5
SKEW_MS = 120_000               # a sealed message older or newer than this is dropped
TEXT_CAP = 10_000
STRING_CAP = 20_000             # one string in an event, as the phone gets it
TAILNET = ipaddress.ip_network("100.64.0.0/10")
# The constants above are the defaults of Settings › Limits (remote.*, cuse/limits.py), read at use
# time through devices._limit: a setting passes the catalogue's floor and ceiling, so the body
# caps, connections and nonce memory are never unlimited (0 is the built-in maximum) and the
# replay window may only narrow. The connection count is read when the listener starts.


def _text_cap() -> int:
    return int(_limit("remote.text_chars", TEXT_CAP))
LEVEL_RANK = {"watch": 0, "answer": 1, "start": 2, "full": 3}     # full (the phone app) is at least start on this old path
OPS = {"hello": "watch", "sessions": "watch", "events": "watch", "wait": "watch",
       "answer": "answer", "message": "answer", "pause": "answer", "stop": "answer",
       "start_options": "start", "start": "start", "resume": "start", "follow_up": "start"}
# What a phone may send for each Start operation; any other field (a path, a mode, a tick, plan,
# a profile, a model) refuses the whole request.
FIELDS = {"start": {"goal", "folder", "folder_name", "toolsets"}, "resume": {"session"},
          "follow_up": {"session", "text"}}
FEED_TYPES = {"event", "status", "request", "settled", "task"}
_BLOB = re.compile(r"[A-Za-z0-9+/=_\-\r\n]+")         # a long run of base64: an image or a file's bytes
IMAGE_KEYS = {"image", "images", "screenshot", "screenshots", "png", "jpeg", "jpg", "data_url", "thumbnail"}
SESSION_KEYS = ("id", "goal", "status", "paused_seconds", "mode", "started", "ended", "steps", "seconds",
                "verified", "parent", "children")
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".json": "application/json",
         ".webmanifest": "application/manifest+json", ".svg": "image/svg+xml", ".png": "image/png"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "worker-src 'self'; manifest-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
       "form-action 'none'")


def _no_constant(name):
    raise ValueError(f"{name} is not a number here")


class Nothing(Exception):
    """The request gets no response: the connection is closed."""


class Said(Exception):
    """An answer the device may read (sealed): the request was authentic but is refused."""


# ---------------------------------------------------------------- where it may listen

def _adapter_names(address: str, interfaces=None) -> list[str]:
    if interfaces is None:
        try:
            import psutil
            interfaces = {name: [a.address for a in addrs] for name, addrs in psutil.net_if_addrs().items()}
        except Exception:
            interfaces = {}
    return [name for name, addrs in interfaces.items() if address in addrs]


def check_bind(address: str, interfaces=None) -> str:
    """The address to listen on, or ValueError saying why not. Only 127.0.0.1, or an address in
    100.64.0.0/10 that sits on this PC's Tailscale adapter (that range is also carrier NAT, so
    the adapter's name is checked too)."""
    text = str(address or "").strip()
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        raise ValueError("Give an IP address: 127.0.0.1, or this PC's Tailscale address (100.x.y.z).") from None
    if ip.version != 4:
        raise ValueError("Only an IPv4 address: 127.0.0.1 or this PC's Tailscale address (100.x.y.z).")
    if str(ip) == "127.0.0.1":
        return "127.0.0.1"
    if ip not in TAILNET:
        raise ValueError(f"{ip} is not 127.0.0.1 or a Tailscale address; remote access never listens on "
                         "all addresses or on the local network.")
    if not any("tailscale" in name.lower() for name in _adapter_names(str(ip), interfaces)):
        raise ValueError(f"{ip} is not on this PC's Tailscale adapter.")
    return str(ip)


def check_url(url: str) -> str:
    """The address the phone is told (QR code): "" (then http://bind:port) or an http(s) address."""
    text = str(url or "").strip()
    if not text:
        return ""
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password \
            or parts.query or parts.fragment or len(text) > 200:
        raise ValueError("The phone's address is http(s)://name[:port], for example the tailscale serve address.")
    return text.rstrip("/")


def _org_allows() -> bool:
    """The organization's lock `remote = false` keeps remote access off; an unreadable file too."""
    from .. import policy
    try:
        return policy.read_org()[1].get("remote") is not False
    except Exception:
        return False


# ---------------------------------------------------------------- what may be answered

def needs_password(kind: str) -> list[str]:
    """The risky kinds an approval of this decision kind may be: [] when none. A decision is named
    by its most severe kind (gate.SEVERITY), so a kind ranked above a risky one may hide it; a kind
    the gate does not know is treated as every risky kind."""
    from ..gate import SEVERITY
    kind = str(kind or "")
    if kind in RISKY:
        return [kind]
    if kind in PASSWORD_TOO or kind not in SEVERITY:
        return list(RISKY)
    if SEVERITY.index(kind) < max(SEVERITY.index(k) for k in RISKY):
        return list(RISKY)
    return []


def phone_request(body: dict, rec: dict, info: dict) -> dict:
    """A pending request as the phone sees it: no "always", and whether a password is needed."""
    out = {k: body.get(k) for k in ("id", "kind", "tool", "what", "why", "args", "decision", "question",
                                    "options", "multi") if k in body}
    out["always"] = False
    if body.get("decision") in SECRET_DECISIONS:         # a password, token or code may be in them
        out["args"] = {k: (v if str(k).lower() in SHOWN_ARGS else "(hidden on the phone)")
                       for k, v in (body.get("args") or {}).items()}
        out["what"] = str(body.get("tool") or "").replace("_", " ") + " (details hidden on the phone)"
    if body.get("kind") == "approval":
        need = needs_password(body.get("decision", ""))
        out["answers"] = ["once", "no"] if need else ["once", "session", "no"]    # a risky yes is for this once only
        out["needs_password"] = bool(need)
        if need:
            switched = all((rec.get("kinds") or {}).get(k) for k in need)
            out["pc_only"] = not switched or not info.get("set") or bool(info.get("locked"))
    elif body.get("kind") != "question":
        out["pc_only"] = True
    return out


def _clean(value, screenshots: bool):
    """Events as the phone gets them: images out (unless the device may have screenshots), each
    string cut to STRING_CAP."""
    if isinstance(value, dict):
        return {k: ("[image]" if not screenshots and str(k).lower() in IMAGE_KEYS else _clean(v, screenshots))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v, screenshots) for v in value]
    if isinstance(value, str):
        if not screenshots and (value.startswith("data:image/") or (len(value) > 1000 and _BLOB.fullmatch(value))):
            return "[image]"
        cap = int(_limit("remote.string_chars", STRING_CAP))
        return value if len(value) <= cap else value[:cap] + "…"
    return value


# ---------------------------------------------------------------- starting from a phone (Start level)
# One set of rules for the phone app and the Telegram channel (docs/designs/mobile.md, Start):
#   - the goal runs in `ask` mode at the widest (a stricter mode in the settings is kept) and is
#     marked from_phone in its start event, so gate.person_texts never takes it to name a place;
#   - the working folder is one of start_folders() by its index (and the name the phone was
#     shown, so a list that changed in between is refused); the phone never sends a path;
#   - tool sets only from the PC's own list (its settings' toolsets);
#   - never a tick (sign-ins, administrator commands, bot checks), plan mode, a profile, a model,
#     a browser or an effort: Runs.start(phone=True) takes only a folder and tool sets.

def start_folders(app) -> list[dict]:
    """The folders a phone may start in, by index: the default folder, then the PC's workspaces
    that still exist. Each {name, folder}; the phone is shown the names only."""
    from . import workspaces
    cfg = app.config()
    default = Path(app.runs.workdir(cfg)).resolve()
    out = [{"name": "Default folder", "folder": str(default)}]
    seen = {workspaces.key(default)}
    for w in workspaces.listing(cfg.root):
        k = workspaces.key(w["folder"])
        if k in seen or not Path(w["folder"]).is_dir():
            continue
        seen.add(k)
        out.append({"name": w["name"], "folder": str(Path(w["folder"]).resolve())})
    return out


def start_toolsets(app) -> list[str]:
    """The tool sets a phone may pick: the PC's settings' own."""
    return [str(t) for t in app.config().toolsets]


def _start_allowed(app) -> None:
    from .runs import Refused
    updates = getattr(app, "updates", None)
    why = updates.blocked() if updates is not None else ""
    if why:
        raise Refused(f"{why} Update cuse at the PC to start tasks.", 426)


def start_goal(app, goal, folder=None, folder_name=None, toolsets=None) -> str:
    """Start a goal sent from a phone or Telegram; its session id. ValueError (or runs.Refused)
    with a sentence the sender may read when it may not start."""
    if not isinstance(goal, str) or not goal.strip():
        raise ValueError("Write the goal.")
    options: dict = {}
    if folder is not None:
        folders = start_folders(app)
        if not isinstance(folder, int) or isinstance(folder, bool) or not 0 <= folder < len(folders):
            raise ValueError("Pick a folder from the list.")
        if folder_name != folders[folder]["name"]:
            raise ValueError("The folder list changed at the PC; pick the folder again.")
        options["workdir"] = folders[folder]["folder"]
    if toolsets is not None:
        allowed = start_toolsets(app)
        if not isinstance(toolsets, list) or not toolsets or not all(isinstance(t, str) for t in toolsets):
            raise ValueError("Tool sets are a list of names from the PC's list.")
        wrong = [t for t in toolsets if t not in allowed]
        if wrong:
            raise ValueError(f"Not among this PC's tool sets: {', '.join(sorted(set(wrong)))[:200]}.")
        options["toolsets"] = list(dict.fromkeys(toolsets))
    _start_allowed(app)
    return app.runs.start(goal.strip()[:_text_cap()], options, phone=True)


# ---------------------------------------------------------------- the feed

class Feed:
    """The app's stream, kept for long polls: the last `size` messages, numbered."""

    def __init__(self, hub, size: int = 500):
        self.hub, self.q = hub, hub.subscribe()
        self.items: deque = deque(maxlen=size)
        self.n = 0
        self.cond = threading.Condition()
        self.closed = False
        threading.Thread(target=self._pump, daemon=True, name="cuse-remote-feed").start()

    def _pump(self) -> None:
        while True:
            message = self.q.get()
            if message is None:
                break
            if message.get("type") not in FEED_TYPES:
                continue
            with self.cond:
                self.n += 1
                self.items.append((self.n, message))
                self.cond.notify_all()
        with self.cond:
            self.closed = True
            self.cond.notify_all()

    def since(self, cursor: int, timeout: float) -> tuple[int, list[dict], bool]:
        """(new cursor, messages after `cursor`, reset). Waits up to `timeout` for one. A cursor
        below 0 starts from now; a cursor the feed no longer holds (or never had) is a reset."""
        with self.cond:
            if cursor < 0:
                return self.n, [], False
            reset = cursor > self.n or (self.items and cursor < self.items[0][0] - 1)
            if reset:
                return self.n, [], True
            if not any(n > cursor for n, _ in self.items) and not self.closed:
                self.cond.wait(timeout)
            return self.n, [m for n, m in self.items if n > cursor], False

    def close(self) -> None:
        self.hub.unsubscribe(self.q)
        self.q.put(None)


# ---------------------------------------------------------------- the listener

class _Server(ThreadingHTTPServer):
    allow_reuse_address = False         # on Windows that would let another program share the port
    daemon_threads = True

    def __init__(self, *args, connections: int = CONNECTIONS, **kwargs):
        self.slots = threading.BoundedSemaphore(max(1, int(connections)))
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):      # too many at once: this one is closed unanswered
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)        # no getfqdn: no name lookup of the address
        self.server_name, self.server_port = self.server_address[:2]


class Remote:
    """The remote listener of one app. start() and stop() may be called again at any time."""

    def __init__(self, app, devices: Devices, mobile: Path = MOBILE, wait_seconds: float | None = None):
        self.app, self.devices = app, devices
        self.mobile = Path(mobile).resolve()
        self.wait_seconds = wait_seconds    # None: remote.wait_seconds at each wait
        self.server: _Server | None = None
        self.feed: Feed | None = None
        self.error = ""
        self.lock = threading.Lock()
        self.seen: dict[str, dict[bytes, float]] = {}       # device id -> box nonce -> drop after
        self.seen_lock = threading.Lock()
        self.turns: dict[str, int] = {}     # device id -> count of its requests: a newer one ends its wait
        self.tunnel = tunnel_module.Tunnel()    # a Cloudflare tunnel to 127.0.0.1 (reach.md 1b)

    @property
    def running(self) -> bool:
        return self.server is not None

    def address(self) -> str:
        if not self.server:
            return ""
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def phone_url(self) -> str:
        if self.tunnel.url:
            return self.tunnel.url
        s = self.devices.remote_settings()
        return "" if s["via"] != "tailscale" else (s["url"] or self.address())

    def status(self) -> dict:
        tunnel_error = self.tunnel.error if self.running and not self.tunnel.running \
            and self.devices.remote_settings()["via"] != "tailscale" else ""
        return {**self.devices.remote_settings(), "running": self.running, "address": self.address(),
                "phone_url": self.phone_url() if self.running else "", "error": self.error or tunnel_error,
                "tunnel_running": self.tunnel.running, "cloudflared": bool(tunnel_module.find()),
                "install": tunnel_module.INSTALL, "allowed": _org_allows()}

    def start(self) -> None:
        """Listen as the settings say. ValueError (and `error` set) when it may not or cannot."""
        with self.lock:
            self._stop()
            s = self.devices.remote_settings()
            try:
                if not _org_allows():
                    raise ValueError("Your organization does not allow remote access.")
                bind = check_bind("127.0.0.1" if s["via"] != "tailscale" else s["bind"])   # a tunnel: loopback only
                if not (1024 <= s["port"] <= 65535):
                    raise ValueError("The port is a number from 1024 to 65535.")
                handler = type("RemoteHandler", (Handler,), {"remote": self})
                try:
                    server = _Server((bind, s["port"]), handler,      # remote.connections: read at start
                                     connections=_limit("remote.connections", CONNECTIONS))
                except OSError as e:
                    raise ValueError(f"Could not listen on {bind}:{s['port']} ({e.strerror or type(e).__name__}).") from None
            except ValueError as e:
                self.error = str(e)
                raise
            self.error = ""
            self.feed = Feed(self.app.hub)
            self.server = server
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True,
                             name="cuse-remote").start()
            log(self.devices.root, {"by": "pc", "action": "remote on", "address": self.address()})
            if s["via"] != "tailscale":
                try:
                    url = self.tunnel.start(s["via"], server.server_address[1], s["tunnel_host"],
                                            self.devices.tunnel_token())
                except ValueError as e:
                    self._stop()
                    self.error = str(e)
                    raise ValueError(self.error) from None
                log(self.devices.root, {"by": "pc", "action": "tunnel on", "kind": s["via"], "address": url})

    def stop(self) -> None:
        with self.lock:
            self._stop()

    def _stop(self) -> None:
        if self.tunnel.proc is not None:
            self.tunnel.stop()
            log(self.devices.root, {"by": "pc", "action": "tunnel off"})
        if self.server is not None:
            server, self.server = self.server, None
            server.shutdown()
            server.server_close()
            log(self.devices.root, {"by": "pc", "action": "remote off"})
        if self.feed is not None:
            self.feed.close()
            self.feed = None

    # ---- replay

    def fresh(self, did: str, nonce: bytes, t) -> bool:
        """A message is taken once, and only near now (a finite time within SKEW_MS)."""
        skew = min(float(SKEW_MS), float(_limit("remote.skew_ms", SKEW_MS)))     # may only narrow
        if not isinstance(t, (int, float)) or isinstance(t, bool) or not math.isfinite(t) \
                or abs(time.time() * 1000 - t) > skew:
            return False
        now = time.monotonic()
        with self.seen_lock:
            for d in list(self.seen):
                inner = self.seen[d]
                for k in [k for k, until in inner.items() if until <= now]:
                    del inner[k]
                if not inner:
                    del self.seen[d]
            seen = self.seen.get(did, {})
            if nonce in seen:
                return False
            if sum(len(v) for v in self.seen.values()) >= max(1, int(_limit("remote.seen_cap", SEEN_CAP))):
                return False                # flooded: refuse rather than forget (the time check still holds)
            self.seen.setdefault(did, {})[nonce] = now + 2 * skew / 1000
            return True

    def turn(self, did: str) -> int:
        with self.seen_lock:
            self.turns[did] = self.turns.get(did, 0) + 1
            return self.turns[did]

    def current_turn(self, did: str) -> int:
        with self.seen_lock:
            return self.turns.get(did, 0)


def for_app(app) -> Remote:
    """The app's Remote (and its Devices), made on first use."""
    with _made:
        if getattr(app, "remote", None) is None:
            app.devices = Devices(app.config().root)
            app.remote = Remote(app, app.devices)
        return app.remote


_made = threading.Lock()


def start_if_on(app) -> None:
    """At the app's start: listen when the setting is on. A failure is written to stderr only."""
    remote = for_app(app)
    if remote.devices.remote_settings()["on"]:
        try:
            remote.start()
        except ValueError as e:
            sys.stderr.write(f"cuse.app: remote access not started: {e}\n")


# ---------------------------------------------------------------- the handler

class Handler(BaseHTTPRequestHandler):
    server_version = "cuse"
    sys_version = ""
    timeout = 10                        # a client that sends nothing does not hold one of the few slots
    remote: Remote                      # set on the subclass made by Remote.start

    def log_message(self, format, *args):
        pass                            # the remote log has what matters, with the device's name

    def send_error(self, code, message=None, explain=None):
        self.close_connection = True    # a malformed request line or header: closed, not a page about it

    def _origin_ok(self) -> bool:
        """No Origin (a native client), or this listener's own: its Host, its address or the phone address."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        own = {f"http://{self.headers.get('Host', '')}", f"https://{self.headers.get('Host', '')}",
               self.remote.address()}
        for url in (self.remote.devices.remote_settings().get("url") or "", self.remote.tunnel.url):
            if url:
                parts = urlsplit(url)
                own.add(f"{parts.scheme}://{parts.netloc}")
        return origin.lower().rstrip("/") in {o.lower().rstrip("/") for o in own if o}

    # -- dispatch

    def do_GET(self):
        self._guard(self._static)

    def do_HEAD(self):
        self._guard(self._static)

    def do_POST(self):
        path = urlsplit(self.path).path
        kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if kind != "application/octet-stream" or not self._origin_ok():
            return self._guard(self._nothing)
        if path == "/r/pair":
            return self._guard(self._pair)
        if path == "/r/api":
            return self._guard(self._api)
        self._guard(self._nothing)

    def do_PUT(self):
        self._guard(self._nothing)

    def do_DELETE(self):
        self._guard(self._nothing)

    def do_OPTIONS(self):
        self._guard(self._nothing)

    def do_PATCH(self):
        self._guard(self._nothing)

    def _guard(self, fn) -> None:
        try:
            fn()
        except Nothing:
            self.close_connection = True        # no status line, no body: the socket is closed
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            self.close_connection = True
        except Exception as e:                  # never a trace, never a body
            sys.stderr.write(f"cuse.remote: failed ({type(e).__name__})\n")
            self.close_connection = True

    def _nothing(self):
        raise Nothing()

    # -- static files of the PWA

    def _static(self) -> None:
        path = urlsplit(self.path).path
        rel = unquote(path).lstrip("/") or "index.html"
        bad = "\\" in rel or "\x00" in rel or ":" in rel or any(p in ("..", ".", "") for p in rel.split("/"))
        root = self.remote.mobile
        target = (root / rel).resolve() if not bad else None
        if target is None or root not in target.parents or not target.is_file():
            return self._plain(404, b"")
        kind = TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._plain(200, target.read_bytes(), kind, {"Cache-Control": "no-cache", "Content-Security-Policy": CSP})

    def _plain(self, status: int, body: bytes, kind: str = "text/plain; charset=utf-8", extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # -- sealed requests

    def _read(self, cap: int | None = None) -> bytes:
        if cap is None:
            cap = int(_limit("remote.body_cap", BODY_CAP))
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise Nothing() from None
        if length < seal.OVERHEAD or length > cap:
            raise Nothing()
        return self.rfile.read(length)

    def _reply(self, key: bytes, nonce: bytes, data: dict) -> None:
        plain = json.dumps({"re": b64(nonce), **data}, ensure_ascii=False, default=str).encode("utf-8")
        self._plain(200, seal.seal(key, plain), "application/octet-stream", {"Cache-Control": "no-store"})

    def _open(self, key: bytes, box: bytes) -> dict:
        msg = json.loads(seal.open_box(key, box).decode("utf-8"), parse_constant=_no_constant)
        if not isinstance(msg, dict):
            raise ValueError("not an object")
        return msg

    def _pair(self) -> None:
        """A phone claims a pairing code: X-Cuse-Key is its public key; the box holds the code."""
        devices = self.remote.devices
        box = self._read(int(_limit("remote.pair_cap", PAIR_CAP)))
        try:
            public = unb64(self.headers.get("X-Cuse-Key") or "")
            key = devices.box_key(public)
            msg = self._open(key, box)
        except (ValueError, seal.SealError, UnicodeDecodeError):
            raise Nothing() from None       # not counted: only a wrong code inside an opened box is
        if msg.get("op") != "pair" or not self.remote.fresh("pair:" + b64(public), box[:seal.NONCE_BYTES], msg.get("t")):
            raise Nothing()
        did = devices.claim(msg.get("code"), public, msg.get("name"), key)
        if did is None:
            log(devices.root, {"by": "phone", "action": "pairing refused", "reason": "wrong code, or used twice (contested)",
                               "fingerprint": fingerprint(public)})
            raise Nothing()
        log(devices.root, {"by": "phone", "device": did, "name": devices_module.clean_name(msg.get("name")),
                           "action": "pairing claimed", "fingerprint": fingerprint(public)})
        self._reply(key, box[:seal.NONCE_BYTES], {"ok": True, "data": {"device": did, "fingerprint": fingerprint(public)}})

    def _api(self) -> None:
        devices = self.remote.devices
        did = self.headers.get("X-Cuse-Device") or ""
        box = self._read()
        found = devices.key_for(did)
        if found is None:
            raise Nothing()
        state, rec, key = found
        try:
            msg = self._open(key, box)
        except (ValueError, seal.SealError, UnicodeDecodeError):
            if state == "device":
                locked = devices.note_unseal_failure(did)
                log(devices.root, {"by": "phone", "device": did, "name": rec.get("name"),
                                   "action": "locked: five boxes did not open" if locked else "box did not open"})
            raise Nothing() from None
        nonce = box[:seal.NONCE_BYTES]
        if not self.remote.fresh(did, nonce, msg.get("t")) or not devices.accept_time(did, msg.get("t")):
            raise Nothing()
        self.remote.turn(did)
        op = msg.get("op")
        args = msg.get("args") if isinstance(msg.get("args"), dict) else {}
        if state == "pending":                  # paired at the PC yet? The only question it may ask
            if op != "paired":
                raise Nothing()
            return self._reply(key, nonce, {"ok": True, "data": {"state": "waiting"}})
        devices.note_seen(did)
        try:
            if op == "paired":
                data = {"state": "paired", "level": rec["level"]}
            else:
                need = OPS.get(op)
                if need is None:
                    raise Said("That is not something a phone can do in this version.")
                if LEVEL_RANK[rec["level"]] < LEVEL_RANK[need]:
                    if need == "start":
                        self._log(did, rec, "refused: below the start level", op=op)
                    raise Said(f"This phone's level ({rec['level']}) does not allow that; change it at the PC.")
                extra = sorted(set(args) - FIELDS[op]) if op in FIELDS else []
                if extra:               # a path, a mode, a tick, plan...: never taken from a phone
                    self._log(did, rec, "refused: field not allowed from a phone", op=op, fields=[str(f)[:40] for f in extra[:10]])
                    raise Said(f"A phone cannot set {', '.join(str(f)[:40] for f in extra[:5])}; that is set at the PC.")
                data = getattr(self, "_op_" + op)(did, rec, args)
                if data is None:                # the device was removed during a wait
                    raise Nothing()
            self._reply(key, nonce, {"ok": True, "data": data})
        except Said as e:
            self._reply(key, nonce, {"ok": False, "error": str(e)})
        except Nothing:
            raise
        except Exception as e:                  # the run registry's refusals are plain sentences
            from .runs import Refused
            if isinstance(e, (Refused, ValueError, KeyError)):
                self._reply(key, nonce, {"ok": False, "error": str(e).strip("'\"") or "Refused."})
            else:
                raise

    # -- the operations (each returns what the phone gets)

    def _log(self, did: str, rec: dict, action: str, **more) -> None:
        log(self.remote.devices.root, {"by": "phone", "device": did, "name": rec.get("name"), "action": action, **more})

    def _op_hello(self, did, rec, args):
        self._log(did, rec, "connected")
        return {"name": rec["name"], "level": rec["level"], "kinds": rec.get("kinds") or {},
                "password": self.remote.devices.password_info(did), "risky": list(RISKY)}

    def _op_sessions(self, did, rec, args):
        runs = self.remote.app.runs
        waiting = runs.requests.sessions_waiting()
        return [{**{k: row.get(k) for k in SESSION_KEYS}, "waiting": row.get("id") in waiting}
                for row in runs.list()[:200]]

    def _op_events(self, did, rec, args):
        runs = self.remote.app.runs
        sid = str(args.get("session") or "")
        after = args.get("after", -1)
        if not isinstance(after, int) or isinstance(after, bool):
            raise Said("after is an event number.")
        runs.dir(sid)
        events = [e for e in runs.events(sid) if e.get("seq", 0) > after][-500:]     # the newest; sealing is pure Python without PyNaCl
        info = self.remote.devices.password_info(did)
        return {"events": _clean(events, bool(rec.get("screenshots"))), "status": runs.status(sid),
                "pending": [phone_request(b, rec, info) for b in runs.requests.pending(sid)]}

    def _op_wait(self, did, rec, args):
        cursor = args.get("cursor", -1)
        if not isinstance(cursor, int) or isinstance(cursor, bool):
            raise Said("cursor is a number.")
        feed = self.remote.feed
        most = float(_limit("remote.wait_seconds", WAIT_SECONDS))
        asked = self.remote.wait_seconds
        end = time.monotonic() + max(0.0, min(most if asked is None else float(asked), most))
        every = max(0.05, float(_limit("remote.check_every", CHECK_EVERY)))   # never a busy loop
        mine = self.remote.current_turn(did)
        while True:
            if not self.remote.devices.active(did) or feed is None or self.remote.feed is not feed or feed.closed:
                return None                     # removed or locked at the PC, or the listener stopped
            n, messages, reset = feed.since(cursor, min(every, max(0.0, end - time.monotonic())))
            if messages or reset or cursor < 0 or time.monotonic() >= end:
                break
            if self.remote.current_turn(did) != mine:
                break                           # the phone sent something newer: this wait gives its slot back
        if not self.remote.devices.active(did):
            return None
        info = self.remote.devices.password_info(did)
        shots = bool(rec.get("screenshots"))
        out = []
        for m in messages:
            if m.get("type") == "request":
                m = {**m, "request": phone_request(m.get("request") or {}, rec, info)}
            out.append(_clean(m, shots))
        return {"cursor": n, "messages": out, "reset": reset}

    def _op_answer(self, did, rec, args):
        devices = self.remote.devices
        requests = self.remote.app.runs.requests
        rid = str(args.get("request") or "")
        body = requests.body(rid)
        if body is None:
            raise Said("No such open request (it may have been answered or timed out).")
        kind = body.get("kind")
        if kind == "question":
            text = args.get("text")
            if not isinstance(text, str):
                raise Said("Answer a question with text.")
            reply = {"text": text[:_text_cap()]}
            what = "answered a question"
        elif kind == "approval":
            answer = args.get("answer")
            if answer == "always":
                self._log(did, rec, "refused: always", request=rid, tool=body.get("tool"))
                raise Said('"Always" can only be given at the PC.')
            if answer not in ("once", "session", "no"):
                raise Said("Answer with once, session or no.")
            need = needs_password(body.get("decision", ""))
            if need and answer == "session":
                self._log(did, rec, "refused: session for a risky kind", request=rid, decision=body.get("decision"))
                raise Said("From the phone this kind is allowed once at a time.")
            if need and answer != "no":
                fresh = devices.get(did) or {}
                if not all((fresh.get("kinds") or {}).get(k) for k in need):
                    self._log(did, rec, "refused: kind is PC-only", request=rid, decision=body.get("decision"))
                    raise Said("This kind of approval is answered only at the PC.")
                info = devices.password_info(did)
                if not info.get("set"):
                    self._log(did, rec, "refused: no phone password", request=rid, decision=body.get("decision"))
                    raise Said("Set a phone password for this phone at the PC to answer this from the phone.")
                if info.get("locked"):
                    self._log(did, rec, "refused: password locked", request=rid, decision=body.get("decision"))
                    raise Said("Five wrong passwords: risky answers from this phone are off until you turn them on at the PC.")
                try:
                    proof = unb64(args.get("proof") or "")
                except ValueError:
                    proof = b""
                if not devices.check_proof(did, proof):
                    after = devices.password_info(did)
                    self._log(did, rec, "refused: wrong phone password", request=rid, decision=body.get("decision"),
                              locked=bool(after.get("locked")))
                    raise Said("Wrong phone password." + (" Risky answers from this phone are now off until you turn "
                                                          "them on at the PC." if after.get("locked") else ""))
            reply = {"answer": answer}
            what = f"answered {answer}"
        else:
            raise Said("This request is answered only at the PC.")
        if not requests.answer(rid, reply):
            raise Said("No such open request (it may have been answered or timed out).")
        self._log(did, rec, what, request=rid, tool=body.get("tool"), decision=body.get("decision"))
        return {"answered": True}

    def _op_message(self, did, rec, args):
        runs = self.remote.app.runs
        sid = str(args.get("session") or "")
        text = args.get("text")
        if not isinstance(text, str):
            raise Said("Write a note.")
        runs.dir(sid)
        runs.message(sid, text[:_text_cap()], from_phone=True)
        self._log(did, rec, "note", session=sid, chars=len(text[:_text_cap()]))
        return {"sent": True}

    def _op_pause(self, did, rec, args):
        runs = self.remote.app.runs
        sid = str(args.get("session") or "")
        on = args.get("on", True)
        if not isinstance(on, bool):
            raise Said("on is true or false.")
        runs.dir(sid)
        runs.pause(sid, on)
        self._log(did, rec, "pause" if on else "unpause", session=sid)
        return {"status": runs.status(sid)}

    def _op_stop(self, did, rec, args):
        runs = self.remote.app.runs
        sid = str(args.get("session") or "")
        runs.dir(sid)
        if not runs.stop(sid):
            raise Said("That run is not going.")
        self._log(did, rec, "stop", session=sid)
        return {"stopped": True}

    # -- the Start level (start_goal's rules; resume and follow-up drop the PC's ticks, ask mode)

    def _op_start_options(self, did, rec, args):
        app = self.remote.app
        return {"folders": [{"i": i, "name": f["name"]} for i, f in enumerate(start_folders(app))],
                "toolsets": start_toolsets(app), "mode": "ask"}

    def _op_start(self, did, rec, args):
        sid = start_goal(self.remote.app, args.get("goal"), args.get("folder"), args.get("folder_name"),
                         args.get("toolsets"))
        self._log(did, rec, "goal (from phone, ask mode)", session=sid, from_phone=True,
                  folder=args.get("folder") if isinstance(args.get("folder"), int) else None,
                  toolsets=args.get("toolsets") if isinstance(args.get("toolsets"), list) else None,
                  chars=len(str(args.get("goal") or "")[:_text_cap()]))
        return {"session": sid}

    def _op_resume(self, did, rec, args):
        runs = self.remote.app.runs
        sid = str(args.get("session") or "")
        runs.dir(sid)
        _start_allowed(self.remote.app)
        runs.resume(sid, phone=True)
        self._log(did, rec, "resume (from phone, ask mode)", session=sid, from_phone=True)
        return {"session": sid}

    def _op_follow_up(self, did, rec, args):
        runs = self.remote.app.runs
        sid = str(args.get("session") or "")
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            raise Said("Write the next request.")
        runs.dir(sid)
        _start_allowed(self.remote.app)
        runs.follow_up(sid, text[:_text_cap()], phone=True)
        self._log(did, rec, "follow up (from phone, ask mode)", session=sid, from_phone=True,
                  chars=len(text[:_text_cap()]))
        return {"session": sid}
