"""Frames: a 4-byte big-endian length, then one UTF-8 JSON object. Binary data goes in base64."""
from __future__ import annotations

import json
import struct

DEFAULT_MAX_FRAME = 64 * 1024 * 1024


def max_frame(limits: dict | None) -> int:
    """The largest frame: the body limit as base64, plus room for the rest of the request."""
    mb = int((limits or {}).get("keys.max_body_mb", 32))
    return mb * 1024 * 1024 * 4 // 3 + 1024 * 1024


PIECE = 65536


def _read_exact(f, n: int) -> bytes:
    """n bytes, asked for in pieces of at most 64 KB so a lying length costs nothing up front."""
    out = bytearray()
    while len(out) < n:
        part = f.read(min(PIECE, n - len(out)))
        if not part:
            raise EOFError("the connection closed inside a frame")
        out += part
    return bytes(out)


def read_frame(f, max_size: int = DEFAULT_MAX_FRAME) -> dict:
    """The next frame as a dict. EOFError when the stream ends; ValueError for a bad frame."""
    head = f.read(4)
    if not head:
        raise EOFError("no frame")
    if len(head) < 4:
        head += _read_exact(f, 4 - len(head))
    (size,) = struct.unpack(">I", head)
    if size > max_size:
        raise ValueError(f"a frame of {size} bytes is over the limit of {max_size}")
    obj = json.loads(_read_exact(f, size).decode("utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("a frame holds one JSON object")
    return obj


def write_frame(f, obj: dict) -> None:
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    f.write(struct.pack(">I", len(data)) + data)
    flush = getattr(f, "flush", None)
    if flush:
        flush()
