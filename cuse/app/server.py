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
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .. import skills
from . import store
from .runs import Hub, Refused, Runs

UI = Path(__file__).resolve().parent / "ui"
FILE_CAP = 200 * 1024
BODY_CAP = 1024 * 1024
KEEPALIVE = 15.0
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
         ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
         ".ico": "image/x-icon", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8"}
# Files /file never serves, wherever they are: keys and secrets.
SECRET_NAMES = re.compile(r"^(keys\.dat|\.env(\..*)?|.*\.(pem|key|pfx|p12|kdbx)|id_(rsa|ed25519|ecdsa)(\.pub)?)$", re.I)


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class App:
    """What the handlers share: the token, the runs, the stream, the flags."""

    def __init__(self, runs: Runs, hub: Hub, *, token: str | None = None, dev: bool = False,
                 keepalive: float = KEEPALIVE, ui: Path = UI, reveal=None, version: str = ""):
        self.runs, self.hub = runs, hub
        self.token = token or secrets.token_urlsafe(32)
        self.dev, self.keepalive, self.ui = dev, keepalive, Path(ui).resolve()
        self.reveal = reveal or _explorer
        self.version = version or _version()
        self.port = 0
        self.closing = threading.Event()

    def config(self):
        return self.runs.config()


def _version() -> str:
    try:
        from importlib.metadata import version
        return version("cuse")
    except Exception:
        return "0.1.0"


def _explorer(folder: Path) -> None:
    subprocess.Popen(["explorer.exe", str(folder)])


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
        if not given and stream:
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
        self._json(status, {"error": message})

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > BODY_CAP:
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

    def _handle(self, method: str) -> None:
        try:
            if not self._own_host():
                return self._error(403, "This server answers only its own window.")
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if not url.path.startswith("/api/"):
                if method != "GET":
                    return self._error(405, "Only GET for files.")
                return self._static(url.path)
            stream = url.path == "/api/stream" and method == "GET"
            if not self._token_ok(query, stream):
                return self._error(401, "Missing or wrong token.")
            if stream:
                return self._stream()
            route = ROUTES.match(method, url.path)
            if route is None:
                return self._error(404, f"No such route: {method} {url.path}")
            fn, params = route
            body = self._body() if method in ("POST", "PUT") else {}
            result = fn(self.app, body=body, query=query, **params)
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
        rel = unquote(path).lstrip("/") or "index.html"
        if "\\" in rel or "\x00" in rel or ":" in rel or any(p in ("..", ".") for p in rel.split("/")):
            return self._error(404, "Not found.")
        target = (self.app.ui / rel).resolve()
        if self.app.ui not in target.parents or not target.is_file():
            return self._error(404, "Not found.")
        kind = TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        cache = "no-store" if self.app.dev else "max-age=300"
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

    def __call__(self, method: str, pattern: str):
        regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

        def add(fn):
            self.table.append((method, regex, fn))
            return fn
        return add

    def match(self, method: str, path: str):
        for m, regex, fn in self.table:
            found = regex.match(path)
            if found and m == method:
                return fn, {k: unquote(v) for k, v in found.groupdict().items()}
        return None


ROUTES = Routes()
route = ROUTES


def _providers(cfg) -> list[dict]:
    return [{"name": name, "kind": p.get("kind", "openai"), "url": p.get("url", ""),
             "has_key": store.provider_has_key(name, p, cfg.root), "needs_key": bool(p.get("key_env"))}
            for name, p in cfg.providers.items()]


@route("GET", "/api/state")
def state(app, **_):
    cfg = app.config()
    return {"version": app.version, "home": str(cfg.root), "workdir": str(app.runs.workdir(cfg)),
            "first_run": first_run(cfg),
            "config": {**store.settings(cfg), "max_running": app.runs.max_running},
            "providers": _providers(cfg)}


_first = {"at": -1e9, "value": None, "key": None}


def first_run(cfg) -> bool:
    """True when no provider that needs a key has one and no Ollama answers. Kept a minute."""
    key = (str(cfg.root), json.dumps(cfg.providers, sort_keys=True, default=str))
    if _first["key"] == key and time.monotonic() - _first["at"] < 60:
        return _first["value"]
    value = not any(store.provider_has_key(n, p, cfg.root) for n, p in cfg.providers.items() if p.get("key_env"))         and not any(_ollama_answers(p) for p in cfg.providers.values() if p.get("kind") == "ollama"
                    or ":11434" in str(p.get("url", "")))
    _first.update(at=time.monotonic(), value=value, key=key)
    return value


def _ollama_answers(p: dict) -> bool:
    from .. import llm
    try:
        url = str(p.get("url", "")).rstrip("/")
        if "{host}" in url:
            url = url.replace("{host}", llm._ollama_host())
        llm._HTTP.get(re.sub(r"/v1$", "", url) + "/api/tags", timeout=1).raise_for_status()
        return True
    except Exception:
        return False


@route("GET", "/api/sessions")
def sessions(app, query, **_):
    return app.runs.list((query.get("q") or [""])[0])


@route("POST", "/api/sessions")
def create(app, body, **_):
    options = {k: body.get(k) for k in ("mode", "driver", "workdir", "toolsets", "browser")}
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
            **app.runs.details(sid, events[0] if events else {})}


@route("POST", "/api/sessions/{sid}/stop")
def stop(app, sid, **_):
    app.runs.dir(sid)
    if not app.runs.stop(sid):
        raise ApiError(409, "That run is not going.")
    return {"ok": True}


@route("POST", "/api/sessions/{sid}/resume")
def resume(app, sid, **_):
    app.runs.resume(sid)
    return {"ok": True}


@route("POST", "/api/sessions/{sid}/message")
def message(app, sid, body, **_):
    app.runs.dir(sid)
    app.runs.message(sid, body.get("text", ""))
    return {"ok": True}


@route("DELETE", "/api/sessions/{sid}")
def delete(app, sid, **_):
    app.runs.delete(sid)
    return {"ok": True}


@route("GET", "/api/sessions/{sid}/changes")
def changes(app, sid, **_):
    return app.runs.changes(sid)


@route("POST", "/api/sessions/{sid}/undo")
def undo_change(app, sid, body, **_):
    n = body.get("n")
    if n is not None and (not isinstance(n, int) or isinstance(n, bool)):
        raise ApiError(400, "n must be a change number.")
    return {"restored": app.runs.undo(sid, n)}


@route("GET", "/api/sessions/{sid}/file")
def read_file(app, sid, query, **_):
    raw = (query.get("path") or [""])[0]
    if not raw or "\x00" in raw:
        raise ApiError(400, "Give a path.")
    folders = [f.resolve() for f in app.runs.folders(sid)]
    path = Path(raw)
    path = (path if path.is_absolute() else folders[0] / path).resolve()
    if not any(path == f or f in path.parents for f in folders):
        raise ApiError(403, "Only files under the session's folder or its working folder.")
    if SECRET_NAMES.match(path.name):
        raise ApiError(403, "That file holds secrets; it is not shown.")
    if not path.is_file():
        raise ApiError(404, "No such file.")
    size = path.stat().st_size
    with open(path, "rb") as f:
        data = f.read(FILE_CAP)
    return {"path": str(path), "size": size, "truncated": size > FILE_CAP,
            "content": data.decode("utf-8", errors="replace")}


@route("POST", "/api/requests/{rid}")
def answer(app, rid, body, **_):
    if "text" in body:
        reply = {"text": str(body.get("text") or "")[:10_000]}
    elif body.get("answer") in ("once", "session", "always", "no"):
        reply = {"answer": body["answer"]}
    else:
        raise ApiError(400, "Answer with {answer: once|session|always|no} or {text}.")
    if not app.runs.requests.answer(rid, reply):
        raise ApiError(404, "No such open request (it may have been answered or timed out).")
    return {"ok": True}


@route("GET", "/api/settings")
def get_settings(app, **_):
    return store.settings(app.config())


@route("PUT", "/api/settings")
def put_settings(app, body, **_):
    store.save_settings(body, app.config())
    return store.settings(app.config())


@route("PUT", "/api/keys/{provider}")
def put_key(app, provider, body, **_):
    store.set_key(provider, body.get("key", ""), app.config().root)
    return {"provider": provider, "has_key": True}


@route("DELETE", "/api/keys/{provider}")
def delete_key(app, provider, **_):
    cfg = app.config()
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
               "The older [sites], [apps] and [approval] tables belong to the retired engine; the harness does not use them.")


@route("GET", "/api/policy")
def get_policy(app, **_):
    return {**store.policy(app.config().policy_path), "note": POLICY_NOTE}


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

def provider_test(cfg, name: str) -> dict:
    """One tiny call to the provider's first configured model: {ok, detail, seconds}. The
    detail is safe to show: the provider's stored or environment key is cut out of it."""
    from .. import llm
    if name not in cfg.providers:
        raise ApiError(404, f"No provider {name!r} in the settings.")
    spec = next((s for chain in cfg.models.values() for s in chain if s.partition(":")[0] == name), None)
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


def _scrub(text: str, cfg, name: str) -> str:
    import os
    secrets_ = [store.get_key(name, cfg.root) or "", os.getenv((cfg.providers[name] or {}).get("key_env") or "") or ""]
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
    threading.Thread(target=server.serve_forever, daemon=True, name="cuse-app-server").start()
    return server


def shutdown(app: App, server: ThreadingHTTPServer, wait: float = 5.0) -> None:
    """Stop the runs (each closes what it opened), end the streams, close the socket."""
    app.runs.stop_all(wait)
    app.closing.set()
    app.hub.close()
    server.shutdown()
    server.server_close()
