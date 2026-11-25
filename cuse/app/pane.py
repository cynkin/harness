"""The browser pane (docs/designs/browser-pane.md): the run's hidden or isolated tab shown in the
app as a CDP screencast, and the person's clicks and keys sent back to it while they have taken
over.

The pane never shares the run's CDP connection (that one is synchronous and reads its replies
inline): it opens a websocket of its own to the same browser and attaches to the run's target.
It starts no browser and stops none; closing it closes only its own websocket.

Nothing of the person's input is written to the session, published on the hub or logged.
"""
from __future__ import annotations

import itertools
import json
import threading
import time

from .runs import Refused

FPS = 8
MAX_SIDE = 1280
QUALITY = 60
WHEEL_CAP = 2000                # these four: the defaults of pane.* in Settings › Limits
KEYS = {"Enter": 13, "Tab": 9, "Backspace": 8, "Escape": 27, "Delete": 46, "Home": 36, "End": 35,
        "PageUp": 33, "PageDown": 34, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40,
        " ": 32}
BUTTONS = ("left", "middle", "right")


def _limit(key: str, default):
    """[limits] `key` (cuse/limits.py, floor and ceiling applied) when cuse.toml sets it, else
    `default`, the module constant: no setting behaves as before."""
    from .. import limits
    cfg = limits.current()
    table = getattr(cfg, "limits", None)
    if isinstance(table, dict) and key in table:
        got = limits.get(cfg, key)
        return default if got is None else got
    return default


def enabled(cfg) -> bool:
    """`[browser] pane`, on unless set false/off."""
    value = ((getattr(cfg, "browser", None) or {}) if cfg is not None else {}).get("pane", True)
    return not (value is False or value == 0 or str(value).strip().lower() in ("off", "false", "no", "0"))


class Wire:
    """The pane's own websocket to the browser. send() is fire-and-forget (it may be called from
    a request thread while the reader thread receives); recv() returns None on a timeout."""

    def __init__(self, url: str):
        from websockets.sync.client import connect
        self.ws = connect(url, max_size=None, open_timeout=10)
        self.ids = itertools.count(1)

    def send(self, method: str, session: str | None = None, **params) -> int:
        msg_id = next(self.ids)
        msg = {"id": msg_id, "method": method, "params": params}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        return msg_id

    def recv(self, timeout: float):
        try:
            return json.loads(self.ws.recv(timeout=timeout))
        except TimeoutError:
            return None

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


class Gone(RuntimeError):
    """The page or the connection went away."""


class Cast:
    """One screencast of the page in `box["page"]`, on a reader thread. Keeps the newest frame
    (at most FPS a second); follows the run's tab when it switches; ends when the page leaves
    the box or the connection fails."""

    def __init__(self, box: dict, wire=Wire, fps: float | None = None, clock=time.monotonic):
        fps = _limit("pane.fps", FPS) if fps is None else fps
        self.box, self.make_wire, self.fps, self.clock = box, wire, max(1, fps), clock
        self.wire = None
        self.session = None             # the pane's CDP session on the target
        self.target = None
        self.meta: dict = {}            # the last frame's metadata: deviceWidth/Height, offsetTop
        self.frame: dict | None = None
        self.seq = 0
        self.alive = True
        self.users = 0
        self.cond = threading.Condition()
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="browser-pane")

    def start(self) -> "Cast":
        self.thread.start()
        return self

    # -- the reader

    def _ask(self, method: str, session: str | None = None, timeout: float = 10, **params) -> dict:
        """A call whose answer the reader waits for (only on the reader thread)."""
        msg_id = self.wire.send(method, session, **params)
        deadline = self.clock() + timeout
        while self.clock() < deadline and not self.stopping.is_set():
            reply = self.wire.recv(0.5)
            if reply is None:
                continue
            if reply.get("id") == msg_id:
                if "error" in reply:
                    raise Gone(f"{method}: {reply['error'].get('message')}")
                return reply.get("result") or {}
            self._on(reply)
        raise Gone(f"{method}: no answer")

    def _attach(self, page) -> None:
        if self.wire is None:
            self.wire = self.make_wire(page.cdp.url)
        if self.session:
            try:
                self.wire.send("Page.stopScreencast", self.session)
                self.wire.send("Target.detachFromTarget", sessionId=self.session)
            except Exception:
                pass
        self.target = page.target
        self.session = self._ask("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
        side = max(1, int(_limit("pane.max_side", MAX_SIDE)))
        self._ask("Page.startScreencast", self.session, format="jpeg", quality=int(_limit("pane.quality", QUALITY)),
                  maxWidth=side, maxHeight=side, everyNthFrame=1)

    def _on(self, msg: dict) -> None:
        if msg.get("method") != "Page.screencastFrame" or msg.get("sessionId") != self.session:
            return
        p = msg.get("params") or {}
        try:
            self.wire.send("Page.screencastFrameAck", self.session, sessionId=p.get("sessionId"))
        except Exception:
            pass
        now = self.clock()
        if self.frame is not None and now - self.frame["at"] < 1.0 / self.fps:
            return                      # acked and dropped: at most FPS a second
        meta = p.get("metadata") or {}
        self.meta = meta
        with self.cond:
            self.seq += 1
            self.frame = {"seq": self.seq, "at": now, "jpeg": p.get("data") or "",
                          "w": meta.get("deviceWidth"), "h": meta.get("deviceHeight")}
            self.cond.notify_all()

    def _run(self) -> None:
        try:
            while not self.stopping.is_set():
                page = self.box.get("page")
                if page is None:
                    break
                if self.session is None or getattr(page, "target", None) != self.target:
                    self._attach(page)
                msg = self.wire.recv(0.25)
                if msg is not None:
                    self._on(msg)
        except Exception:
            pass                        # display only: a failure ends the pane, never the run
        finally:
            self._end()

    def _end(self) -> None:
        with self.cond:
            self.alive = False
            self.cond.notify_all()
        if self.wire is not None:
            try:
                if self.session:
                    self.wire.send("Page.stopScreencast", self.session)
            except Exception:
                pass
            self.wire.close()

    # -- for the routes

    def wait(self, after: int, timeout: float) -> dict | None:
        """The newest frame after `after`, or None on a timeout or the end."""
        with self.cond:
            self.cond.wait_for(lambda: not self.alive or (self.frame and self.frame["seq"] > after), timeout)
            if self.frame and self.frame["seq"] > after:
                return self.frame
            return None

    def stop(self) -> None:
        self.stopping.set()

    def dispatch(self, event: dict) -> None:
        """One input event of the person's, already checked, to the tab."""
        if not self.alive or self.wire is None or not self.session:
            raise Refused("The browser pane is not showing a page.")
        for method, params in to_cdp(event, self.meta):
            self.wire.send(method, self.session, **params)


def _number(value, low: float, high: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number.")
    return max(low, min(high, float(value)))


def _modifiers(value) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 15:
        raise ValueError("modifiers is 0..15 (Alt 1, Ctrl 2, Meta 4, Shift 8).")
    return value


def to_cdp(event: dict, meta: dict) -> list[tuple[str, dict]]:
    """The person's event as CDP Input calls. x and y are fractions of the picture."""
    if not isinstance(event, dict):
        raise ValueError("The input is one event object.")
    kind = event.get("kind")
    mods = _modifiers(event.get("modifiers"))
    if kind in ("click", "dblclick", "wheel"):
        width = float(meta.get("deviceWidth") or 0)
        height = float(meta.get("deviceHeight") or 0)
        if width <= 0 or height <= 0:
            raise Refused("No picture yet: wait for the page to show.")
        x = _number(event.get("x"), 0, 1, "x") * width
        y = _number(event.get("y"), 0, 1, "y") * height + float(meta.get("offsetTop") or 0)
        if kind == "wheel":
            wheel = _limit("pane.wheel_cap", WHEEL_CAP)
            dx = _number(event.get("dx", 0), -wheel, wheel, "dx")
            dy = _number(event.get("dy", 0), -wheel, wheel, "dy")
            return [("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x, "y": y, "deltaX": dx,
                                                  "deltaY": dy, "modifiers": mods})]
        button = event.get("button", "left")
        if button not in BUTTONS:
            raise ValueError("button is left, middle or right.")
        out = [("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "modifiers": mods})]
        for count in ((1, 2) if kind == "dblclick" else (1,)):
            for kind_ in ("mousePressed", "mouseReleased"):
                out.append(("Input.dispatchMouseEvent", {"type": kind_, "x": x, "y": y, "button": button,
                                                         "clickCount": count, "modifiers": mods}))
        return out
    if kind == "key":
        key = event.get("key")
        if not isinstance(key, str) or not key or len(key) > 20:
            raise ValueError("key is the key's name.")
        code = event.get("code") or ""
        if not isinstance(code, str) or len(code) > 30:
            raise ValueError("code is the key's code.")
        down = {"type": "keyDown", "key": key, "code": code, "modifiers": mods}
        if key in KEYS:
            down["windowsVirtualKeyCode"] = down["nativeVirtualKeyCode"] = KEYS[key]
        if len(key) == 1 and not mods & (1 | 2 | 4):
            down["text"] = key                  # a printable character (Shift is in the key itself)
        elif key == "Enter" and not mods:
            down["text"] = "\r"
        up = {"type": "keyUp", "key": key, "code": code, "modifiers": mods}
        if key in KEYS:
            up["windowsVirtualKeyCode"] = up["nativeVirtualKeyCode"] = KEYS[key]
        return [("Input.dispatchKeyEvent", down), ("Input.dispatchKeyEvent", up)]
    raise ValueError("kind is click, dblclick, wheel or key.")


class Panes:
    """The browser panes of the app's runs: one Cast per session, shared by every window that
    watches, and who has taken over."""

    def __init__(self, runs, wire=Wire, fps: float | None = None):     # None: pane.fps when a cast starts
        self.runs, self.wire, self.fps = runs, wire, fps
        self.casts: dict[str, Cast] = {}
        self.taken: dict[str, bool] = {}        # sid -> the take-over paused the run itself
        self.lock = threading.Lock()

    def _box(self, sid: str) -> dict | None:
        live = self.runs.live.get(sid)
        return getattr(live, "pane", None) if live is not None else None

    def _enabled(self) -> bool:
        try:
            return enabled(self.runs.config())
        except Exception:
            return True

    def available(self, sid: str) -> bool:
        box = self._box(sid)
        return bool(box and box.get("page") is not None and self.runs.running(sid))

    def info(self, sid: str) -> dict:
        on = self._enabled()
        return {"enabled": on, "available": on and self.available(sid), "taken": sid in self.taken}

    def _cast(self, sid: str) -> Cast:
        """The session's screencast, started when first wanted (and again after one ended)."""
        with self.lock:
            cast = self.casts.get(sid)
            if cast is None or not cast.alive:
                box = self._box(sid)
                if not box or box.get("page") is None:
                    raise Refused("This run shows no hidden browser.")
                cast = self.casts[sid] = Cast(box, self.wire, self.fps).start()
            return cast

    def frames(self, sid: str, closing=None, keepalive: float = 15.0):
        """Frames for one watching window: dicts {seq, w, h, jpeg} and None for a keep-alive.
        Ends when the page goes, the run ends or the pane is off."""
        if not self._enabled() or not self.available(sid):
            return
        cast = self._cast(sid)
        with self.lock:
            cast.users += 1
        try:
            seen, idle = 0, 0.0
            while cast.alive and not (closing and closing.is_set()):
                frame = cast.wait(seen, 0.5)
                if frame is None:
                    idle += 0.5
                    if idle >= keepalive:
                        idle = 0.0
                        yield None
                    if not self.runs.running(sid) or not self._enabled():
                        break
                    continue
                idle, seen = 0.0, frame["seq"]
                yield {"seq": frame["seq"], "w": frame["w"], "h": frame["h"], "jpeg": frame["jpeg"]}
        finally:
            with self.lock:
                cast.users -= 1
                if cast.users <= 0 and sid not in self.taken:
                    cast.stop()
                    if self.casts.get(sid) is cast:
                        del self.casts[sid]

    def take(self, sid: str) -> dict:
        if not self._enabled():
            raise Refused("The browser pane is off in Settings.")
        if not self.available(sid):
            raise Refused("This run shows no hidden browser.")
        if sid not in self.taken:
            live = self.runs.live.get(sid)
            paused_here = not live.pause.is_set()
            self.runs.pause(sid, True)
            self.taken[sid] = paused_here
            self._cast(sid)
        return self.info(sid)

    def give(self, sid: str) -> dict:
        paused_here = self.taken.pop(sid, None)
        if paused_here and self.runs.running(sid):
            self.runs.pause(sid, False)
        with self.lock:
            cast = self.casts.get(sid)
            if cast is not None and cast.users <= 0:
                cast.stop()
                del self.casts[sid]
        return self.info(sid)

    def input(self, sid: str, event: dict) -> dict:
        if sid not in self.taken:
            raise Refused("Take over first: the run has the browser.")
        if not self._enabled():
            raise Refused("The browser pane is off in Settings.")
        if not self.runs.running(sid):
            self.taken.pop(sid, None)
            raise Refused("That run is not going.")
        self._cast(sid).dispatch(event)
        return {"ok": True}

