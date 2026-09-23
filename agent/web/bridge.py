"""The link to cuse's extension in the person's own browser (extension/).

Chrome refuses a debugging port on a person's everyday profile, so cuse used to
read their browser through UI Automation — a lossy copy of the page that needed
a fix for every site (docs/jev/06-live-runs.md). The extension reads the page
itself, with the same observe.js the CDP engine uses, and this module is the
other end of its socket.

cuse listens on 127.0.0.1:BRIDGE_PORT; the extension connects whenever cuse is
running. Only a connection whose Origin is the extension's own is accepted: a
web page can open a socket to localhost too, but cannot forge its Origin, so no
page can pretend to be the browser.

    link = bridge.link("chrome", wait=3)      # None when it is not connected
    link.call("tabs")                         # every tab, as the extension sees it

Each browser profile's extension is its own connection (`Link.instance`): two
Chrome profiles open at once are two links, and surface.front() takes the one
whose tab is in front.
"""
import itertools
import json
import logging
import queue
import threading
import time

from websockets.sync.server import serve

from .. import config

# Fixed by the public key in extension/manifest.json. Its private key was thrown
# away, so no packed extension can ever claim this id.
EXTENSION_ID = "hpobjdogbmepghaegfgfgdedgeahknan"
ORIGINS = [f"chrome-extension://{EXTENSION_ID}", f"extension://{EXTENSION_ID}"]


class BridgeError(RuntimeError):
    """The extension answered a command with an error, or not at all."""


class Link:
    """One connected browser: commands out, answers back, one at a time."""

    def __init__(self, connection, hello):
        self.connection = connection
        self.browser = hello.get("browser", "chrome")
        self.instance = hello.get("instance", "")
        self.version = hello.get("version", "")
        self.ids = itertools.count(1)
        self.answers = {}
        self.lock = threading.Lock()
        self.open = True

    def call(self, cmd, timeout=15, **args):
        if not self.open:
            raise BridgeError(f"{cmd}: the {self.browser} extension is not connected")
        msg_id = next(self.ids)
        box = self.answers[msg_id] = queue.Queue(1)
        with self.lock:
            self.connection.send(json.dumps({"id": msg_id, "cmd": cmd, **args}))
        try:
            reply = box.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError(f"{cmd}: no answer from the extension in {timeout}s") from None
        finally:
            self.answers.pop(msg_id, None)
        if reply is None:
            raise BridgeError(f"{cmd}: the {self.browser} extension disconnected")
        if "error" in reply:
            raise BridgeError(f"{cmd}: {reply['error']}")
        return reply.get("value")

    def _answer(self, reply):
        box = self.answers.get(reply.get("id"))
        if box is not None:
            box.put(reply)

    def _closed(self):
        self.open = False
        for box in list(self.answers.values()):
            box.put(None)


class Bridge:
    def __init__(self, port):
        self.port = port
        self.links = {}                     # instance -> its Link, in the order they connected
        self.changed = threading.Condition()
        # A refused connection is the check working, not an error to print.
        quiet = logging.getLogger("cuse.bridge")
        quiet.setLevel(logging.CRITICAL)
        self.server = serve(self._serve, "127.0.0.1", port, origins=ORIGINS, max_size=None,
                            logger=quiet)
        threading.Thread(target=self.server.serve_forever, daemon=True, name="cuse-bridge").start()

    def _serve(self, connection):
        try:
            hello = json.loads(connection.recv(timeout=10)).get("hello") or {}
        except Exception:
            return
        link = Link(connection, hello)
        with self.changed:
            self.links.pop(link.instance, None)
            self.links[link.instance] = link
            self.changed.notify_all()
        try:
            for message in connection:
                link._answer(json.loads(message))
        except Exception:
            pass
        finally:
            link._closed()
            with self.changed:
                if self.links.get(link.instance) is link:
                    del self.links[link.instance]

    def all(self, browser):
        """Every connected profile of `browser` ("chrome" or "edge"), newest last."""
        with self.changed:
            return [k for k in self.links.values() if k.browser == browser]

    def link(self, browser, wait=0.0):
        """The newest connected `browser`, waiting up to `wait` seconds for one."""
        deadline = time.monotonic() + wait
        with self.changed:
            while True:
                found = [k for k in self.links.values() if k.browser == browser]
                if found or time.monotonic() >= deadline:
                    return found[-1] if found else None
                self.changed.wait(deadline - time.monotonic())

    def close(self):
        self.server.shutdown()


_bridge = None
_started = threading.Lock()


def get():
    """This process's bridge, started on first use. None if the port is taken
    (another cuse is running): its browser is then that cuse's, not ours."""
    global _bridge
    with _started:
        if _bridge is None:
            try:
                _bridge = Bridge(config.BRIDGE_PORT)
            except OSError:
                return None
        return _bridge


def link(browser, wait=0.0):
    """The extension in `browser`, if it is connected (see Bridge.link)."""
    b = get()
    return b.link(browser, wait) if b else None


def links(browser):
    """Every connected profile of `browser` (see Bridge.all)."""
    b = get()
    return b.all(browser) if b else []
