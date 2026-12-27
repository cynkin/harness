"""Select among explicit implementations. Ranking is never an approval or an action."""
from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import resources
from .locking import file_lock

MAX_ROWS = 512
LIFETIME = 30 * 86400
METHODS = {"browser": "dom", "screen": "vision", "app": "uia", "files": "filesystem",
           "documents": "structured", "remote": "device", "mcp": "mcp", "web": "api",
           "system": "native", "media": "media", "shell": "command", "terminal": "command"}


def digest(value):
    raw = json.dumps(value, default=str, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def method(tool, args):
    if tool.name.endswith(("_keys", "_key", "_hotkey")):
        return "keyboard"
    if tool.toolset == "browser" and "devtools" in tool.name:
        return "cdp"
    if tool.toolset == "screen":
        if tool.name == "screen_read":
            return "ocr"
        if args.get("x") is not None:
            return "pointer"
    return METHODS.get(tool.toolset, "integration")


def scope(ctx, tool, args):
    """Origin, device, application and interface shape. Never save path, query or text."""
    state = ctx.state
    family = tool.toolset
    browser = (state.get("browser_seen") or {}) if family == "browser" else {}
    origin = ""
    try:
        url = urlsplit(str(args.get("url") or browser.get("url") or ""))
        origin = (url.scheme, url.hostname, url.port)
    except ValueError:
        pass
    device = (args.get("device") or args.get("host") or state.get("device_id") or "local")
    app = state.get("application") or args.get("app") or family
    if family in ("app", "screen"):
        win = state.get("app_surfaces", {}).get(state.get("app_current"))
        current = (state.get("app_seen") or {}).get("state") or {}
        app = getattr(win, "app", None) or current.get("app") or current.get("process") or app
    shape = [(c.get("kind"), c.get("role"), c.get("frame")) for c in
             (browser.get("controls") or [])[:64] if isinstance(c, dict)]
    return digest([str(ctx.workdir), device, app, state.get("app_version"), origin,
                   shape, state.get("interface_version"), family])


@dataclass(frozen=True)
class Option:
    scope: str
    tool: str
    method: str
    category: str
    proof: float = 0.
    available: bool = True
    recoverable: bool = False
    busy: bool = False

    @property
    def key(self):
        return digest([self.scope, self.tool, self.method, self.category])


def _rows(path):
    try:
        if path.stat().st_size > 512_000:
            return {}
        rows = json.loads(path.read_text(encoding="utf-8"))
        cutoff = time.time() - LIFETIME
        return {k: v for k, v in rows.items() if cutoff < v["updated"] <= time.time() + 60
                and all(math.isfinite(v[f]) and v[f] >= 0 for f in ("wins", "losses", "ms", "cost"))
                and v["wins"] + v["losses"] > 0}
    except (OSError, TypeError, AttributeError, ValueError, KeyError, OverflowError):
        return {}


def manage(root, action="list", key="", updates=()):
    path = Path(root) / "runs" / "strategies.json"
    with file_lock(path.with_suffix(".lock"), timeout=.25):
        rows = _rows(path)
        if action == "list":
            return rows
        if action == "reset":
            rows.clear()
        elif action == "remove":
            rows.pop(key, None)
        elif action == "update":
            for opt, verified, ms, cost in updates:
                row = rows.setdefault(opt.key, dict(method=opt.method, category=opt.category,
                    scope=opt.scope, tool_id=digest(opt.tool), wins=0, losses=0, ms=0., cost=0.))
                n = row["wins"] + row["losses"]
                weight = 1 / min(16, n + 1)
                for k, sample in (("ms", ms), ("cost", cost)):
                    row[k] += weight * (sample - row[k])
                row["wins" if verified else "losses"] += 1
                row["updated"] = time.time()
            rows = dict(sorted(rows.items(), key=lambda item: item[1]["updated"])[-MAX_ROWS:])
        else:
            raise ValueError("Unknown performance operation")
        from . import replacing
        replacing.write_bytes(path, json.dumps(rows, allow_nan=False).encode("utf-8"))
        return rows


class Resolver:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lock = threading.RLock()
        self.pending = []
        self.failed = {}
        self.prefer = ctx.config.adaptive.get("prefer", [])
        self.persistent = ctx.config.memory and not ctx.state.get("no_procedures")
        try:
            self.rows = manage(ctx.config.root) if self.persistent else {}
        except OSError:
            self.rows = {}

    def option(self, tool, args):
        group = tool.toolset
        state = self.ctx.state
        ready = group != "browser" or tool.name == "browser_open" or bool(state.get("browser_seen"))
        if group == "screen" and self.ctx.config.screen.get("send") == "never":
            # Local OCR and accessibility remain possible. Never request an image provider here.
            ready = tool.name not in {"look", "screen_ask"}
        if group == "remote":
            ready = args.get("host") in self.ctx.config.remote
        return Option(scope(self.ctx, tool, args), tool.name, method(tool, args), tool.effect,
                      proof=1. if tool.postcondition else 0., available=ready,
                      recoverable=not resources.mutates(tool) or group == "files",
                      busy=resources.occupied(tool, args, self.ctx))

    def score(self, opt):
        # Beta(2,2) shrinks small samples. Latency gains grow with evidence.
        row = self.rows.get(opt.key, {})
        wins, losses = row.get("wins", 0), row.get("losses", 0)
        n = wins + losses
        weight = n / (n + 5)
        p = (wins + 2) / (4 + n)
        latency = math.log1p(row.get("ms", 100) / 100)
        preferred = opt.tool in self.prefer or opt.method in self.prefer
        return (4 * p + .35 * opt.proof + .15 * opt.recoverable + .45 * preferred
                - .6 * opt.busy - .55 * (weight * latency + (1 - weight) * math.log(2))
                - weight * math.log1p(row.get("cost", 0) * 100) - self.failed.get(opt.key, 0))

    def best(self, options):
        with self.lock:
            allowed = [o for o in options if o.available and self.failed.get(o.key, 0) < 2]
            return max(allowed, key=self.score, default=None)

    def observe(self, opt, verified, seconds, cost=0.):
        if verified is None or not isinstance(cost, (int, float)) or not math.isfinite(cost):
            return
        with self.lock:
            if verified:
                self.failed.pop(opt.key, None)
            else:
                self.failed[opt.key] = self.failed.get(opt.key, 0) + 1
            self.pending.append((opt, verified, max(0., seconds * 1000), max(0., cost)))
            self.pending = self.pending[-MAX_ROWS:]

    def flush(self):
        with self.lock:
            if self.pending and self.persistent:
                self.rows = manage(self.ctx.config.root, "update", updates=self.pending)
                self.pending.clear()

    def select_read(self, choices, tools):
        pairs = [(self.option(tools[c["call"]], c["args"]), c) for c in choices]
        chosen = self.best([o for o, _ in pairs])
        return next((c for o, c in pairs if o == chosen), None)
