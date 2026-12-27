"""The app's local HTTP server: the API of docs/designs/app.md and the interface's files.

This server can make the PC act, so three checks come before anything else:
  - it listens on 127.0.0.1 only;
  - Host must be this server's own (127.0.0.1:port or localhost:port), and an Origin, when
    sent, must be too: a web page in a browser cannot reach it, even by DNS rebinding;
  - every /api request carries the token (header X-Cuse-Token; ?token= only for the stream,
    which EventSource cannot give headers to), compared in constant time.
Static files come only from cuse/app/ui/, by resolved path, never a listing.
"""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .. import doc_view, platform_paths, skills
from . import answer_guard, store
from .runs import Hub, Refused, Runs
from .. import keylock

UI = Path(__file__).resolve().parent / "ui"
FILE_CAP = 200 * 1024
BODY_CAP = 1024 * 1024
KEEPALIVE = 15.0
ATTACHMENT_BYTES = None            # limits.md: no size cap of its own by default; the body cap still holds
# FILE_CAP, BODY_CAP, KEEPALIVE, IMAGE_CAP, DOC_CAP and ATTACHMENT_BYTES are the defaults of server.* in
# Settings › Limits (cuse/limits.py), read at each request through _limit; the body cap keeps its
# floor and ceiling (0 is the built-in maximum, never unlimited).
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
         ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
         ".ico": "image/x-icon", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8"}
# Files /file never serves, wherever they are: keys and secrets.
SECRET_NAMES = re.compile(r"^(keys\.dat|\.env(\..*)?|.*\.(pem|key|pfx|p12|kdbx)|id_(rsa|ed25519|ecdsa)(\.pub)?"
                          r"|\.git-credentials|\.netrc|_netrc|\.pgpass|\.npmrc|\.pypirc)$", re.I)
# Names that are secrets only inside a certain folder: .aws/credentials, .docker/config.json.
SECRET_IN_DIR = {"credentials": ".aws", "config.json": ".docker"}


def hidden_file(path: Path, phone: bool = False) -> str:
    """Why /file never shows `path`, or "". On the phone path the gate's own checks for secrets and
    credential stores (gate.secret_path) run on the resolved path as well."""
    if SECRET_NAMES.match(path.name):
        return "That file holds secrets; it is not shown."
    folder = SECRET_IN_DIR.get(path.name.lower())
    if folder and folder in {p.lower() for p in path.parts[:-1]}:
        return "That file holds secrets; it is not shown."
    if phone:
        from .. import gate
        if gate.secret_path(path):
            return "That file holds secrets or logins; it is not shown on the phone."
    return ""


def _limit(key: str, default):
    """[limits] `key` (floor and ceiling applied) when the current config sets it, else `default`,
    the module constant. An off entry set to 0 gives None (no limit)."""
    from .. import limits
    cfg = limits.current()
    table = getattr(cfg, "limits", None)
    if isinstance(table, dict) and key in table:
        return limits.get(cfg, key)
    return default


def body_cap() -> int:
    got = _limit("server.body_cap", BODY_CAP)
    return int(got) if got else BODY_CAP        # never None: server.body_cap has no "off"


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def ui_file(ui: Path, path: str) -> Path | None:
    """The interface's file for a request path, or None. /classic/ is the look before app-looks.md,
    frozen in ui/classic; a file that folder does not hold is the shared one."""
    rel = unquote(path).lstrip("/")
    roots = [ui]
    if rel.startswith("classic/"):
        rel, roots = rel[len("classic/"):], [ui / "classic", ui]
    rel = rel or "index.html"
    if "\\" in rel or "\x00" in rel or ":" in rel or any(p in ("..", ".", "") for p in rel.split("/")):
        return None
    for root in roots:
        target = (root / rel).resolve()
        if root in target.parents and target.is_file():
            return target
    return None


class App:
    """What the handlers share: the token, the runs, the stream, the flags."""

    @property
    def keepalive(self) -> float:
        """The event stream's keep-alive: what the caller gave, else server.keepalive (at each wait)."""
        if self._keepalive is not None:
            return self._keepalive
        return max(0.05, float(_limit("server.keepalive", KEEPALIVE)))

    def __init__(self, runs: Runs, hub: Hub, *, token: str | None = None, dev: bool = False,
                 keepalive: float | None = None, ui: Path = UI, reveal=None, version: str = "",
                 pick=None, launch=None):
        self.runs, self.hub = runs, hub
        self.token = token or secrets.token_urlsafe(32)
        self.dev, self._keepalive, self.ui = dev, keepalive, Path(ui).resolve()
        self.reveal = reveal or _explorer
        self.pick = pick or _pick_folder            # the native folder dialog (tests hand in their own)
        self.launch = launch or subprocess.Popen    # starts the bench (tests hand in their own)
        self.bench = None                           # the suite run this server started, if any
        self.version = version or _version()
        from .updates import Updates
        self.updates = Updates(self.version)
        self.port = 0
        self.closing = threading.Event()
        self.devices = None                         # paired phones and the remote listener (remote.for_app)
        self.remote = None
        self.telegram = None                        # the Telegram channel (channels.for_app), off by default
        self.push = None                            # the push (ntfy) channel (channels.get), off by default
        self.discord = self.slack = self.email = None   # watch-only notices (channels.md, step 2), off by default
        self.answer_guard = None                    # answer_guard.for_app() in the real app (app-v4.md, Safety)
        self.url_token = True                       # ?token= on the stream; False under the shell (--header-token-only)

    def config(self):
        return self.runs.config()


def _version() -> str:
    # The desktop shell passes its own version: a frozen server may carry no package metadata.
    if os.getenv("CUSE_APP_VERSION"):
        return os.environ["CUSE_APP_VERSION"]
    try:
        from importlib.metadata import version
        return version("cuse")
    except Exception:
        return "0.1.0"


def _explorer(folder: Path) -> None:
    subprocess.Popen(["explorer.exe", str(folder)])


_picking = threading.Lock()


def _pick_folder(start: str = "") -> str:
    """The Windows folder dialog, on top of other windows; "" when cancelled. It runs in a
    PowerShell -STA child (pick_folder.ps1, IFileOpenDialog), so the frozen server needs no GUI
    module of its own (tkinter is not bundled). The start folder goes in an environment variable,
    never into the command line."""
    if not _picking.acquire(blocking=False):
        raise ApiError(409, "A folder dialog is already open.")
    try:
        script = Path(__file__).with_name("pick_folder.ps1")
        env = {**os.environ, "CUSE_PICK_START": start or ""}
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            capture_output=True, env=env, timeout=3600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode != 0:
            raise ApiError(500, "The folder dialog could not open. " + done.stderr.decode("utf-8", "replace").strip()[:300])
        return done.stdout.decode("utf-8", "replace").strip()
    finally:
        _picking.release()


# ---------------------------------------------------------------- the handler

class Handler(BaseHTTPRequestHandler):
    server_version = "cuse"
    sys_version = ""
    app: App            # set on the subclass made by serve()

    def log_message(self, format, *args):       # no query strings (the stream's token) in any log
        if self.app.dev:
            sys.stderr.write(f"{self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}\n")

    # -- the checks

    def _own_host(self) -> bool:
        port = self.app.port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "").lower() not in allowed:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() not in {f"http://{h}" for h in allowed}:
            return False
        return True

    def _token_ok(self, query: dict, stream: bool) -> bool:
        given = self.headers.get("X-Cuse-Token") or ""
        if not given and stream and getattr(self.app, "url_token", True):     # off under the desktop shell
            given = (query.get("token") or [""])[0]
        return bool(given) and hmac.compare_digest(given.encode(), self.app.token.encode())

    # -- answering

    def _send(self, status: int, body: bytes, kind: str, extra: dict | None = None) -> None:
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

    def _json(self, status: int, data) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"),
                   "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _error(self, status: int, message: str) -> None:
        self._drain()
        self._json(status, {"error": message})

    def _drain(self) -> None:
        """Read a small body no route read before an early refusal (401, 403, 404): a socket closed
        with unread bytes is reset on Windows, and the reset can reach the client before the answer."""
        if getattr(self, "_read_body", True):
            return
        self._read_body = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if 0 < length <= body_cap():
            try:
                self.connection.settimeout(2)       # a client that never sends its body does not hold us
                self.rfile.read(length)
            except OSError:
                pass

    def _body(self) -> dict:
        self._read_body = True
        length = int(self.headers.get("Content-Length") or 0)
        if length > body_cap():
            raise ApiError(413, "The request is too large.")
        raw = self.rfile.read(length) if length else b""
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            raise ApiError(400, "The body is not JSON.") from None
        if not isinstance(data, dict):
            raise ApiError(400, "The body must be a JSON object.")
        return data

    # -- dispatch

    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    ASK_KEYS = ("kind", "tool", "args", "what", "why", "decision", "rule", "question", "options", "multi")

    def _unattended_ask(self) -> None:
        """unattended-asks.md 1: a scheduled or automation run asks the owner. The ask token can
        only open a request like a live run's (the approval card, the phone); it answers nothing."""
        given = self.headers.get("X-Cuse-Ask-Token") or ""
        token = getattr(self.app, "ask_token", "") or ""
        if not token or not hmac.compare_digest(given.encode(), token.encode()):
            return self._error(401, "Missing or wrong ask token.")
        body = self._body()
        sid = str(body.get("session") or "")
        req = body.get("body") if isinstance(body.get("body"), dict) else {}
        req = {k: req[k] for k in self.ASK_KEYS if k in req}
        if not re.fullmatch(r"[\w.-]{1,80}", sid) or req.get("kind") not in ("approval", "question"):
            return self._error(400, "An ask needs a session and an approval or a question.")
        req.update(unattended=True, always=False)
        from .. import limits as catalogue
        most = float(catalogue.value(self.app.config(), "schedule.ask_seconds") or 3600)
        try:
            seconds = min(max(1.0, float(body.get("seconds") or most)), most)
        except (TypeError, ValueError):
            seconds = most
        answer = self.app.runs.requests.ask(sid, req, seconds)
        self._json(200, {"answer": answer})

    def _handle(self, method: str) -> None:
        self._read_body = method == "GET"
        try:
            if not self._own_host():
                return self._error(403, "This server answers only its own window.")
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if not url.path.startswith("/api/"):
                if method != "GET":
                    return self._error(405, "Only GET for files.")
                return self._static(url.path)
            if url.path == "/api/asks" and method == "POST":     # unattended-asks.md: its own token
                return self._unattended_ask()
            stream = url.path == "/api/stream" and method == "GET"
            if not self._token_ok(query, stream):
                return self._error(401, "Missing or wrong token.")
            if stream:
                return self._stream()
            if method == "GET" and PANE_FRAMES.match(url.path):     # browser-pane.md: header token only
                return pane_frames(self, PANE_FRAMES.match(url.path)["sid"])
            route = ROUTES.match(method, url.path)
            if route is None:
                return self._error(404, f"No such route: {method} {url.path}")
            fn, params = route
            body = self._body() if method in ("POST", "PUT") else {}
            guard = getattr(self.app, "answer_guard", None)
            if guard is None and (self.headers.get("X-Cuse-Press") or "").startswith("uac:"):
                return self._error(409, answer_guard.NO_KEYS)      # nothing here can ask Windows: never taken unasked
            if guard is not None and (why := guard.refuse_request(method, url.path, body, self.headers.get("X-Cuse-Press"), self.app, self.headers.get("X-Cuse-Press-Why"))):
                return self._error(409, why)    # app-v4.md, Safety: answers and gate writes need the person's press
            if guard is not None and (why := guard.refuse_hello(method, url.path, body=body)):
                return self._error(403, why)    # a key or a sign-in from the window: Windows Hello first
            result = fn(self.app, body=body, query=query, **params)
            if isinstance(result, Raw):
                return self._send(200, result.body, result.kind, result.headers)
            status, data = result if isinstance(result, tuple) else (200, result)
            self._json(status, data)
        except ApiError as e:
            self._error(e.status, str(e))
        except Refused as e:
            self._error(e.status, str(e))
        except ValueError as e:
            self._error(400, str(e))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:          # never a trace to the client: the kind of failure only
            sys.stderr.write(f"cuse.app: {method} {urlsplit(self.path).path} failed: {type(e).__name__}\n")
            try:
                self._error(500, f"The server failed ({type(e).__name__}).")
            except OSError:
                pass

    # -- static files

    def _static(self, path: str) -> None:
        target = ui_file(self.app.ui, path)
        if target is None:
            return self._error(404, "Not found.")
        kind = TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        # no-cache: the window asks again each time (local, so cheap), so an updated UI shows on
        # the next start instead of up to five minutes later.
        cache = "no-store" if self.app.dev else "no-cache"
        self._send(200, target.read_bytes(), kind, {"Cache-Control": cache})

    # -- the event stream

    def _stream(self) -> None:
        q = self.app.hub.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b": connected\n\n")
            for message in self.app.runs.hello():
                self._event(message)
            self.wfile.flush()
            while not self.app.closing.is_set():
                try:
                    message = q.get(timeout=self.app.keepalive)
                except Exception:           # queue.Empty: a comment keeps the connection open
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    continue
                if message is None:
                    break
                self._event(message)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass                            # the client went away
        finally:
            self.app.hub.unsubscribe(q)
            self.close_connection = True

    def _event(self, message: dict) -> None:
        data = json.dumps(message, ensure_ascii=False, default=str)
        self.wfile.write(f"data: {data}\n\n".encode("utf-8"))


# ---------------------------------------------------------------- routes

class Routes:
    """(method, "/api/sessions/{id}") patterns to functions(app, body, query, **params)."""

    def __init__(self):
        self.table: list[tuple[str, re.Pattern, object]] = []
        self.patterns: list[str] = []           # the pattern string of each table row ("/api/sessions/{sid}/stop")

    def __call__(self, method: str, pattern: str):
        regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

        def add(fn):
            self.table.append((method, regex, fn))
            self.patterns.append(pattern)
            return fn
        return add

    def match(self, method: str, path: str):
        for m, regex, fn in self.table:
            found = regex.match(path)
            if found and m == method:
                return fn, {k: unquote(v) for k, v in found.groupdict().items()}
        return None

    def match_full(self, method: str, path: str):
        """Like match, with the route's pattern string too: (fn, params, pattern) or None."""
        for (m, regex, fn), pattern in zip(list(self.table), list(self.patterns)):
            found = regex.match(path)
            if found and m == method:
                return fn, {k: unquote(v) for k, v in found.groupdict().items()}, pattern
        return None


ROUTES = Routes()
route = ROUTES


class Raw:
    """A route's answer that is not JSON: bytes, a content type and extra headers."""

    def __init__(self, body: bytes, kind: str, headers: dict | None = None):
        self.body, self.kind, self.headers = body, kind, headers or {}


def _providers(cfg) -> list[dict]:
    return [{"name": name, "kind": p.get("kind", "openai"), "url": p.get("url", ""),
             "has_key": store.provider_has_key(name, p, cfg.root), "needs_key": bool(p.get("key_env"))}
            for name, p in cfg.providers.items()]


@route("GET", "/api/state")
def state(app, **_):
    from .. import bot_checks
    cfg = app.config()
    return {"version": app.version, "home": str(cfg.root), "workdir": str(app.runs.workdir(cfg)),
            "first_run": first_run(cfg), "first_choices": first_choices(),
            "config": {**store.settings(cfg), "max_running": app.runs.max_running},
            "providers": _providers(cfg), "locks": org_locks(), "user": _user_name(),
            "editions": {"bot_checks": bot_checks.AVAILABLE}}   # internal notes


def _user_name() -> str:
    """The Windows account's name, for the sidebar's profile chip (this PC only)."""
    import getpass
    try:
        return getpass.getuser()
    except Exception:
        return ""


def org_locks() -> dict:
    """The organization's locks (policy.py LOCKS), for Settings to grey what they set. A file that
    cannot be read locks what it could have: security_auto, admin_helper and project trust."""
    from .. import policy
    try:
        return dict(policy.read_org()[1])
    except Exception:
        return {"security_auto": False, "admin_helper": False, "project_trust": False, "bot_checks": False,
                "unreadable": True}


_first = {"at": -1e9, "value": None, "key": None}


def first_choices() -> list[dict]:
    """The hosted providers the first-run sheet offers: name, label, url, model, and where credit is added."""
    from ..tui import firstrun
    return [{"name": p, **{k: firstrun.PROVIDERS[p][k] for k in ("label", "url", "model", "credit")}}
            for p in firstrun.CHOICE]


def first_run(cfg) -> bool:
    """True when the main model cannot run: no provider in the driver's chain has a key, and none is
    an Ollama (the person chose it, so it counts while it is closed). Kept a minute."""
    chain = cfg.chain("driver")
    key = (str(cfg.root), json.dumps([chain, cfg.providers], sort_keys=True, default=str))
    if _first["key"] == key and time.monotonic() - _first["at"] < 60:
        return _first["value"]
    used = {n: cfg.providers[n] for n in (m.partition(":")[0] for m in chain) if n in cfg.providers}
    value = not any(_is_ollama(p) or store.provider_has_key(n, p, cfg.root) for n, p in used.items())
    _first.update(at=time.monotonic(), value=value, key=key)
    return value


def _is_ollama(p: dict) -> bool:
    return p.get("kind") == "ollama" or ":11434" in str(p.get("url", ""))


def _ollama_tags(p: dict, timeout: float):
    """Ollama's answer to /api/tags (the models it has); raises when there is none."""
    from .. import llm
    url = str(p.get("url", "")).rstrip("/")
    if "{host}" in url:
        url = url.replace("{host}", llm._ollama_host())
    r = llm._HTTP.get(re.sub(r"/v1$", "", url) + "/api/tags", timeout=timeout)
    r.raise_for_status()
    return r


def _ollama_answers(p: dict) -> bool:
    try:
        _ollama_tags(p, 1)
        return True
    except Exception:
        return False


@route("GET", "/api/sessions")
def sessions(app, query, **_):
    """Every session, newest first; with q, the runs whose logs hold those words, best first
    (cuse/search.py), each with its snippets. If the index cannot be used, the goal filter."""
    q = (query.get("q") or [""])[0].strip()
    if not q:
        return _marked(app.runs.list())
    from .. import search
    try:
        hits = search.find(app.runs.root, q, limit=None)
    except Exception:               # no FTS5, a locked or unreadable index: search goals only
        return _marked(app.runs.list(q))
    rows = []
    for hit in hits:
        try:
            rows.append({**app.runs.summary(hit["id"]), "snippets": hit["snippets"]})
        except (OSError, ValueError, Refused):
            continue                # removed since it was indexed
    return _marked(rows)


def _marked(rows: list[dict]) -> list[dict]:
    """Each summary with `scheduled`: the schedule id from its start event (cuse run-scheduled), or None."""
    for row in rows:
        if "folder" not in row:
            continue
        row["scheduled"] = None
        try:
            with open(Path(row["folder"]) / "events.jsonl", encoding="utf-8") as f:
                row["scheduled"] = json.loads(f.readline() or "{}").get("scheduled")
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return rows


@route("GET", "/api/schedules")
def schedules(app, **_):
    """The schedules in <home>/schedules.toml, each with whether its system task exists, its next
    start (`next`, local time or None) and its newest run (`last`: id, status, refused, or None)."""
    from .. import schedule
    root = app.config().root
    try:
        installed = schedule.installed()
    except Exception:
        installed = set()
    try:
        last = schedule.last_runs(app.runs.root)
    except Exception:
        last = {}
    stopped = schedule.paused(root)
    return [{**s, "installed": s["id"] in installed, "when": schedule.when(s), "last": last.get(s["id"]),
             "next": None if stopped else schedule.next_run(s)} for s in schedule.load(root)]


@route("GET", "/api/schedule-history")
def schedule_history(app, **_):
    """Every scheduled and automation run, skip and not-run, newest first
    (docs/designs/scheduled-history.md), each with its goal and where it came from."""
    from .. import automations, schedule
    from . import event_runs
    root = app.config().root
    sources = {}
    try:
        for s in schedule.load(root):
            sources[s["id"]] = {"goal": s["goal"], "kind": "schedule", "when": schedule.when(s)}
    except Exception:
        pass
    try:
        for a in automations.load(root):
            sources[f"auto-{a['id']}"] = {"goal": a["goal"], "kind": "automation", "when": event_runs.when(a)}
    except Exception:
        pass
    goals = {}
    entries = schedule.history(root, app.runs.root)
    for e in entries:
        src = sources.get(e["id"])
        if src:
            e["goal"], e["source"] = src["goal"], src["kind"]
            continue
        e["source"] = "gone"
        if e.get("session") and e["id"] not in goals:
            try:
                goals[e["id"]] = app.runs.summary(e["session"])["goal"]
            except Exception:
                pass
    for e in entries:
        if e["source"] == "gone":
            e["goal"] = goals.get(e["id"], "")
            sources.setdefault(e["id"], {"goal": e["goal"], "kind": "gone", "when": ""})
    return {"entries": entries, "sources": sources}


# Making and changing schedules: the app only (docs/designs/scheduled-app.md). The phone router
# keeps these at the laptop; a phone reads the list above and nothing more.
SCHEDULE_SYSTEM = True              # tests set False: no real system task


def _schedule_call(fn):
    from .. import schedule
    try:
        return fn(schedule)
    except schedule.ScheduleError as e:
        raise ApiError(404 if str(e).startswith("There is no schedule") else 400, str(e)) from None


def _schedule_fields(body) -> dict:
    from .. import schedule
    return {k: body[k] for k in schedule.EDITABLE if k in body}


@route("POST", "/api/schedules")
def add_schedule(app, body, **_):
    cfg = app.config()
    root = cfg.root
    f = _schedule_fields(body)
    f["workdir"] = f.get("workdir") or str(app.runs.workdir(cfg))     # the app's folder, not the server's cwd
    sid = _schedule_call(lambda sc: sc.add(root, f.pop("goal", ""), system=SCHEDULE_SYSTEM, **f))
    return 201, {"id": sid}


@route("PUT", "/api/schedules/{sid}")
def edit_schedule(app, body, sid, **_):
    root = app.config().root
    return _schedule_call(lambda sc: sc.update(root, sid, _schedule_fields(body), system=SCHEDULE_SYSTEM))


@route("DELETE", "/api/schedules/{sid}")
def delete_schedule(app, sid, **_):
    root = app.config().root
    _schedule_call(lambda sc: sc.remove(root, sid, system=SCHEDULE_SYSTEM))
    return {"ok": True}


@route("POST", "/api/schedules/{sid}/enabled")
def enable_schedule(app, body, sid, **_):
    root = app.config().root
    _schedule_call(lambda sc: sc.set_enabled(root, sid, bool(body.get("on"))))
    return {"ok": True}


@route("GET", "/api/schedule-pause")
def schedule_pause(app, **_):
    from .. import schedule
    return {"paused": schedule.paused(app.config().root)}


@route("PUT", "/api/schedule-pause")
def set_schedule_pause(app, body, **_):
    from .. import schedule
    root = app.config().root
    (schedule.pause if body.get("paused") else schedule.resume)(root)
    return {"paused": schedule.paused(root)}


# Settings › Automations (docs/designs/automations.md, "In the app"): runs set off by files, a
# webhook or a mail. At this PC only (not in the phone's table); a mail password needs the Windows
# prompt first (answer_guard.HELLO).

def _automation_call(app, fn, watch=False):
    from .. import automations
    from . import event_runs
    try:
        out = fn(event_runs, app.config().root)
    except automations.AutomationError as e:
        raise ApiError(404 if isinstance(e, event_runs.NotThere) else 400, str(e)) from None
    if watch:
        event_runs.see_watched(app)
    return out


@route("GET", "/api/automations")
def automations_list(app, **_):
    return _automation_call(app, lambda ev, root: ev.listing(root))


@route("POST", "/api/automations")
def add_automation(app, body, **_):
    """The id; for a webhook also its `token`, which no later answer holds."""
    folder = str(app.runs.workdir(app.config()))
    return 201, _automation_call(app, lambda ev, root: ev.add(root, body, folder), watch=True)


@route("PUT", "/api/automations/{aid}")
def edit_automation(app, aid, body, **_):
    return _automation_call(app, lambda ev, root: ev.edit(root, aid, body), watch=True)


@route("DELETE", "/api/automations/{aid}")
def delete_automation(app, aid, **_):
    _automation_call(app, lambda ev, root: ev.remove(root, aid))
    return {"ok": True}


@route("POST", "/api/automations/{aid}/enabled")
def enable_automation(app, aid, body, **_):
    _automation_call(app, lambda ev, root: ev.enable(root, aid, bool(body.get("on"))), watch=True)
    return {"ok": True}


@route("PUT", "/api/automations/{aid}/password")
def automation_password(app, aid, body, **_):
    """Kept as `cuse automation mail-password` keeps it; the answer says only that one is saved.
    The body names the server, port and user it was typed for (event_runs.keep_password)."""
    return _automation_call(app, lambda ev, root: ev.keep_password(root, aid, body))


def _not_blocked(app):
    """An update that is required stops new work here too, so an old window cannot skip it."""
    why = app.updates.blocked()
    if why:
        raise ApiError(426, f"{why} Update cuse to start tasks.")


@route("GET", "/api/update")
def update_status(app, query, **_):
    return app.updates.status(refresh=(query.get("refresh") or [""])[0] == "1")


@route("POST", "/api/sessions")
def create(app, body, **_):
    _not_blocked(app)
    # Every option the new-task form sends: the ticks (sign_ins, admin, bot_checks, plan) and the
    # profile too. Before 29 Nov only the first six reached the run, so every tick was ignored.
    # from_phone is set only by the phone path (remote.start_goal), never by the desktop body.
    from .runs import OPTIONS
    options = {k: body.get(k) for k in OPTIONS if k != "from_phone"}
    return 201, {"id": app.runs.start(body.get("goal", ""), options)}


@route("GET", "/api/sessions/{sid}/events")
def events(app, sid, query, **_):
    try:
        after = int((query.get("after") or ["-1"])[0])
    except ValueError:
        raise ApiError(400, "after must be a number.") from None
    app.runs.dir(sid)
    events = app.runs.events(sid)
    return {"events": [e for e in events if e.get("seq", 0) > after],
            "status": app.runs.status(sid), "pending": app.runs.requests.pending(sid),
            **app.runs.details(sid, events)}


@route("POST", "/api/sessions/{sid}/stop")
def stop(app, sid, **_):
    app.runs.dir(sid)
    if not app.runs.stop(sid):
        raise ApiError(409, "That run is not going.")
    return {"ok": True}


@route("POST", "/api/sessions/{sid}/calls/{call}/stop")
def stop_call(app, sid, call, **_):
    """Stop command: ends that one command (its process tree, by id), not the run."""
    app.runs.dir(sid)
    app.runs.stop_call(sid, call)
    return {"ok": True}


@route("POST", "/api/sessions/{sid}/resume")
def resume(app, sid, **_):
    _not_blocked(app)
    if getattr(app, "panes", None):
        _panes(app).before_run(sid, False)      # the pane's own browser closes: one at a time
    app.runs.resume(sid)
    return {"ok": True}


@route("POST", "/api/reload")
def reload_route(app, body, **_):
    """reload.md: the app reads its settings at each run; this restarts MCP servers and says
    what the next run will have."""
    from .. import reload as reload_module
    cfg = app.config()
    return {"ok": True, "lines": reload_module._reload_mcp() + reload_module._counts(cfg, None)}


@route("POST", "/api/sessions/{sid}/message")
def message(app, sid, body, **_):
    _not_blocked(app)
    app.runs.dir(sid)
    app.runs.message(sid, body.get("text", ""), now=bool(body.get("now")))     # steering.md 2
    return {"ok": True}


@route("DELETE", "/api/sessions/{sid}")
def delete(app, sid, **_):
    app.runs.delete(sid)
    return {"ok": True}


@route("GET", "/api/sessions/{sid}/tasks")
def tasks_list(app, sid, **_):
    return app.runs.tasks(sid)


@route("POST", "/api/sessions/{sid}/tasks/{tid}/cancel")
def task_cancel(app, sid, tid, **_):
    return app.runs.task_act(sid, tid, "cancel")


@route("POST", "/api/sessions/{sid}/tasks/{tid}/message")
def task_message(app, sid, tid, body=None, **_):
    return app.runs.task_act(sid, tid, "message", (body or {}).get("text", ""))


@route("GET", "/api/sessions/{sid}/changes")
def changes(app, sid, **_):
    return app.runs.changes(sid)


@route("GET", "/api/sessions/{sid}/diff")
def change_diff(app, sid, query, **_):
    """?path=: a changed file against the copy kept before this session first changed it."""
    path = (query.get("path") or [""])[0]
    if not path:
        raise ApiError(400, "path names a file this session changed")
    return app.runs.diff(sid, path)


@route("POST", "/api/sessions/{sid}/undo")
def undo_change(app, sid, body, **_):
    n = body.get("n")
    if n is not None and (not isinstance(n, int) or isinstance(n, bool)):
        raise ApiError(400, "n must be a change number.")
    return {"restored": app.runs.undo(sid, n)}


@route("GET", "/api/sessions/{sid}/file")
def read_file(app, sid, query, **_):
    """?path=: a file's text, or a picture. &view=1 adds its `kind` and what the viewer draws;
    &raw=1 gives a PDF's bytes (docs/designs/doc-viewer.md)."""
    raw = (query.get("path") or [""])[0]
    if not raw or "\x00" in raw:
        raise ApiError(400, "Give a path.")
    folders = [platform_paths.resolved(f) for f in app.runs.folders(sid)]
    path = Path(raw)
    path = platform_paths.resolved(path if path.is_absolute() else folders[0] / path)      # the network is not asked before the 403
    if not any(path == f or f in path.parents for f in folders) \
            and str(path) not in {a["path"] for a in app.runs.artifacts(sid)}:     # a file the run wrote
        raise ApiError(403, "Only files under the session's folder or its working folder, or files the run wrote.")
    from .runs import from_full_phone
    why = hidden_file(path, phone=from_full_phone())
    if why:
        raise ApiError(403, why)
    if not path.is_file():
        raise ApiError(404, "No such file.")
    size = path.stat().st_size
    if query.get("raw") == ["1"]:
        if from_full_phone():       # its masking of secrets cannot read a PDF's bytes
            raise ApiError(403, "A PDF is shown on the PC only.")
        return _raw_pdf(path, size)
    view = query.get("view") == ["1"]
    kind = IMAGE_TYPES.get(path.suffix.lower())
    if kind:                                    # a picture: as a data URL, up to IMAGE_CAP
        image_cap = _limit("server.image_cap", IMAGE_CAP)
        if image_cap is not None and size > image_cap:
            raise ApiError(413, f"The picture is over {image_cap / (1024 * 1024):g} MB; open its folder instead.")
        import base64
        return {"path": str(path), "size": size, "truncated": False, "image": True, **({"kind": "image"} if view else {}),
                "content": f"data:{kind};base64,{base64.b64encode(path.read_bytes()).decode()}"}
    file_cap = _limit("server.file_cap", FILE_CAP)       # None: the whole file
    if view:
        return {"path": str(path), "size": size, "truncated": False,
                **doc_view.view(path, file_cap, _limit("server.image_cap", IMAGE_CAP))}
    with open(path, "rb") as f:
        data = f.read(file_cap) if file_cap is not None else f.read()
    return {"path": str(path), "size": size, "truncated": file_cap is not None and size > file_cap,
            "content": data.decode("utf-8", errors="replace")}


def _raw_pdf(path: Path, size: int) -> Raw:
    if not doc_view.is_pdf(path):
        raise ApiError(415, "Only a PDF is given as it is.")
    doc_cap = _limit("server.doc_cap", DOC_CAP)
    if doc_cap is not None and size > doc_cap:
        raise ApiError(413, f"The PDF is over {doc_cap / (1024 * 1024):g} MB; open its folder instead.")
    return Raw(path.read_bytes(), "application/pdf",
               {"Content-Disposition": "attachment", "Cache-Control": "no-store"})


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp"}
IMAGE_CAP = 5 * 1024 * 1024
DOC_CAP = 50 * 1024 * 1024           # a PDF, whole (&raw=1)


# ---- run controls (docs/designs/app-controls.md)

def _seq(body) -> int:
    seq = body.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        raise ApiError(400, "seq must be an event number.")
    return seq


@route("POST", "/api/sessions/{sid}/pause")
def pause(app, sid, **_):
    app.runs.dir(sid)
    app.runs.pause(sid, True)
    return {"ok": True, "status": app.runs.status(sid)}


@route("POST", "/api/sessions/{sid}/unpause")
def unpause(app, sid, **_):
    app.runs.dir(sid)
    app.runs.pause(sid, False)
    return {"ok": True, "status": app.runs.status(sid)}


@route("POST", "/api/sessions/{sid}/mode")
def set_mode(app, sid, body, **_):
    """A going run's permission mode, from its next action on. A looser one needs the person's press (answer_guard)."""
    if sid not in app.runs.live:            # dir() reads the settings: broken ones must not hold back a stricter mode
        app.runs.dir(sid)
    return {"ok": True, "mode": app.runs.set_mode(sid, body.get("mode"), body.get("was"))}


@route("POST", "/api/sessions/{sid}/checkpoint")
def checkpoint(app, sid, body, **_):
    app.runs.dir(sid)
    return app.runs.checkpoint(sid, str(body.get("label") or ""))


@route("POST", "/api/sessions/{sid}/from-prompt")
def from_prompt(app, sid, body, **_):
    """Branch, Retry or Edit at one of the person's prompts: body {seq, action, text}."""
    if body.get("action") != "branch":
        _not_blocked(app)
    return 201, app.runs.from_prompt(sid, _seq(body), str(body.get("action") or ""), body.get("text"))


@route("POST", "/api/sessions/{sid}/rewind")
def rewind(app, sid, body, **_):
    app.runs.dir(sid)
    return 201, app.runs.rewind(sid, _seq(body))


@route("POST", "/api/sessions/{sid}/follow_up")
def follow_up(app, sid, body, **_):
    app.runs.dir(sid)
    # research-pane.md 6: the pane's own browser closes first (one browser at a time); with
    # "pane": true the new run is offered what the person did there.
    note = _panes(app).before_run(sid, body.get("pane") is True) if getattr(app, "panes", None) else ""
    app.runs.follow_up(sid, body.get("text", ""), body.get("effort"), body.get("mode"))
    live = app.runs.live.get(sid)
    if note and live is not None:
        live.inbox.put({"pane": note})
    return {"ok": True}


@route("GET", "/api/sessions/{sid}/artifacts")
def artifacts(app, sid, **_):
    app.runs.dir(sid)
    out = app.runs.artifacts(sid)
    seen = {a["path"] for a in out}
    for p in _pages(app, sid):      # pages the run published (tools/artifacts.py)
        if str(p) not in seen:
            out.append({"path": str(p), "name": p.name, "how": "publish", "exists": True,
                        "size": p.stat().st_size, "image": False, "page": True})
    return out


PAGE_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'unsafe-inline'; "
            "sandbox allow-scripts")


def _pages(app, sid) -> list[Path]:
    """The pages a session published: <its working folder>/artifacts/*.html."""
    folder = (app.runs.folders(sid)[1] / "artifacts").resolve()
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.html") if p.is_file() and p.resolve().parent == folder)


@route("GET", "/api/artifacts/{sid}/{name}")
def artifact_page(app, sid, name, **_):
    app.runs.dir(sid)
    if "/" in name or "\\" in name or chr(0) in name or name.startswith(".") or not name.endswith(".html"):
        raise ApiError(404, "No such page.")
    for p in _pages(app, sid):
        if p.name == name:
            return Raw(p.read_bytes(), "text/html; charset=utf-8",
                       {"Content-Security-Policy": PAGE_CSP, "Cache-Control": "no-store"})
    raise ApiError(404, "No such page.")


@route("GET", "/api/sessions/{sid}/export")
def export(app, sid, query, **_):
    app.runs.dir(sid)
    return app.runs.export(sid, (query.get("format") or ["md"])[0])


@route("POST", "/api/pick-folder")
def pick_folder(app, body, **_):
    start = str(body.get("start") or "")
    return {"path": app.pick(start if start and Path(start).is_dir() else "")}


@route("GET", "/api/doctor")
def doctor(app, **_):
    """The checks of `cuse doctor` (less the terminal's size), the home folder, the versions."""
    cfg = app.config()
    rows = []
    try:
        from ..tui import commands
        rows = [{"what": w, "ok": ok, "detail": d} for w, ok, d in commands.doctor_rows(cfg) if w != "terminal"]
    except Exception as e:
        rows.append({"what": "checks", "ok": False, "detail": f"could not run: {type(e).__name__}"})
    home = Path(cfg.root)
    try:
        probe = home / f".write-test-{secrets.token_hex(3)}"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        rows.append({"what": "home", "ok": True, "detail": f"{home} (writable)"})
    except OSError as e:
        rows.append({"what": "home", "ok": False, "detail": f"{home}: {type(e).__name__}"})
    rows.append({"what": "versions", "ok": True,
                 "detail": f"cuse {app.version}, Python {sys.version.split()[0]}"})
    return {"rows": rows}


@route("GET", "/api/doctor/security")
def doctor_security(app, **_):
    """cuse.doctor.security: the findings, worst first. Read-only: nothing is fixed from here."""
    from .. import doctor as doctor_module
    return {"rows": [{"severity": f.severity, "what": f.what, "fix": f.fix}
                     for f in doctor_module.security(app.config())]}


# ---- connections: MCP servers and hooks, read-only (edited in cuse.toml)

@route("GET", "/api/mcp")
def mcp_status(app, **_):
    """Each configured MCP server with the manager's status; one not started yet says so."""
    from .. import mcp, monitor
    cfg = app.config()
    status = mcp.manager().status()
    ours = monitor.entry(getattr(cfg, "monitor", None))        # [monitor] stands for it: no entry to edit or delete
    rows = []
    for name in sorted(set(cfg.mcp or {}) | set(status)):
        info = status.get(name)
        spec = (cfg.mcp or {}).get(name) or {}
        switch = name == monitor.NAME and ours is not None and spec == ours
        rows.append({"name": name, "configured": name in (cfg.mcp or {}) and not switch, "switch": switch,
                     "command": str(spec.get("command") or "") if isinstance(spec, dict) else "",
                     "state": "not started yet" if info is None else "running" if info["ok"] else "failed",
                     "error": str((info or {}).get("error") or ""), "tools": list((info or {}).get("tools") or []),
                     "skipped": list((info or {}).get("skipped") or []),
                     # Live state (W20): tools held for approval, version, idle stop, failure, restarts.
                     "held": list((info or {}).get("held") or []), "version": str((info or {}).get("version") or ""),
                     "idle": bool((info or {}).get("idle")), "failed": str((info or {}).get("failed") or ""),
                     "restarts": int((info or {}).get("restarts") or 0)})
    return {"servers": rows}


@route("GET", "/api/hooks")
def hooks_list(app, **_):
    """The person's own [[hooks]] of <home>/cuse.toml (editable), and apart, read-only, the hooks a
    run gets from elsewhere (a trusted plugin, a CUSE_CONFIG file): never copied into cuse.toml."""
    from .. import hooks
    from . import connections
    cfg = app.config()
    keys = ("name", "on", "kind", "match", "run", "path", "match_path", "timeout")
    own = connections.own_hooks(cfg.root)
    others = [h for h in (cfg.hooks or []) if isinstance(h, dict) and h not in own]
    return {"hooks": [{k: h.get(k) for k in keys} for h in own],
            "elsewhere": [{k: h.get(k) for k in keys} for h in others],
            "events": list(hooks.EVENTS), "kinds": list(hooks.KINDS)}


# Settings › Hooks and MCP (profiles-app.md): written to cuse.toml, checked first. Not in the
# phone's table, so laptop-only; no press of the person's is asked for (answer_guard).
@route("PUT", "/api/hooks")
def hooks_save(app, body, **_):
    """{"hooks": [entry, ...], "renamed": {old: new}}: the whole list, in order."""
    from . import connections
    try:
        connections.save_hooks(app.config().root, (body or {}).get("hooks"), (body or {}).get("renamed"))
    except connections.ConnectionError_ as e:
        raise ApiError(400, str(e)) from None
    return hooks_list(app)


@route("GET", "/api/mcp/{name}")
def mcp_entry(app, name, **_):
    from . import connections
    try:
        return {"name": name, "entry": connections.read_mcp(app.config().root, name)}
    except connections.ConnectionError_ as e:
        raise ApiError(404, str(e)) from None


@route("PUT", "/api/mcp/{name}")
def mcp_save(app, name, body, **_):
    """{"entry": {...}, "rename": "new-name"}: a new server, or in place of the old."""
    from . import connections
    body = body or {}
    try:
        return connections.save_mcp(app.config().root, name, body.get("entry"), body.get("rename"), bool(body.get("new")))
    except connections.ConnectionError_ as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/mcp/{name}")
def mcp_delete(app, name, **_):
    from . import connections
    try:
        if not connections.delete_mcp(app.config().root, name):
            raise ApiError(404, f"no server {name!r} in cuse.toml")
    except connections.ConnectionError_ as e:
        raise ApiError(400, str(e)) from None
    return {"ok": True}


# ---- context and compaction of a session (loop.context_report, loop.compact_now)

def _run_config(app, sid):
    options = app.runs._options(sid)
    return app.runs._configure(app.runs._settings(options), options)


@route("GET", "/api/sessions/{sid}/context")
def session_context(app, sid, **_):
    from .. import loop, spend, usage
    live = app.runs.live.get(sid)
    session = live.session if live else app.runs._load(sid)
    report = loop.context_report(session, _run_config(app, sid))
    report["running"] = bool(live and app.runs.running(sid))
    run = spend.live_run(live.control) if report["running"] else None
    if run is not None:         # the ends hold what earlier turns cost, the run what this one has so far
        report["spent"] = usage.session_total(session.events(), run)["cost"]
    report["in_call"] = bool(live and live.control.get("in_call"))
    return report


@route("GET", "/api/sessions/{sid}/usage")
def session_usage(app, sid, **_):
    """/usage (usage.md): context, the spend limit, spend by source, today and this week."""
    from .. import spend, usage
    live = app.runs.live.get(sid)
    session = live.session if live else app.runs._load(sid)
    run = spend.live_run(live.control) if live and app.runs.running(sid) else None
    return usage.report(session, _run_config(app, sid), session.dir.parent, run=run)


@route("POST", "/api/sessions/{sid}/aside")
def session_aside(app, sid, body=None, **_):
    """A side question (side-chats-forks-tasks.md 1): answered from the conversation with no
    tools, saved in asides.jsonl; the log gets only its `usage` event (compaction-next.md 2),
    or the live run counts it. Fine while the run goes."""
    from .. import aside, spend
    question = str((body or {}).get("question") or "").strip()
    if not question:
        raise ApiError(400, "Ask something.")
    live = app.runs.live.get(sid)
    session = live.session if live else app.runs._load(sid)
    run = spend.live_run(live.control) if live and app.runs.running(sid) else None
    try:
        row = aside.ask(session, _run_config(app, sid), question, run=run)
    except aside.SpendLimit as e:
        raise ApiError(409, str(e)) from None
    except ApiError:
        raise
    except Exception as e:                      # no model, no key, a failed call: one plain line
        raise ApiError(502, f"The side chat failed: {str(e)[:200]}") from None
    return {"text": row["text"], "cost": row["cost"], "time": row["time"]}


@route("GET", "/api/sessions/{sid}/aside")
def session_asides(app, sid, **_):
    from .. import aside
    return aside.list_asides(app.runs.dir(sid))


@route("GET", "/api/sessions/{sid}/family")
def session_family(app, sid, **_):
    """The session tree holding this one (tree.family) as JSON, for the fork switcher."""
    import json as _json
    from .. import tree
    app.runs.dir(sid)
    try:
        nodes = tree.family(app.runs.root, sid)
    except ValueError:
        raise ApiError(404, "No such session.") from None

    def started(n):
        try:
            with open(app.runs.root / n.id / "events.jsonl", "rb") as f:
                return _json.loads(f.readline()).get("t")
        except (OSError, ValueError):
            return None
    return {"current": sid,
            "nodes": [{"id": n.id, "parent": n.parent, "at": n.at, "status": n.status, "first": n.first,
                       "last": n.last, "started": started(n)} for n in nodes]}


@route("POST", "/api/sessions/{sid}/compact")
def session_compact(app, sid, body, **_):
    """Compact now (conversation.md, section 2): at once when the run has ended; while it runs,
    queued for its next step; refused while a model call is under way, or when the spend limit is
    used up. With words, the messages they name are pinned first (compaction-next.md 3)."""
    from .. import loop, spend
    app.runs.dir(sid)
    keep = " ".join(str(body.get("keep") or "").split())[:500]
    live = app.runs.live.get(sid)
    config = _run_config(app, sid)
    if live and app.runs.running(sid):
        if live.control.get("in_call"):
            raise ApiError(409, "The model is answering now; compact when this step's call is back.")
        refused = spend.refusal(live.session, config, spend.live_run(live.control))
        if refused:
            raise ApiError(409, refused)
        live.control["compact"] = keep
        return 202, {"queued": True}
    session = app.runs._load(sid)
    refused = spend.refusal(session, config)
    if refused:
        raise ApiError(409, refused)
    return loop.compact_now(session, config, keep=keep)


@route("POST", "/api/sessions/{sid}/unpin")
def session_unpin(app, sid, body, **_):
    """Unpin a message (compaction-next.md 3): a later compaction may fold it; nothing changes now."""
    from .. import context
    app.runs.dir(sid)
    live = app.runs.live.get(sid)
    session = live.session if live else app.runs._load(sid)
    try:
        context.unpin(session, int(body.get("seq")))
    except (TypeError, ValueError) as e:
        raise ApiError(400, str(e) if isinstance(e, ValueError) and "invalid literal" not in str(e)
                       else "seq must be a pinned message's number.") from None
    return {"pins": session.pins()}


@route("POST", "/api/sessions/{sid}/drop")
def session_drop(app, sid, body, **_):
    """Drop one tool result from the context: it becomes its stub; the log keeps the full text."""
    from .. import context
    app.runs.dir(sid)
    live = app.runs.live.get(sid)
    session = live.session if live else app.runs._load(sid)
    before = context.estimate(session.messages())
    try:
        context.drop(session, int(body.get("seq")))
    except (TypeError, ValueError) as e:
        raise ApiError(400, str(e) if isinstance(e, ValueError) and "invalid literal" not in str(e)
                       else "seq must be a tool result's number.") from None
    return {"before": before, "after": context.estimate(session.messages())}


# ---- the Harness views (cuse/app/harness_data.py)

def _days(query) -> int:
    try:
        return max(1, min(365, int((query.get("days") or ["30"])[0])))
    except ValueError:
        raise ApiError(400, "days must be a number.") from None


@route("GET", "/api/harness/overview")
def harness_overview(app, query, **_):
    from . import harness_data
    return harness_data.overview(app.config(), app.runs, _days(query))


@route("GET", "/api/harness/suites")
def harness_suites(app, **_):
    from . import harness_data
    return harness_data.suites(app.config(), running=_bench_running(app))


@route("POST", "/api/harness/suites/{name}/run")
def harness_run_suite(app, name, **_):
    from . import harness_data
    if _bench_running(app):
        raise ApiError(409, "A suite is already running.")
    command = harness_data.suite_command(app.config(), name)
    app.bench = app.launch(command, cwd=str(harness_data.repo()))
    return 202, {"ok": True, "set": name, "pid": getattr(app.bench, "pid", None)}


def _bench_running(app) -> bool:
    return bool(app.bench is not None and app.bench.poll() is None)


@route("GET", "/api/harness/runs")
def harness_runs(app, **_):
    from . import harness_data
    return harness_data.runs(app.config())


@route("GET", "/api/harness/runs/{rid}")
def harness_run(app, rid, **_):
    from . import harness_data
    return harness_data.run(app.config(), rid)


@route("GET", "/api/harness/compare")
def harness_compare(app, query, **_):
    from . import harness_data
    a, b = (query.get("a") or [""])[0], (query.get("b") or [""])[0]
    if not a or not b:
        raise ApiError(400, "Give two runs: a and b.")
    return harness_data.compare(app.config(), a, b)


@route("POST", "/api/requests/{rid}")
def answer(app, rid, body, **_):
    if app.runs.requests.offered(rid) is not None:
        return _go_on(app, rid, body)
    if "text" in body:
        reply = {"text": str(body.get("text") or "")[:10_000]}
    elif body.get("answer") in ("once", "session", "always", "no"):
        reply = {"answer": body["answer"]}
    else:
        raise ApiError(400, "Answer with {answer: once|session|always|no} or {text}.")
    if not app.runs.requests.answer(rid, reply):
        raise ApiError(404, "No such open request (it may have been answered or timed out).")
    return {"ok": True}


def _go_on(app, rid, body):
    """The person lets one run go on while they have Control stopped (Runs.go_on). answer_guard has seen their press by now; where nothing
    can see one, and from a phone, it is refused."""
    from .runs import from_full_phone
    if from_full_phone():
        raise ApiError(403, "This is answered only at the PC.")
    if app.answer_guard is None:
        raise ApiError(409, answer_guard.NOT_WATCHING)
    if body != {"answer": "session"}:
        raise ApiError(400, "Answer with {answer: session}.")
    app.runs.go_on(rid)
    return {"ok": True}


@route("GET", "/api/processes")
def processes_list(app, **_):
    """Processes the agent started, across sessions (held-processes.md): pid, command, state."""
    from .. import processes
    return processes.all_sessions(app.runs.root)


@route("POST", "/api/processes/{pid}/stop")
def processes_stop(app, pid, **_):
    """Stop one registered process by pid; never anything by name, never a pid cuse did not start."""
    from .. import processes
    if not str(pid).isdigit():
        raise ApiError(400, "pid is a number")
    ok, text = processes.stop_in_sessions(app.runs.root, int(pid))
    if not ok and "not started by cuse" in text:
        raise ApiError(404, text)
    return {"stopped": ok, "message": text}


@route("GET", "/api/settings")
def get_settings(app, query=None, **_):
    """`?programs=1`: also whether control and watch-mon are installed and open. It looks at their ports, so only when asked."""
    cfg = app.config()
    if not (query or {}).get("programs"):
        return store.settings(cfg)
    from .. import control_program, monitor
    return {**store.settings(cfg), "programs": {"control": control_program.state(cfg), "monitor": monitor.state(cfg)}}


@route("GET", "/api/handover")
def handover_state(app, **_):
    """Who has the PC (core-next.md C1), for the pill and the Resume button."""
    from agent import presence
    h = presence._shared
    desk = app.config().desktop
    if h is None:
        return {"on": desk.get("handover") == "on", "key": desk.get("handover_key"), "paused": False,
                "registered": None, "label": ""}
    return {"on": desk.get("handover") == "on", "key": h.key, "paused": h.paused, "why": h.why,
            "registered": h.registered if h._thread else None,     # None: not asked of Windows by this process
            "label": presence.label(h)}


@route("POST", "/api/handover")
def handover_act(app, body, **_):
    """The app's Take over / Resume: the same as the key."""
    from agent import presence
    h = presence.shared(str(app.config().desktop.get("handover_key") or "alt+x"))
    act = (body or {}).get("action")
    if act == "resume":
        h.resume()
    elif act == "pause":
        h.pause("app")
    else:
        raise ApiError(400, "action is pause or resume")
    return handover_state(app)


@route("PUT", "/api/settings")
def put_settings(app, body, **_):
    store.save_settings(body, app.config())
    cfg = app.config()
    if isinstance(body.get("desktop"), dict) and "handover_key" in body["desktop"]:     # at once, not from the next start
        from agent import presence
        from .. import island
        island.use_key(cfg.desktop["handover_key"])
        presence.rekey(cfg.desktop["handover_key"])
    return store.settings(cfg)


# Settings › Limits (docs/designs/limits.md): the whole catalogue with what cuse.toml says.
@route("GET", "/api/limits")
def get_limits(app, **_):
    from .. import limits
    return limits.catalog_json(app.config())


@route("PUT", "/api/limits")
def put_limits(app, body, **_):
    """{key: value, ...}: validated against the catalogue; null resets a key to its default."""
    from .. import limits
    store.save_limits(body, app.config())
    cfg = app.config()
    limits.set_current(cfg)                 # app-server limits take effect at once
    return limits.catalog_json(cfg)


# Settings › Models and keys › Prices and off-peak hours (docs/designs/price-calendar.md).
@route("GET", "/api/pricing")
def get_pricing(app, **_):
    from .. import pricing
    return {"models": pricing.listing(app.config()), "keys": list(pricing.KEYS)}


@route("PUT", "/api/pricing")
def put_pricing(app, body, **_):
    """{model: {key: value | null}}: checked; null returns a key to what cuse ships."""
    from .. import pricing
    if not isinstance(body, dict) or not body:
        raise ApiError(400, "pricing: {model: {setting: value or null}}")
    try:
        checked = {m: pricing.check(m, v) for m, v in body.items()}
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    cfg = app.config()
    path = Path(cfg.root) / "cuse.toml"
    with store._lock:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        for model, values in checked.items():
            table = f'pricing."{model}"'
            for key, value in values.items():
                text = store.remove_value(text, table, key) if value is None else store.set_value(text, table, key, value)
        store._save_toml(path, text)
    return get_pricing(app)


def _sign_ins_locked() -> bool:
    """True when the organization's policy locks security_auto off (or cannot be read)."""
    return org_locks().get("security_auto") is False


# Saved sign-ins (docs/designs/bridge.md, "As built, 20 Nov: browser_sign_in"). The password and
# the code secret go in only: no route returns them, and no error repeats them.
@route("GET", "/api/sign_ins")
def sign_ins(app, **_):
    from .. import vault
    return {"locked": _sign_ins_locked(), "items": vault.listing(app.config().root)}


@route("POST", "/api/sign_ins")
def add_sign_in(app, body, **_):
    from .. import vault
    if _sign_ins_locked():
        raise ApiError(403, "Your organization does not allow this.")
    try:
        return vault.add(app.config().root, str(body.get("site") or ""), str(body.get("user") or ""),
                         str(body.get("password") or ""), str(body.get("code") or ""),
                         bool(body.get("subdomains")))
    except (vault.Refused, ValueError) as e:
        raise ApiError(400, f"Not saved: {e}") from None


@route("DELETE", "/api/sign_ins/{sid}")
def remove_sign_in(app, sid, **_):
    from .. import vault
    if _sign_ins_locked():
        raise ApiError(403, "Your organization does not allow this.")
    if not vault.remove(app.config().root, sid):
        raise ApiError(404, "No such saved sign-in.")
    return {"ok": True}


# Devices (docs/designs/mobile.md, reach.md 1): the remote listener and paired phones, set only
# here, at the PC. The remote listener itself (cuse/app/remote.py) serves none of these routes.

def _remote(app):
    from . import remote
    return remote.for_app(app)


def _pc_log(app, action: str, **more) -> None:
    from .devices import log
    log(app.devices.root, {"by": "pc", "action": action, **more})


def _device_or_404(app, did: str) -> dict:
    rec = app.devices.get(did)
    if rec is None:
        raise ApiError(404, "No such device.")
    return rec


@route("GET", "/api/devices")
def devices_list(app, **_):
    from .devices import LEVELS, RISKY
    r = _remote(app)
    return {"remote": r.status(), "devices": app.devices.list(), "pending": app.devices.pending(),
            "levels": list(LEVELS), "kinds": list(RISKY)}


@route("GET", "/api/devices/log")
def devices_log(app, **_):
    from .devices import read_log
    _remote(app)
    return list(reversed(read_log(app.devices.root, 100)))


@route("PUT", "/api/devices/remote")
def devices_remote(app, body, **_):
    """{on?, bind?, port?, url?}: saved, then the listener is started or stopped to match."""
    from .remote import check_bind, check_url
    r = _remote(app)
    changes = {}
    if "bind" in body:
        changes["bind"] = check_bind(body["bind"])
    if "port" in body:
        port = body["port"]
        if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
            raise ApiError(400, "The port is a number from 1024 to 65535.")
        changes["port"] = port
    if "url" in body:
        changes["url"] = check_url(body["url"])
    # The Cloudflare tunnel (reach.md 1b). The token is write-only: saved, never sent back.
    from .devices import VIAS
    from .tunnel import TunnelError, check_host, check_token
    if "via" in body:
        if body["via"] not in VIAS:
            raise ApiError(400, "via is tailscale, quick or named.")
        changes["via"] = body["via"]
    try:
        if body.get("tunnel_host"):
            changes["tunnel_host"] = check_host(body["tunnel_host"])
        if body.get("tunnel_token"):
            app.devices.set_tunnel_token(check_token(body["tunnel_token"]))
    except TunnelError as e:
        raise ApiError(400, str(e)) from None
    if body.get("forget_token") is True:
        app.devices.set_tunnel_token("")
    if "on" in body:
        if not isinstance(body["on"], bool):
            raise ApiError(400, "on is true or false.")
        changes["on"] = body["on"]
    settings = app.devices.set_remote(**changes)
    if settings["on"]:
        try:
            r.start()
        except ValueError as e:
            app.devices.set_remote(on=False)
            raise ApiError(409, str(e)) from None
    else:
        r.stop()
    _pc_log(app, "remote settings", **{k: v for k, v in settings.items()})
    return devices_list(app)


# The phone app over the owner's relay (docs/designs/phone-app.md). Before "/api/devices/{did}".

def _relay(app):
    from . import relay_client
    return relay_client.for_app(app)


@route("GET", "/api/devices/app")
def devices_app(app, **_):
    return _relay(app).status()


@route("PUT", "/api/devices/app")
def devices_app_set(app, body, **_):
    """{on?, relay?}: saved, then the relay connection is started, restarted or stopped to match."""
    from .devices import check_relay_url
    c = _relay(app)
    before = app.devices.app_settings()
    changes = {}
    if "relay" in body:
        try:
            changes["relay"] = check_relay_url(body["relay"])
        except ValueError as e:
            raise ApiError(400, str(e)) from None
    if "on" in body:
        if not isinstance(body["on"], bool):
            raise ApiError(400, "on is true or false.")
        changes["on"] = body["on"]
    settings = app.devices.set_app(**changes)
    if settings["on"]:
        if not c.running or settings["relay"] != before["relay"]:
            try:
                c.start()
            except ValueError as e:
                app.devices.set_app(on=False)
                raise ApiError(409, str(e)) from None
    else:
        c.stop()
    _pc_log(app, "phone app settings", **settings)
    return c.status()


@route("POST", "/api/devices/app/pair")
def devices_app_pair(app, **_):
    """A one-time code and token, and the link the phone app scans: cuse://pair#<base64url JSON>."""
    from .devices import b64
    c = _relay(app)
    s = app.devices.app_settings()
    if not s["on"] or not s["relay"] or not c.running:
        raise ApiError(409, "Turn on the phone app and give the relay address first.")
    p = app.devices.start_app_pairing()
    pairing = json.dumps({"v": 2, "r": s["relay"], "m": app.devices.room_id(), "k": p["pc"], "p": p["token"], "c": p["code"]},
                         separators=(",", ":"))
    _pc_log(app, "pairing started (phone app)", pairing=p["id"])
    return {"id": p["id"], "code": p["code"], "link": "cuse://pair#" + b64(pairing.encode("utf-8")),
            "expires": time.time() + p["expires_in"], "expires_in": p["expires_in"]}


@route("POST", "/api/devices/pair")
def devices_pair(app, **_):
    """A one-time code for two minutes, and the QR link: the phone's address with, after #, the
    PC's public key and the code (a fragment never reaches a server or a proxy's log)."""
    from .devices import b64
    r = _remote(app)
    if not r.running:
        raise ApiError(409, "Turn on remote access first.")
    p = app.devices.start_pairing()
    pairing = json.dumps({"v": 1, "k": p["pc"], "c": p["code"]}, separators=(",", ":"))
    link = f"{r.phone_url()}/#pair={b64(pairing.encode('utf-8'))}"
    _pc_log(app, "pairing started", pairing=p["id"])
    return {"id": p["id"], "code": p["code"], "expires_in": p["expires_in"], "link": link, "url": r.phone_url()}


@route("POST", "/api/devices/pairing/{pid}/confirm")
def devices_confirm(app, pid, body, **_):
    """{level, check}: check is the first four characters of the fingerprint the phone shows."""
    from .devices import DEFAULT_LEVEL
    _remote(app)
    try:
        rec = app.devices.confirm(pid, body.get("level") or DEFAULT_LEVEL, str(body.get("check") or ""))
    except KeyError:
        raise ApiError(404, "No such pairing waiting (it may have run out of time).") from None
    _pc_log(app, "paired", device=rec["id"], name=rec["name"], level=rec["level"])
    return rec


@route("DELETE", "/api/devices/pairing/{pid}")
def devices_decline(app, pid, **_):
    _remote(app)
    if not app.devices.decline(pid):
        raise ApiError(404, "No such pairing.")
    _pc_log(app, "pairing declined", pairing=pid)
    return {"ok": True}


@route("PUT", "/api/devices/{did}")
def devices_update(app, did, body, **_):
    """{level?, kinds?, screenshots?}"""
    _remote(app)
    rec = _device_or_404(app, did)
    out = app.devices.update(did, level=body.get("level"), kinds=body.get("kinds"), screenshots=body.get("screenshots"))
    _pc_log(app, "device changed", device=did, name=rec["name"],
            **{k: body[k] for k in ("level", "kinds", "screenshots") if k in body})
    return out


@route("DELETE", "/api/devices/{did}")
def devices_remove(app, did, **_):
    """Unpair: the device's next request, or its open wait within half a second, gets nothing."""
    _remote(app)
    rec = _device_or_404(app, did)
    app.devices.remove(did)
    _pc_log(app, "removed", device=did, name=rec["name"])
    return {"ok": True}


@route("PUT", "/api/devices/{did}/password")
def devices_password(app, did, body, **_):
    """{password}: the phone password for risky approvals from this device. Never stored or sent in clear."""
    _remote(app)
    rec = _device_or_404(app, did)
    password = body.get("password")
    if not isinstance(password, str):
        raise ApiError(400, "Give a password.")
    app.devices.set_password(did, password)
    _pc_log(app, "phone password set", device=did, name=rec["name"])
    return {"ok": True}


@route("DELETE", "/api/devices/{did}/password")
def devices_password_clear(app, did, **_):
    _remote(app)
    rec = _device_or_404(app, did)
    app.devices.clear_password(did)
    _pc_log(app, "phone password cleared", device=did, name=rec["name"])
    return {"ok": True}


@route("POST", "/api/devices/{did}/password/unlock")
def devices_password_unlock(app, did, **_):
    _remote(app)
    rec = _device_or_404(app, did)
    app.devices.unlock_password(did)
    _pc_log(app, "risky answers turned on again", device=did, name=rec["name"])
    return {"ok": True}


# Channels (docs/designs/reach.md, section 2): Telegram, set only here, at the PC. The bot token
# goes in only: no route returns it, and no error or log line repeats it.

def _telegram(app):
    from . import channels
    return channels.for_app(app)


@route("GET", "/api/channels")
def channels_list(app, **_):
    from . import channels
    return {name: channels.get(app, name).status() for name in channels.KINDS}


@route("PUT", "/api/channels/telegram")
def channels_telegram(app, body, **_):
    """{token?, owner?, level?, on?}: saved, then the channel is started or stopped to match.
    token is write-only; "" removes it."""
    from .channels.telegram import LEVELS, check_owner, check_token
    t = _telegram(app)
    changes = {}
    if "owner" in body:
        changes["owner"] = check_owner(body["owner"])
    if "level" in body:
        if body["level"] not in LEVELS:
            raise ApiError(400, "level is watch, answer or start.")
        changes["level"] = body["level"]
    if "on" in body:
        if not isinstance(body["on"], bool):
            raise ApiError(400, "on is true or false.")
        changes["on"] = body["on"]
    if "token" in body:
        if not isinstance(body["token"], str):
            raise ApiError(400, "The token is text.")
        try:
            token = check_token(body["token"])
        except ValueError as e:
            raise ApiError(400, str(e)) from None      # the message never repeats what was typed
        t.store.set_token(token)
        t.log_pc("telegram token set" if token else "telegram token removed")
    settings = t.store.update(**changes)
    if settings["on"]:
        try:
            t.start()
        except ValueError as e:
            t.store.update(on=False)
            raise ApiError(409, str(e)) from None
    else:
        t.stop()
    t.log_pc("telegram settings", **settings)
    return channels_list(app)


@route("POST", "/api/channels/telegram/test")
def channels_telegram_test(app, **_):
    from .channels.telegram import ChannelError
    try:
        _telegram(app).test()
    except ChannelError as e:
        raise ApiError(502, str(e)) from None
    return {"ok": True}


# The push channel (docs/designs/channels.md): watch only. The topic goes in only, as the token.

@route("PUT", "/api/channels/push")
def channels_push(app, body, **_):
    """{server?, topic?, goal?, on?}: saved, then started or stopped to match. topic is write-only."""
    from . import channels
    try:
        channels.get(app, "push").configure(body)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    except LookupError as e:
        raise ApiError(409, str(e)) from None
    return channels_list(app)


@route("POST", "/api/channels/push/test")
def channels_push_test(app, **_):
    from . import channels
    from .channels.push import PushError
    try:
        channels.get(app, "push").test()
    except PushError as e:
        raise ApiError(502, str(e)) from None
    return {"ok": True}


# Discord, Slack and e-mail (docs/designs/channels.md, step 2): watch only. The secret is set
# only in a terminal (`cuse channel secret <name>`); these routes take the other settings.
def _notice_put(app, name: str, body) -> dict:
    from . import channels
    try:
        channels.get(app, name).configure(body)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    except LookupError as e:
        raise ApiError(409, str(e)) from None
    return channels_list(app)


def _notice_test(app, name: str) -> dict:
    from . import channels
    from .channels.notify import NoticeError
    try:
        channels.get(app, name).test()
    except NoticeError as e:
        raise ApiError(502, str(e)) from None
    return {"ok": True}


@route("PUT", "/api/channels/discord")
def channels_discord(app, body, **_):
    return _notice_put(app, "discord", body)


@route("POST", "/api/channels/discord/test")
def channels_discord_test(app, **_):
    return _notice_test(app, "discord")


@route("PUT", "/api/channels/slack")
def channels_slack(app, body, **_):
    return _notice_put(app, "slack", body)


@route("POST", "/api/channels/slack/test")
def channels_slack_test(app, **_):
    return _notice_test(app, "slack")


@route("PUT", "/api/channels/email")
def channels_email(app, body, **_):
    return _notice_put(app, "email", body)


@route("POST", "/api/channels/email/test")
def channels_email_test(app, **_):
    return _notice_test(app, "email")


# Trust (docs/designs/platform.md, W16): a project's hooks and MCP servers run only once the
# person has trusted exactly that content. Granted only here, on the person's own click in the
# app; never from a tool, a hook, --yes, a scheduled or a remote run.
@route("GET", "/api/trust")
def trust_list(app, **_):
    from .. import trust
    return {"locked": org_locks().get("project_trust") is False,
            "items": [{"folder": e["path"], "kind": e["kind"], "date": e.get("date", "")}
                      for e in trust.entries(app.config().root)]}


@route("POST", "/api/trust")
def trust_grant(app, body, **_):
    """{folder, kind, digest}: trust what the folder's project file holds now, only when it is
    what the person was shown (the digest), so a file changed after the prompt is not granted."""
    from .. import trust
    folder, kind, seen = str(body.get("folder") or ""), str(body.get("kind") or ""), str(body.get("digest") or "")
    if not folder or not Path(folder).is_dir():
        raise ApiError(400, "No such folder.")
    cfg = app.runs.config(workdir=Path(folder).resolve())
    item = next((u for u in getattr(cfg, "untrusted", None) or [] if u["kind"] == kind), None)
    if item is None:
        raise ApiError(404, "Nothing of that kind waits for trust in this folder.")
    try:
        if not seen or trust.digest(kind, item["value"]) != seen:
            raise ApiError(409, "The project file changed since it was shown. Look at it again.")
        entry = trust.grant(cfg.root, Path(folder).resolve(), kind, item["value"], org_locks())
    except ValueError as e:
        raise ApiError(400, f"Not trusted: {e}") from None
    return {"folder": entry["path"], "kind": entry["kind"], "date": entry["date"]}


@route("POST", "/api/trust/remove")
def trust_remove(app, body, **_):
    from .. import trust
    folder, kind = str(body.get("folder") or ""), body.get("kind")
    if not folder:
        raise ApiError(400, "Which folder?")
    return {"removed": trust.revoke(app.config().root, folder, str(kind) if kind else None)}


@route("POST", "/api/attachments")
def add_attachment(app, body, **_):
    """A file the person attached in the composer: {name, data (base64), workdir?}. Saved in
    <working folder>/attachments/ so the agent reads it with its own tools; returns its path
    relative to the working folder, for the request ("Attached: attachments/x.png")."""
    import base64
    import re as _re
    cfg = app.config()
    name = _re.sub(r"[^A-Za-z0-9._ -]", "_", str((body or {}).get("name") or "")).strip(" .")[:120]
    if not name:
        raise ApiError(400, "name is the file's name")
    try:
        data = base64.b64decode(str((body or {}).get("data") or ""), validate=True)
    except ValueError:
        raise ApiError(400, "data is the file in base64") from None
    most = _limit("server.attachment_bytes", ATTACHMENT_BYTES)      # None: no cap of its own (the body cap holds)
    if not data or (most is not None and len(data) > most):
        raise ApiError(400, f"an attachment is 1 byte to {most / (1024 * 1024):g} MB" if most else "an attachment is empty")
    workdir = Path((body or {}).get("workdir") or app.runs.workdir(cfg)).resolve()
    folder = workdir / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    target, n = folder / name, 1
    while target.exists():
        stem, dot, ext = name.rpartition(".")
        target = folder / (f"{stem} ({n}).{ext}" if dot else f"{name} ({n})")
        n += 1
    target.write_bytes(data)
    return {"path": target.relative_to(workdir).as_posix(), "bytes": len(data)}


@route("GET", "/api/voice")
def voice_settings(app, **_):
    """multimodal.md 4: the longest recording the composer's microphone makes."""
    from .. import limits
    return {"seconds": float(limits.get(app.config(), "voice.seconds") or 60)}


@route("POST", "/api/voice")
def voice_text(app, body, **_):
    """multimodal.md 4: a WAV from the composer's microphone, in parts that each fit the body
    cap: {id, part (0, 1, ...), data (base64), last}. The parts are joined in <home>/voice/<id>.wav;
    with `last`, it is transcribed with DeepSeek's speech recognition: {text, cost}."""
    import base64
    import re as _re
    from .. import voice
    body = body or {}
    rid = str(body.get("id") or "")
    if not _re.fullmatch(r"[A-Za-z0-9-]{8,64}", rid):
        raise ApiError(400, "id names the recording (8 to 64 letters, digits or dashes)")
    try:
        data = base64.b64decode(str(body.get("data") or ""), validate=True)
    except ValueError:
        raise ApiError(400, "data is the recording in base64") from None
    part = body.get("part")
    if not isinstance(part, int) or part < 0:
        raise ApiError(400, "part counts the pieces from 0")
    cfg = app.config()
    path = voice.folder(cfg.root) / f"voice-{rid}.wav"
    if part == 0:
        if data[:4] != b"RIFF":
            raise ApiError(400, "the recording must be a WAV file")
        path.write_bytes(data)
    else:
        if not path.is_file():
            raise ApiError(400, "part 0 of this recording was not sent")
        with path.open("ab") as f:
            f.write(data)
    if not body.get("last"):
        return {"ok": True}
    ok, text, cost = voice.to_text(path, cfg, None)
    if not ok:
        raise ApiError(502, text)
    return {"text": "" if text == "(no speech found)" else text, "cost": cost}


@route("GET", "/api/commands")
def commands_list(app, **_):
    """The custom slash commands, for the composer's / menu."""
    from .. import commands
    cfg = app.config()
    return commands.listing(cfg.root, app.runs.workdir(cfg))


@route("GET", "/api/complete/path")
def complete_path(app, query, **_):
    """The entries of the folder an @path names, under the working folder, for the composer's @
    menu and colour (docs/designs/command-highlight.md): names only, folders first, hidden names
    skipped, 500 at most (the menu shows 60). A path that leaves the working folder lists nothing.
    Not a phone route."""
    from ..tui.highlight import safe_rel
    q = (query.get("q") or [""])[0]
    cfg = app.config()
    workdir = Path((query.get("workdir") or [""])[0] or app.runs.workdir(cfg)).resolve()
    rel = safe_rel(q) if q else ""
    if rel is None:
        return {"folder": "", "entries": []}
    folder = rel.rpartition("/")[0] if "/" in rel else ""
    base = (workdir / folder).resolve()
    if base != workdir and workdir not in base.parents:
        return {"folder": folder, "entries": []}
    rows = []
    try:
        with os.scandir(base) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    rows.append((e.name, e.is_dir()))
                except OSError:                 # one odd entry never empties the list
                    rows.append((e.name, False))
                if len(rows) >= 5000:           # a huge folder stays quick
                    break
    except OSError:
        pass
    rows.sort(key=lambda r: (not r[1], r[0].lower()))
    return {"folder": folder, "entries": [{"name": n, "dir": d} for n, d in rows[:500]]}


@route("GET", "/api/plugins")
def plugins_list(app, **_):
    """Installed plugins: version, problem, and each capability's state (no command lines run)."""
    from .. import plugins
    return [{k: v for k, v in r.items() if k != "values"} for r in plugins.installed(Path(app.config().root))]


@route("GET", "/api/plugins/defaults")
def plugins_defaults(app, **_):
    """The plugins shipped with cuse, each with whether it is installed."""
    from .. import plugins
    return plugins.shipped(Path(app.config().root))


@route("GET", "/api/workspaces")
def workspaces_list(app, **_):
    """The named working folders tasks start in; the default folder is listed when none is kept."""
    from . import workspaces
    cfg = app.config()
    items = workspaces.listing(cfg.root)
    if not items:
        d = app.runs.workdir(cfg)
        items = [{"name": Path(d).name or "Work", "folder": str(d)}]
    return items


@route("POST", "/api/workspaces")
def workspaces_add(app, body, **_):
    """{name, folder, create?}: a new workspace, or the existing one for that folder."""
    from . import workspaces
    try:
        w, new = workspaces.add(app.config().root, body.get("name", ""), body.get("folder", ""), bool(body.get("create")))
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return {**w, "new": new}


@route("POST", "/api/workspaces/remove")
def workspaces_remove(app, body, **_):
    from . import workspaces
    return {"removed": workspaces.remove(app.config().root, str(body.get("folder") or ""))}


@route("POST", "/api/plugins")
def plugins_create(app, body, **_):
    """Scaffold and install a new plugin (name, description), or {"defaults": true} to install the
    shipped ones. Prompt-only parts; nothing in it runs."""
    from .. import plugins
    root = Path(app.config().root)
    body = body or {}
    try:
        d = body.get("defaults")
        if isinstance(d, list):         # {"defaults": [names]}: only the ticked shipped plugins
            return {"installed": plugins.install_defaults(root, {str(n) for n in d})}
        if d:
            return {"installed": plugins.install_defaults(root)}
        e = plugins.create(root, str(body.get("name") or ""), str(body.get("description") or ""))
    except plugins.PluginError as e:
        raise ApiError(400, str(e)) from None
    return {k: v for k, v in e.items() if k != "files"}


@route("GET", "/api/profiles")
def profiles_list(app, **_):
    """The profiles a new task may start with (W18): name, level and description."""
    from .. import profiles
    cfg = app.config()
    return [{k: p[k] for k in ("name", "level", "description", "browser", "editable", "file")}
            for p in profiles.listing(Path(cfg.root), app.runs.workdir(cfg))]


@route("GET", "/api/profiles/{name}")
def profile_read(app, name, **_):
    """One profile for Settings › Profiles (profiles-app.md)."""
    from .. import profiles
    cfg = app.config()
    try:
        return profiles.read(Path(cfg.root), name, app.runs.workdir(cfg))
    except profiles.ProfileError as e:
        raise ApiError(404, str(e)) from None


@route("PUT", "/api/profiles/{name}")
def profile_save(app, name, body, **_):
    """description, browser, toolsets, mcp, hooks (null: as Settings says), rename."""
    from .. import profiles
    try:
        return profiles.save(Path(app.config().root), name, body or {})
    except profiles.ProfileError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/profiles/{name}")
def profile_delete(app, name, **_):
    from .. import profiles
    try:
        return {"deleted": profiles.delete(Path(app.config().root), name)}
    except profiles.ProfileError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/presets")
def presets_create(app, body, **_):
    """Save settings as a new preset (a home profile): name, description, brief, mode, toolsets,
    effort, limits, memory; overwrite=true replaces one of the same name."""
    from .. import profiles
    try:
        return profiles.create(Path(app.config().root), body or {})
    except profiles.ProfileError as e:
        raise ApiError(400, str(e)) from None


@route("PUT", "/api/keys/{provider}")
def put_key(app, provider, body, **_):
    cfg = app.config()
    if body.get("setup") is True:
        return _set_up_key(cfg, provider, body.get("key", ""))
    from .. import keybroker
    if keybroker.installed():
        # the key goes to the key service only, behind one Windows prompt; nothing is stored here
        from .. import keys_install
        from ..tui import firstrun
        spec = cfg.providers.get(provider) or firstrun.PROVIDERS.get(provider) or {}
        url = str(spec.get("url", ""))
        where = keylock.builtin_origins().get(provider) or ("" if "{" in url else keylock.origin(url))
        key = firstrun.clean(body.get("key", ""))
        if not where:
            raise ApiError(400, f"{provider} has no fixed address in cuse.toml, so its key cannot be tied to one.")
        if not key:
            raise ApiError(400, "The key is empty or not a single line of text.")
        got = keys_install.change(keys_install.set_frame(provider, key, spec, where))
        if got.get("error"):
            raise ApiError(400, f"The key was not saved: {got['error']}")
        # A key left in keys.dat from before the service would still be used first (llm takes a
        # local key before the service's) and send the old key: it goes now.
        store.delete_key(provider, cfg.root)
        return {"provider": provider, "has_key": True}
    store.set_key(provider, body.get("key", ""), cfg.root, url=(cfg.providers.get(provider) or {}).get("url"))
    return {"provider": provider, "has_key": True}


def _set_up_key(cfg, provider: str, key) -> dict:
    """The first-run sheet's save: the key is checked with its own provider, and only then stored and
    the roles pointed at that provider. Nothing is saved on a refusal; no message holds the key."""
    from .. import keybroker
    from ..tui import firstrun
    spec = firstrun.PROVIDERS.get(provider)
    if spec is None:
        raise ApiError(400, "That provider cannot be set up here. Add its key in Settings > Models and keys.")
    label, key = spec["label"], firstrun.clean(str(key or ""))
    if not key or any(c.isspace() for c in key):
        raise ApiError(400, "The key is empty or has a space in it. Paste only the key.")
    where, own = firstrun.address(cfg, provider), firstrun.builtin_address(provider)
    if where != own:                    # the check itself sends the key, so this comes before it
        raise ApiError(400, f"The key was not sent. cuse.toml gives {label} the address {where or '(no address)'}, "
                            f"not its own, {own}. Look at it in Settings > Models and keys.")
    status = firstrun.check_key(provider, key, (cfg.providers.get(provider) or {}).get("url")).status
    if status == "wrong":
        raise ApiError(400, f"{label} did not accept that key. Check it was copied whole, then paste it again.")
    if status == "network":
        raise ApiError(400, f"Could not reach {label}, so the key was not saved. Check the internet connection, then try again.")
    if status not in ("ok", "quota"):
        raise ApiError(400, f"Could not get a clear answer from {label}, so the key was not saved. Try again in a minute.")
    try:
        firstrun.save(cfg, provider, key, lead=True)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    except OSError:
        raise ApiError(500, "The settings could not be written. Check that the disk is not full, then try again.") from None
    if keybroker.installed():
        store.delete_key(provider, cfg.root)        # an old copy in keys.dat would be used first (put_key)
    _first["key"] = None                            # the kept answer is from before this key
    out = {"provider": provider, "has_key": True}
    if status == "quota":
        out["note"] = (f"The key is saved, but {label} says the account has no credit or is over its limit. "
                       f"Add credit at {spec['credit']}.")
    return out


@route("DELETE", "/api/keys/{provider}")
def delete_key(app, provider, **_):
    cfg = app.config()
    from .. import keybroker
    if keybroker.installed():
        from .. import keys_install
        got = keys_install.change({"do": "delete", "provider": provider})
        if got.get("error"):
            raise ApiError(400, f"The key was not deleted: {got['error']}")
    store.delete_key(provider, cfg.root)
    return {"provider": provider, "has_key": store.provider_has_key(provider, cfg.providers.get(provider) or {}, cfg.root)}


@route("POST", "/api/providers/{name}/test")
def test_provider(app, name, **_):
    return provider_test(app.config(), name)


@route("GET", "/api/memory")
def get_memory(app, **_):
    return {"content": skills.read_memory(app.config().root)}


@route("PUT", "/api/memory")
def put_memory(app, body, **_):
    ok, text = skills.rewrite_memory(app.config().root, str(body.get("content", "")))
    if not ok:
        raise ApiError(400, text)
    return {"content": skills.read_memory(app.config().root)}


@route("GET", "/api/skills")
def list_skills(app, **_):
    return [{"name": n, "description": d} for n, d in skills.skills(app.config().root)]


def _skill_name(name: str) -> str:
    if not skills.NAME.match(name or "") or len(name) > 48:
        raise ApiError(400, "A skill name is lowercase letters and digits joined by hyphens.")
    return name


# Proposed skills (next-features.md, 4): registered before /api/skills/{name}, which would match.
@route("GET", "/api/skills/proposals")
def list_proposals(app, **_):
    return [{k: p[k] for k in ("name", "description", "from_session", "proposed", "body")}
            for p in skills.proposals(app.config().root)]


@route("POST", "/api/skills/proposals/{name}/keep")
def keep_proposal(app, name, body, **_):
    """{body?, replace?}: the body as edited, if it was."""
    text = (body or {}).get("body")
    ok, said = skills.keep(app.config().root, _skill_name(name), None if text is None else str(text),
                           replace=bool((body or {}).get("replace")))
    if not ok:
        raise ApiError(409 if "already exists" in said else 400, said)
    return get_skill(app, name)


@route("DELETE", "/api/skills/proposals/{name}")
def discard_proposal(app, name, **_):
    ok, said = skills.discard(app.config().root, _skill_name(name))
    if not ok:
        raise ApiError(404, said)
    return {"ok": True}


@route("GET", "/api/skills/{name}")
def get_skill(app, name, **_):
    path = skills.skill_path(app.config().root, _skill_name(name))
    if not path.is_file():
        raise ApiError(404, "No such skill.")
    return {"name": name, "content": path.read_text(encoding="utf-8")}


@route("PUT", "/api/skills/{name}")
def put_skill(app, name, body, **_):
    """{description, body}, or {content}: the whole file, front matter included."""
    name = _skill_name(name)
    description, text = body.get("description"), body.get("body")
    if "content" in body:
        content = str(body["content"])
        m = re.match(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", content, re.S)
        if not m:
            raise ApiError(400, "The skill needs its front matter (--- name, description ---).")
        description = next((line.partition(":")[2].strip().strip('"') for line in m.group(1).splitlines()
                            if line.partition(":")[0].strip().lower() == "description"), "")
        text = m.group(2)
    ok, said = skills.save(app.config().root, name, str(description or ""), str(text or ""))
    if not ok:
        raise ApiError(400, said)
    return get_skill(app, name)


@route("DELETE", "/api/skills/{name}")
def delete_skill(app, name, **_):
    root = app.config().root
    path = skills.skill_path(root, _skill_name(name))
    if not path.is_file():
        raise ApiError(404, "No such skill.")
    import shutil
    shutil.rmtree(path.parent)
    return {"ok": True}


POLICY_NOTE = ("These are the rules in policy.toml [harness], with the saved \"always\" answers. "
               "The harness also reads the mode line, [approval], [defences], [run], [sites] blocked and "
               "[apps] (docs/designs/free-mode.md).")


@route("GET", "/api/policy")
def get_policy(app, **_):
    from .. import policy
    got = policy.settings(app.config().policy_path)
    return {**store.policy(app.config().policy_path), "note": POLICY_NOTE,
            # free-mode.md: the switch, the defences, and what is relaxed
            "free": {"on": got.free, "by": got.free_by, "refused": got.refused,
                     "defences": dict(got.defences), "relaxed": got.relaxed(), "lines": got.lines()}}


@route("PUT", "/api/policy/free")
def put_policy_free(app, body, **_):
    """Free mode on or off, and the two injection defences (docs/designs/free-mode.md). Laptop
    only (phone_router). Writes policy.toml as the panel does, keeping every other line."""
    from agent import policy as legacy
    from .. import policy
    path = app.config().policy_path
    # Everything is checked before anything is written (review N2).
    if "on" in body and not isinstance(body["on"], bool):
        raise ApiError(400, "on must be true or false.")
    defences = body.get("defences") or {}
    if not isinstance(defences, dict):
        raise ApiError(400, "defences must be an object of true/false switches.")
    for name, on in defences.items():
        if name not in policy.DEFENCES or not isinstance(on, bool):
            raise ApiError(400, f"No defence {name!r}, or not true/false.")
    if body.get("on") is True and policy.read_org_safe().get("free_mode") is False:
        raise ApiError(403, "Your organization's policy keeps free mode off.")
    if "on" in body:
        legacy.set_free(body["on"], path)
    for name, on in defences.items():
        legacy.set_defence(name, on, path)
    return get_policy(app)


@route("PUT", "/api/policy")
def put_policy(app, body, **_):
    store.save_policy(app.config().policy_path, body)
    return get_policy(app)


@route("POST", "/api/reveal")
def reveal(app, body, **_):
    """Only a session's folder or a working folder some session used (or the default one)."""
    raw = str(body.get("path") or "")
    if not raw:
        raise ApiError(400, "Give a path.")
    path = Path(raw).resolve()
    sessions_root = app.runs.root.resolve()
    allowed = path.parent == sessions_root and (path / "events.jsonl").is_file()
    if not allowed:
        known = {app.runs.workdir(app.config()).resolve()}
        for row in app.runs.list():
            known.update(f.resolve() for f in app.runs.folders(row["id"])[1:])
        allowed = path in known
    if not allowed or not path.is_dir():
        raise ApiError(403, "Only a session folder or a working folder is shown.")
    app.reveal(path)
    return {"ok": True}


# ---------------------------------------------------------------- the provider test

TEST_MODELS = {"jev": {"*": "{name}:jev-latest"}, "openai": {"deepseek": "deepseek:deepseek-flash"}}


def provider_test(cfg, name: str) -> dict:
    """One tiny call to the provider's first configured model: {ok, detail, seconds}. The
    detail is safe to show: the provider's stored or environment key is cut out of it."""
    from .. import llm
    if name not in cfg.providers:
        raise ApiError(404, f"No provider {name!r} in the settings.")
    spec = next((s for chain in cfg.models.values() for s in chain if s.partition(":")[0] == name), None)
    if spec is None:                    # a provider no role uses yet is tested on its usual model
        usual = TEST_MODELS.get(str(cfg.providers[name].get("kind") or ""), {})
        spec = usual.get(name) or (usual.get("*") or "").format(name=name) or None
    if spec is None and _is_ollama(cfg.providers[name]):
        return _ollama_models(cfg, name)
    if spec is None:
        return {"ok": False, "detail": f"No role uses a model of {name}; pick one in Models.", "seconds": 0.0}
    started = time.perf_counter()
    try:
        model = llm.Model(spec, cfg)
        if model.kind == "jev":
            llm.Checker([model]).yes_no("Is two more than one?", "2 > 1")
            detail = f"{spec} answered."
        else:
            reply = llm.Chain([model], "test").chat([{"role": "user", "content": "Reply with ok."}], max_tokens=8)
            said = " ".join((reply.content or "").split())[:60]
            detail = f"{spec} answered" + (f": {said}" if said else ".")
        ok = True
    except Exception as e:
        ok, detail = False, str(e)[:400] or type(e).__name__
    return {"ok": ok, "detail": _scrub(detail, cfg, name), "seconds": round(time.perf_counter() - started, 2)}


def _ollama_models(cfg, name: str) -> dict:
    """The test of an Ollama no role uses yet: does it answer, and which models does it have?"""
    p, started = cfg.providers[name], time.perf_counter()
    try:
        models = [str(m["name"]) for m in _ollama_tags(p, 5).json().get("models") or []]
        detail = (f"Ollama has {len(models)} model{'' if len(models) == 1 else 's'}." if models else
                  "Ollama answered but has no model yet. Get one in a terminal: ollama pull qwen3:8b")
    except Exception:
        models, detail = [], f"Ollama did not answer at {p.get('url', '')}. Start Ollama, then try again."
    return {"ok": bool(models), "detail": _scrub(detail, cfg, name), "models": models,
            "seconds": round(time.perf_counter() - started, 2)}


def _scrub(text: str, cfg, name: str) -> str:
    import os
    try:                                        # no stored key when the key service holds it
        stored = store.get_key(name, cfg.root) or ""
    except Exception:
        stored = ""
    secrets_ = [stored, keylock.env_key((cfg.providers[name] or {}).get("key_env") or "") or ""]
    for s in secrets_:
        if len(s) >= 4:
            text = text.replace(s, "[key]")
    return re.sub(r"(?i)(bearer\s+|sk-)[A-Za-z0-9._\-]{6,}", r"\1[key]", text)


# ---------------------------------------------------------------- starting it

def serve(app: App, port: int = 0) -> ThreadingHTTPServer:
    """Listen on 127.0.0.1 (port 0: a free one) and answer on daemon threads."""
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    app.port = server.server_port
    try:
        from .. import limits
        limits.set_current(app.config())        # app-server limits read from the person's cuse.toml
        from .. import skills
        skills.idle_pass_async(app.config().root)       # the daily skill tidy (internal notes, 2)
    except Exception:  # noqa: BLE001  (a config that cannot be read now is read again per request)
        pass
    threading.Thread(target=server.serve_forever, daemon=True, name="cuse-app-server").start()
    from . import relay_client
    relay_client.start_if_on(app)               # the phone app's relay connection, only when turned on in Settings
    return server


def shutdown(app: App, server: ThreadingHTTPServer, wait: float = 5.0) -> None:
    """Stop the runs (each closes what it opened), end the streams, close the socket."""
    if getattr(app, "relay", None) is not None:
        app.relay.stop()
    if app.remote is not None:
        app.remote.stop()
    from . import channels
    channels.stop(app)
    if getattr(app, "automations_stop", None) is not None:
        app.automations_stop.set()              # the automations watcher (automations.md)
    if getattr(app, "ask_file", None) is not None:
        try:
            app.ask_file.unlink()               # unattended-asks.md: no app, no asks
        except OSError:
            pass
    if getattr(app, "control_watch", None) is not None:
        app.control_watch.stop()
    app.runs.stop_all(wait)
    if getattr(app, "panes", None) is not None:
        app.panes.bench.close()                 # the pane's own browser (research-pane.md 5)
    app.closing.set()
    app.hub.close()
    server.shutdown()
    server.server_close()


# ---------------------------------------------------------------- the browser pane
# docs/designs/browser-pane.md: the run's hidden or isolated tab as a screencast, and the person's
# input while they have taken over. Kept in one block: only the frame stream needs the handler.

PANE_FRAMES = re.compile(r"^/api/sessions/(?P<sid>[^/]+)/pane/frames$")


def _panes(app):
    """The app's Panes, made on first use."""
    from .pane import Panes
    panes = getattr(app, "panes", None)
    if panes is None:
        panes = app.panes = Panes(app.runs)
    return panes


def pane_frames(handler, sid: str) -> None:
    """The frame stream: server-sent events of {seq, w, h, jpeg}, newest only, then {end: true}.
    The token came in the header (_token_ok without the stream's ?token=)."""
    app = handler.app
    sid = unquote(sid)
    app.runs.dir(sid)
    frames = _panes(app).frames(sid, closing=app.closing, keepalive=app.keepalive)
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Accel-Buffering", "no")
        handler.end_headers()
        handler.wfile.write(b": pane\n\n")
        handler.wfile.flush()
        for frame in frames:
            if frame is None:
                handler.wfile.write(b": keep-alive\n\n")
            else:
                handler._event(frame)
            handler.wfile.flush()
        handler._event({"end": True})
        handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass                                # the window went away
    finally:
        frames.close()
        handler.close_connection = True


@route("GET", "/api/sessions/{sid}/pane")
def pane_info(app, sid, **_):
    app.runs.dir(sid)
    return _panes(app).info(sid)


@route("POST", "/api/sessions/{sid}/pane/take")
def pane_take(app, sid, **_):
    app.runs.dir(sid)
    return _panes(app).take(sid)


@route("POST", "/api/sessions/{sid}/pane/give")
def pane_give(app, sid, **_):
    app.runs.dir(sid)
    return _panes(app).give(sid)


@route("POST", "/api/sessions/{sid}/pane/input")
def pane_input(app, sid, body, **_):
    """One click, wheel or key of the person's, to the tab. Never logged, stored or published."""
    app.runs.dir(sid)
    return _panes(app).input(sid, body)


# ---------------------------------------------------------------- the research pane
# docs/designs/research-pane.md: the session's searches, pages, crawls, datasets and sources, and
# what the person does in the pane (searches, crawls, the pane's own browser when no run is going).

@route("POST", "/api/sessions/{sid}/pane/open")
def pane_open(app, sid, body, **_):
    """The pane's own isolated browser, with no run going (seeded profile, one at a time)."""
    app.runs.dir(sid)
    return _panes(app).open(sid, str(body.get("url") or ""))


@route("POST", "/api/sessions/{sid}/pane/close")
def pane_close(app, sid, **_):
    app.runs.dir(sid)
    return _panes(app).close(sid)


@route("GET", "/api/sessions/{sid}/research")
def research_digest(app, sid, **_):
    from .research import digest
    app.runs.dir(sid)
    panes = _panes(app)
    out = digest(app.runs.events(sid), panes.bench.rows(sid), panes.bench.live_crawls(sid))
    out["offer"] = None if app.runs.running(sid) else panes.bench.offer(sid)
    out["person"] = panes.person_may(sid)
    return out


@route("GET", "/api/sessions/{sid}/research/export")
def research_export(app, sid, query, **_):
    from .research import export_dataset
    folder = app.runs.dir(sid)
    return export_dataset(app.runs.events(sid), folder, (query.get("dataset") or [""])[0],
                          (query.get("format") or ["csv"])[0])


@route("POST", "/api/sessions/{sid}/research/search")
def research_search(app, sid, body, **_):
    app.runs.dir(sid)
    return _panes(app).bench.search(sid, body.get("query", ""))


@route("POST", "/api/sessions/{sid}/research/crawl")
def research_crawl(app, sid, body, **_):
    app.runs.dir(sid)
    return _panes(app).bench.crawl(sid, body)


@route("POST", "/api/sessions/{sid}/research/crawl/{cid}/{act}")
def research_crawl_act(app, sid, cid, act, **_):
    app.runs.dir(sid)
    return _panes(app).bench.control(sid, cid, act)
