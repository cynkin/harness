"""The one place that speaks the Chrome DevTools Protocol.

One websocket to the browser, commands sent and answered in order. Events are
read and dropped, but one: a page's own dialog (alert, confirm, prompt) opening,
which blocks the page until it is answered. It is kept by session, and a call
waiting on that page ends with DialogOpen instead of timing out (a live run,
1 Oct: "click 'Click for JS Confirm'" hung for 15 s).
"""
import itertools
import json
import time
import urllib.request

from websockets.sync.client import connect


class CDPError(RuntimeError):
    """Chrome answered a command with an error."""


class DialogOpen(CDPError):
    """The page opened its own dialog while a call waited on it."""


def browser_url(port):
    """The browser-level websocket of a Chrome started with --remote-debugging-port."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=5) as r:
        return json.loads(r.read())["webSocketDebuggerUrl"]


class CDP:
    def __init__(self, ws_url, open_timeout=10):
        self.ws = connect(ws_url, max_size=None, open_timeout=open_timeout)
        self.url = ws_url           # the browser pane opens its own connection here (browser-pane.md)
        self.ids = itertools.count(1)
        self.dialogs = {}           # session -> Page.javascriptDialogOpening's params

    def call(self, method, session=None, timeout=15, **params):
        msg_id = next(self.ids)
        msg = {"id": msg_id, "method": method, "params": params}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{method}: no answer in {timeout}s")
            reply = json.loads(self.ws.recv(timeout=remaining))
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

    def close(self):
        self.ws.close()
