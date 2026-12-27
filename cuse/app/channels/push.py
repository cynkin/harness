"""The push channel (docs/designs/channels.md): ntfy-style notices, watch only, outbound only.

It tells the person that a run needs them or ended; it takes no answer, so no approval rule can be
weakened through it. An ntfy topic is readable by whoever knows it, so by default a notice holds
no goal, argument, question or answer: only the kinds. The topic is the address and so a secret:
kept in channels.dat (DPAPI) as the Telegram token is, never returned, logged or put in an error.
"""
from __future__ import annotations

import re
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

import requests

from ..devices import log
from ..remote import _org_allows
from .telegram import Store, _short

DEFAULT_SERVER = "https://ntfy.sh"
TOPIC = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
SEND_SECONDS = 15.0


def _lim(key: str, default):
    """A [limits] entry (Settings), or the default when it cannot be read."""
    try:
        from ... import limits
        return limits.value(None, key) or default
    except Exception:  # noqa: BLE001
        return default
GOAL_CHARS = 120


class PushError(Exception):
    """A send failed; the message names the kind of failure only."""


def check_topic(topic) -> str:
    topic = str(topic or "").strip()
    if topic and not TOPIC.match(topic):
        raise ValueError("The topic is 16 to 64 letters, digits, - or _, so it cannot be guessed.")
    return topic


def check_server(url) -> str:
    url = str(url or "").strip().rstrip("/") or DEFAULT_SERVER
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise ValueError("The server is an https address (http only on this PC).")
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The server is a plain address, like https://ntfy.sh.")
    return url


class PushStore(Store):
    SECTION = "push"

    def settings(self) -> dict:
        p = self.data[self.SECTION]
        try:
            server = check_server(p.get("server"))
        except ValueError:
            server = DEFAULT_SERVER
        return {"on": bool(p.get("on")), "server": server, "goal": bool(p.get("goal"))}

    def update(self, **changes) -> dict:
        with self.lock:
            p = self.data[self.SECTION]
            for k in ("on", "server", "goal"):
                if k in changes:
                    p[k] = changes[k]
            self._save()
            return self.settings()

    def token(self) -> str:
        """The topic. For this module only."""
        return str(self.data[self.SECTION].get("topic") or "")

    def set_token(self, topic: str) -> None:
        with self.lock:
            self.data[self.SECTION]["topic"] = check_topic(topic)
            self._save()


class Push:
    """The push channel of one app. start() and stop() may be called again at any time."""
    name = "push"

    def __init__(self, app, store: PushStore | None = None, http=None):
        self.app = app
        self.root = Path(app.config().root)
        self.store = store or PushStore(self.root)
        self.http = http or requests.Session()
        self.lock = threading.RLock()
        self.gen = 0
        self.hub_q = None
        self.error = ""
        self.goals: dict[str, str] = {}

    @property
    def running(self) -> bool:
        return self.hub_q is not None

    def status(self) -> dict:
        return {**self.store.settings(), "topic_set": bool(self.store.token()), "running": self.running,
                "error": self.error, "allowed": _org_allows()}

    def _log(self, action: str, **more) -> None:
        log(self.root, {"by": "push", "action": action, **more})

    def log_pc(self, action: str, **more) -> None:
        log(self.root, {"by": "pc", "action": action, **more})

    def configure(self, body: dict) -> dict:
        """{server?, topic?, goal?, on?} from Settings: checked, saved, started or stopped to match.
        ValueError with a message that never repeats the topic; LookupError when it may not start."""
        changes = {}
        if "server" in body:
            changes["server"] = check_server(body["server"])
        for k in ("goal", "on"):
            if k in body:
                if not isinstance(body[k], bool):
                    raise ValueError(f"{k} is true or false.")
                changes[k] = body[k]
        if "topic" in body:
            if not isinstance(body["topic"], str):
                raise ValueError("The topic is text.")
            self.store.set_token(body["topic"])
            self.log_pc("push topic set" if body["topic"] else "push topic removed")
        settings = self.store.update(**changes)
        if settings["on"]:
            try:
                self.start()
            except ValueError as e:
                self.store.update(on=False)
                raise LookupError(str(e)) from None
        else:
            self.stop()
        self.log_pc("push settings", **settings)
        return self.status()

    # ---- starting and stopping

    def start(self) -> None:
        with self.lock:
            self._stop()
            try:
                if not _org_allows():
                    raise ValueError("Your organization does not allow remote access.")
                if not self.store.token():
                    raise ValueError("Set the topic first.")
            except ValueError as e:
                self.error = str(e)
                raise
            self.error = ""
            self.gen += 1
            self.hub_q = self.app.hub.subscribe()
            threading.Thread(target=self._pump, args=(self.gen, self.hub_q), daemon=True,
                             name="cuse-push-send").start()
            self._log("push on")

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
        self._log("push off")

    # ---- sending

    def send(self, title: str, text: str, priority: str = "default", tags: str = "") -> None:
        topic = self.store.token()
        if not topic:
            raise PushError("No topic is set.")
        headers = {"Title": title, "Priority": priority}
        if tags:
            headers["Tags"] = tags
        try:
            r = self.http.post(f"{self.store.settings()['server']}/{topic}", data=text.encode("utf-8"),
                               headers=headers, timeout=float(_lim("push.send_seconds", SEND_SECONDS)))
        except requests.RequestException as e:
            raise PushError(f"The server could not be reached ({type(e).__name__}).") from None
        if r.status_code >= 400:
            raise PushError(f"The server refused the notice (HTTP {r.status_code}).")

    def test(self) -> None:
        self.send("cuse", "A test notice from cuse at your PC.")
        self._log("sent a test")

    def _goal(self, sid: str) -> str:
        if not self.store.settings()["goal"]:
            return ""
        if sid not in self.goals:
            try:
                events = self.app.runs.events(sid)
                self.goals[sid] = _short((events[0] if events else {}).get("goal") or "", int(_lim("push.goal_chars", GOAL_CHARS)))
            except Exception:
                return ""
        return self.goals[sid]

    def _request(self, sid: str, body: dict) -> None:
        kind = str(body.get("kind") or "request")
        what = kind if kind != "approval" else f"approval ({body.get('decision') or 'unknown'})"
        goal = self._goal(sid)
        self.send("cuse: a run needs you", f"A run waits for an answer: {what}."
                  + (f"\nRun: {goal}" if goal else "") + "\nAnswer at the PC or in the phone app.",
                  priority="high", tags="bell")
        self._log("sent a request", session=sid, kind=kind, decision=body.get("decision"))

    def _end(self, sid: str, event: dict) -> None:
        status = str(event.get("status") or "ended")
        goal = self._goal(sid)
        self.send(f"cuse: run {status}", f"The run ended: {status}." + (f"\nRun: {goal}" if goal else ""))
        self._log("sent a run's end", session=sid, status=status)

    def _pump(self, gen: int, q) -> None:
        while True:
            m = q.get()
            if m is None or gen != self.gen:
                return
            try:
                kind = m.get("type")
                if kind == "request":
                    self._request(str(m.get("session") or ""), m.get("request") or {})
                elif kind == "event" and (m.get("event") or {}).get("type") == "end":
                    self._end(str(m.get("session") or ""), m["event"])
                else:
                    continue
                self.error = ""
            except PushError as e:
                self.error = str(e)
            except Exception as e:                      # never the content, never a trace
                sys.stderr.write(f"cuse.push: sending failed ({type(e).__name__})\n")
