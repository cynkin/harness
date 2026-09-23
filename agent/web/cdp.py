"""The one place that speaks the Chrome DevTools Protocol.

One websocket to the browser, commands sent and answered in order. Events are
read and dropped: nothing here subscribes to any, and page.py asks for what it
needs instead of listening for it.
"""
import itertools
import json
import time
import urllib.request

from websockets.sync.client import connect


class CDPError(RuntimeError):
    """Chrome answered a command with an error."""


def browser_url(port):
    """The browser-level websocket of a Chrome started with --remote-debugging-port."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=5) as r:
        return json.loads(r.read())["webSocketDebuggerUrl"]


class CDP:
    def __init__(self, ws_url, open_timeout=10):
        self.ws = connect(ws_url, max_size=None, open_timeout=open_timeout)
        self.ids = itertools.count(1)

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
            if reply.get("id") != msg_id:
                continue                    # an event, or a late answer to a timed-out call
            if "error" in reply:
                raise CDPError(f"{method}: {reply['error'].get('message')}")
            return reply.get("result", {})

    def close(self):
        self.ws.close()
