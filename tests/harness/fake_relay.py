"""A small stand-in for the phone app's relay (docs/designs/phone-app.md, section 8.1), in Python.

A websockets server on 127.0.0.1 (port 0), used as a context manager:

    with FakeRelay() as relay:
        relay.url                     # "http://127.0.0.1:<port>", what Settings takes as the relay address

It keeps what the real Worker keeps: rooms with an owner key (the first Ed25519 key that signs the
challenge for a room id), the allowed device and pairing hashes (a socket not on the list is closed
with 4003), message routing between the laptop ("pc") and phones, presence, a rate limit (30 frames
a second, bursts to 60, closed with 4008 after 100 drops) and the 96 KB cap (closed with 1009 by the
library). Nothing about a frame's content is read; `seen` records (role, frame type, size) only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
from urllib.parse import parse_qs, urlsplit

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

MAX_FRAME = 96 * 1024
MAX_ROOMS = 3
PAIR_SECONDS = 150.0


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    text = str(text).replace("+", "-").replace("/", "_").rstrip("=")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Room:
    def __init__(self):
        self.owner: bytes | None = None
        self.pc = None
        self.devices: set[str] = set()
        self.pairing: dict[str, float] = {}         # hash -> drop after
        self.phones: dict[str, object] = {}         # device id -> socket
        self.pairs: dict[str, object] = {}          # pairing token -> socket


class FakeRelay:
    def __init__(self, max_rooms: int = MAX_ROOMS):
        self.max_rooms = max_rooms
        self.rooms: dict[str, Room] = {}
        self.lock = threading.RLock()
        self.send_lock = threading.Lock()
        self.seen: list[tuple[str, str, int]] = []          # (role, frame "t", bytes): no content
        self.closes: list[tuple[str, int]] = []             # (role, close code) as this side closed them
        self.server = None
        self.thread: threading.Thread | None = None
        self.port = 0

    # ---- the context manager

    def __enter__(self) -> "FakeRelay":
        self.server = serve(self._handle, "127.0.0.1", 0, max_size=MAX_FRAME, compression=None)
        self.port = self.server.socket.getsockname()[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True, name="fake-relay")
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def ws_url(self, room: str, **query) -> str:
        q = "&".join(f"{k}={v}" for k, v in query.items())
        return f"ws://127.0.0.1:{self.port}/room/{room}?{q}"

    # ---- helpers

    def _send(self, ws, frame) -> bool:
        try:
            with self.send_lock:
                ws.send(frame if isinstance(frame, str) else json.dumps(frame, separators=(",", ":")))
            return True
        except Exception:
            return False

    def _close(self, ws, role: str, code: int, reason: str = "") -> None:
        self.closes.append((role, code))
        try:
            ws.close(code, reason)
        except Exception:
            pass

    def room_of(self, room: str) -> Room | None:
        return self.rooms.get(room)

    def pc_connected(self, room: str) -> bool:
        r = self.rooms.get(room)
        return bool(r and r.pc is not None)

    def phone_connected(self, room: str, did: str) -> bool:
        r = self.rooms.get(room)
        return bool(r and did in r.phones)

    # ---- one connection

    def _handle(self, ws) -> None:
        url = urlsplit(ws.request.path)
        parts = url.path.strip("/").split("/")
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if len(parts) != 2 or parts[0] != "room" or not parts[1]:
            return self._close(ws, "?", 4000, "bad path")
        room_id, role = parts[1], query.get("role")
        try:
            if role == "pc":
                self._pc(ws, room_id)
            elif role == "phone" and query.get("device"):
                self._phone(ws, room_id, query["device"])
            elif role == "pair" and query.get("pair"):
                self._pair(ws, room_id, query["pair"])
            else:
                self._close(ws, str(role), 4000, "bad role")
        except ConnectionClosed:
            pass

    def _limited(self, bucket: dict) -> bool:
        """True when the frame is dropped: 30 a second, bursts to 60."""
        now = time.monotonic()
        bucket["tokens"] = min(60.0, bucket["tokens"] + (now - bucket["at"]) * 30.0)
        bucket["at"] = now
        if bucket["tokens"] >= 1.0:
            bucket["tokens"] -= 1.0
            return False
        bucket["drops"] += 1
        return True

    def _frames(self, ws, role: str):
        """Yield (text, parsed) for each frame; closes on 4008. "ping" is answered "pong"."""
        bucket = {"tokens": 60.0, "at": time.monotonic(), "drops": 0}
        for raw in ws:
            if self._limited(bucket):
                if bucket["drops"] > 100:
                    self._close(ws, role, 4008, "too fast")
                    return
                continue
            if raw == "ping":
                self._send(ws, "pong")
                continue
            try:
                frame = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(frame, dict):
                self.seen.append((role, str(frame.get("t")), len(raw)))
                yield frame

    # ---- the laptop

    def _pc(self, ws, room_id: str) -> None:
        n = base64.b64encode(os.urandom(32)).decode()
        self._send(ws, {"t": "challenge", "n": n})
        first = json.loads(ws.recv(timeout=10))
        if not isinstance(first, dict) or first.get("t") != "auth":
            return self._close(ws, "pc", 4001, "auth first")
        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            key = _unb64(first["key"])
            sig = _unb64(first["sig"])
            if _b64url(hashlib.sha256(key).digest())[:32] != room_id:
                return self._close(ws, "pc", 4001, "key does not match the room")
            Ed25519PublicKey.from_public_bytes(key).verify(sig, f"cuse-relay-v1:{room_id}:{n}".encode())
        except (InvalidSignature, KeyError, ValueError, TypeError):
            return self._close(ws, "pc", 4001, "bad signature")
        with self.lock:
            room = self.rooms.get(room_id)
            if room is None:
                if len(self.rooms) >= self.max_rooms:
                    return self._close(ws, "pc", 4002, "too many rooms")
                room = self.rooms[room_id] = Room()
            if room.owner is None:
                room.owner = key
            elif room.owner != key:
                return self._close(ws, "pc", 4001, "room has another owner")
            old, room.pc = room.pc, ws
        if old is not None:
            self._close(old, "pc", 4000, "replaced")
        self._send(ws, {"t": "ok"})
        with self.lock:
            for did, sock in list(room.phones.items()):
                self._send(sock, {"t": "pc", "on": True})
                self._send(ws, {"t": "phone", "from": did, "on": True})
        try:
            for frame in self._frames(ws, "pc"):
                self._pc_frame(room, frame)
        finally:
            with self.lock:
                if room.pc is ws:
                    room.pc = None
                    for sock in list(room.phones.values()) + list(room.pairs.values()):
                        self._send(sock, {"t": "pc", "on": False})

    def _pc_frame(self, room: Room, frame: dict) -> None:
        kind = frame.get("t")
        if kind == "devices" and isinstance(frame.get("ids"), list):
            with self.lock:
                room.devices = {str(i) for i in frame["ids"]}
                for did, sock in list(room.phones.items()):
                    if _b64url(hashlib.sha256(did.encode()).digest()) not in room.devices:
                        self._close(sock, "phone", 4003, "unpaired")        # its handler then leaves the room and tells the pc
        elif kind == "pairing" and isinstance(frame.get("ids"), list):
            with self.lock:
                until = time.monotonic() + PAIR_SECONDS
                room.pairing = {str(i): until for i in frame["ids"]}
                for token, sock in list(room.pairs.items()):
                    if _b64url(hashlib.sha256(token.encode()).digest()) not in room.pairing:
                        self._close(sock, "pair", 4003, "pairing over")
        elif kind == "msg" and isinstance(frame.get("to"), str) and isinstance(frame.get("box"), str):
            to = frame["to"]
            with self.lock:
                sock = room.pairs.get(to[5:]) if to.startswith("pair:") else room.phones.get(to)
            if sock is not None:
                self._send(sock, {"t": "msg", "box": frame["box"]})

    # ---- a phone and a pairing phone

    def _phone(self, ws, room_id: str, did: str) -> None:
        with self.lock:
            room = self.rooms.get(room_id)
            if room is None or _b64url(hashlib.sha256(did.encode()).digest()) not in room.devices:
                return self._close(ws, "phone", 4003, "not on the list")
            old, room.phones[did] = room.phones.get(did), ws
            pc = room.pc
        if old is not None:
            self._close(old, "phone", 4000, "replaced")
        self._send(ws, {"t": "pc", "on": pc is not None})
        if pc is not None:
            self._send(pc, {"t": "phone", "from": did, "on": True})
        try:
            for frame in self._frames(ws, "phone"):
                if frame.get("t") == "msg" and isinstance(frame.get("box"), str) and room.pc is not None:
                    self._send(room.pc, {"t": "msg", "from": did, "box": frame["box"]})
        finally:
            with self.lock:
                mine = room.phones.get(did) is ws
                if mine:
                    del room.phones[did]
                pc = room.pc
            if mine and pc is not None:
                self._send(pc, {"t": "phone", "from": did, "on": False})

    def _pair(self, ws, room_id: str, token: str) -> None:
        with self.lock:
            room = self.rooms.get(room_id)
            h = _b64url(hashlib.sha256(token.encode()).digest())
            if room is None or room.pairing.get(h, 0) <= time.monotonic():
                return self._close(ws, "pair", 4003, "not on the list")
            old, room.pairs[token] = room.pairs.get(token), ws
            pc = room.pc
        if old is not None:
            self._close(old, "pair", 4000, "replaced")
        self._send(ws, {"t": "pc", "on": pc is not None})
        try:
            for frame in self._frames(ws, "pair"):
                if frame.get("t") == "msg" and isinstance(frame.get("box"), str) and room.pc is not None:
                    out = {"t": "msg", "from": "pair:" + token, "box": frame["box"]}
                    if isinstance(frame.get("key"), str):
                        out["key"] = frame["key"]
                    self._send(room.pc, out)
        finally:
            with self.lock:
                if room.pairs.get(token) is ws:
                    del room.pairs[token]
