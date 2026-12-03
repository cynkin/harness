"""The browser pane (docs/designs/browser-pane.md): the run's hidden or isolated tab shown in the
app as a CDP screencast, and the person's clicks and keys sent back to it while they have taken
over.

The pane never shares the run's CDP connection (that one is synchronous and reads its replies
inline): it opens a websocket of its own to the same browser and attaches to the run's target.
It starts no browser and stops none; closing it closes only its own websocket.

Nothing of the person's input is written to the session, published on the hub or logged.
"""
from __future__ import annotations

import contextlib
import itertools
import json
import queue
import re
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
        # research-pane.md 5: the browser's tabs (from target events on this connection), commands
        # of the person's that need an answer (run on the reader thread), and the shown tab's page.
        self.tabs: dict[str, dict] = {}         # targetId -> {url, title}, page targets only
        self.created: set[str] = set()          # tabs the pane opened
        self.todo: queue.Queue = queue.Queue()
        self.current: dict | None = None        # the shown tab's {url, title, t}
        self.on_visit = None                    # called with the page left, while the person has the pane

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

    def shown(self, page) -> str:
        """The tab to show: the one the person picked (box "view"), else the run's."""
        view = self.box.get("view")
        if view and (not self.tabs or view in self.tabs):
            return view
        return page.target

    def _attach(self, page, target: str | None = None) -> None:
        if self.wire is None:
            self.wire = self.make_wire(page.cdp.url)
            # Fire and forget: the browser answers with a target event per tab, then one per change.
            self.wire.send("Target.setDiscoverTargets", discover=True)
        if self.session:
            try:
                self.wire.send("Page.stopScreencast", self.session)
                self.wire.send("Target.detachFromTarget", sessionId=self.session)
            except Exception:
                pass
        self.target = target or page.target
        self.session = self._ask("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
        if self.box.get("own") or self.target in self.created:
            # A tab no Page set up: the size and focus a hidden Page gives its own tabs.
            self.wire.send("Emulation.setDeviceMetricsOverride", self.session, width=1120, height=780,
                           deviceScaleFactor=1, mobile=False)
            self.wire.send("Emulation.setFocusEmulationEnabled", self.session, enabled=True)
        side = max(1, int(_limit("pane.max_side", MAX_SIDE)))
        self._ask("Page.startScreencast", self.session, format="jpeg", quality=int(_limit("pane.quality", QUALITY)),
                  maxWidth=side, maxHeight=side, everyNthFrame=1)
        self._seen(self.tabs.get(self.target))

    def _seen(self, info: dict | None) -> None:
        """The shown tab's page, kept for the box ("last") and, when it changed, the page left."""
        if not info:
            return
        url, title = info.get("url") or "", info.get("title") or ""
        cur = self.current
        if cur is not None and cur["url"] == url:
            cur["title"] = title
        else:
            if cur is not None and self.on_visit and not cur["url"].startswith(("about:", "chrome")):
                with contextlib.suppress(Exception):
                    self.on_visit(dict(cur))
            self.current = {"url": url, "title": title, "t": time.time()}
        self.box["last"] = {"url": url, "title": title}

    def flush_visit(self) -> None:
        """Hand the shown page to on_visit (a take-over ends, the browser closes)."""
        cur = self.current
        if cur is not None and self.on_visit and not cur["url"].startswith(("about:", "chrome")):
            with contextlib.suppress(Exception):
                self.on_visit(dict(cur))
        self.current = None

    def _target_event(self, msg: dict) -> None:
        method, p = msg.get("method"), msg.get("params") or {}
        if method in ("Target.targetCreated", "Target.targetInfoChanged"):
            info = p.get("targetInfo") or {}
            if info.get("type") == "page" and not str(info.get("url") or "").startswith("devtools://"):
                self.tabs[info["targetId"]] = {"url": info.get("url") or "", "title": info.get("title") or ""}
                if info["targetId"] == self.target:
                    self._seen(self.tabs[info["targetId"]])
        elif method == "Target.targetDestroyed":
            self.tabs.pop(p.get("targetId"), None)
            self.created.discard(p.get("targetId"))
            if self.box.get("view") == p.get("targetId"):
                self.box.pop("view", None)

    def _command(self, cmd: tuple) -> None:
        """One of the person's commands, on the reader thread."""
        kind = cmd[0]
        if kind == "new":
            tid = self._ask("Target.createTarget", url=cmd[1] or "about:blank")["targetId"]
            self.created.add(tid)
            self.tabs.setdefault(tid, {"url": cmd[1] or "about:blank", "title": ""})
            self.box["view"] = tid
        elif kind == "close":
            self.wire.send("Target.closeTarget", targetId=cmd[1])
        elif kind == "switch":
            self.box["view"] = cmd[1]
            self.wire.send("Target.activateTarget", targetId=cmd[1])
        elif kind == "navigate" and self.session:
            self.wire.send("Page.navigate", self.session, url=cmd[1])
        elif kind == "history" and self.session:
            if cmd[1] == "reload":
                self.wire.send("Page.reload", self.session)
            else:
                self.wire.send("Runtime.evaluate", self.session,
                               expression="history.back()" if cmd[1] == "back" else "history.forward()")

    def state(self) -> dict:
        """The shown tab's address and title, and every tab (the run's marked)."""
        page = self.box.get("page")
        run_target = getattr(page, "target", None)
        shown = self.target
        info = self.tabs.get(shown) or {}
        return {"url": info.get("url") or "", "title": info.get("title") or "",
                "tabs": [{"id": t, "url": v["url"], "title": v["title"], "active": t == shown,
                          "run": t == run_target and not self.box.get("own")} for t, v in self.tabs.items()]}

    def _on(self, msg: dict) -> None:
        if str(msg.get("method") or "").startswith("Target.target"):
            self._target_event(msg)
            return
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
                want = self.shown(page)
                if self.session is None or want != self.target:
                    self._attach(page, want)
                url = self.box.pop("navigate", None)
                if url:
                    self.todo.put(("navigate", url))
                while not self.todo.empty():
                    try:
                        self._command(self.todo.get_nowait())
                    except queue.Empty:
                        break
                    except Gone:
                        pass                # a tab that would not open: the pane goes on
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

    def command(self, cmd: tuple) -> None:
        """A tab or navigation command of the person's, run on the reader thread."""
        if not self.alive:
            raise Refused("The browser pane is not showing a page.")
        self.todo.put(cmd)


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




URL = re.compile(r"^https?://\S+$")


def nav_event(event) -> tuple | None:
    """A navigation or tab command of the person's (research-pane.md 5) as (kind, arg), checked;
    None for a pointer or key event, which to_cdp checks."""
    kind = event.get("kind") if isinstance(event, dict) else None

    def address(value, blank_ok=False) -> str:
        url = str(value or "").strip()
        if blank_ok and not url:
            return ""
        if len(url) > 2048 or not URL.match(url):
            raise ValueError("url is a full http(s) address.")
        return url
    if kind == "navigate":
        return ("navigate", address(event.get("url")))
    if kind == "history":
        if event.get("action") not in ("back", "forward", "reload"):
            raise ValueError("action is back, forward or reload.")
        return ("history", event["action"])
    if kind == "tab":
        act = event.get("action")
        if act == "new":
            return ("new", address(event.get("url"), blank_ok=True))
        if act in ("switch", "close"):
            tid = event.get("id")
            if not isinstance(tid, str) or not tid or len(tid) > 100:
                raise ValueError("id is a tab's id.")
            return (act, tid)
        raise ValueError("action is new, switch or close.")
    return None


class Panes:
    """The browser panes of the app's runs: one Cast per session, shared by every window that
    watches, and who has taken over. `bench` is the person's own side (research.Workbench):
    searches, crawls and, with no run going, the pane's own isolated browser."""

    def __init__(self, runs, wire=Wire, fps: float | None = None, starter=None, searcher=None, getter=None):
        from . import research
        self.runs, self.wire, self.fps = runs, wire, fps     # fps None: pane.fps when a cast starts
        self.casts: dict[str, Cast] = {}
        self.taken: dict[str, bool] = {}        # sid -> the take-over paused the run itself
        self.took: dict[str, dict] = {}         # sid -> {t, tabs, url} when the take-over began
        self.lock = threading.Lock()
        self.bench = research.Workbench(runs, self.person_may, starter=starter or research.start_isolated,
                                        searcher=searcher or research._search, getter=getter)

    def _live_box(self, sid: str) -> dict | None:
        live = self.runs.live.get(sid)
        return getattr(live, "pane", None) if live is not None else None

    def own(self, sid: str) -> bool:
        """The pane's own browser is open for this session and no run is going in it."""
        return self.bench.box(sid) is not None and not self.runs.running(sid)

    def _box(self, sid: str) -> dict | None:
        box = self._live_box(sid)
        if box and box.get("page") is not None and self.runs.running(sid):
            return box
        if self.own(sid):
            return self.bench.box(sid)
        return box

    def _enabled(self) -> bool:
        try:
            return enabled(self.runs.config())
        except Exception:
            return True

    def available(self, sid: str) -> bool:
        box = self._box(sid)
        return bool(box and box.get("page") is not None and (self.runs.running(sid) or self.own(sid)))

    def person_may(self, sid: str) -> bool:
        """The person may search, crawl and browse in this session's pane now."""
        return not self.runs.running(sid) or sid in self.taken

    def info(self, sid: str) -> dict:
        on = self._enabled()
        out = {"enabled": on, "available": on and self.available(sid), "taken": sid in self.taken}
        running = self.runs.running(sid)
        out.update({"running": running, "mode": "own" if self.own(sid) else ("run" if out["available"] else None),
                    "input": on and ((running and sid in self.taken) or self.own(sid)),
                    "url": "", "title": "", "tabs": []})
        cast = self.casts.get(sid)
        if cast is not None and cast.alive:
            out.update(cast.state())
        elif out["available"]:
            last = (self._box(sid) or {}).get("last") or {}
            out.update({"url": last.get("url") or "", "title": last.get("title") or ""})
        return out

    def _visit(self, sid: str):
        def record(v: dict) -> None:
            if not v.get("run"):
                self.bench.append(sid, {"kind": "visit", "url": v["url"], "title": v.get("title") or ""})
        return record

    def _cast(self, sid: str) -> Cast:
        """The session's screencast, started when first wanted (and again after one ended)."""
        with self.lock:
            cast = self.casts.get(sid)
            if cast is None or not cast.alive:
                box = self._box(sid)
                if not box or box.get("page") is None:
                    raise Refused("This run shows no hidden browser.")
                cast = self.casts[sid] = Cast(box, self.wire, self.fps).start()
                if box.get("own") or sid in self.taken:
                    cast.on_visit = self._visit(sid)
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
                self.bench.touch(sid)
                frame = cast.wait(seen, 0.5)
                if frame is None:
                    idle += 0.5
                    if idle >= keepalive:
                        idle = 0.0
                        yield None
                    if not self.available(sid) or not self._enabled():
                        break
                    continue
                idle, seen = 0.0, frame["seq"]
                yield {"seq": frame["seq"], "w": frame["w"], "h": frame["h"], "jpeg": frame["jpeg"]}
        finally:
            with self.lock:
                cast.users -= 1
                if cast.users <= 0 and sid not in self.taken and not self.own(sid):
                    cast.stop()
                    if self.casts.get(sid) is cast:
                        del self.casts[sid]

    def take(self, sid: str) -> dict:
        if not self._enabled():
            raise Refused("The browser pane is off in Settings.")
        if not self.available(sid):
            raise Refused("This run shows no hidden browser.")
        if not self.runs.running(sid):
            return self.info(sid)               # the pane's own browser: the person has it already
        if sid not in self.taken:
            live = self.runs.live.get(sid)
            paused_here = not live.pause.is_set()
            self.runs.pause(sid, True)
            self.taken[sid] = paused_here
            cast = self._cast(sid)
            state = cast.state()
            self.took[sid] = {"t": time.time(), "tabs": {t["id"]: t for t in state["tabs"]}, "url": state["url"]}
            if cast.current is not None:
                cast.current["run"] = True      # the page the run left is not the person's visit
            cast.on_visit = self._visit(sid)
        return self.info(sid)

    def give(self, sid: str) -> dict:
        paused_here = self.taken.pop(sid, None)
        took = self.took.pop(sid, None)
        if took is not None:
            with contextlib.suppress(Exception):
                self._tell(sid, took)
        if paused_here and self.runs.running(sid):
            self.runs.pause(sid, False)
        with self.lock:
            cast = self.casts.get(sid)
            if cast is not None and cast.users <= 0:
                cast.stop()
                del self.casts[sid]
        return self.info(sid)

    def _tell(self, sid: str, took: dict) -> None:
        """research-pane.md 6: one note to the run about what the person did while it was paused."""
        from .research import note
        cast = self.casts.get(sid)
        box = self._live_box(sid)
        page = (box or {}).get("page")
        state = cast.state() if cast is not None else {"url": "", "title": "", "tabs": []}
        if cast is not None:
            cast.flush_visit()
            cast.on_visit = None
        now = {t["id"]: t for t in state["tabs"]}
        opened = [v for t, v in now.items() if t not in took["tabs"]]
        closed = [v for t, v in took["tabs"].items() if t not in now]
        shown = cast.target if cast is not None else None
        switched = False
        if box is not None and page is not None and shown and shown != getattr(page, "target", None):
            box["switch_to"] = shown           # cuse/tools/browser.py moves the run there, on its own thread
            switched = True
        elif box is not None:
            box.pop("view", None)
        rows = self.bench.rows(sid, took["t"])
        moved = (state.get("url") or "") != (took.get("url") or "")
        if not (opened or closed or rows or switched or moved):
            return
        live = self.runs.live.get(sid)
        if live is None:
            return
        live.inbox.put({"pane": note("While the run was paused, the person used the browser pane.",
                                     page={"url": state.get("url"), "title": state.get("title")},
                                     opened=opened, closed=closed, rows=rows, switched=switched)})

    def input(self, sid: str, event: dict) -> dict:
        if not self._enabled():
            raise Refused("The browser pane is off in Settings.")
        if self.runs.running(sid):
            if sid not in self.taken:
                raise Refused("Take over first: the run has the browser.")
        elif not self.own(sid):
            self.taken.pop(sid, None)
            raise Refused("That run is not going, and the pane has no browser open.")
        cmd = nav_event(event)
        cast = self._cast(sid)
        self.bench.touch(sid)
        if cmd is None:
            cast.dispatch(event)
            return {"ok": True}
        if cmd[0] in ("switch", "close") and cmd[1] not in cast.tabs:
            raise Refused("No such tab.", 404)
        if cmd[0] == "close" and len(cast.tabs) <= 1:
            raise Refused("The last tab stays open: close the browser instead.")
        cast.command(cmd)
        return {"ok": True}

    # -- the pane's own browser (no run going)

    def open(self, sid: str, url: str = "") -> dict:
        if not self._enabled():
            raise Refused("The browser pane is off in Settings.")
        self.bench.open(sid, url)
        return self.info(sid)

    def close(self, sid: str) -> dict:
        box = self.bench.box(sid)
        if box is None:
            raise Refused("The pane has no browser open.", 404)
        cast = self.casts.get(sid)
        if cast is not None:
            cast.flush_visit()
            cast.on_visit = None
        self.bench.close(sid)
        with self.lock:
            cast = self.casts.pop(sid, None)
        if cast is not None:
            cast.stop()
        return self.info(sid)

    def before_run(self, sid: str, carry: bool) -> str:
        """A run is about to start in `sid`: the continue note (when `carry`), and the pane's own
        browser closed (one browser at a time)."""
        text = self.bench.continue_note(sid) if carry else ""
        if self.bench.box(sid) is not None:
            with contextlib.suppress(Refused):
                self.close(sid)
        return text
