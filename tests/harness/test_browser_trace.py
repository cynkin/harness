"""browser_devtools action 'trace' (docs/designs/browser-devtools.md, "Performance trace"), with a
stand-in browser and made-up trace events in Chrome's own shape: no browser is started."""
import json
import threading
import time
from collections import deque
from types import SimpleNamespace

import pytest

from agent.web import cdp as cdp_module
from cuse.config import Config
from cuse.tools import browser_trace
from cuse.tools.registry import get
from cuse.types import Context

MAIN, KID, T0 = 11, 12, 5_000_000                     # process ids; the trace's first moment (µs)
HERE, OTHER = "TARGET1", "FRAME2"
SHOP = "https://shop.test/"


def meta(pid, tid, name):
    return {"ph": "M", "name": "thread_name", "pid": pid, "tid": tid, "ts": 0, "args": {"name": name}}


def x(name, at, ms, pid=MAIN, tid=1, **data):
    """One complete event, `at` and `ms` in milliseconds from the start."""
    return {"ph": "X", "name": name, "pid": pid, "tid": tid, "ts": T0 + round(at * 1000), "dur": round(ms * 1000),
            "args": {"data": data} if data else {}}


def mark(name, at, args, pid=MAIN):
    return {"ph": "I", "name": name, "pid": pid, "tid": 1, "ts": T0 + round(at * 1000), "args": args}


def shift(at, score, had_input=False):
    return mark("LayoutShift", at, {"data": {"is_main_frame": True, "had_recent_input": had_input, "score": score,
                                             "weighted_score_delta": score}})


EVENTS = [
    meta(MAIN, 1, "CrRendererMain"), meta(MAIN, 2, "Compositor"), meta(KID, 1, "CrRendererMain"),
    mark("TracingStartedInBrowser", 0, {"data": {"frames": [{"frame": HERE, "url": SHOP, "processId": MAIN},
                                                            {"frame": OTHER, "parent": HERE, "processId": KID}]}}),
    mark("navigationStart", 100, {"frame": HERE, "data": {"navigationId": "N1", "isOutermostMainFrame": True}}),
    # 200 ms: 120 in a script, of which 30 is layout and 10 garbage; 80 of the task's own.
    x("RunTask", 200, 200), x("EvaluateScript", 210, 120, url=SHOP + "app.js"), x("v8.run", 211, 100), x("Layout", 220, 30), x("MinorGC", 260, 10),
    x("RunTask", 500, 60), x("ParseHTML", 505, 40),
    x("RunTask", 700, 20), x("Paint", 701, 15),
    x("RunTask", 200, 900, tid=2), x("RunTask", 200, 800, pid=KID), x("EvaluateScript", 200, 800, pid=KID, url="https://ads.test/ad.js"),
    shift(300, 0.05), shift(800, 0.1), shift(900, 0.4, had_input=True), shift(9000, 0.02),
    mark("largestContentfulPaint::Candidate", 400, {"frame": HERE, "data": {"navigationId": "N1", "nodeName": "H1", "type": "text", "size": 900}}),
    mark("largestContentfulPaint::Candidate", 850, {"frame": HERE, "data": {"navigationId": "N1", "nodeName": "IMG", "type": "image", "size": 45000}}),
    mark("largestContentfulPaint::Candidate", 990, {"frame": OTHER, "data": {"navigationId": "N2", "nodeName": "IMG", "size": 1, "isMainFrame": False}}),
    mark("ResourceReceiveResponse", 150, {"data": {"url": SHOP, "statusCode": 200, "headers": [{"name": "Set-Cookie", "value": "sid=SECRET"}]}}),
]


class Browser:
    """The trace's own connection, as agent.web.cdp.CDP: answers from a list of events."""

    def __init__(self, events=EVENTS, loss=False, piece=700):
        self.text = json.dumps({"traceEvents": events, "metadata": {"x": 1}})
        self.loss, self.piece, self.calls, self.closed, self.at = loss, piece, [], False, 0
        self.lock = threading.Lock()

    def open(self, url):
        self.url = url
        return self

    def call(self, method, session=None, timeout=15, **params):
        with self.lock:
            self.calls.append((method, session, params))
        if method == "Target.attachToTarget":
            return {"sessionId": "S9"}
        if method == "IO.read":
            data = self.text[self.at:self.at + self.piece]
            self.at += self.piece
            return {"data": data, "eof": self.at >= len(self.text)}
        return {}

    def wait(self, method, session=None, timeout=15):
        assert method == "Tracing.tracingComplete" and session == "S9"
        return {"stream": "st1", "dataLossOccurred": self.loss}

    def close(self):
        self.closed = True

    def methods(self):
        with self.lock:
            return [c[0] for c in self.calls]


@pytest.fixture
def go(tmp_path, monkeypatch):
    def start(browser=None, **page):
        browser = browser or Browser()
        monkeypatch.setattr(browser_trace, "CDP", browser.open)
        ctx = Context(goal="", session=None, workdir=tmp_path, config=Config(), cancel=threading.Event())
        ctx.state["browser"] = SimpleNamespace(**{"cdp": SimpleNamespace(url="ws://b/1"), "target": HERE, "session": "S1", "shared": False,
                                                  "evaluate": lambda e: SHOP, **page})
        return browser, ctx, lambda: get("browser_devtools").run({"action": "trace"}, ctx)
    return start


def test_the_first_call_starts_and_the_second_ends_and_sums_up(go, tmp_path):
    browser, ctx, call = go()
    first = call()
    assert first.ok and "30 s" in first.text and "again" in first.text and not first.data
    assert browser.url == "ws://b/1" and browser.methods() == ["Target.attachToTarget", "Tracing.start"]
    method, session, params = browser.calls[1]
    config = params["traceConfig"]
    assert session == "S9" and params["transferMode"] == "ReturnAsStream" and config["recordMode"] == "recordUntilFull"
    assert config["traceBufferSizeInKb"] == browser_trace.BUFFER_KB and "*" in config["excludedCategories"]
    assert not any("screenshot" in c or "netlog" in c or "v8-source" in c for c in config["includedCategories"])
    second = call()
    assert second.ok and second.data == {"new": True} and browser.closed
    assert "Tracing.end" in browser.methods()
    text = second.text
    assert "main thread: busy 280 ms: script 80, style and layout 30, paint 15, parsing 40, garbage collection 10, other 105" in text
    assert "long tasks (over 50 ms): 2, 260 ms in all, 160 ms of it past 50 ms" in text
    assert "at 200 ms: 200 ms, mostly script (https://shop.test/app.js)" in text and "ads.test" not in text
    assert "layout shifts: 3, score 0.150" in text                  # the worst burst; the one after input is not counted
    assert "largest contentful paint: 750 ms after the navigation (IMG, image, 45000 px²)" in text
    [saved] = (tmp_path / ".cuse" / "traces").glob("*.json")
    assert str(saved) in text
    raw = saved.read_text(encoding="utf-8")
    assert len(json.loads(raw)["traceEvents"]) == len(EVENTS)
    assert "SECRET" not in raw and "Set-Cookie" not in raw and "SECRET" not in text      # no headers, in the file either
    assert call().text == first.text                                # the next one starts another


def test_headers_stay_only_with_the_settings_switch(go, tmp_path):
    _, ctx, call = go()
    ctx.config.limits["devtools.headers"] = 1
    call(), call()
    [saved] = (tmp_path / ".cuse" / "traces").glob("*.json")
    assert "Set-Cookie" in saved.read_text(encoding="utf-8")


def test_the_file_holds_no_query_no_user_and_no_mark_details(go, tmp_path):
    login = "https://me:hunter2@shop.test/login?password=hunter2&next=it's#token=hunter2"
    events = EVENTS + [
        x("EvaluateScript", 1200, 90, url=login),
        mark("ResourceSendRequest", 1300, {"data": {"url": login, "requestMethod": "GET", "initiator": {"stack": [{"url": login}]}}}),
        mark("FunctionCall", 1301, {"data": {"text": f"at load ({login}) then /login?password=hunter2 done", "raw": "WSS://me:hunter2@s.test/a?k=hunter2",
                                             "escaped": "https:\\/\\/shop.test\\/a?k=hunter2", "inline": "data:text/plain,hunter2", "no_scheme": "//me:hunter2@s.test/a"}}),
        {**mark("typed", 1302, {"detail": '{"q":"hunter2"}', "data": {"detail": "hunter2", "startTime": 1}}), "cat": "blink.user_timing"}]
    _, ctx, call = go(Browser(events))
    ctx.config.limits["devtools.headers"] = 1                       # that switch is for headers only
    call()
    text = call().text
    [saved] = (tmp_path / ".cuse" / "traces").glob("*.json")
    raw = saved.read_text(encoding="utf-8")
    assert "hunter2" not in raw and "hunter2" not in text and "token=" not in raw
    kept = json.loads(raw)["traceEvents"]
    assert kept[-3]["args"]["data"]["url"] == "https://shop.test/login" and "https://shop.test/login" in text
    assert kept[-2]["args"]["data"]["text"].startswith("at load (https://shop.test/login") and kept[-1]["name"] == "typed"


def test_stop_does_not_wait_for_the_browser(go):
    browser, ctx, call = go()
    hold = threading.Event()
    browser.wait = lambda *a, **k: hold.wait(20) and {"stream": "st1"}
    call()
    threading.Timer(0.2, ctx.cancel.set).start()
    began = time.monotonic()
    got = call()
    hold.set()
    assert time.monotonic() - began < 5 and not got.ok and "stopped" in got.text


def test_a_forgotten_trace_ends_by_itself(go, monkeypatch):
    monkeypatch.setattr(browser_trace, "SECONDS", 0.05)
    browser, _, call = go()
    call()
    for _ in range(200):
        if browser.closed:
            break
        time.sleep(0.01)
    assert browser.closed and "Tracing.end" in browser.methods()    # with no second call
    assert "stopped by itself after" in call().text


def test_a_trace_too_large_is_cut_and_still_readable(go, tmp_path, monkeypatch):
    browser = Browser(EVENTS + [x("RunTask", 1000 + i, 0.5) for i in range(5000)])
    monkeypatch.setattr(browser_trace, "MAX_BYTES", 20_000)
    _, _, call = go(browser)
    call()
    text = call().text
    assert "cut" in text and "script 80" in text
    [saved] = (tmp_path / ".cuse" / "traces").glob("*.json")
    kept = json.loads(saved.read_text(encoding="utf-8"))["traceEvents"]
    assert len(EVENTS) < len(kept) < 5000 and saved.stat().st_size <= 21_000
    assert browser.at <= 20_000 + 2 * browser.piece                 # the rest is never read


def test_a_full_buffer_is_said(go):
    _, _, call = go(Browser(loss=True))
    call()
    assert "buffer was full" in call().text


def test_a_quiet_page_has_plain_words_and_no_made_up_paint(go):
    _, _, call = go(Browser([meta(MAIN, 1, "CrRendererMain"), x("RunTask", 0, 2)]))
    call()
    text = call().text
    assert "long tasks (over 50 ms): none" in text and "layout shifts: none" in text
    assert "largest contentful paint: none seen" in text and "reload" in text


def test_the_persons_own_browser_is_never_traced(go):
    browser, _, call = go(shared=True)
    got = call()
    assert not got.ok and "own browser" in got.text and browser.calls == []


def test_the_extensions_tab_is_the_persons_own_browser_too(tmp_path):
    from cuse.tools.browser import ExtensionPage
    ctx = Context(goal="", session=None, workdir=tmp_path, config=Config(), cancel=threading.Event())
    ctx.state["browser"] = ExtensionPage(SimpleNamespace(target="T"))
    got = get("browser_devtools").run({"action": "trace"}, ctx)
    assert not got.ok and "own browser" in got.text and "AttributeError" not in got.text


def test_a_browser_that_went_away_is_said_and_the_next_call_starts_again(go):
    browser, _, call = go()

    def gone(*a, **k):
        raise ConnectionError("closed")
    call()
    browser.wait = gone
    lost = call()
    assert not lost.ok and "closed" in lost.text and browser.closed
    del browser.wait
    assert "again" in call().text


def test_a_start_that_is_refused_leaves_nothing_open(go):
    browser, ctx, call = go()
    real = browser.call
    browser.call = lambda method, *a, **k: (_ for _ in ()).throw(cdp_module.CDPError("Tracing has already been started")) \
        if method == "Tracing.start" else real(method, *a, **k)
    got = call()
    assert not got.ok and "already been started" in got.text and browser.closed and not ctx.state.get("devtools_trace")


# ---- the connection: waiting for one event

class FakeWS:
    def __init__(self, frames):
        self.frames = deque(json.dumps(f) for f in frames)

    def send(self, text):
        pass

    def recv(self, timeout=None):
        if not self.frames:
            raise TimeoutError
        return self.frames.popleft()


@pytest.mark.parametrize("early", [True, False])
def test_the_connection_waits_for_an_event_that_came_before_or_after_the_answer(early):
    done = {"method": "Tracing.tracingComplete", "sessionId": "s1", "params": {"stream": "7"}}
    other = {"method": "Tracing.tracingComplete", "sessionId": "s2", "params": {"stream": "8"}}
    c = cdp_module.CDP.__new__(cdp_module.CDP)
    c.ids, c.dialogs, c.events = iter(range(1, 99)), {}, {}
    c.ws = FakeWS([other, done, {"id": 1, "result": {}}] if early else [{"id": 1, "result": {}}, other, done])
    c.call("Tracing.end", session="s1")
    assert c.wait("Tracing.tracingComplete", session="s1", timeout=1) == {"stream": "7"}
    with pytest.raises(TimeoutError):
        c.wait("Tracing.tracingComplete", session="s1", timeout=0.05)


def test_traces_stay_out_of_the_projects_git(tmp_path):
    from cuse.tools import browser_trace
    path = browser_trace.save([], tmp_path)
    assert (path.parent / ".gitignore").read_text(encoding="utf-8") == "*\n"


@pytest.mark.parametrize("unit", ["/", "#", "data:", "?", "//", "/#", "#=", "//u:p@", "javascript:", "a:", "\\/", "x"])
def test_a_long_text_of_the_pages_choosing_takes_no_time(unit):
    text = "x:" + unit * (200_000 // len(unit))
    began = time.monotonic()
    browser_trace.clean({"text": text + "-1", "with": text + " https://me:hunter2@s.test/a?k=hunter2#hunter2", unit * 1000: 1})
    assert time.monotonic() - began < 0.5


@pytest.mark.parametrize("text, left", [
    ("https://s.test/a?k=S#S", "https://s.test/a"), ("/p#S", "/p"), ("#a/b#S", "#a/b"), ("#S=S", ""), ("see #k=S there", "see  there"),
    ("https://s.test/??S", "https://s.test/"), ("x/#/reset/S", "x/"), ("data:text/plain;x=S", "data:"), ("data:S", "data:"),
    ("a data:text/plain,S S", "a data:"), ("#fff solid", "#fff solid"), ("What? yes", "What? yes"), ("a/b? c", "a/b? c"),
    ("//u:S@h.test/a //u:S@h/b", "//h.test/a //h/b"), ("blob:https://h/x", "blob:https://h/x"), ("metadata: 3", "metadata: 3")])
def test_what_is_taken_out_of_a_text(text, left):
    assert browser_trace.clean(text) == left
