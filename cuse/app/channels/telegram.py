"""The Telegram channel (docs/designs/reach.md, section 2). Off by default; everything set at the PC.

What it guards, in order:
  - outbound only: long polling of getUpdates, no webhook and no open port. Updates that waited
    while the channel was off are skipped at its start (offset -1), so an old /goal never runs;
  - the bot token is kept in <home>/channels.dat, encrypted with Windows DPAPI for this user (as
    devices.dat and vault.dat); it is never in cuse.toml, a log, an error or an answer of the API.
    Errors name the kind of failure only, with the token scrubbed from anything Telegram says;
  - it talks only to the owner's user id, set at the PC: an update from any other user, or from
    any chat but the owner's private chat with the bot, is dropped unanswered and logged without
    its content;
  - its level (watch < answer < start, default answer) is the phone's: watch only sends; answer
    adds buttons, replies, notes and /stop; start adds /goal, which goes through the phone app's
    own remote.start_goal: `ask` mode, marked from_phone, the default folder, never a tick;
  - approvals: the buttons are only "Allow once" and "No". "Always" and "session" are never
    offered. A risky kind (remote.needs_password: purchase, credentials, secret, account, system,
    the PASSWORD_TOO kinds, a kind ranked above a risky one, an unknown kind) is never allowed
    here, even with a phone password, because Telegram is not end-to-end sealed: only "No" is
    offered and the message says to answer at the PC or in the phone app. Arguments of
    secret-carrying decisions are masked as remote.phone_request masks them for the phone;
  - a button carries only a random token, mapped here to the request id and the answer. Nothing
    else in the callback is trusted; each token works once, and every token of a request goes
    when one is used or the request settles. What is answered is checked again against the open
    request itself (its kind and decision), never against what the button said;
  - a note is tagged from_phone, so the gate's person_texts never takes it to name a place.
Every action is logged to runs/remote-log.jsonl with "by": "telegram" (devices.log).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit

import requests

from ...replacing import replace
from ..devices import LEVELS, _limit, log
from ..remote import TEXT_CAP, _org_allows, needs_password, phone_request, start_goal

def _text_cap() -> int:
    """remote.text_chars: the longest reply or note taken from Telegram, as from the phone."""
    return int(_limit("remote.text_chars", TEXT_CAP) or TEXT_CAP)


FILE = "channels.dat"
DEFAULT_API = "https://api.telegram.org"
DEFAULT_LEVEL = "answer"
LEVEL_RANK = {"watch": 0, "answer": 1, "start": 2, "full": 2}   # full (the phone app) is start here
ANSWER_CAP = None               # a run's answer, as sent: None sends it whole, in parts (telegram.answer_chars)
MESSAGE_CAP = 4000              # one message; Telegram takes 4096 characters (telegram.message_chars, at most 4096)
POLL_SECONDS = 25.0             # getUpdates' long poll
SEND_SECONDS = 20.0
KEEP = 500                      # sent messages remembered (for replies), newest kept
OPTION_BUTTONS = 8
BUTTON_CHARS = 190              # the note after a button press; Telegram takes 200
# The constants above are the defaults of Settings › Limits (telegram.*, cuse/limits.py), read at
# use time; Telegram's own limits (4096 a message, 200 a button note) stay ceilings.


# The agent must never answer its own request (app-v4.md, Safety): it could drive a signed-in
# Telegram on this PC. So no answer (other than "no") is taken while its input tools are sending,
# or while any program sent a click or key on this PC (the answer guard's hooks see Windows' injected
# flag: a script, a delayed click), within AGENT_QUIET seconds. Not counted: its browser tools
# (CDP) and UI Automation, which send no input; see the design's "Not covered".
AGENT_QUIET = 10.0
AGENT_ACTING = ("Not taken: the agent or a program was using this PC's mouse or keyboard just now. "
                "Answer again in a few seconds.")


def agent_acting(guard=None) -> bool:
    if guard is not None and guard.injected_recently(AGENT_QUIET):
        return True
    try:
        from agent.native import own
    except Exception:
        return False
    return own.busy(tail=AGENT_QUIET)


def _message_cap() -> int:
    return max(1, min(4096, int(_limit("telegram.message_chars", MESSAGE_CAP))))


def _answer_cap() -> int | None:
    """Characters of a run's answer sent; None (the default, telegram.answer_chars = 0): all of it."""
    cap = _limit("telegram.answer_chars", ANSWER_CAP)
    return int(cap) if cap else None


def _send_seconds() -> float:
    return float(_limit("telegram.send_seconds", SEND_SECONDS))
PC_ONLY = "answer at the PC or in the phone app"
TOKEN = re.compile(r"^\d{3,20}:[A-Za-z0-9_-]{20,100}$")
COMMAND = re.compile(r"^/([A-Za-z_]+)(?:@\w+)?(?:\s+(.*))?$", re.S)
HELP = ("cuse on this PC. Commands: /stop (the run of the message you reply to, or the latest), "
        "/goal <text> (at the start level; runs in ask mode). Reply to a question to answer it; "
        "any other text is a note to the run.")


class ChannelError(Exception):
    """Telegram could not be reached or refused; the message never holds the token."""


# ---------------------------------------------------------------- settings and the token

def check_token(token) -> str:
    text = str(token or "").strip()
    if text and not TOKEN.match(text):
        raise ValueError("That is not a bot token (BotFather gives one like 123456789:AA...).")
    return text


def check_owner(owner) -> int:
    if isinstance(owner, str) and owner.strip().isdigit():
        owner = int(owner.strip())
    if not isinstance(owner, int) or isinstance(owner, bool) or not 0 < owner < 10 ** 15:
        raise ValueError("Your Telegram user id is a number (a bot such as @userinfobot tells it).")
    return owner


def check_api(url) -> str:
    """https://host, or http only on this PC (a local fake of the Bot API)."""
    text = str(url or "").strip().rstrip("/")
    parts = urlsplit(text)
    local = parts.hostname in ("127.0.0.1", "localhost")
    if parts.scheme not in ("https", "http") or (parts.scheme == "http" and not local) or not parts.hostname \
            or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The Bot API address is https://host (http only on 127.0.0.1).")
    return text


def _dpapi(data: bytes, protect: bool) -> bytes:
    from ..store import _crypt
    return _crypt(data, protect)


FILE_LOCK = threading.Lock()


class Store:
    """<home>/channels.dat: the channel's settings and its bot token, DPAPI-encrypted. One section
    per channel (SECTION); a save rewrites only its own section, read again from the file."""
    SECTION = "telegram"

    def __init__(self, root, crypt=None):
        self.root = Path(root)
        self.crypt = crypt or (_dpapi if os.name == "nt" else None)
        self.lock = threading.RLock()
        self.data = self._load()

    @property
    def path(self) -> Path:
        return self.root / FILE

    def _load(self, strict: bool = False) -> dict:
        data = None
        if self.crypt and self.path.is_file():
            try:
                data = json.loads(self.crypt(self.path.read_bytes(), False).decode("utf-8"))
            except Exception:           # another account's file, or damaged: nothing is trusted from it
                if strict:              # a save: never write over what could not be read
                    raise ChannelError("The channel settings file could not be read; nothing was saved.") from None
                data = None
        if not isinstance(data, dict):
            data = {}
        if not isinstance(data.get(self.SECTION), dict):
            data[self.SECTION] = {}
        return data

    def _save(self) -> None:
        if not self.crypt:
            return                      # no DPAPI (not Windows): kept in memory only
        with FILE_LOCK:                 # each channel writes only its own section (channels.md)
            for attempt in range(3):    # a file held for a moment (a scanner) is read again
                try:
                    data = self._load(strict=True)
                    break
                except ChannelError:
                    time.sleep(0.2)
            else:                       # unreadable for good (damaged): this copy, as before 7 Dec
                data = dict(self.data)
            data[self.SECTION] = self.data[self.SECTION]
            self.data = data
            raw = self.crypt(json.dumps(data).encode("utf-8"), True)
            self._write(raw)

    def _write(self, raw: bytes) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(raw)
        replace(tmp, self.path)

    def settings(self) -> dict:
        """The settings without the token."""
        t = self.data["telegram"]
        owner = t.get("owner")
        return {"on": bool(t.get("on")), "owner": owner if isinstance(owner, int) and not isinstance(owner, bool) else 0,
                "level": t.get("level") if t.get("level") in LEVELS else DEFAULT_LEVEL}

    def update(self, **changes) -> dict:
        with self.lock:
            t = self.data["telegram"]
            for k in ("on", "owner", "level"):
                if k in changes:
                    t[k] = changes[k]
            self._save()
            return self.settings()

    def token(self) -> str:
        """For this module only. Never put its value in an answer, a log or an error."""
        return str(self.data["telegram"].get("token") or "")

    def set_token(self, token: str) -> None:
        """A checked token, or "" to remove it."""
        with self.lock:
            self.data["telegram"]["token"] = check_token(token)
            self._save()


# ---------------------------------------------------------------- the channel

def split_message(text: str, cap: int) -> list[str]:
    """`text` in parts of at most `cap` characters (Telegram takes 4096), broken at a line end or
    a space where one is near the end of a part, else mid-word."""
    cap = max(1, min(int(cap), 4096))
    parts = []
    while len(text) > cap:
        cut = text.rfind("\n", cap // 2, cap)
        if cut <= 0:
            cut = text.rfind(" ", cap // 2, cap)
        if cut <= 0:
            cut = cap
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n") if text[cut:cut + 1] == "\n" else text[cut:]
    parts.append(text)
    return [p for p in parts if p] or [""]


def _short(value, n: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class Telegram:
    """The Telegram channel of one app. start() and stop() may be called again at any time."""

    def __init__(self, app, store: Store | None = None, api: str = DEFAULT_API,
                 poll_seconds: float | None = None, http=None):
        self.app = app
        self.root = Path(app.config().root)
        self.store = store or Store(self.root)
        self.api = check_api(api)
        self.poll_seconds = poll_seconds    # None: telegram.poll_seconds at each poll
        self.http = http or requests.Session()
        self.lock = threading.RLock()
        self.gen = 0                    # a newer start makes an older poller's results void
        self.stop_event: threading.Event | None = None
        self.hub_q = None
        self.error = ""
        self.offset = 0
        self.buttons: dict[str, dict] = {}              # token -> {request, session, answer | text, message}
        self.sent: OrderedDict[int, dict] = OrderedDict()   # message id -> {session, request?, kind?}
        self.by_request: dict[str, int] = {}            # open request id -> its message id
        self.goals: dict[str, str] = {}

    # ---- state

    @property
    def running(self) -> bool:
        return self.stop_event is not None

    def status(self) -> dict:
        """What Settings shows: never the token, only whether one is set."""
        return {**self.store.settings(), "token_set": bool(self.store.token()), "running": self.running,
                "error": self.error, "allowed": _org_allows(), "levels": list(LEVELS)}

    def level(self) -> int:
        return LEVEL_RANK[self.store.settings()["level"]]

    def _log(self, action: str, **more) -> None:
        log(self.root, {"by": "telegram", "action": action, **more})

    def log_pc(self, action: str, **more) -> None:
        """A change made at the PC (Settings), in the same log."""
        log(self.root, {"by": "pc", "action": action, **more})

    def _scrub(self, text: str) -> str:
        token = self.store.token()
        text = str(text)
        if token:
            text = text.replace(token, "[token]")
            text = text.replace(token.split(":", 1)[-1], "[token]")
        return re.sub(r"bot\d{3,20}:[A-Za-z0-9_-]{6,}", "bot[token]", text)

    # ---- starting and stopping

    def start(self) -> None:
        """Poll as the settings say. ValueError (and `error` set) when it may not."""
        with self.lock:
            self._stop()
            s = self.store.settings()
            try:
                if not _org_allows():
                    raise ValueError("Your organization does not allow remote access.")
                if not self.store.token():
                    raise ValueError("Set the bot token first.")
                if not s["owner"]:
                    raise ValueError("Set your Telegram user id first.")
            except ValueError as e:
                self.error = str(e)
                raise
            self.error = ""
            self.gen += 1
            gen, stop = self.gen, threading.Event()
            self.stop_event = stop
            self.hub_q = self.app.hub.subscribe()
            threading.Thread(target=self._poll, args=(gen, stop), daemon=True, name="cuse-telegram-poll").start()
            threading.Thread(target=self._pump, args=(gen, self.hub_q), daemon=True, name="cuse-telegram-send").start()
            self._log("telegram on", level=s["level"])

    def stop(self) -> None:
        with self.lock:
            self._stop()

    def _stop(self) -> None:
        if self.stop_event is None:
            return
        self.stop_event.set()
        self.stop_event = None
        self.gen += 1
        if self.hub_q is not None:
            self.app.hub.unsubscribe(self.hub_q)
            self.hub_q.put(None)
            self.hub_q = None
        self.buttons.clear()            # no button outlives the channel's run
        self.by_request.clear()
        self._log("telegram off")

    # ---- the Bot API

    def _call(self, method: str, payload: dict, timeout: float | None = None):
        if timeout is None:
            timeout = _send_seconds()
        token = self.store.token()
        if not token:
            raise ChannelError("No bot token is set.")
        try:
            r = self.http.post(f"{self.api}/bot{token}/{method}", json=payload, timeout=(10, timeout))
        except requests.RequestException as e:      # its text holds the address, so the token: never shown
            raise ChannelError(f"Telegram could not be reached ({type(e).__name__}).") from None
        try:
            data = r.json()
        except ValueError:
            raise ChannelError(f"Telegram answered {r.status_code} without JSON.") from None
        if not isinstance(data, dict) or not data.get("ok"):
            said = str((data or {}).get("description") or r.status_code) if isinstance(data, dict) else str(r.status_code)
            raise ChannelError(self._scrub(f"Telegram refused {method}: {said[:200]}"))
        return data.get("result")

    def send(self, text: str, buttons=None, reply_to: int | None = None) -> int | None:
        """A plain-text message to the owner (no parse mode); the last part's message id. A text
        longer than Telegram takes is split into parts, never cut (limits.md); the first part
        replies to `reply_to`, the last carries the buttons."""
        parts = split_message(text or "(empty)", _message_cap())
        mid = None
        for i, part in enumerate(parts):
            payload = {"chat_id": self.store.settings()["owner"], "text": part, "disable_web_page_preview": True}
            if buttons and i == len(parts) - 1:
                payload["reply_markup"] = {"inline_keyboard": [[{"text": label, "callback_data": token}]
                                                               for label, token in buttons]}
            if reply_to and i == 0:
                payload["reply_to_message_id"] = reply_to
                payload["allow_sending_without_reply"] = True
            got = self._call("sendMessage", payload)
            mid = _int((got or {}).get("message_id")) if isinstance(got, dict) else None
        return mid

    def _quiet(self, method: str, payload: dict) -> None:
        try:
            self._call(method, payload)
        except ChannelError:
            pass

    def _remember(self, message_id, info: dict) -> None:
        if message_id is None:
            return
        with self.lock:
            self.sent[message_id] = info
            while len(self.sent) > max(1, int(_limit("telegram.keep", KEEP))):
                self.sent.popitem(last=False)

    def test(self) -> None:
        """Settings' "Send test message": ChannelError when it did not go."""
        if not _org_allows():
            raise ValueError("Your organization does not allow remote access.")
        if not self.store.settings()["owner"]:
            raise ValueError("Set your Telegram user id first.")
        self.send("cuse: a test message from your PC. This bot answers only you.")
        self._log("test message sent")

    # ---- what the app says: requests, settled requests, ends of runs

    def _pump(self, gen: int, q) -> None:
        try:
            runs = self.app.runs
            for sid in list(runs.live):                 # what already waits when the channel starts
                for body in runs.requests.pending(sid):
                    self._request(sid, body)
        except ChannelError as e:
            self.error = str(e)
        while True:
            m = q.get()
            if m is None or gen != self.gen:
                return
            try:
                kind = m.get("type")
                if kind == "request":
                    self._request(str(m.get("session") or ""), m.get("request") or {})
                elif kind == "settled":
                    self._settled(str(m.get("id") or ""))
                elif kind == "event" and (m.get("event") or {}).get("type") == "end":
                    self._end(str(m.get("session") or ""), m["event"])
            except ChannelError as e:
                self.error = str(e)
            except Exception as e:                      # never the content, never a trace
                sys.stderr.write(f"cuse.telegram: sending failed ({type(e).__name__})\n")

    def _goal(self, sid: str) -> str:
        if sid not in self.goals:
            try:
                events = self.app.runs.events(sid)
                self.goals[sid] = _short((events[0] if events else {}).get("goal") or "", 120)
            except Exception:
                return ""
        return self.goals[sid]

    def _request(self, sid: str, body: dict) -> None:
        rid = str(body.get("id") or "")
        if not rid:
            return
        shown = phone_request(body, {}, {})            # secret-carrying arguments masked, no "always"
        kind = body.get("kind")
        level = self.level()
        lines = [f"cuse run: {self._goal(sid)}"]
        choices: list[tuple[str, dict]] = []
        if kind == "approval":
            decision = str(body.get("decision") or "")
            lines += ["Approval needed: " + _short(shown.get("what") or "", 300), "Why: " + _short(shown.get("why") or "", 300)]
            for k, v in list((shown.get("args") or {}).items())[:8]:
                lines.append(f"  {k}: {_short(v, 300)}")
            if level < LEVEL_RANK["answer"]:
                lines.append(f"This channel only watches: {PC_ONLY}.")
            elif needs_password(decision):
                lines.append(f"This kind ({decision or 'unknown'}) is not allowed from Telegram: {PC_ONLY}. "
                             "You may refuse it here.")
                choices = [("No", {"answer": "no"})]
            else:
                choices = [("Allow once", {"answer": "once"}), ("No", {"answer": "no"})]
        elif kind == "question":
            lines.append("Question: " + _short(shown.get("question") or "", 3000))
            if level < LEVEL_RANK["answer"]:
                lines.append(f"This channel only watches: {PC_ONLY}.")
            else:
                options = [o for o in (shown.get("options") or []) if isinstance(o, str) and o.strip()]
                if options and not shown.get("multi"):
                    choices = [(_short(o, 40), {"text": o[:_text_cap()]}) for o in options[:max(1, int(_limit("telegram.option_buttons", OPTION_BUTTONS)))]]
                lines.append("Reply to this message to answer.")
        else:
            lines.append(f"Something waits for you: {PC_ONLY}.")
        tokens = [(label, secrets.token_urlsafe(12), what) for label, what in choices]
        with self.lock:
            for _, token, what in tokens:
                self.buttons[token] = {"request": rid, "session": sid, "message": None, **what}
        try:
            mid = self.send("\n".join(lines), [(label, token) for label, token, _ in tokens])
        except ChannelError:
            with self.lock:
                for _, token, _ in tokens:
                    self.buttons.pop(token, None)
            raise
        with self.lock:
            for _, token, _ in tokens:
                if token in self.buttons:
                    self.buttons[token]["message"] = mid
            if mid is not None:
                self.by_request[rid] = mid
        self._remember(mid, {"session": sid, "request": rid, "kind": kind})
        self._log("sent a request", session=sid, request=rid, kind=kind, decision=body.get("decision"),
                  buttons=[label for label, _, _ in tokens])

    def _drop_buttons(self, rid: str) -> int | None:
        with self.lock:
            for token in [t for t, b in self.buttons.items() if b["request"] == rid]:
                del self.buttons[token]
            return self.by_request.pop(rid, None)

    def _settled(self, rid: str) -> None:
        mid = self._drop_buttons(rid)
        if mid is not None:
            self._quiet("editMessageReplyMarkup", {"chat_id": self.store.settings()["owner"], "message_id": mid,
                                                   "reply_markup": {"inline_keyboard": []}})

    def _end(self, sid: str, event: dict) -> None:
        answer = str(event.get("answer") or "")
        cap = _answer_cap()
        cut = cap is not None and len(answer) > cap
        text = f"Run {event.get('status') or 'ended'}: {self._goal(sid)}\n\n{answer[:cap] if cut else answer}"
        if cut:
            text += "\n\n(cut here; the whole answer is at the PC)"
        mid = self.send(text)
        self._remember(mid, {"session": sid})
        self._log("sent a run's end", session=sid, status=event.get("status"))

    # ---- what the owner says

    def _poll(self, gen: int, stop: threading.Event) -> None:
        backoff, first = 1.0, True
        while not stop.is_set() and gen == self.gen:
            try:
                if first:                   # forget what waited while the channel was off
                    got = self._call("getUpdates", {"offset": -1, "timeout": 0}, timeout=_send_seconds())
                    if got:
                        self.offset = max(_int(u.get("update_id")) or 0 for u in got) + 1
                        self._log("skipped messages sent while off")
                    first = False
                    continue
                poll = float(_limit("telegram.poll_seconds", POLL_SECONDS) if self.poll_seconds is None
                             else self.poll_seconds)
                updates = self._call("getUpdates", {"offset": self.offset, "timeout": int(poll),
                                                    "allowed_updates": ["message", "callback_query"]},
                                     timeout=poll + 15)
                if stop.is_set() or gen != self.gen:
                    return
                for u in updates or []:
                    if not isinstance(u, dict):
                        continue
                    uid = _int(u.get("update_id"))
                    if uid is not None:
                        self.offset = max(self.offset, uid + 1)
                    try:
                        self._update(u)
                    except ChannelError as e:
                        self.error = str(e)
                    except Exception as e:
                        sys.stderr.write(f"cuse.telegram: an update failed ({type(e).__name__})\n")
                backoff = 1.0
                if self.error.startswith("Telegram"):
                    self.error = ""
            except ChannelError as e:
                self.error = str(e)
                stop.wait(backoff)
                backoff = min(60.0, backoff * 2)

    def _update(self, u: dict) -> None:
        owner = self.store.settings()["owner"]
        if isinstance(u.get("callback_query"), dict):
            q = u["callback_query"]
            who = _int((q.get("from") or {}).get("id"))
            chat = ((q.get("message") or {}).get("chat") or {})
            if not owner or who != owner or _int(chat.get("id")) != owner:
                self._log("dropped: not the owner", update="button", sender=who)
                return
            return self._callback(q)
        if isinstance(u.get("message"), dict):
            m = u["message"]
            who = _int((m.get("from") or {}).get("id"))
            chat = m.get("chat") or {}
            if not owner or who != owner or _int(chat.get("id")) != owner or chat.get("type") != "private":
                self._log("dropped: not the owner", update="message", sender=who)
                return
            return self._message(m)
        self._log("dropped: not a message", update=next((k for k in u if k != "update_id"), ""))

    def _latest(self) -> str | None:
        """The most recently started run that is going."""
        runs = self.app.runs
        for sid in reversed(list(runs.live)):
            if runs.running(sid):
                return sid
        return None

    def _message(self, m: dict) -> None:
        text = m.get("text")
        mid = _int(m.get("message_id"))
        if not isinstance(text, str) or not text.strip():
            self.send("Only text messages are read.", reply_to=mid)
            return
        text = text.strip()
        reply_to = _int((m.get("reply_to_message") or {}).get("message_id"))
        with self.lock:
            target = dict(self.sent.get(reply_to) or {}) if reply_to is not None else {}
        level = self.level()
        command = COMMAND.match(text)
        if command:
            name, rest = command.group(1).lower(), (command.group(2) or "").strip()
            if name in ("start", "help"):
                self.send(HELP + f" This channel's level: {self.store.settings()['level']}.", reply_to=mid)
            elif name == "stop":
                self._stop_run(target, level, mid)
            elif name == "goal":
                self._goal_command(rest, level, mid)
            else:
                self.send("Commands: /goal <text>, /stop.", reply_to=mid)
            return
        if level < LEVEL_RANK["answer"]:
            self._log("refused: watch level", what="text")
            self.send(f"This channel only watches: {PC_ONLY}.", reply_to=mid)
            return
        runs = self.app.runs
        rid = target.get("request")
        if rid and target.get("kind") == "question":
            body = runs.requests.body(rid)
            if body is not None and agent_acting(getattr(self.app, "answer_guard", None)):
                self._log("refused: the agent was using the PC's input", request=rid)
                self.send(AGENT_ACTING, reply_to=mid)
                return
            if body is None or body.get("kind") != "question" or not runs.requests.answer(rid, {"text": text[:_text_cap()]}):
                self.send("That question is no longer open.", reply_to=mid)
                return
            self._log("answered a question", session=target.get("session"), request=rid, chars=len(text[:_text_cap()]))
            self.send("Answered.", reply_to=mid)
            return
        if rid:
            self.send(f"Answer this with its buttons, or {PC_ONLY}.", reply_to=mid)
            return
        sid = target.get("session") or self._latest()
        if not sid:
            self.send("No run is going.", reply_to=mid)
            return
        from ..runs import Refused
        try:
            runs.message(sid, text[:_text_cap()], from_phone=True)
        except Refused as e:
            self.send(str(e), reply_to=mid)
            return
        self._log("note", session=sid, chars=len(text[:_text_cap()]))
        self.send("Note sent to the run.", reply_to=mid)

    def _stop_run(self, target: dict, level: int, mid) -> None:
        if level < LEVEL_RANK["answer"]:
            self._log("refused: watch level", what="stop")
            self.send(f"This channel only watches: {PC_ONLY}.", reply_to=mid)
            return
        sid = target.get("session") or self._latest()
        if not sid or not self.app.runs.stop(sid):
            self.send("No run is going." if not sid else "That run is not going.", reply_to=mid)
            return
        self._log("stop", session=sid)
        self.send(f"Stopping: {self._goal(sid)}", reply_to=mid)

    def _goal_command(self, goal: str, level: int, mid) -> None:
        if level < LEVEL_RANK["start"]:
            self._log("refused: goal below the start level", level=self.store.settings()["level"])
            self.send("Starting goals from Telegram is off (this channel's level is "
                      f"{self.store.settings()['level']}); change it at the PC.", reply_to=mid)
            return
        if not goal:
            self.send("Write /goal and then the goal.", reply_to=mid)
            return
        from ..runs import Refused
        try:
            sid = start_goal(self.app, goal)        # the phone's rules: ask mode, from_phone, the default folder
        except (Refused, ValueError) as e:
            self.send(str(e), reply_to=mid)
            return
        self._log("goal (from telegram, ask mode)", session=sid, from_phone=True, chars=len(goal[:_text_cap()]))
        sent = self.send(f"Started in ask mode: {self._goal(sid)}", reply_to=mid)
        self._remember(sent, {"session": sid})

    def _ack(self, qid, text: str) -> None:
        if isinstance(qid, str):
            self._quiet("answerCallbackQuery", {"callback_query_id": qid,
                                                 "text": text[:max(1, min(200, int(_limit("telegram.button_chars", BUTTON_CHARS))))]})

    def _callback(self, q: dict) -> None:
        qid, data = q.get("id"), q.get("data")
        mid = _int((q.get("message") or {}).get("message_id"))
        with self.lock:
            b = self.buttons.get(data) if isinstance(data, str) else None
            if b is not None and b.get("message") is not None and b["message"] != mid:
                b = None                # a token is good only under the message it was sent with
            if b is not None:
                del self.buttons[data]  # single use; the request's other tokens go once it is answered
        if b is None:
            self._log("refused: unknown or used button")
            return self._ack(qid, "That button was already used or has run out.")
        rid = b["request"]
        if self.level() < LEVEL_RANK["answer"]:
            self._log("refused: watch level", what="button", request=rid)
            return self._ack(qid, f"This channel only watches: {PC_ONLY}.")
        requests_ = self.app.runs.requests
        body = requests_.body(rid)                     # decided from the open request, never the button
        if body is None:
            return self._ack(qid, "That is no longer open.")
        if body.get("kind") == "approval" and "answer" in b:
            answer = b["answer"]
            if answer not in ("once", "no"):
                self._log("refused: not once or no", request=rid)
                return self._ack(qid, '"Always" and "this run" are given only at the PC.')
            if answer != "no" and needs_password(str(body.get("decision") or "")):
                self._log("refused: risky kind", request=rid, decision=body.get("decision"))
                return self._ack(qid, f"Not from Telegram: {PC_ONLY}.")
            reply, what = {"answer": answer}, f"answered {answer}"
        elif body.get("kind") == "question" and "text" in b:
            reply, what = {"text": b["text"]}, "answered a question"
        else:
            self._log("refused: answered only at the PC", request=rid)
            return self._ack(qid, f"This is answered only at the PC: {PC_ONLY}.")
        if reply.get("answer") != "no" and agent_acting(getattr(self.app, "answer_guard", None)):
            self._log("refused: the agent was using the PC's input", request=rid)
            return self._ack(qid, AGENT_ACTING)
        if not requests_.answer(rid, reply):
            return self._ack(qid, "That is no longer open.")
        with self.lock:
            for token in [t for t, x in self.buttons.items() if x["request"] == rid]:
                del self.buttons[token]
        self._log(what, session=b.get("session"), request=rid, tool=body.get("tool"), decision=body.get("decision"))
        self._ack(qid, "Answered.")
