"""The one place that speaks the Chrome DevTools Protocol.

One websocket to the browser, commands sent and answered in order. Events are
read and dropped, except those RECORDED for browser_devtools (kept, bounded, by
session; they arrive only for a tab whose capture is on), and one: a page's own dialog (alert, confirm, prompt) opening,
which blocks the page until it is answered. It is kept by session, and a call
waiting on that page ends with DialogOpen instead of timing out (a live run,
1 Oct: "click 'Click for JS Confirm'" hung for 15 s).
"""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import itertools
import json
import time
import urllib.request
from collections import deque

from websockets.sync.client import connect

# Events kept for browser_devtools once a tab's capture is on (docs/designs/browser-devtools.md).
RECORDED = {"Runtime.consoleAPICalled", "Runtime.exceptionThrown", "Log.entryAdded",
            "Network.requestWillBeSent", "Network.responseReceived", "Network.loadingFinished",
            "Network.loadingFailed", "Tracing.tracingComplete"}
KEEP_EVENTS = 400


def _keep() -> int:
    """[limits] devtools.keep_events, read from cuse when it is there (the device layer works without it)."""
    try:
        from cuse import limits
        return int(limits.value(None, "devtools.keep_events") or KEEP_EVENTS)
    except Exception:  # noqa: BLE001
        return KEEP_EVENTS


class CDPError(RuntimeError):
    """Chrome answered a command with an error."""


class DialogOpen(CDPError):
    """The page opened its own dialog while a call waited on it."""


def browser_url(port):
    """The browser-level websocket of a Chrome started with --remote-debugging-port."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=5) as r:
        return json.loads(r.read())["webSocketDebuggerUrl"]


_stop = ContextVar("cdp_stop", default=None)


@contextmanager
def cancellable(stopped):
    token = _stop.set(stopped)
    try:
        yield
    finally:
        _stop.reset(token)


def _check_stop():
    stop = _stop.get()
    if stop and stop():
        raise InterruptedError("Browser operation stopped.")


class CDP:
    def __init__(self, ws_url, open_timeout=10):
        self._stack = ExitStack()
        self.ws = self._stack.enter_context(connect(ws_url, max_size=None, open_timeout=open_timeout))
        self.url = ws_url           # the browser pane opens its own connection here (browser-pane.md)
        self.ids = itertools.count(1)
        self.dialogs = {}           # session -> Page.javascriptDialogOpening's params
        # Recorded events, by session, for browser_devtools (browser-devtools.md); the rest dropped.
        self.events = {}            # session -> deque of {"method", "params"}

    def _receive(self, remaining):
        if _stop.get() is None:
            return self.ws.recv(timeout=remaining)
        deadline = time.monotonic() + remaining
        while True:
            _check_stop()
            try:
                return self.ws.recv(timeout=min(.1, remaining))
            except TimeoutError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise

    def call(self, method, session=None, timeout=15, **params):
        msg_id = next(self.ids)
        msg = {"id": msg_id, "method": method, "params": params}
        if session:
            msg["sessionId"] = session
        _check_stop()
        self.ws.send(json.dumps(msg))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{method}: no answer in {timeout}s")
            reply = json.loads(self._receive(remaining))
            if self._kept(reply):
                continue
            if reply.get("method") == "Page.javascriptDialogOpening":
                self.dialogs[reply.get("sessionId")] = reply["params"]
                if session and reply.get("sessionId") == session:
                    raise DialogOpen(reply["params"].get("message", ""))
                continue
            if reply.get("method") == "Page.javascriptDialogClosed":
                self.dialogs.pop(reply.get("sessionId"), None)
                continue
            if reply.get("id") != msg_id:
                continue                    # an event, or a late answer to a timed-out call
            if "error" in reply:
                raise CDPError(f"{method}: {reply['error'].get('message')}")
            return reply.get("result", {})

    def _kept(self, reply):
        """Is this one of the RECORDED events? Then it is kept."""
        if reply.get("method") not in RECORDED:
            return False
        kept = self.events.setdefault(reply.get("sessionId"), deque(maxlen=_keep()))
        kept.append({"method": reply["method"], "params": reply.get("params", {})})
        return True

    def wait(self, method, session=None, timeout=15):
        """The params of the next RECORDED event `method` of `session`: one kept already, else the first to
        come. For a connection that does nothing else meanwhile: what is not RECORDED is dropped."""
        deadline = time.monotonic() + timeout
        while True:
            kept = self.events.get(session, ())
            for e in kept:
                if e["method"] == method:
                    kept.remove(e)
                    return e["params"]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{method}: not seen in {timeout}s")
            self._kept(json.loads(self._receive(remaining)))

    def close(self):
        self._stack.close()
