"""cuse's connection to control, the C# program that reads and drives this PC
(internal notes; control's contract 0.60.0 or later).

    seen = control.resolve(target)      what the target really is: the gate judges this
    control.act("click", seen)          done only if the target is still what was judged

One kept HTTP connection to control's MCP address, without the MCP SDK (a tenth of its cost, E1).
cuse has its own key to control (cuse.key, made by control when it starts), which gives a session without
limits; every other program has the shared token, and a UAC prompt decides. control protects nobody: what cuse may do is decided by the gate before a call is made. App windows are
read through it with [desktop] reads = "control" (agent/native/control_tree.py); the other tool families follow.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import threading
import time
from pathlib import Path

PORT = 7430
TIMEOUT = 120.0         # control ends its own calls long before this
CONNECTS = 0.25         # seconds to connect: one that listens answers at once, and Windows tries a closed port for 2 s
DOWN_FOR = 30.0         # seconds a control that was not there is not tried again
STALE = 60.0            # a connection unused this long may have been closed at the other end: a new one
READS = frozenset({"resolve", "find", "snapshot", "list_windows", "read_text", "screenshot", "get_focus", "wait_for", "status",
                   "read_tree", "read_screen_text", "look", "page_read"})
SESSION_GONE = ("session_not_found", "session_expired")


class ControlError(RuntimeError):
    """control refused or failed. `delivered`: True when input reached the app, False when nothing was
    sent, None when it is not known (look before repeating)."""

    def __init__(self, code: str, message: str, delivered: bool | None = None, error: dict | None = None):
        super().__init__(message)
        self.code, self.delivered, self.error = code, delivered, error or {}


class TargetChanged(ControlError):
    """The target is no longer what the gate judged. It must be judged again, never just repeated."""


class Lost(Exception):
    """The call was sent and no answer came."""


def key_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Control" / "cuse.key"


def cuse_key() -> str:
    """cuse's key to control; "" when there is none, or a damaged one, which cannot go in a header."""
    try:
        key = key_path().read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return key if re.fullmatch(r"[!-~]+", key) else ""


class Control:
    def __init__(self, port: int = PORT, token: str | None = None):
        self.port, self._token, self._given = port, token, token is not None
        self.timeout = TIMEOUT                  # for the next connection; longer than the longest call on it
        self._conn: http.client.HTTPConnection | None = None
        self._used = 0.0
        self.down_until = 0.0                   # it was not there: until then no call tries to connect
        self._session = ""
        self._id = 0
        self._lock = threading.RLock()          # one pointer, one keyboard: one call at a time

    # ---- the calls ----

    def resolve(self, target) -> dict:
        """What `target` (a ref, a selector or {"x", "y"}) is right now, for the gate and then for `act`."""
        seen = self.call("resolve", target=target)["data"]
        ref = (seen.get("element") or {}).get("ref")
        return {**seen, "target": ref or target}

    def act(self, action: str, seen: dict, **args) -> dict:
        """`action` on what `resolve` returned; TargetChanged when it is not that any more."""
        return self.call(action, **{**args, "target": seen["target"], "expect": seen["expect"]})

    def call(self, action: str, **args) -> dict:
        """control's whole answer to one action, or a ControlError."""
        with self._lock:
            for again in (False, True):
                if not self._session:
                    self._session = self._open()
                got = self._ask(action, {**args, "session": self._session})
                error = got.get("error") or {}
                # control was started again: it knows no sessions, and refused this before doing anything.
                if again or got.get("ok") or error.get("code") not in SESSION_GONE:
                    return self._checked(got)
                self._session = ""
        raise AssertionError("unreachable")

    def another(self) -> "Control":
        """A connection and session of its own, for a call that may take long while others go on. The caller closes it."""
        line = Control(self.port, self._token if self._given else None)     # not given: read from the file, which may change
        line.down_until = self.down_until
        return line

    def close(self) -> None:
        with self._lock:
            if self._session and self._conn is not None:
                try:
                    self._ask("close_session", {"session": self._session})
                except ControlError:
                    pass
            self._session = ""
            self._hang_up()

    def hang_up(self) -> None:
        """End the call another thread is waiting in; control stops it too. That call fails with `connection_lost`, a read as well unless it
        is one of READS, which are asked again: `watch`, made to be ended like this, is not among them."""
        conn = self._conn
        sock = conn.sock if conn is not None else None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass                            # it ended by itself

    # ---- the connection ----

    def _open(self) -> str:
        # cuse shows the person itself what it does, so its takeovers start at once (control's C-214).
        got = self._ask("open_session", {"scope": {"groups": ["unrestricted"]}, "caller": "cuse", "takeover_warning": False})
        error = got.get("error") or {}
        if error.get("code") == "policy_denied":    # no call can work: not the same as control refusing one window
            raise ControlError("refused", f"control opened no session for cuse: {error.get('message') or 'no reason given'}", False, error)
        return self._checked(got)["data"]["session"]

    @staticmethod
    def _checked(got: dict) -> dict:
        if got.get("ok"):
            return got
        error = got.get("error") or {}
        code = str(error.get("code") or "unknown")
        kind = TargetChanged if code == "target_changed" else ControlError
        raise kind(code, str(error.get("message") or "control gave no reason"), error.get("delivered"), error)

    def _ask(self, action: str, args: dict) -> dict:
        for again in (False, True):
            try:
                return self._send(action, args)
            except Lost:
                # Only a read may be asked again: an action may have been done.
                if again or action not in READS:
                    raise ControlError("connection_lost", f"control did not answer {action}; it may have been done, "
                                       "so look before repeating it") from None
        raise AssertionError("unreachable")

    def _connect(self) -> http.client.HTTPConnection:
        if self._conn is not None and time.monotonic() - self._used > STALE:
            self._hang_up()
        if self._conn is None:
            if time.monotonic() < self.down_until:
                raise self._not_running()
            try:
                self._conn = self._dial()
            except OSError:
                self._conn = self._started()
        return self._conn

    def _dial(self) -> http.client.HTTPConnection:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=CONNECTS)
        conn.connect()
        conn.timeout = self.timeout             # for the answers; http.client also connects again by itself, with this one
        conn.sock.settimeout(self.timeout)
        return conn

    def _started(self) -> http.client.HTTPConnection:
        """A connection to the person's control, which was not running: the one cuse carries is started."""
        from . import control_program
        try:
            if not self._given and control_program.up(self.port):
                return self._dial()
        except OSError:
            pass
        self.down_until = time.monotonic() + DOWN_FOR
        raise self._not_running()

    def _not_running(self) -> ControlError:
        return ControlError("not_running", f"control is not running (nothing answers on port {self.port})", False)

    def _hang_up(self) -> None:
        if self._conn is not None:
            self._conn.close()
        self._conn = None

    def _key(self) -> str:
        if not self._token:
            self._token = cuse_key()
            if not self._token:
                raise ControlError("not_running", "control has made no key for cuse: it has never run for this user, or the installed "
                                   "control is older than contract 0.60.0", False)
        return self._token

    def _changed_key(self) -> bool:
        """Read the key file again: does it hold another key than the one control just refused?"""
        if self._given:
            return False
        old, self._token = self._token, None
        return self._key() != old

    def _send(self, action: str, args: dict, again: bool = False) -> dict:
        from agent.native import stop
        if stop.without_control():      # the person stopped it, and lets this run go on without it
            raise ControlError("not_running", "the person has stopped Control, so it is not asked", False)
        self._id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self._id, "method": "tools/call", "params": {"name": action, "arguments": args}})
        conn = self._connect()                      # first: control makes the key when it starts
        headers = {"Authorization": f"Bearer {self._key()}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        try:
            conn.request("POST", "/mcp", body, headers)
            answer = conn.getresponse()
            raw = answer.read().decode("utf-8")
        except (OSError, http.client.HTTPException):
            self._hang_up()
            raise Lost from None
        self._used = time.monotonic()
        if answer.status == 401:                    # refused before anything was done, so an action may be sent again
            if not again and self._changed_key():
                return self._send(action, args, again=True)
            raise ControlError("refused", "control refused cuse's key", False)
        try:
            message = json.loads(raw if raw.lstrip().startswith("{") else
                                 next(line[5:] for line in raw.splitlines() if line.startswith("data:")))
        except (ValueError, StopIteration):
            raise ControlError("bad_answer", f"control answered {action} with something cuse cannot read (HTTP {answer.status})") from None
        got = (message.get("result") or {}).get("structuredContent")
        if not isinstance(got, dict):
            why = (message.get("error") or {}).get("message") or next(
                (c.get("text") for c in (message.get("result") or {}).get("content") or [] if c.get("text")), "no result")
            if re.match(r"unknown tool\b", str(why), re.I):         # an older control: nothing was sent, and its other tools work
                raise ControlError("unknown_action", f"this control has no {action}: a newer one has to be installed", False)
            raise ControlError("bad_answer", f"control did not run {action}: {why}")
        return got
