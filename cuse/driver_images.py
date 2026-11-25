"""Screenshots for drivers that can see (docs/designs/computer-use-next.md, section 2).

A tool that looked at a window (screen_find, screen_read, look) may leave the picture it used,
password fields already blacked out, as `data["image_path"]` with `data["surface"]`. When the
driver's profile says `vision = true` and `[limits] driver_images` is not 0, the latest picture of
each surface goes to the driver as an image part, long edge at most sight.long_edge px, in a user
message right after the tool results it belongs to. An older picture of the same surface is not
sent again; one line says a newer one replaced it (the "latest per surface" rule of observations).

Nothing changes for a driver that takes no images (DeepSeek Flash): this module adds nothing.
"""
from __future__ import annotations

import base64
import io
from pathlib import Path



def __getattr__(name):
    if name == "LONG_EDGE":                 # the limit sight.long_edge, read when asked
        from . import limits
        return limits.get(None, "sight.long_edge")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def wanted(profile: dict, config) -> bool:
    """Does this run's driver get pictures?"""
    try:
        on = config.limit("driver_images") != 0
    except Exception:
        on = True
    return bool(profile.get("vision")) and on


def data_uri(path: str | Path) -> str | None:
    """The picture at `path` as a PNG data URI, long edge at most LONG_EDGE; None if unreadable."""
    try:
        from PIL import Image
        image = Image.open(path).convert("RGB")
    except Exception:
        return None
    from . import limits
    edge = limits.get(None, "sight.long_edge")
    long_edge = max(image.size)
    if long_edge > edge:
        k = edge / long_edge
        image = image.resize((round(image.width * k), round(image.height * k)))
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def attach(entries: list[tuple[int, dict]], events: list[dict]) -> list[dict]:
    """The messages of `entries` (session.entries()), with the latest picture per surface added
    after the tool results that left it."""
    by_seq = {e["seq"]: e for e in events if e.get("type") == "tool"}
    latest: dict[str, int] = {}
    for seq, e in by_seq.items():
        data = e.get("data") or {}
        if data.get("image_path"):
            latest[str(data.get("surface") or e.get("name"))] = seq
    if not latest:
        return [m for _, m in entries]
    send = set(latest.values())
    out: list[dict] = []
    pending: list[dict] = []
    for i, (seq, m) in enumerate(entries):
        out.append(m)
        e = by_seq.get(seq) if m.get("role") == "tool" else None
        if e is not None and seq in send:
            data = e["data"]
            uri = data_uri(data["image_path"])
            if uri:
                pending.append({"type": "text", "text": f"The picture {e.get('name')} looked at "
                                f"({data.get('surface')}); passwords are blacked out. Older pictures of "
                                "this surface are not shown again."})
                pending.append({"type": "image_url", "image_url": {"url": uri}})
        nxt = entries[i + 1][1] if i + 1 < len(entries) else None
        if pending and (nxt is None or nxt.get("role") != "tool"):
            out.append({"role": "user", "content": pending})
            pending = []
    return out
