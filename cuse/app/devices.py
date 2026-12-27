"""Paired phones (docs/designs/mobile.md; the phone password of docs/designs/reach.md, section 1).

Everything lives in <home>/devices.dat, encrypted with Windows DPAPI for the current user (as
keys.dat and vault.dat): the PC's own X25519 key pair, the remote listener's settings, and per
device its id, name, public key, level, per-kind switches, last seen, failure counters and the
phone-password verifier. Nothing here is ever sent to a phone except the PC's public key (in the
QR code) and a device's own password salt.

Pairing is in memory only: a one-time code good for PAIR_SECONDS, claimed by one phone, then
confirmed (or declined) by the person at the PC within CONFIRM_SECONDS of the claim. The person
confirms by typing the first four characters of the fingerprint the phone shows (the PC does not
show it). A second claim of the same code makes the pairing "contested": it cannot be confirmed.

The phone password: the phone sends H = PBKDF2-SHA256(password, salt, PHONE_ITERATIONS), sealed.
The PC keeps only a verifier of H: Argon2id(H, salt2) (argon2-cffi or `cryptography`), else
PBKDF2-SHA256(H, salt2, 600k). So devices.dat alone does not let anyone answer as the phone.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from . import seal
from .. import limits as catalogue
from ..session import log_lines
from ..replacing import replace

FILE = "devices.dat"
LOG = ("runs", "remote-log.jsonl")
LEVELS = ("watch", "answer", "start", "full")      # full: the phone app (docs/designs/phone-app.md)
DEFAULT_LEVEL = "answer"
RISKY = ("purchase", "credentials", "secret", "account", "system")   # answered from a phone only with its password
PAIR_SECONDS = 120.0
CONFIRM_SECONDS = 120.0
MAX_UNSEAL_FAILS = 5            # then the device is shut out for a while: LOCK_FIRST, doubling each time
LOCK_FIRST = 60.0
LOCK_MAX = 3600.0
CONFIRM_TRIES = 3               # wrong fingerprint letters at the PC: the pairing is cancelled
MAX_PROOF_FAILS = 5             # then risky answers from it are off until the PC turns them on
MAX_PAIR_FAILS = 5              # wrong pairing claims: every pending code is cancelled
SEEN_EVERY = 60.0               # last_seen is written at most this often
PHONE_ITERATIONS = 600_000      # the phone's PBKDF2 of the password
PBKDF2_ITERATIONS = 600_000     # the PC's verifier when no Argon2id is at hand
ARGON2 = {"time_cost": 3, "memory_cost": 65536, "parallelism": 4}     # memory in KiB
MIN_PASSWORD = 8
DEFAULT_PORT = 47615
APP_PAIR_SECONDS = 150.0        # how long the relay keeps a pairing token (phone-app.md 8.3)
COUNTER_START = -1             # a phone app's first message counter may be 0 or more
VIAS = ("tailscale", "quick", "named")      # how the phone reaches the listener (reach.md 1b)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"                   # no 0/O, 1/I
CODE_LENGTH = 10
_NAME_BAD = re.compile(r"[\x00-\x1f\x7f<>]")
_proof_lock = threading.Lock()  # one verifier at a time: Argon2id takes memory
# The constants above are the defaults; Settings › Limits (cuse/limits.py) may change them, read at
# use time through _limit. The catalogue's floors hold: a safety counter is never below 1, the
# iterations never below 600,000 and the password never shorter than 8 (docs/designs/limits.md).


def _limit(key: str, default):
    """[limits] key from the current config when cuse.toml sets it (floor and ceiling applied),
    else default, the module constant (today's behaviour; a test may patch it)."""
    cfg = catalogue.current()
    table = getattr(cfg, "limits", None)
    if isinstance(table, dict) and key in table:
        got = catalogue.get(cfg, key)
        return default if got is None else got
    return default


def lock_times() -> tuple[float, float]:
    """(first lock-out, longest lock-out) in seconds. Never 0: a lock-out of no time would make
    failed unseals unlimited guesses, whatever cuse.toml says."""
    first = max(1.0, float(_limit("devices.lock_first", LOCK_FIRST)))
    return first, max(first, float(_limit("devices.lock_max", LOCK_MAX)))


def counter(key: str, default: int) -> int:
    """A security counter (failed tries before a lock): at least 1, never unlimited."""
    return max(1, int(_limit(key, default)))


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(bytes(data)).decode("ascii").rstrip("=")


def unb64(text: str) -> bytes:
    text = str(text or "")
    if not re.fullmatch(r"[A-Za-z0-9_\-+/]*={0,2}", text):
        raise ValueError("not base64")
    text = text.replace("+", "-").replace("/", "_").rstrip("=")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def check_relay_url(url) -> str:
    """The relay's address: "" or https://host[:port], or http://127.0.0.1:<port> for tests and
    `wrangler dev`. No path, query, fragment or credentials. ValueError with a plain sentence."""
    text = str(url or "").strip()
    if not text:
        return ""
    bad = ValueError("The relay address is https://name (the address `wrangler deploy` printed), with no path.")
    if len(text) > 200 or "?" in text or "#" in text or any(c.isspace() for c in text):
        raise bad
    parts = urlsplit(text)
    try:
        port = parts.port
    except ValueError:
        raise bad from None
    if parts.username or parts.password or not parts.hostname or parts.path not in ("", "/"):
        raise bad
    if parts.scheme == "https":
        return f"https://{parts.netloc.lower()}"
    if parts.scheme == "http" and parts.hostname == "127.0.0.1" and port:
        return f"http://127.0.0.1:{port}"
    raise bad


def fingerprint(public: bytes) -> str:
    """Eight groups the person can compare between the PC and the phone."""
    h = hashlib.sha256(b"cuse-device:" + bytes(public)).hexdigest()[:16].upper()
    return " ".join(h[i:i + 4] for i in range(0, 16, 4))


def clean_name(name) -> str:
    text = _NAME_BAD.sub("", " ".join(str(name or "").split()))[:40].strip()
    return text or "Phone"


def phone_hash(password: str, salt: bytes, iterations: int) -> bytes:
    """What the phone computes and sends (sealed): PBKDF2-SHA256 of the NFC password."""
    pw = unicodedata.normalize("NFC", str(password)).encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", pw, bytes(salt), int(iterations), 32)


def _verifier(h: bytes, salt: bytes, alg: str, params: dict) -> bytes:
    if alg == "argon2id":
        try:
            from argon2.low_level import Type, hash_secret_raw
            return hash_secret_raw(h, salt, time_cost=params["time_cost"], memory_cost=params["memory_cost"],
                                   parallelism=params["parallelism"], hash_len=32, type=Type.ID)
        except ImportError:
            from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
            return Argon2id(salt=salt, length=32, iterations=params["time_cost"], lanes=params["parallelism"],
                            memory_cost=params["memory_cost"]).derive(h)
    if alg == "pbkdf2-sha256":
        return hashlib.pbkdf2_hmac("sha256", h, salt, int(params["iterations"]), 32)
    raise ValueError("unknown verifier")


def _best_alg() -> tuple[str, dict]:
    try:
        import argon2.low_level  # noqa: F401
        return "argon2id", dict(ARGON2)
    except ImportError:
        pass
    try:
        from cryptography.hazmat.primitives.kdf.argon2 import Argon2id  # noqa: F401
        return "argon2id", dict(ARGON2)
    except ImportError:
        return "pbkdf2-sha256", {"iterations": max(PBKDF2_ITERATIONS, int(_limit("devices.pbkdf2_iterations", PBKDF2_ITERATIONS)))}


def _dpapi(data: bytes, protect: bool) -> bytes:
    from .store import _crypt
    return _crypt(data, protect)


class Devices:
    """The paired devices of one home. Thread-safe; every change is written at once."""

    def __init__(self, root, crypt=None, clock=time.time):
        self.root = Path(root)
        self.crypt = crypt or (_dpapi if os.name == "nt" else None)
        self.clock = clock
        self.lock = threading.RLock()
        self.pairings: dict[str, dict] = {}         # device id -> {code, created, expires, claimed}
        self.pair_fails = 0
        self.watchers: list = []                    # callables told (without blocking) that devices or pairings changed
        self._keys: dict[str, bytes] = {}           # device id -> box key (memory only)
        self._seen_saved: dict[str, float] = {}
        self.data = self._load()

    # ---- the file

    @property
    def path(self) -> Path:
        return self.root / FILE

    def _load(self) -> dict:
        data = None
        exists = self.path.is_file()
        if self.crypt and exists:
            try:
                data = json.loads(self.crypt(self.path.read_bytes(), False).decode("utf-8"))
            except Exception:           # another account's file, or damaged: nothing is trusted from it
                data = None
        if not isinstance(data, dict) or not isinstance(data.get("pc"), dict):
            sk, pk = seal.keypair()
            data = {"pc": {"sk": b64(sk), "pk": b64(pk)}, "devices": {}, "remote": {}}
            self.data = data
            if not exists:              # an unreadable file is replaced only by the next change
                self._save()
        data.setdefault("devices", {})
        data.setdefault("remote", {})
        data.setdefault("app", {})
        return data

    def _changed(self) -> None:
        for fn in list(self.watchers):
            try:
                fn()
            except Exception:
                pass

    def _save(self) -> None:
        if not self.crypt:
            return                      # no DPAPI (not Windows): kept in memory only
        raw = self.crypt(json.dumps(self.data).encode("utf-8"), True)
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(raw)
        replace(tmp, self.path)

    # ---- the PC's key and the remote settings

    def pc_public(self) -> bytes:
        return unb64(self.data["pc"]["pk"])

    def _pc_secret(self) -> bytes:
        return unb64(self.data["pc"]["sk"])

    def box_key(self, public: bytes) -> bytes:
        """The shared key between the PC and `public` (SealError for a bad key)."""
        return seal.box_key(self._pc_secret(), public)

    def remote_settings(self) -> dict:
        r = self.data.get("remote") or {}
        via = r.get("via") if r.get("via") in VIAS else "tailscale"
        return {"on": bool(r.get("on")), "bind": str(r.get("bind") or "127.0.0.1"),
                "port": int(r.get("port") or DEFAULT_PORT), "url": str(r.get("url") or ""),
                "via": via, "tunnel_host": str(r.get("tunnel_host") or ""),
                "has_token": bool(self.data.get("tunnel_token"))}

    def set_remote(self, **changes) -> dict:
        with self.lock:
            r = self.remote_settings()
            r.pop("has_token")
            r.update({k: v for k, v in changes.items() if k in r})
            self.data["remote"] = r
            self._save()
            return self.remote_settings()

    def set_tunnel_token(self, token: str) -> None:
        """The named tunnel's token: kept here (DPAPI) only, never returned (reach.md 1b)."""
        with self.lock:
            if token:
                self.data["tunnel_token"] = token
            else:
                self.data.pop("tunnel_token", None)
            self._save()

    def tunnel_token(self) -> str:
        return str(self.data.get("tunnel_token") or "")

    # ---- the relay key and the phone app's settings (phone-app.md 8.1)

    def _relay_key(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        with self.lock:
            r = self.data.get("relay")
            if not isinstance(r, dict) or not r.get("sk"):
                sk = Ed25519PrivateKey.generate()
                r = self.data["relay"] = {"sk": b64(sk.private_bytes_raw()), "pk": b64(sk.public_key().public_bytes_raw())}
                self._save()
            return Ed25519PrivateKey.from_private_bytes(unb64(r["sk"]))

    def relay_public(self) -> bytes:
        """The laptop's Ed25519 relay key (made at first use, kept here with DPAPI like the sealing key)."""
        return self._relay_key().public_key().public_bytes_raw()

    def relay_sign(self, message: bytes) -> bytes:
        return self._relay_key().sign(bytes(message))

    def room_id(self) -> str:
        """base64url (no padding) of SHA-256 of the relay public key, first 32 characters."""
        return b64(hashlib.sha256(self.relay_public()).digest())[:32]

    def app_settings(self) -> dict:
        a = self.data.get("app") or {}
        return {"on": bool(a.get("on")), "relay": str(a.get("relay") or "")}

    def set_app(self, **changes) -> dict:
        with self.lock:
            a = self.app_settings()
            a.update({k: v for k, v in changes.items() if k in a})
            self.data["app"] = a
            self._save()
            return self.app_settings()

    # ---- devices

    def get(self, did: str) -> dict | None:
        rec = self.data["devices"].get(str(did or ""))
        return dict(rec) if rec else None

    def list(self) -> list[dict]:
        with self.lock:
            return [self.public(r) for r in self.data["devices"].values()]

    @staticmethod
    def public(rec: dict) -> dict:
        pw = rec.get("password") or None
        return {"id": rec["id"], "name": rec["name"], "level": rec["level"], "kinds": dict(rec.get("kinds") or {}),
                "screenshots": bool(rec.get("screenshots")), "paired": rec.get("paired"),
                "last_seen": rec.get("last_seen"), "locked": Devices._locked(rec), "locked_until": rec.get("locked_until"),
                "fails": int(rec.get("fails") or 0),
                "fingerprint": fingerprint(unb64(rec["pk"])),
                "password": {"set": bool(pw), "locked": bool(rec.get("pw_locked")), "fails": int(rec.get("pw_fails") or 0)}}

    @staticmethod
    def _locked(rec: dict, now: float | None = None) -> bool:
        until = rec.get("locked_until")
        return isinstance(until, (int, float)) and (time.time() if now is None else now) < until

    def active(self, did: str) -> bool:
        """A paired device that is not shut out: the only kind a request is answered for."""
        rec = self.data["devices"].get(str(did or ""))
        return bool(rec) and not self._locked(rec, self.clock())

    def key_for(self, did: str):
        """("device"|"pending", record, box key) for a known id, else None. A locked device, or a
        pending one past its time, is None: such a request gets nothing."""
        did = str(did or "")
        with self.lock:
            rec = self.data["devices"].get(did)
            if rec is not None:
                if self._locked(rec, self.clock()):
                    return None
                key = self._keys.get(did)
                if key is None:
                    key = self._keys[did] = self.box_key(unb64(rec["pk"]))
                return "device", dict(rec), key
            p = self._pairing(did)
            if p and p.get("claimed"):
                return "pending", dict(p), p["claimed"]["key"]
            return None

    def note_unseal_failure(self, did: str) -> bool:
        """Count a box from this device that did not open; True when it is now shut out. Five in a
        row shut it out for LOCK_FIRST, then twice as long each time, at most LOCK_MAX: anyone who
        learns a device id can cause this, so it is a back-off, not a permanent lock."""
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            if rec is None:
                return False
            rec["fails"] = int(rec.get("fails") or 0) + 1
            if rec["fails"] >= counter("devices.max_unseal_fails", MAX_UNSEAL_FAILS):
                n = int(rec.get("lockouts") or 0)
                first, most = lock_times()
                rec["locked_until"] = self.clock() + min(most, first * (2 ** min(n, 16)))
                rec["lockouts"], rec["fails"] = n + 1, 0
            self._save()
            locked = self._locked(rec, self.clock())
        if locked:
            self._changed()
        return locked

    def accept_time(self, did: str, t) -> bool:
        """A message's time must be later than every one taken before from this device (kept in
        devices.dat, so a restart does not reopen the window for a replay)."""
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            target = rec if rec is not None else self._pairing(str(did or ""))
            if target is None:
                return False
            if t <= float(target.get("t_seen") or 0):
                return False
            target["t_seen"] = t
            if rec is not None:
                self._save()
            return True

    def accept_counter(self, did: str, n) -> bool:
        """The phone app's message counter: true only for an int above the last one taken from this
        device (or pairing). Kept in devices.dat, so a restart does not reopen a replay."""
        if not isinstance(n, int) or isinstance(n, bool) or n < 0 or n > 2 ** 53:
            return False
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            target = rec if rec is not None else self._pairing(str(did or ""))
            if target is None:
                return False
            if n <= int(target.get("n_seen", COUNTER_START)):
                return False
            target["n_seen"] = n
            if rec is not None:
                self._save()
            return True

    def peek_counter(self, did: str, n) -> bool:
        """Would accept_counter take this n? Nothing is changed."""
        if not isinstance(n, int) or isinstance(n, bool) or n < 0 or n > 2 ** 53:
            return False
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            target = rec if rec is not None else self._pairing(str(did or ""))
            return target is not None and n > int(target.get("n_seen", COUNTER_START))

    def note_seen(self, did: str) -> None:
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            if rec is None:
                return
            now = self.clock()
            rec["last_seen"] = now
            changed = bool(rec.get("fails") or rec.get("lockouts"))
            rec["fails"] = rec["lockouts"] = 0      # five failures in a row shut it out
            if changed or now - self._seen_saved.get(rec["id"], 0) >= _limit("devices.seen_every", SEEN_EVERY):
                self._seen_saved[rec["id"]] = now
                self._save()

    def remove(self, did: str) -> bool:
        with self.lock:
            rec = self.data["devices"].pop(str(did or ""), None)
            self._keys.pop(str(did or ""), None)
            if rec is not None:
                self._save()
        if rec is not None:
            self._changed()
        return rec is not None

    def update(self, did: str, level=None, kinds=None, screenshots=None) -> dict:
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            if rec is None:
                raise KeyError("no such device")
            if level is not None:
                if level not in LEVELS:
                    raise ValueError("level is watch, answer, start or full")
                rec["level"] = level
            if kinds is not None:
                if not isinstance(kinds, dict) or any(k not in RISKY or not isinstance(v, bool) for k, v in kinds.items()):
                    raise ValueError("kinds maps " + ", ".join(RISKY) + " to true or false")
                rec["kinds"] = {**rec.get("kinds", {}), **kinds}
            if screenshots is not None:
                if not isinstance(screenshots, bool):
                    raise ValueError("screenshots is true or false")
                rec["screenshots"] = screenshots
            self._save()
            out = self.public(rec)
        self._changed()
        return out

    # ---- the phone password

    def set_password(self, did: str, password: str) -> None:
        password = str(password or "")
        shortest = max(MIN_PASSWORD, int(_limit("devices.min_password", MIN_PASSWORD)))
        if len(password) < shortest or len(password) > 256:
            raise ValueError(f"A phone password has {shortest} to 256 characters.")
        salt, salt2 = os.urandom(16), os.urandom(16)
        # Read now and kept with this password: a later change of the setting never breaks it (the
        # phone is told the stored count, and check_proof uses the stored verifier parameters).
        iterations = int(_limit("devices.phone_iterations", PHONE_ITERATIONS))
        h = phone_hash(password, salt, iterations)
        alg, params = _best_alg()
        verifier = _verifier(h, salt2, alg, params)
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            if rec is None:
                raise KeyError("no such device")
            rec["password"] = {"salt": b64(salt), "iterations": iterations, "alg": alg, "params": params,
                               "salt2": b64(salt2), "verifier": b64(verifier)}
            rec["pw_fails"], rec["pw_locked"] = 0, False
            self._save()

    def clear_password(self, did: str) -> None:
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            if rec is None:
                raise KeyError("no such device")
            rec["password"], rec["pw_fails"], rec["pw_locked"] = None, 0, False
            self._save()

    def unlock_password(self, did: str) -> None:
        """The person at the PC turns risky answers from this phone back on after five wrong tries."""
        with self.lock:
            rec = self.data["devices"].get(str(did or ""))
            if rec is None:
                raise KeyError("no such device")
            rec["pw_fails"], rec["pw_locked"] = 0, False
            self._save()

    def password_info(self, did: str) -> dict:
        """What the phone needs to make its proof: the salt and the iterations. Never the verifier."""
        rec = self.data["devices"].get(str(did or "")) or {}
        pw = rec.get("password")
        if not pw:
            return {"set": False}
        return {"set": True, "salt": pw["salt"], "iterations": pw["iterations"], "locked": bool(rec.get("pw_locked"))}

    def check_proof(self, did: str, proof) -> bool:
        """Is `proof` (the phone's H, bytes) right? A wrong one counts; five lock risky answers."""
        with _proof_lock:
            with self.lock:
                rec = self.data["devices"].get(str(did or ""))
                if rec is None or not rec.get("password") or rec.get("pw_locked"):
                    return False
                pw = dict(rec["password"])
            ok = False
            if isinstance(proof, (bytes, bytearray)) and len(proof) == 32:
                try:
                    got = _verifier(bytes(proof), unb64(pw["salt2"]), pw["alg"], pw["params"])
                except Exception:       # this PC cannot compute the verifier (a library gone): no answer, no count
                    return False
                ok = hmac.compare_digest(got, unb64(pw["verifier"]))
            with self.lock:
                rec = self.data["devices"].get(str(did or ""))
                if rec is None:
                    return False
                if ok:
                    if rec.get("pw_fails"):
                        rec["pw_fails"] = 0
                        self._save()
                    return True
                rec["pw_fails"] = int(rec.get("pw_fails") or 0) + 1
                if rec["pw_fails"] >= counter("devices.max_proof_fails", MAX_PROOF_FAILS):
                    rec["pw_locked"] = True
                self._save()
                return False

    # ---- pairing

    def _pairing(self, did: str) -> dict | None:
        """A pairing still in its time; expired ones are dropped."""
        now = self.clock()
        for k in [k for k, p in self.pairings.items() if p["expires"] <= now]:
            del self.pairings[k]
        return self.pairings.get(did)

    def start_pairing(self) -> dict:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        did = "d" + secrets.token_hex(8)
        now = self.clock()
        with self.lock:
            self._pairing("")           # drop the expired
            lasts = float(_limit("devices.pair_seconds", PAIR_SECONDS))
            self.pairings[did] = {"id": did, "code": code, "created": now, "expires": now + lasts, "claimed": None}
        return {"id": did, "code": code, "expires_in": lasts, "pc": b64(self.pc_public())}

    def claim(self, code: str, public: bytes, name: str, key: bytes) -> str | None:
        """A phone that knows the code asks to pair: its device id, or None. A second claim of a
        code already claimed makes that pairing contested (two phones had the code: neither is
        paired). Five claims with a wrong code cancel every pending code."""
        code = str(code or "").strip().upper()
        with self.lock:
            self._pairing("")
            for p in self.pairings.values():
                if not hmac.compare_digest(p["code"].encode(), code.encode()):
                    continue
                if p["claimed"] is None and not p.get("contested"):
                    p["claimed"] = {"pk": b64(public), "name": clean_name(name), "key": key, "at": self.clock()}
                    p["expires"] = self.clock() + float(_limit("devices.confirm_seconds", CONFIRM_SECONDS))
                    return p["id"]
                p["contested"], p["claimed"] = True, None
                return None
            self.note_pair_failure()
            return None

    def note_pair_failure(self) -> None:
        with self.lock:
            self.pair_fails += 1
            if self.pair_fails >= counter("devices.max_pair_fails", MAX_PAIR_FAILS):
                self.pairings.clear()
                self.pair_fails = 0

    def pending(self) -> list[dict]:
        """Pairings waiting: unclaimed codes and claims waiting for the person's yes."""
        with self.lock:
            self._pairing("")
            now = self.clock()
            out = []
            for p in self.pairings.values():          # never the fingerprint: the person types it from the phone
                c = p["claimed"]
                out.append({"id": p["id"], "claimed": bool(c), "contested": bool(p.get("contested")),
                            "app": bool(p.get("token")),
                            "name": c["name"] if c else "", "seconds_left": max(0, int(p["expires"] - now))})
            return out

    def confirm(self, did: str, level: str = DEFAULT_LEVEL, check: str = "") -> dict:
        """Pair the phone that claimed `did`, when `check` is the first four characters of the
        fingerprint the phone shows. CONFIRM_TRIES wrong ones cancel the pairing."""
        if level not in LEVELS:
            raise ValueError("level is watch, answer, start or full")
        with self.lock:
            p = self._pairing(str(did or ""))
            if p is not None and p.get("contested"):
                raise ValueError("Two phones used this code, so neither is paired. Make a new code.")
            if p is None or not p["claimed"]:
                raise KeyError("no such claimed pairing")
            c = p["claimed"]
            want = fingerprint(unb64(c["pk"])).replace(" ", "")[:4]
            got = re.sub(r"\s", "", str(check or "")).upper()[:4]
            if len(got) != 4 or not hmac.compare_digest(want.encode(), got.encode()):
                p["tries"] = int(p.get("tries") or 0) + 1
                tries = counter("devices.confirm_tries", CONFIRM_TRIES)
                if p["tries"] >= tries:
                    del self.pairings[p["id"]]
                    raise ValueError(("Wrong three times" if tries == 3 else f"Wrong {tries} times")
                                     + ": the pairing is cancelled. Make a new code.")
                raise ValueError("Those are not the first four characters the phone shows.")
            if any(r["pk"] == c["pk"] for r in self.data["devices"].values()):
                del self.pairings[p["id"]]
                raise ValueError("that phone's key is already paired")
            rec = {"id": p["id"], "name": c["name"], "pk": c["pk"], "level": level,
                   "kinds": {k: True for k in RISKY}, "screenshots": False, "paired": self.clock(),
                   "last_seen": None, "fails": 0, "lockouts": 0, "locked_until": None, "t_seen": p.get("t_seen") or 0,
                   "n_seen": p.get("n_seen", COUNTER_START),
                   "password": None, "pw_fails": 0, "pw_locked": False}
            self.data["devices"][rec["id"]] = rec
            self._keys[rec["id"]] = c["key"]
            del self.pairings[p["id"]]
            self._save()
            out = self.public(rec)
        self._changed()
        return out

    def decline(self, did: str) -> bool:
        with self.lock:
            gone = self.pairings.pop(str(did or ""), None) is not None
        if gone:
            self._changed()
        return gone

    # ---- pairing the phone app over the relay (phone-app.md 8.3)

    def start_app_pairing(self) -> dict:
        """start_pairing's data plus a random pairing token the relay is told the hash of."""
        out = self.start_pairing()
        token = secrets.token_urlsafe(24)
        with self.lock:
            self.pairings[out["id"]]["token"] = token
        self._changed()
        return {**out, "token": token}

    def app_pairings(self) -> dict[str, str]:
        """token -> device id of each app pairing still waiting (a claimed one included)."""
        with self.lock:
            self._pairing("")
            return {p["token"]: p["id"] for p in self.pairings.values() if p.get("token")}

    def pairing_state(self, did: str) -> dict | None:
        """What the relay client needs of a waiting pairing: whether it is claimed, by which key."""
        with self.lock:
            p = self._pairing(str(did or ""))
            if p is None:
                return None
            c = p.get("claimed")
            return {"claimed": bool(c), "pk": c["pk"] if c else "", "contested": bool(p.get("contested"))}


# ---------------------------------------------------------------- the log

def log(root, entry: dict) -> None:
    """One line per remote action (and per change at the PC), with the device's name."""
    path = Path(root).joinpath(*LOG)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 3), **entry}, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


def read_log(root, n: int = 100) -> list[dict]:
    path = Path(root).joinpath(*LOG)
    try:
        lines = log_lines(path.read_text(encoding="utf-8"))[-n:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
