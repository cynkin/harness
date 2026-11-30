"""The laptop's side of the phone app's relay (docs/designs/phone-app.md, sections 2, 5 and 8).

One thread holds one outbound WebSocket to this laptop's room on the owner's own relay (a
Cloudflare Worker), while "Phone app" is on. It signs in with the laptop's Ed25519 relay key,
tells the relay which device ids (hashes only) and pairing tokens may knock, opens each sealed
message with the device's box key (seal.py), and hands what it opened to the phone router:
`router.handle(did, rec, msg, send)`, and `router.closed(did)` when a phone's socket goes.

What it guards:
  - only devices at the "full" level that are not shut out are on the relay's list; removing one,
    locking it or lowering its level sends it {"k":"bye"} and pushes the new list, within a second;
  - a box that does not open counts toward the device's lock (devices.note_unseal_failure); a
    message whose time is more than 120 s off, or whose counter "n" is not above the last one
    taken (kept in devices.dat), is dropped;
  - the app turns on only when the organization's `remote = false` lock allows it.
Frames are base64 text; this side writes standard base64 for the relay's `key`, `sig` and `box`
fields and base64url (no padding) for ids, and reads either.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import seal
from .devices import b64, check_relay_url, clean_name, fingerprint, log, unb64

MAX_FRAME = 96 * 1024
SKEW_SECONDS = 120.0
TICK_SECONDS = 1.0              # devices and pairings are looked at least this often (a hook wakes it sooner)
PAIR_REPUSH = 60.0              # a waiting pairing is told to the relay again this often (it drops ids after 150 s)
PING_SECONDS = 30.0
BACKOFF = (1.0, 60.0)           # reconnect delay: 1 s, doubling to 60 s
WORKER_THREADS = 8


def std_b64(data: bytes) -> str:
    return base64.b64encode(bytes(data)).decode("ascii")


def hash_id(text: str) -> str:
    """What the relay's lists hold for a device id or pairing token: base64url SHA-256."""
    return b64(hashlib.sha256(str(text).encode("utf-8")).digest())


def _org_allows() -> bool:
    from .remote import _org_allows as allows
    return allows()


def ws_url(relay: str, room: str, role: str = "pc") -> str:
    base = "wss://" + relay[len("https://"):] if relay.startswith("https://") else "ws://" + relay[len("http://"):]
    return f"{base.rstrip('/')}/room/{room}?role={role}"


class RelayClient:
    """The relay connection of one app. start() and stop() may be called again at any time."""

    def __init__(self, app, devices, router_factory, backoff=BACKOFF):
        self.app, self.devices = app, devices
        self.router_factory = router_factory
        self.backoff = backoff
        self.router = None
        self.thread: threading.Thread | None = None
        self.stopping = threading.Event()
        self.dirty = threading.Event()
        self.lock = threading.RLock()           # status and the maps below
        self.send_lock = threading.Lock()
        self.ws = None
        self.connected = False
        self.error = ""
        self.online: set[str] = set()           # device ids whose phone socket is open at the relay
        self.keys: dict[str, bytes] = {}        # device id -> box key, kept so a bye can go after removal
        self.pairs: dict[str, dict] = {}        # device id of a claimed pairing -> {"token", "key"}
        self.workers: dict[str, ThreadPoolExecutor] = {}
        self.out_n = 0                          # "n" of the next message to a phone, per relay connection
        self.epoch = secrets.token_urlsafe(12)  # "e" of every message to a phone: new for each relay connection
        self.listed: set[str] | None = None     # device ids the relay was last told
        self.listed_pairing: set[str] | None = None
        self.pairing_pushed = 0.0

    # ---- status

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def status(self) -> dict:
        s = self.devices.app_settings()
        with self.lock:
            return {"on": s["on"], "relay": s["relay"], "room": self.devices.room_id(),
                    "running": self.running, "connected": self.connected and self.running,
                    "error": self.error, "phones": len(self.online), "allowed": _org_allows()}

    def _fail(self, text: str) -> None:
        with self.lock:
            self.error = text

    # ---- start and stop

    def start(self) -> None:
        """Connect as the settings say. ValueError (and `error` set) when it may not or cannot."""
        self.stop()
        s = self.devices.app_settings()
        try:
            if not _org_allows():
                raise ValueError("Your organization does not allow remote access.")
            if not s["relay"]:
                raise ValueError("Give the relay address first (the one `wrangler deploy` printed).")
            check_relay_url(s["relay"])
            self._detach_router()
            try:
                self.router = self.router_factory(self.app, self.devices)
            except Exception as e:                      # the router file missing or broken
                raise ValueError(f"The phone router did not start ({type(e).__name__}).") from None
        except ValueError as e:
            self._fail(str(e))
            raise
        self._fail("")
        self.stopping.clear()
        self.dirty.set()
        self.devices.watchers.append(self.dirty.set)
        self.thread = threading.Thread(target=self._run, daemon=True, name="cuse-relay")
        self.thread.start()
        log(self.devices.root, {"by": "pc", "action": "phone app on", "relay": s["relay"]})

    def stop(self) -> None:
        thread, self.thread = self.thread, None
        if thread is None:
            return
        self.stopping.set()
        try:
            self.devices.watchers.remove(self.dirty.set)
        except ValueError:
            pass
        ws = self.ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        thread.join(5.0)
        for ex in list(self.workers.values()):
            ex.shutdown(wait=False, cancel_futures=True)
        self.workers.clear()
        self._closed_all()
        self._detach_router()
        with self.lock:
            self.connected = False
            self.online.clear()
        log(self.devices.root, {"by": "pc", "action": "phone app off"})

    def _detach_router(self) -> None:
        router, self.router = self.router, None
        detach = getattr(router, "detach", None)
        if detach is not None:
            self._call(detach)

    def restart(self) -> None:
        self.start()

    # ---- the thread

    def _run(self) -> None:
        low, high = self.backoff
        delay = low
        while not self.stopping.is_set():
            came_up = False
            try:
                came_up = self._session()
            except Exception as e:                      # refused, unreachable, dropped: tried again, slower each time
                if not self.stopping.is_set():
                    self._fail(self._why(e))
            with self.lock:
                self.connected = False
            self.ws = None
            self._closed_all()
            if self.stopping.is_set():
                break
            delay = low if came_up else min(high, delay * 2)
            self.stopping.wait(delay)

    @staticmethod
    def _why(e: Exception) -> str:
        code = getattr(getattr(e, "rcvd", None), "code", None)
        if code is not None:
            return f"The relay closed the connection ({code})."
        return f"{type(e).__name__}: {str(e)[:160]}".strip(": ")

    def _session(self) -> bool:
        from websockets.sync.client import connect
        s = self.devices.app_settings()
        room = self.devices.room_id()
        kwargs = {"max_size": MAX_FRAME + 4096, "open_timeout": 15, "close_timeout": 2, "compression": None}
        try:
            ws = connect(ws_url(s["relay"], room), proxy=None, **kwargs)
        except TypeError:                               # a websockets without the proxy option
            ws = connect(ws_url(s["relay"], room), **kwargs)
        self.ws = ws
        try:
            self._sign_in(ws, room)
            with self.lock:
                self.connected, self.error = True, ""
                self.online.clear()
                self.out_n = 0
                self.epoch = secrets.token_urlsafe(12)
                self.listed = self.listed_pairing = None
            last_tick = last_ping = 0.0
            while not self.stopping.is_set():
                try:
                    raw = ws.recv(timeout=0.25)
                except TimeoutError:
                    raw = None
                if raw is not None:
                    self._frame(raw)
                now = time.monotonic()
                if self.dirty.is_set() or now - last_tick >= TICK_SECONDS:
                    self.dirty.clear()
                    last_tick = now
                    self._sync()
                if now - last_ping >= PING_SECONDS:
                    last_ping = now
                    with self.send_lock:
                        ws.send("ping")
            return True
        finally:
            try:
                ws.close()
            except Exception:
                pass

    def _sign_in(self, ws, room: str) -> None:
        first = json.loads(ws.recv(timeout=10))
        if not isinstance(first, dict) or first.get("t") != "challenge" or not isinstance(first.get("n"), str):
            raise ValueError("The relay did not send a challenge.")
        sig = self.devices.relay_sign(f"cuse-relay-v1:{room}:{first['n']}".encode("utf-8"))
        ws.send(json.dumps({"t": "auth", "key": std_b64(self.devices.relay_public()), "sig": std_b64(sig)}))
        ok = json.loads(ws.recv(timeout=10))
        if not isinstance(ok, dict) or ok.get("t") != "ok":
            raise ValueError(f"The relay refused this laptop ({str(ok.get('why') or ok.get('t') or 'no reason')[:60]}).")

    # ---- sending

    def _send_raw(self, frame: dict) -> bool:
        text = json.dumps(frame, separators=(",", ":"))
        if len(text.encode("utf-8")) > MAX_FRAME:
            return False
        ws = self.ws
        if ws is None or not self.connected:
            return False
        try:
            with self.send_lock:
                ws.send(text)
            return True
        except Exception:
            return False

    def _send_to(self, to: str, key: bytes, data: dict) -> bool:
        """Seal `data` (with the next "n") for `to` (a device id or "pair:<token>") and send it."""
        with self.lock:
            self.out_n += 1
            body = {"n": self.out_n, "e": self.epoch, **data}
        box = seal.seal(key, json.dumps(body, ensure_ascii=False, default=str).encode("utf-8"))
        return self._send_raw({"t": "msg", "to": to, "box": b64(box)})

    def sender(self, did: str):
        """send(dict) for the router: seals with this device's key and sends it. False when it cannot."""
        def send(data: dict) -> bool:
            key = self.keys.get(did)
            if key is None or did not in self.online:
                return False
            return self._send_to(did, key, dict(data))
        return send

    # ---- what comes from the relay

    def _frame(self, raw) -> None:
        if not isinstance(raw, str) or raw == "pong":
            return
        try:
            frame = json.loads(raw)
        except ValueError:
            return
        if not isinstance(frame, dict):
            return
        kind = frame.get("t")
        if kind == "msg":
            self._on_msg(frame)
        elif kind == "phone":
            did = frame.get("from")
            if isinstance(did, str) and not did.startswith("pair:"):
                self._presence(did, bool(frame.get("on")))

    def _presence(self, did: str, on: bool) -> None:
        with self.lock:
            was = did in self.online
            (self.online.add if on else self.online.discard)(did)
        if on:
            self.dirty.set()
        elif was:
            self._tell_closed(did)

    def _call(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception as e:                          # the router's own fault never takes the connection down
            sys.stderr.write(f"cuse.relay: router failed ({type(e).__name__})\n")

    def _tell_closed(self, did: str) -> None:
        ex = self.workers.pop(did, None)
        if ex is not None:
            ex.shutdown(wait=False, cancel_futures=True)
        if self.router is not None:
            self._call(self.router.closed, did)

    def _closed_all(self) -> None:
        with self.lock:
            gone = list(self.online)
            self.online.clear()
        for did in gone:
            self._tell_closed(did)

    def _fresh(self, t) -> bool:
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t):
            return False
        if t > 1e11:                                    # milliseconds, as the old PWA sent them
            t /= 1000.0
        return abs(time.time() - t) <= SKEW_SECONDS

    @staticmethod
    def _decode(box_text) -> bytes | None:
        if not isinstance(box_text, str) or len(box_text) > MAX_FRAME:
            return None
        try:
            return unb64(box_text)
        except ValueError:
            return None

    def _open(self, key: bytes, box: bytes):
        msg = json.loads(seal.open_box(key, box).decode("utf-8"))
        if not isinstance(msg, dict):
            raise ValueError("not an object")
        return msg

    def _on_msg(self, frame: dict) -> None:
        who = frame.get("from")
        box = self._decode(frame.get("box"))
        if not isinstance(who, str) or box is None:
            return
        if who.startswith("pair:"):
            return self._on_pair(who[5:], frame, box)
        found = self.devices.key_for(who)
        if found is None or found[0] != "device" or found[1].get("level") != "full":
            return
        _, rec, key = found
        self.keys[who] = key
        try:
            msg = self._open(key, box)
        except (ValueError, seal.SealError, UnicodeDecodeError):
            locked = self.devices.note_unseal_failure(who)
            log(self.devices.root, {"by": "phone", "device": who, "name": rec.get("name"),
                                    "action": "locked: five boxes did not open" if locked else "box did not open"})
            return
        if not self._fresh(msg.get("t")) or not self.devices.accept_counter(who, msg.get("n")):
            log(self.devices.root, {"by": "phone", "device": who, "name": rec.get("name"),
                                    "action": "refused: old or repeated message"})
            return
        self.devices.note_seen(who)
        with self.lock:
            self.online.add(who)
        if msg.get("k") == "paired":
            self._send_to(who, key, {"k": "paired", "state": "paired", "device": who, "level": rec["level"]})
            return
        ex = self.workers.get(who)
        if ex is None:
            ex = self.workers[who] = ThreadPoolExecutor(1, thread_name_prefix="cuse-relay-" + who[:6])
        ex.submit(self._call, self.router.handle, who, rec, msg, self.sender(who))

    def _on_pair(self, token: str, frame: dict, box: bytes) -> None:
        """A phone on a pair socket (phone-app.md 8.3): `pair` claims the code, `paired` asks if confirmed."""
        did = self.devices.app_pairings().get(token)
        if did is None:
            return
        try:
            public = unb64(frame.get("key") or "")
            key = self.devices.box_key(public)
            msg = self._open(key, box)
        except (ValueError, seal.SealError, UnicodeDecodeError):
            return                                      # not counted: only a wrong code in an opened box is
        state = self.devices.pairing_state(did) or {}
        if state.get("claimed") and state.get("pk") != b64(public):
            return                                      # another key than the one that claimed it
        if not self._fresh(msg.get("t")):
            return
        to = "pair:" + token
        # The counter moves only for the key that claimed this pairing, and only after the claim
        # went through: a box from any other key before a claim must not use up the real phone's numbers.
        if msg.get("k") == "pair":
            if not self.devices.peek_counter(did, msg.get("n")):
                return
            got = self.devices.claim(msg.get("code"), public, msg.get("name"), key)
            if got != did:
                if got is not None:                     # the code belonged to another pairing: neither goes on
                    self.devices.decline(got)
                log(self.devices.root, {"by": "phone", "action": "pairing refused", "reason": "wrong code, or used twice (contested)"})
                self._send_to(to, key, {"k": "bye", "why": "refused"})
                return
            self.devices.accept_counter(did, msg.get("n"))
            log(self.devices.root, {"by": "phone", "device": did, "name": clean_name(msg.get("name")),
                                    "action": "pairing claimed (phone app)", "fingerprint": fingerprint(public)})
            self.pairs[did] = {"token": token, "key": key}
            self._send_to(to, key, {"k": "paired", "state": "waiting", "device": did})
        elif msg.get("k") == "paired" and state.get("claimed"):
            if not self.devices.accept_counter(did, msg.get("n")):
                return
            self.pairs.setdefault(did, {"token": token, "key": key})
            self._send_to(to, key, {"k": "paired", "state": "waiting", "device": did})

    # ---- what the relay is told

    def _push(self, kind: str, ids) -> None:
        self._send_raw({"t": kind, "ids": sorted(ids)})

    def _sync(self) -> None:
        """Compare devices and pairings with what the relay was told; tell it the difference."""
        devs = {d["id"]: d for d in self.devices.list()}
        eligible = set()
        for did, d in devs.items():
            if d["level"] == "full" and not d["locked"]:
                eligible.add(did)
                found = self.devices.key_for(did)
                if found is not None and found[0] == "device":
                    self.keys[did] = found[2]
        tokens = self.devices.app_pairings()
        # a claimed pairing that is now confirmed (or gone): the phone is told before its pair socket is dropped
        for did in list(self.pairs):
            if did in tokens.values():
                continue
            info = self.pairs.pop(did)
            to, key = "pair:" + info["token"], info["key"]
            if did in devs:
                self._send_to(to, key, {"k": "paired", "state": "paired", "device": did, "level": devs[did]["level"]})
            else:
                self._send_to(to, key, {"k": "bye", "why": "declined"})
        # a device that was listed and no longer may be: told, then the relay is told
        if self.listed is not None:
            for did in sorted(self.listed - eligible):
                if did in self.online and did in self.keys:
                    d = devs.get(did)
                    why = "unpaired" if d is None else "locked" if d["locked"] else "level"
                    self._send_to(did, self.keys[did], {"k": "bye", "why": why})
                    self._presence(did, False)          # the relay is about to close it: the router lets go now
                if did not in devs:
                    self.keys.pop(did, None)
        if self.listed != eligible:
            self._push("devices", (hash_id(i) for i in eligible))
            self.listed = set(eligible)
        hashes = {hash_id(t) for t in tokens}
        now = time.monotonic()
        if self.listed_pairing != hashes or (hashes and now - self.pairing_pushed >= PAIR_REPUSH):
            self._push("pairing", hashes)
            self.listed_pairing, self.pairing_pushed = hashes, now


def for_app(app) -> RelayClient:
    """The app's RelayClient (and its Devices), made on first use."""
    from . import remote
    remote.for_app(app)
    with _made:
        if getattr(app, "relay", None) is None:
            def factory(a, d):
                from .phone_router import Router
                return Router(a, d)
            app.relay = RelayClient(app, app.devices, factory)
        return app.relay


_made = threading.Lock()


def start_if_on(app) -> None:
    """At the app's start: connect when "Phone app" is on. A failure is written to stderr only."""
    try:
        from pathlib import Path
        from .devices import FILE
        if getattr(app, "devices", None) is None and not (Path(app.config().root) / FILE).is_file():
            return                                      # nothing was ever set up: no file is made just to find that out
        client = for_app(app)
        if client.devices.app_settings()["on"]:
            client.start()
    except ValueError as e:
        sys.stderr.write(f"cuse.app: phone app not started: {e}\n")
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"cuse.app: phone app not started ({type(e).__name__})\n")


def stop(app) -> None:
    client = getattr(app, "relay", None)
    if client is not None:
        client.stop()
