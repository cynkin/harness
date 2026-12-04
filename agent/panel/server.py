"""The panel's server: where a run's events go, and where its questions wait.

It lives in the panel's own process (agent/panel/window.py) and outlives a run.
A run posts its events and questions here; the page in the panel reads them
over Server-Sent Events and posts the person's answers back.

    POST /events   {"events": [...]}      from a run; answers {"stop", "held", "notes"}
    GET  /snapshot ?since=N               this run's events, for a page (re)loading
    GET  /stream   ?since=N               the same, live (text/event-stream)
    POST /ask      {"id", "request"}      a run's question
    GET  /answer   ?id=..&wait=S          a run waiting for its answer (long-poll)
    POST /cancel   {"id", "note"}         a run giving up waiting (a browser's auto-yes)
    POST /reply    {"id", "answer", "remember"}   the person's answer, from the page
    POST /stop                            the person's Stop, from the page
    POST /retire                          a run with newer panel code: close (run token)
    POST /hold     {"held": bool}          the person taking over, and handing back
    POST /steer    {"text"}               a note from the person for the run as it works
    GET  /policy, POST /policy            policy.toml's [approval] and risky apps
    POST /window   {"do": ...}            the page asking its window to resize, close...

Two tokens (?token= or X-Cuse-Token), and everything but the page's own files
needs one:
- the run's, in runs/panel.json: events, questions, waiting for answers;
- the page's, given to the panel's window alone and never written to a file:
  answers, Stop, [approval] edits, the window.
Any web page in the person's browser can reach 127.0.0.1, and a run's shell
commands can read runs/panel.json: neither can answer "yes" for the person.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

UI = Path(__file__).resolve().parent / "ui"
KEEP = 3000                     # events kept for one run (a page reloading replays them)
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}


class Hub:
    """The panel's state: this run's events, the open questions, the Stop."""

    def __init__(self, token, page_token=None):
        self.token, self.page_token = token, page_token or token
        self.cond = threading.Condition()
        self.events, self.seq = [], 0
        self.asks = {}              # id -> {"request", "done", "answer", "remember"}
        self.stop = False
        self.held = False           # the person has taken over: the run waits
        self.notes = []             # the person's notes for this run, in order (a run reads them all)
        self.on_ask = self.on_reply = self.on_window = self.on_event = None     # the window's hooks

    def push(self, event):
        if event.get("kind") == "target":
            # Where the run acts, for the screen's corners: shown, never kept.
            if self.on_event:
                self.on_event(event)
            return event
        with self.cond:
            if event.get("kind") == "run":
                self.events, self.stop, self.held, self.notes = [], False, False, []
            elif event.get("kind") == "end":
                # A Stop is for the run it was pressed in, never a later one
                # that only asks here (8 Oct: one Stop ended four runs).
                self.stop = False
                self.asks = {k: a for k, a in self.asks.items() if not a["done"]}
            self.seq += 1
            event = {**event, "seq": self.seq, "t": event.get("t") or time.time()}
            self.events.append(event)
            del self.events[:-KEEP]
            self.cond.notify_all()
        if self.on_event:
            self.on_event(event)
        return event

    def since(self, seq, wait=0.0):
        """This run's events after `seq`, waiting up to `wait` s for one."""
        with self.cond:
            if wait:
                self.cond.wait_for(lambda: self.seq > seq, wait)
            return [e for e in self.events if e["seq"] > seq]

    def ask(self, qid, request):
        with self.cond:
            self.asks[qid] = {"request": request, "done": False, "answer": None, "remember": False}
        # A password is asked for, never shown back: the request has no answer in it.
        self.push({"kind": "ask", "id": qid, "request": request})
        if self.on_ask:
            self.on_ask(request)

    def reply(self, qid, answer, remember=False, auto=False):
        with self.cond:
            asked = self.asks.get(qid)
            if asked is None or asked["done"]:
                return False
            # A run giving up waiting gives no answer, whatever its note says.
            asked.update(done=True, answer=None if auto else answer, remember=bool(remember) and not auto, auto=auto)
            secret = asked["request"].get("kind") == "secret"
        self.push({"kind": "answered", "id": qid, "auto": auto,
                   "answer": ("(typed)" if answer else "(none)") if secret else answer})
        # (the note of a cancel is shown in the log only; the run gets no answer from it)
        if self.on_reply and not auto:
            self.on_reply()
        return True

    def answer(self, qid, wait):
        """{"answered": False} or {"answered": True, "answer", "remember"}; waits up to `wait` s."""
        with self.cond:
            self.cond.wait_for(lambda: qid not in self.asks or self.asks[qid]["done"], wait)
            asked = self.asks.get(qid)
            if asked is None:
                return {"answered": False, "gone": True}
            if not asked["done"]:
                return {"answered": False}
            del self.asks[qid]          # handed over once: a typed password is not kept
            return {"answered": True, "answer": asked["answer"], "remember": asked["remember"],
                    "auto": asked.get("auto", False)}


def policy_view():
    """What the Approvals tab shows, read from the file afresh."""
    from .. import policy
    from cuse import policy as rules
    now = policy.load()
    got = rules.settings(policy.path())
    return {"modes": {k: policy._mode(now, k) for k in policy.KINDS}, "kinds": policy.KINDS,
            "words": now["approval_words"], "apps": now["apps"]["ask_before_opening"],
            "file": str(policy.path()),
            # free-mode.md: the Free mode switch and the two defences
            "free": got.free, "free_by": got.free_by, "refused": got.refused,
            "defences": dict(got.defences), "lines": got.lines()}


def handler(hub):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass                                    # a quiet panel: no request log on stderr

        # ------------------------------------------------------------ helpers
        def _query(self):
            return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

        def _authorised(self, who="any"):
            """`who`: "run" (the run's token), "page" (the panel page's), "any"."""
            given = self.headers.get("X-Cuse-Token") or self._query().get("token")
            if given and ((who in ("run", "any") and given == hub.token)
                          or (who in ("page", "any") and given == hub.page_token)):
                return True
            self._json({"error": "no token"}, 403)
            return False

        def _body(self):
            size = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(size) or b"{}") if size else {}

        def _json(self, data, status=200):
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        # ------------------------------------------------------------- routes
        def do_GET(self):
            route, q = urlparse(self.path).path, self._query()
            if route in ("/", "/index.html") or (route.count("/") == 1 and Path(route).suffix in TYPES):
                return self._static("index.html" if route == "/" else route.lstrip("/"))
            if not self._authorised("run" if route == "/answer" else "any"):
                return
            if route == "/ping":
                return self._json({"ok": True})
            if route == "/snapshot":
                return self._json({"events": hub.since(int(q.get("since", 0)))})
            if route == "/answer":
                return self._json(hub.answer(q.get("id", ""), min(float(q.get("wait", 20)), 30)))
            if route == "/policy":
                return self._json(policy_view())
            if route == "/stream":
                return self._stream(int(q.get("since", 0)))
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            route = urlparse(self.path).path
            if not self._authorised("run" if route in ("/events", "/ask", "/cancel", "/retire") else "page"):
                return
            body = self._body()
            if route == "/events":
                for event in body.get("events", ()):
                    hub.push(event)
                return self._json({"stop": hub.stop, "held": hub.held, "notes": hub.notes})
            if route == "/ask":
                hub.ask(body["id"], body["request"])
                return self._json({"ok": True})
            if route == "/cancel":
                return self._json({"ok": hub.reply(body["id"], body.get("note"), auto=True)})
            if route == "/reply":
                return self._json({"ok": hub.reply(body["id"], body.get("answer"), body.get("remember"))})
            if route == "/stop":
                hub.stop = True
                hub.push({"kind": "stopping"})
                return self._json({"ok": True})
            if route == "/retire":
                # A run whose panel code is newer than this panel's: it closes,
                # and the run starts the new one. Closing is all it can do.
                return self._json({"ok": bool(hub.on_window and hub.on_window({"do": "close"}))})
            if route == "/hold":
                hub.held = bool(body.get("held"))
                hub.push({"kind": "held" if hub.held else "released"})
                return self._json({"ok": True})
            if route == "/steer":
                text = str(body.get("text") or "").strip()[:500]
                if not text:
                    return self._json({"ok": False})
                hub.notes.append(text)
                hub.push({"kind": "note", "text": text})
                return self._json({"ok": True})
            if route == "/policy":
                return self._set_policy(body)
            if route == "/window":
                return self._json({"ok": bool(hub.on_window and hub.on_window(body))})
            self._json({"error": "not found"}, 404)

        def _set_policy(self, body):
            from .. import policy
            try:
                if "kind" in body:
                    policy.set_mode(body["kind"], body["mode"])
                if "apps" in body:
                    policy.set_apps(body["apps"])
                if "free" in body:                 # the panel is this PC's own window (free-mode.md)
                    policy.set_free(bool(body["free"]))
                if "defence" in body:
                    policy.set_defence(str(body["defence"]), bool(body.get("on")))
            except (ValueError, OSError) as e:
                return self._json({"error": str(e)}, 400)
            self._json(policy_view())

        def _static(self, name):
            file = (UI / name).resolve()
            if file.parent != UI or not file.is_file():
                return self._json({"error": "not found"}, 404)
            raw = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", TYPES.get(file.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _stream(self, seq):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    events = hub.since(seq, wait=15)
                    if not events:
                        self.wfile.write(b": still here\n\n")        # keeps the connection open
                    for e in events:
                        seq = e["seq"]
                        self.wfile.write(f"id: {seq}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
                                         .encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionError, OSError):
                pass                                    # the page went away
    return Handler


def serve(hub, port=0):
    """Start the server on 127.0.0.1 in a thread; returns it (its port: server.server_port)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), handler(hub))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name="cuse-panel-server").start()
    return server
