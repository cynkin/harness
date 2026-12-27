"""Watch-only notice channels (docs/designs/channels.md, step 2): Discord, Slack and e-mail.

Each tells the person that a run needs them, that a call was refused, or that a run ended. None
takes an answer, so no approval rule can be weakened through them. A notice names only kinds
(the request kind, the decision kind, the tool's name, the end status), and the goal's first 120
characters only when the person ticks "Include the goal".

The secret (a webhook URL, an SMTP password) lives in channels.dat (DPAPI), one section per
channel. It is set only from a real terminal (`cuse channel secret <name>`), never through the
API, and is never returned, logged or put in an error. The section is read from the file again
before each send, so a secret set in the terminal works without restarting the app.
"""
from __future__ import annotations

import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from ..devices import log
from ..remote import _org_allows
from .telegram import Store, _short

GOAL_CHARS = 120
REFUSAL_GAP = 60.0          # seconds: at most one refusal notice per run in this time
LOCAL = ("127.0.0.1", "localhost", "::1")


class NoticeError(Exception):
    """A send failed; the message names the kind of failure only, never the secret or a reply."""


def check_webhook(url) -> str:
    """A webhook address: https (http only on this PC), no user, password or fragment."""
    url = str(url or "").strip()
    if not url:
        return ""
    if any(c.isspace() for c in url):
        raise ValueError("The webhook address has no spaces.")
    parts = urlsplit(url)
    local = parts.hostname in LOCAL
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise ValueError("The webhook address is an https address (http only on this PC).")
    if not parts.hostname or parts.username or parts.password or parts.fragment:
        raise ValueError("The webhook address is a plain address, as the platform gave it.")
    return url


class NoticeStore(Store):
    """One channel's section of channels.dat. FIELDS are the settings besides on and goal."""
    SECTION = ""
    FIELDS: dict = {}           # name -> default

    def _fresh(self) -> dict:
        with self.lock:
            if self.crypt and self.path.is_file():
                self.data = self._load()
            return self.data[self.SECTION]

    def settings(self) -> dict:
        p = self._fresh()
        out = {"on": bool(p.get("on")), "goal": bool(p.get("goal"))}
        for k, default in self.FIELDS.items():
            out[k] = p.get(k, default)
        return out

    def update(self, **changes) -> dict:
        with self.lock:
            p = self._fresh()
            for k in ("on", "goal", *self.FIELDS):
                if k in changes:
                    p[k] = changes[k]
            self._save()
            return self.settings()

    def token(self) -> str:
        """The secret. For the channel's own module and the CLI only."""
        return str(self._fresh().get("secret") or "")

    def set_token(self, secret: str) -> None:
        with self.lock:
            p = self._fresh()
            p["secret"] = secret
            if not secret:
                p["on"] = False
            self._save()


class Notice:
    """A watch-only channel of one app. Subclasses set name, label, Store, check_secret() and
    deliver(title, text, urgent). start() and stop() may be called again at any time."""
    name = ""
    label = ""
    Store = NoticeStore

    def __init__(self, app, store: NoticeStore | None = None, http=None):
        self.app = app
        self.root = Path(app.config().root)
        self.store = store or self.Store(self.root)
        self.http = http
        self.lock = threading.RLock()
        self.gen = 0
        self.hub_q = None
        self.error = ""
        self.goals: dict[str, str] = {}
        self.refusals: dict[str, list] = {}     # session -> [last sent (monotonic), held back since]

    # ---- the parts a platform supplies

    @staticmethod
    def check_secret(secret: str) -> str:
        return secret

    def check(self, body: dict) -> dict:
        """The platform's own settings from a PUT body, checked. ValueError never repeats a secret."""
        return {}

    def ready(self) -> str:
        """Why the channel cannot send yet, or ""."""
        return "" if self.store.token() else f"Set the secret first: `cuse channel secret {self.name}` in a terminal."

    def deliver(self, title: str, text: str, urgent: bool = False) -> None:
        raise NotImplementedError

    # ---- the interface

    @property
    def running(self) -> bool:
        return self.hub_q is not None

    def status(self) -> dict:
        return {**self.store.settings(), "secret_set": bool(self.store.token()), "running": self.running,
                "error": self.error, "allowed": _org_allows()}

    def _log(self, action: str, **more) -> None:
        log(self.root, {"by": self.name, "action": action, **more})

    def configure(self, body: dict) -> dict:
        """The non-secret settings from Settings: checked, saved, started or stopped to match.
        ValueError for a bad value; LookupError when it may not start. A secret is refused here."""
        if not isinstance(body, dict):
            raise ValueError("The settings are an object.")
        if any(k in body for k in ("secret", "token", "url", "webhook", "password")):
            raise ValueError(f"The secret is set only in a terminal: `cuse channel secret {self.name}`.")
        changes = {}
        for k in ("goal", "on"):
            if k in body:
                if not isinstance(body[k], bool):
                    raise ValueError(f"{k} is true or false.")
                changes[k] = body[k]
        changes.update(self.check(body))
        settings = self.store.update(**changes)
        if settings["on"]:
            try:
                self.start()
            except ValueError as e:
                self.store.update(on=False)
                raise LookupError(str(e)) from None
        else:
            self.stop()
        log(self.root, {"by": "pc", "action": f"{self.name} settings", "on": settings["on"], "goal": settings["goal"]})
        return self.status()

    def start(self) -> None:
        with self.lock:
            self._stop()
            try:
                if not _org_allows():
                    raise ValueError("Your organization does not allow remote access.")
                why = self.ready()
                if why:
                    raise ValueError(why)
            except ValueError as e:
                self.error = str(e)
                raise
            self.error = ""
            self.gen += 1
            self.hub_q = self.app.hub.subscribe()
            threading.Thread(target=self._pump, args=(self.gen, self.hub_q), daemon=True,
                             name=f"cuse-{self.name}-send").start()
            self._log(f"{self.name} on")

    def stop(self) -> None:
        with self.lock:
            self._stop()

    def _stop(self) -> None:
        if self.hub_q is None:
            return
        self.gen += 1
        self.app.hub.unsubscribe(self.hub_q)
        self.hub_q.put(None)
        self.hub_q = None
        self._log(f"{self.name} off")

    def send(self, title: str, text: str, urgent: bool = False) -> None:
        why = self.ready()
        if why:
            raise NoticeError(why)
        self.deliver(title, text, urgent)

    def test(self) -> None:
        self.send("cuse", "A test notice from cuse at your PC.")
        self._log("sent a test")

    # ---- what is sent

    def _goal(self, sid: str) -> str:
        if not self.store.settings()["goal"]:
            return ""
        if sid not in self.goals:
            try:
                events = self.app.runs.events(sid)
                self.goals[sid] = _short((events[0] if events else {}).get("goal") or "", GOAL_CHARS)
            except Exception:
                return ""
        return self.goals[sid]

    def _with_goal(self, sid: str, text: str) -> str:
        goal = self._goal(sid)
        return text + (f"\nRun: {goal}" if goal else "")

    def _request(self, sid: str, body: dict) -> None:
        kind = _word(body.get("kind") or "request")
        what = kind if kind != "approval" else f"approval ({_word(body.get('decision') or 'unknown')})"
        self.send("cuse: a run needs you", self._with_goal(sid, f"A run waits for an answer: {what}.")
                  + "\nAnswer at the PC or in the phone app.", urgent=True)
        self._log("sent a request", session=sid, kind=kind, decision=body.get("decision"))

    def _refusal(self, sid: str, event: dict) -> None:
        now = time.monotonic()
        last = self.refusals.setdefault(sid, [None, 0])
        if last[0] is not None and now - last[0] < REFUSAL_GAP:
            last[1] += 1
            return
        held, last[0], last[1] = last[1], now, 0
        tool, kind = _word(event.get("tool") or "a tool"), _word(event.get("kind") or "a rule")
        more = f" ({held} more since the last notice)" if held else ""
        self.send("cuse: an action was refused",
                  self._with_goal(sid, f"A run's call to {tool} was refused ({kind}){more}. The run goes on."))
        self._log("sent a refusal", session=sid, tool=tool, kind=kind, held=held)

    def _end(self, sid: str, event: dict) -> None:
        status = _word(event.get("status") or "ended")
        self.send(f"cuse: run {status}", self._with_goal(sid, f"The run ended: {status}."))
        self.refusals.pop(sid, None)
        self._log("sent a run's end", session=sid, status=status)

    def _pump(self, gen: int, q) -> None:
        while True:
            m = q.get()
            if m is None or gen != self.gen:
                return
            try:
                kind = m.get("type")
                event = m.get("event") or {}
                sid = str(m.get("session") or "")
                if kind == "request":
                    self._request(sid, m.get("request") or {})
                elif kind == "event" and event.get("type") == "end":
                    self._end(sid, event)
                elif kind == "event" and event.get("type") == "approval" and event.get("verdict") == "deny":
                    self._refusal(sid, event)
                else:
                    continue
                self.error = ""
            except NoticeError as e:
                self.error = str(e)
            except Exception as e:                      # never the content, never a trace
                sys.stderr.write(f"cuse.{self.name}: sending failed ({type(e).__name__})\n")


def _word(value) -> str:
    """A harness word (a kind, a tool's name, a status) as it may appear in a notice: short, and
    only letters, digits and _ . - so nothing a page or a model wrote can ride along."""
    return re.sub(r"[^A-Za-z0-9_.-]", "", str(value))[:40] or "unknown"


def post_json(http, url: str, payload: dict, seconds: float = 15.0) -> None:
    """POST JSON to a webhook. NoticeError names the failure kind only (never the address)."""
    import requests
    http = http or requests
    try:
        r = http.post(url, json=payload, timeout=seconds)
    except requests.RequestException as e:
        raise NoticeError(f"The server could not be reached ({type(e).__name__}).") from None
    if r.status_code >= 400:
        raise NoticeError(f"The server refused the notice (HTTP {r.status_code}).")
