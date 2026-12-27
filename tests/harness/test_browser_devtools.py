"""browser_devtools against a real headless Chrome and a local server (docs/designs/browser-devtools.md)."""
import functools
import http.server
import json
import threading
import time
from collections import deque
from pathlib import Path

import pytest

from agent.web import cdp as cdp_module
from agent.web.page import Page
from cuse.config import Config
from cuse.tools.registry import get
from cuse.types import Context

import web_chrome

PAGE = """<!doctype html><html><body><h1>Prices</h1><div id=out>loading</div><script>
console.log("hello from the page", 42);
fetch("data.json").then(r => r.json()).then(d => { document.getElementById("out").textContent = "ok"; });
fetch("missing.json");
setTimeout(() => { throw new Error("boom in a timer"); }, 10);
</script></body></html>"""
DATA = {"price": 1234, "currency": "EUR", "secret_word": "plum"}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    root = tmp_path_factory.mktemp("site")
    (root / "index.html").write_text(PAGE, encoding="utf-8")
    (root / "data.json").write_text(json.dumps(DATA), encoding="utf-8")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/index.html"
    srv.shutdown()


@pytest.fixture
def ctx(site):
    if web_chrome.find() is None:
        pytest.skip("Chrome is not installed")
    with web_chrome.headless() as cdp:
        page = Page(cdp, site, visible=False)
        c = Context(goal="", session=None, workdir=Path("."), config=Config(), cancel=threading.Event())
        c.state["browser"] = page
        yield c
        page.close()


def call(ctx, **args):
    return get("browser_devtools").run(args, ctx)


def reload(ctx):
    page = ctx.state["browser"]
    page.call("Page.reload")
    time.sleep(1.5)


def test_console_network_response(ctx):
    first = call(ctx, action="console")
    assert first.ok and "Capture is on" in first.text
    reload(ctx)
    con = call(ctx, action="console")
    assert "hello from the page 42" in con.text
    assert "boom in a timer" in con.text
    net = call(ctx, action="network")
    assert call(ctx, action="network").data == {}   # nothing new: a repeat may be a stall
    lines = net.text.splitlines()
    data = next(l for l in lines if "data.json" in l)
    assert " 200 " in f" {data} " and any("missing.json" in l and " 404 " in f" {l} " for l in lines)
    assert "cookie" not in net.text.lower() and "user-agent" not in net.text.lower()
    rid = data.split()[0]
    body = call(ctx, action="response", id=rid)
    assert body.ok and json.loads(body.text.split("\n", 1)[1]) == DATA
    assert "user-agent" not in body.text.lower()
    ctx.config.limits["devtools.headers"] = 1           # the Settings switch shows them
    shown = call(ctx, action="response", id=rid)
    assert "request headers:" in shown.text and "user-agent" in shown.text.lower()
    assert json.loads(shown.text.split("body:\n", 1)[1]) == DATA
    ctx.config.limits.pop("devtools.headers")
    assert "data.json" in call(ctx, action="network", filter="data").text
    assert "missing" not in call(ctx, action="network", filter="data").text
    reload(ctx)
    assert call(ctx, action="network").data == {"new": True}   # new requests: not a stall


def test_performance_and_bad_input(ctx):
    perf = call(ctx, action="performance")
    assert perf.ok and "load (ms)" in perf.text and "metrics:" in perf.text
    assert not call(ctx, action="nope").ok
    call(ctx, action="network")
    assert not call(ctx, action="response", id="r99").ok


def test_heap(ctx):
    heap = call(ctx, action="heap")
    assert heap.ok and "JavaScript heap:" in heap.text and "MB used of" in heap.text and "elements" in heap.text


def test_no_page():
    c = Context(goal="", session=None, workdir=Path("."), config=Config(), cancel=threading.Event())
    assert not call(c, action="console").ok


class FakeWS:
    def __init__(self, frames):
        self.frames = deque(frames)

    def send(self, text):
        pass

    def recv(self, timeout=None):
        return self.frames.popleft()


def test_cdp_keeps_recorded_events_and_drops_others():
    c = cdp_module.CDP.__new__(cdp_module.CDP)
    c.ids, c.dialogs, c.events = iter(range(1, 99)), {}, {}
    c.ws = FakeWS([json.dumps({"method": "Network.requestWillBeSent", "sessionId": "s1", "params": {"requestId": "1"}}),
                   json.dumps({"method": "Page.frameNavigated", "sessionId": "s1", "params": {}}),
                   json.dumps({"method": "Runtime.consoleAPICalled", "sessionId": "s2", "params": {"args": []}}),
                   json.dumps({"id": 1, "result": {"ok": True}})])
    assert c.call("Runtime.evaluate") == {"ok": True}
    assert [e["method"] for e in c.events["s1"]] == ["Network.requestWillBeSent"]
    assert [e["method"] for e in c.events["s2"]] == ["Runtime.consoleAPICalled"]
    assert c.events["s1"].maxlen == cdp_module.KEEP_EVENTS
