"""crypto_box between the PC and a paired phone (docs/designs/mobile.md, "End-to-end sealed").

The construction is libsodium's crypto_box_easy, byte for byte:
  key   = HSalsa20(X25519(own secret, their public), 16 zero bytes)      (crypto_box_beforenm)
  box   = nonce (24 random bytes) || Poly1305 tag (16) || XSalsa20 ciphertext
so a phone may seal with libsodium.js, tweetnacl or @noble/ciphers (the PWA vendors the last).

PyNaCl is used when it is installed. Without it, X25519 and Poly1305 come from `cryptography`
(already a dependency) and only the Salsa20 core is written here; tests check it against the
vendored @noble/ciphers and against PyNaCl when both are present.
"""
from __future__ import annotations

import os

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.poly1305 import Poly1305

KEY_BYTES = 32
NONCE_BYTES = 24
TAG_BYTES = 16
OVERHEAD = NONCE_BYTES + TAG_BYTES

try:                                    # the libsodium binding, when present
    from nacl import bindings as _nacl
except Exception:                       # not installed: the code below
    _nacl = None


class SealError(Exception):
    """A box that does not open, or a key that is not a key. Says nothing about why."""


# ---------------------------------------------------------------- keys

def keypair() -> tuple[bytes, bytes]:
    """(secret, public), 32 bytes each."""
    sk = X25519PrivateKey.generate()
    return sk.private_bytes_raw(), sk.public_key().public_bytes_raw()


def public_key(secret: bytes) -> bytes:
    return X25519PrivateKey.from_private_bytes(bytes(secret)).public_key().public_bytes_raw()


def box_key(secret: bytes, public: bytes) -> bytes:
    """The shared key of crypto_box_beforenm. SealError for a key of the wrong size or a public
    key of small order (its shared secret would be all zeros)."""
    secret, public = bytes(secret), bytes(public)
    if len(secret) != KEY_BYTES or len(public) != KEY_BYTES:
        raise SealError("bad key")
    try:
        shared = X25519PrivateKey.from_private_bytes(secret).exchange(X25519PublicKey.from_public_bytes(public))
    except ValueError:
        raise SealError("bad key") from None
    if not any(shared):
        raise SealError("bad key")
    return hsalsa20(shared, bytes(16))


# ---------------------------------------------------------------- sealing

def seal(key: bytes, plaintext: bytes, nonce: bytes | None = None) -> bytes:
    """nonce || tag || ciphertext. A fresh random nonce unless one is given (tests only)."""
    key = bytes(key)
    if len(key) != KEY_BYTES:
        raise SealError("bad key")
    nonce = os.urandom(NONCE_BYTES) if nonce is None else bytes(nonce)
    if len(nonce) != NONCE_BYTES:
        raise SealError("bad nonce")
    plaintext = bytes(plaintext)
    if _nacl is not None:
        return nonce + _nacl.crypto_secretbox(plaintext, nonce, key)
    stream = _xsalsa20_stream(key, nonce, 32 + len(plaintext))
    cipher = _xor(plaintext, stream[32:])
    return nonce + Poly1305.generate_tag(stream[:32], cipher) + cipher


def open_box(key: bytes, box: bytes) -> bytes:
    """The plaintext of nonce || tag || ciphertext; SealError when it does not open."""
    key, box = bytes(key), bytes(box)
    if len(key) != KEY_BYTES or len(box) < OVERHEAD:
        raise SealError("does not open")
    nonce, rest = box[:NONCE_BYTES], box[NONCE_BYTES:]
    if _nacl is not None:
        try:
            return _nacl.crypto_secretbox_open(rest, nonce, key)
        except Exception:
            raise SealError("does not open") from None
    tag, cipher = rest[:TAG_BYTES], rest[TAG_BYTES:]
    sub, n8 = hsalsa20(key, nonce[:16]), nonce[16:24]
    first = _salsa20_stream(sub, n8, 64)                    # the Poly1305 key and 32 bytes of stream
    try:
        Poly1305.verify_tag(first[:32], cipher, tag)        # constant time, before any decrypting
    except InvalidSignature:
        raise SealError("does not open") from None
    stream = first[32:] + _salsa20_stream(sub, n8, max(0, len(cipher) - 32), counter=1)
    return _xor(cipher, stream)


# ---------------------------------------------------------------- Salsa20 (the fallback)

_M = 0xFFFFFFFF
_SIGMA = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)       # "expand 32-byte k"


def _words(b: bytes) -> list[int]:
    return [int.from_bytes(b[i:i + 4], "little") for i in range(0, len(b), 4)]


def _rounds(x: list[int]) -> list[int]:
    """Salsa20's 20 rounds (10 double rounds) over 16 words, as in the specification."""
    x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15 = x
    for _ in range(10):
        t = (x0 + x12) & _M; x4 ^= ((t << 7) & _M) | (t >> 25)
        t = (x4 + x0) & _M; x8 ^= ((t << 9) & _M) | (t >> 23)
        t = (x8 + x4) & _M; x12 ^= ((t << 13) & _M) | (t >> 19)
        t = (x12 + x8) & _M; x0 ^= ((t << 18) & _M) | (t >> 14)
        t = (x5 + x1) & _M; x9 ^= ((t << 7) & _M) | (t >> 25)
        t = (x9 + x5) & _M; x13 ^= ((t << 9) & _M) | (t >> 23)
        t = (x13 + x9) & _M; x1 ^= ((t << 13) & _M) | (t >> 19)
        t = (x1 + x13) & _M; x5 ^= ((t << 18) & _M) | (t >> 14)
        t = (x10 + x6) & _M; x14 ^= ((t << 7) & _M) | (t >> 25)
        t = (x14 + x10) & _M; x2 ^= ((t << 9) & _M) | (t >> 23)
        t = (x2 + x14) & _M; x6 ^= ((t << 13) & _M) | (t >> 19)
        t = (x6 + x2) & _M; x10 ^= ((t << 18) & _M) | (t >> 14)
        t = (x15 + x11) & _M; x3 ^= ((t << 7) & _M) | (t >> 25)
        t = (x3 + x15) & _M; x7 ^= ((t << 9) & _M) | (t >> 23)
        t = (x7 + x3) & _M; x11 ^= ((t << 13) & _M) | (t >> 19)
        t = (x11 + x7) & _M; x15 ^= ((t << 18) & _M) | (t >> 14)
        t = (x0 + x3) & _M; x1 ^= ((t << 7) & _M) | (t >> 25)
        t = (x1 + x0) & _M; x2 ^= ((t << 9) & _M) | (t >> 23)
        t = (x2 + x1) & _M; x3 ^= ((t << 13) & _M) | (t >> 19)
        t = (x3 + x2) & _M; x0 ^= ((t << 18) & _M) | (t >> 14)
        t = (x5 + x4) & _M; x6 ^= ((t << 7) & _M) | (t >> 25)
        t = (x6 + x5) & _M; x7 ^= ((t << 9) & _M) | (t >> 23)
        t = (x7 + x6) & _M; x4 ^= ((t << 13) & _M) | (t >> 19)
        t = (x4 + x7) & _M; x5 ^= ((t << 18) & _M) | (t >> 14)
        t = (x10 + x9) & _M; x11 ^= ((t << 7) & _M) | (t >> 25)
        t = (x11 + x10) & _M; x8 ^= ((t << 9) & _M) | (t >> 23)
        t = (x8 + x11) & _M; x9 ^= ((t << 13) & _M) | (t >> 19)
        t = (x9 + x8) & _M; x10 ^= ((t << 18) & _M) | (t >> 14)
        t = (x15 + x14) & _M; x12 ^= ((t << 7) & _M) | (t >> 25)
        t = (x12 + x15) & _M; x13 ^= ((t << 9) & _M) | (t >> 23)
        t = (x13 + x12) & _M; x14 ^= ((t << 13) & _M) | (t >> 19)
        t = (x14 + x13) & _M; x15 ^= ((t << 18) & _M) | (t >> 14)
    return [x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15]


def hsalsa20(key: bytes, inp: bytes) -> bytes:
    """HSalsa20(key 32, input 16) -> 32 bytes: words 0, 5, 10, 15, 6, 7, 8, 9 after the rounds."""
    k, n = _words(key), _words(inp)
    s = _SIGMA
    x = _rounds([s[0], k[0], k[1], k[2], k[3], s[1], n[0], n[1], n[2], n[3], s[2], k[4], k[5], k[6], k[7], s[3]])
    return b"".join(w.to_bytes(4, "little") for w in (x[0], x[5], x[10], x[15], x[6], x[7], x[8], x[9]))


def _salsa20_stream(key: bytes, nonce8: bytes, length: int, counter: int = 0) -> bytes:
    k, n = _words(key), _words(nonce8)
    s = _SIGMA
    out = bytearray()
    while len(out) < length:
        state = [s[0], k[0], k[1], k[2], k[3], s[1], n[0], n[1],
                 counter & _M, (counter >> 32) & _M, s[2], k[4], k[5], k[6], k[7], s[3]]
        mixed = _rounds(state)
        out += b"".join(((a + b) & _M).to_bytes(4, "little") for a, b in zip(mixed, state))
        counter += 1
    return bytes(out[:length])


def _xsalsa20_stream(key: bytes, nonce: bytes, length: int) -> bytes:
    return _salsa20_stream(hsalsa20(key, nonce[:16]), nonce[16:24], length)


def _xor(a: bytes, b: bytes) -> bytes:
    n = len(a)
    if not n:
        return b""
    return (int.from_bytes(a, "little") ^ int.from_bytes(b[:n], "little")).to_bytes(n, "little")
