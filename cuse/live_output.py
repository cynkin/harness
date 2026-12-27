"""A command's output as it prints, made safe to show (docs/designs/live-view.md, A).

tools/shell.py calls ctx.state["on_output"](call, text, info) as output arrives; a ShellStream
is that callable. It masks secrets, keeps colour (SGR) and removes every other escape sequence,
holds back an unfinished line (at most HOLD characters) so a secret is never split between two
messages, drops the middle of a flood, and sends at most one message per INTERVAL per call.
Display only: nothing here reaches the session log or the model.
"""
from __future__ import annotations

import os
import re
import threading
import time
from . import keylock

MASK = "•••"
# Any escape sequence: CSI, OSC (BEL or ST ended), DCS/SOS/PM/APC strings, and two-byte escapes.
ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[PX^_][^\x1b]*\x1b\\|[ -/]*(?![\[\]PX^_])[0-~])")
SGR = re.compile(r"\x1b\[[0-9;:]*m")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")      # ESC left over, C1 (\x9b CSI) too
KEY = re.compile(r"(?i)(bearer\s+|sk-)[A-Za-z0-9._\-]{6,}")


def display(text: str) -> str:
    """Colour codes kept, every other escape sequence (cursor moves, titles, OSC 8 links, OSC 52
    clipboard) and control character removed; PowerShell's CLIXML error records as their messages."""
    text = ESCAPE.sub(lambda m: m.group(0) if SGR.fullmatch(m.group(0)) else "", text)
    text = re.sub(r"\x1b(?!\[[0-9;:]*m)", "", text)
    text = CONTROL.sub(lambda m: "\x1b" if m.group(0) == "\x1b" else "", text)
    text = re.sub(r"#< CLIXML\r?\n?", "", text)
    text = re.sub(r"<Objs .*?</Objs>", lambda m: "".join(
        re.findall(r'<S S="Error">(.*?)</S>', m.group(0))).replace("_x000D__x000A_", "\n"), text, flags=re.S)
    return text.replace("\r\n", "\n")


def _unfinished(buf: str) -> int:
    """Where an escape sequence or a CLIXML block still open at the end starts, or -1."""
    at = buf.rfind("\x1b")
    if at >= 0 and not ESCAPE.match(buf, at):
        return at
    objs = buf.rfind("<Objs ")
    if objs >= 0 and buf.find("</Objs>", objs) < 0:
        return objs
    return -1


def known_keys(cfg) -> list[str]:
    """The providers' keys, from the app's store and the environment."""
    out = []
    try:
        from .app import store
    except Exception:
        store = None
    for name, p in (getattr(cfg, "providers", None) or {}).items():
        try:                                    # none here when the key service holds the key
            stored = store.get_key(name, getattr(cfg, "root", None)) if store else None
        except Exception:
            stored = None
        for value in (stored, keylock.env_key((p or {}).get("key_env") or "")):
            if value and len(value) >= 4:
                out.append(value)
    return out


class ShellStream:
    """ctx.state["on_output"] for one run. `send(message)` gets {"call", "text", "done", ...}; the
    caller adds the type and session. `secrets` may be a list shared with the run (the loop adds
    the goal secrets it types); `keys` are fixed values to mask."""

    INTERVAL = 0.1          # seconds between two messages of one call
    HOLD = 200              # characters of an unfinished line held back
    FLOOD = 256_000         # characters a second past which the middle is dropped
    HELD_MAX = 65_536       # an open escape or CLIXML block longer than this is let through
    SKIPPED = "\n... output skipped ...\n"

    def __init__(self, send, secrets: list | None = None, keys=(), clock=time.monotonic):
        self.send, self.clock = send, clock
        self.secrets = secrets if secrets is not None else []
        self.keys = [k for k in keys if k and len(k) >= 4]
        self.calls: dict[str, dict] = {}
        self.lock = threading.RLock()

    # ---- masking

    def _values(self) -> list[str]:
        return [*self.keys, *(s for s in list(self.secrets) if isinstance(s, str) and len(s) >= 4)]

    def _spans(self, text: str) -> list[tuple[int, int]]:
        spans = []
        for value in self._values():
            at = text.find(value)
            while at >= 0:
                spans.append((at, at + len(value)))
                at = text.find(value, at + 1)
        spans += [(m.start(), m.end()) for m in KEY.finditer(text)]
        return spans

    def mask(self, text: str) -> str:
        for value in sorted(self._values(), key=len, reverse=True):
            text = text.replace(value, MASK)
        return KEY.sub(lambda m: m.group(1) + MASK, text)

    # ---- the stream

    def __call__(self, call: str, text: str, info: dict | None = None) -> None:
        with self.lock:
            if info and "command" in info:
                self.calls[call] = self._new()
                self.send({"call": call, "command": self.mask(str(info.get("command") or "")),
                           "background": bool(info.get("background")), "text": "", "done": False})
                return
            c = self.calls.get(call)
            if c is None:               # output of a call whose start was not seen
                c = self.calls[call] = self._new()
            if text:
                c["raw"] += text
                self._take(c, final=False)
            if info and info.get("done"):
                self._take(c, final=True)
                if c["skipping"]:       # the flood lasted to the end
                    c["pending"] += self.SKIPPED
                if c["timer"]:
                    c["timer"].cancel()
                self.calls.pop(call, None)
                self.send({"call": call, "text": c["pending"], "done": True, "code": info.get("code"),
                           "seconds": info.get("seconds"), "stopped": bool(info.get("stopped"))})
                return
            self._due(call, c)

    def _new(self) -> dict:
        return {"raw": "", "pending": "", "last": -1e9, "timer": None, "window": self.clock(), "chars": 0,
                "skipping": False}

    def _take(self, c: dict, final: bool) -> None:
        """Move what is safe to show from raw to pending: masked, cleaned, flood-limited."""
        buf = c["raw"]
        if final:
            cut = len(buf)
        else:
            line = buf.rfind("\n") + 1
            cut = line if len(buf) - line <= self.HOLD else len(buf) - self.HOLD
            open_at = _unfinished(buf)
            if 0 <= open_at < cut and len(buf) - open_at <= self.HELD_MAX:
                cut = open_at
            for start, end in self._spans(buf):    # never cut through a secret
                if start < cut < end:
                    cut = start
        ready, c["raw"] = buf[:cut], buf[cut:]
        if not ready:
            return
        now = self.clock()
        if now - c["window"] >= 1.0:
            c["window"], c["chars"] = now, 0
        c["chars"] += len(ready)
        if c["chars"] > self.FLOOD and not final:
            c["skipping"] = True        # the middle of a flood: dropped
            return
        shown = display(self.mask(ready))
        if c["skipping"]:
            shown, c["skipping"] = self.SKIPPED + shown, False
        c["pending"] += shown

    def _due(self, call: str, c: dict) -> None:
        if not c["pending"]:
            return
        wait = self.INTERVAL - (self.clock() - c["last"])
        if wait <= 0:
            self._flush(call, c)
        elif c["timer"] is None:
            c["timer"] = threading.Timer(wait, self._later, (call,))
            c["timer"].daemon = True
            c["timer"].start()

    def _later(self, call: str) -> None:
        with self.lock:
            c = self.calls.get(call)
            if c is not None:
                c["timer"] = None
                self._flush(call, c)

    def _flush(self, call: str, c: dict) -> None:
        if c["pending"]:
            self.send({"call": call, "text": c["pending"], "done": False})
            c["pending"], c["last"] = "", self.clock()
