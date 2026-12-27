"""A control's id names one control over the page and its frames from other sites (open issue 111): each such frame
numbers its own controls from 1, as the page does. Pages of this test's own in a headless Chrome, which maps every name
to this PC, so top.test, one.test and two.test are three sites and no real one is asked."""
import http.server
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.web.page import Page
from cuse.config import Config
from cuse.tools.registry import get
from cuse.types import Context

import web_chrome

needs_chrome = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")
FLAGS = ("--host-resolver-rules=MAP * 127.0.0.1", "--site-per-process", "--no-proxy-server",
         "--disable-features=HttpsUpgrades,HttpsFirstBalancedModeAutoEnable")


def body(where):
    """The same controls in the same order everywhere, so that the numbering of each document is the same."""
    return (f"<!doctype html><meta charset=utf-8><title>{where}</title>"
            f"<button onclick=\"this.textContent = '{where} pressed'\">{where} button</button>"
            f"<input aria-label='{where} name'><input aria-label='{where} town'>"
            f"<select aria-label='{where} size'><option>Small<option>Large</select>"
            f"<input type=file aria-label='{where} file'>")


@pytest.fixture(scope="module")
def port():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            where = self.headers["Host"].split(".")[0]
            text = body(where)
            if where == "top":
                at = self.server.server_address[1]
                text += "".join(f"<iframe id={n} src='http://{n}.test:{at}/' width=700 height=120></iframe>" for n in ("one", "two"))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def chrome():
    with web_chrome.headless(*FLAGS) as cdp:
        yield cdp


@pytest.fixture
def ctx(chrome, port, tmp_path):
    (tmp_path / "cv.pdf").write_text("cv", encoding="utf-8")
    page = Page(chrome, f"http://top.test:{port}/", visible=False)
    ctx = Context(goal="", session=None, workdir=tmp_path, config=Config(), cancel=threading.Event())
    ctx.state["browser"] = page
    end = time.time() + 10
    while True:                                     # a frame's own page can come a moment later
        assert call(ctx, "browser_read", mode="both").ok
        if all(any(c["label"] == f"{w} size" for c in seen(ctx)) for w in ("top", "one", "two")):
            break
        assert time.time() < end, "the frames were not read"
        time.sleep(0.1)
    yield ctx
    page.close()


def call(ctx, name, **args):
    return get(name).run(args, ctx)


def seen(ctx):
    return ctx.state["browser_seen"]["controls"]


def ids(ctx):
    return {c["label"]: c["id"] for c in seen(ctx)}


def values(ctx):
    return {c["label"]: c.get("value") for c in seen(ctx) if c.get("value")}


@needs_chrome
def test_no_two_controls_share_an_id_and_a_second_read_keeps_them(ctx):
    every = [c["id"] for c in seen(ctx)] + [u["id"] for u in ctx.state["browser_seen"]["uploads"]]
    assert len(every) == 15 and len(set(every)) == 15, every
    first = ids(ctx)
    assert first["top button"] == 1                 # the page's own are as they were
    call(ctx, "browser_read", mode="both")
    assert ids(ctx) == first


@needs_chrome
@pytest.mark.parametrize("where", ["top", "one", "two"])
def test_a_shown_id_acts_on_that_very_control(ctx, where):
    at = ids(ctx)
    assert call(ctx, "browser_fill", id=at[f"{where} name"], text="Ann").ok
    assert call(ctx, "browser_fill_form", fields=[{"id": at[f"{where} town"], "text": "Oslo"}]).ok
    assert call(ctx, "browser_select", id=at[f"{where} size"], option="Large").ok
    assert call(ctx, "browser_click", id=at[f"{where} button"]).ok
    call(ctx, "browser_read", mode="both")
    got = values(ctx)
    assert {k: v for k, v in got.items() if "size" not in k} == {f"{where} name": "Ann", f"{where} town": "Oslo"}
    assert [k for k, v in got.items() if v == "Large"] == [f"{where} size"]
    assert [c["label"] for c in seen(ctx) if "pressed" in c["label"]] == [f"{where} pressed"]


@needs_chrome
def test_a_form_over_the_page_and_a_frame_goes_to_both(ctx):
    at = ids(ctx)
    assert call(ctx, "browser_fill_form", fields=[{"id": at[f"{w} name"], "text": w} for w in ("top", "one", "two")]).ok
    call(ctx, "browser_read", mode="both")
    assert {k: v for k, v in values(ctx).items() if "name" in k} == {"top name": "top", "one name": "one", "two name": "two"}


@needs_chrome
def test_a_file_never_goes_to_the_pages_own_input_for_a_frames_id(ctx):
    rows = {u["label"]: u["id"] for u in ctx.state["browser_seen"]["uploads"]}
    r = call(ctx, "browser_upload", id=rows["one file"], paths=["cv.pdf"])
    assert not r.ok and "not a file input" in r.text and "othing was attached" in r.text, r.text
    assert ctx.state["browser"].evaluate("document.querySelector('input[type=file]').files.length") == 0


@needs_chrome
def test_a_control_whose_frame_is_gone_is_refused_and_the_other_frame_keeps_its_ids(ctx):
    at, page = ids(ctx), ctx.state["browser"]
    page.evaluate("document.getElementById('one').remove()")
    r = call(ctx, "browser_click", id=at["one button"])
    assert not r.ok and "browser_read" in r.text, r.text
    call(ctx, "browser_read", mode="both")
    r = call(ctx, "browser_click", id=at["one button"])
    assert not r.ok and "browser_read" in r.text, r.text
    assert ids(ctx) == {k: v for k, v in at.items() if not k.startswith("one")}


def test_an_id_two_controls_share_is_refused():
    row = {"id": 7, "kind": "click", "role": "button", "guard": "g"}
    ctx = Context(goal="", session=None, workdir=Path("."), config=Config(), cancel=threading.Event())
    ctx.state.update(browser=SimpleNamespace(dialog=lambda: None), browser_seen={
        "url": "", "title": "", "text": "", "controls": [{**row, "label": "Keep"}, {**row, "label": "Delete", "frame": "F"}]})
    r = call(ctx, "browser_click", id=7)
    assert not r.ok and "more than one control" in r.text and "browser_read" in r.text, r.text
