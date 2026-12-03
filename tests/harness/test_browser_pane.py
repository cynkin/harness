"""The browser pane (docs/designs/browser-pane.md) with a fake CDP connection: no browser."""
import http.client
import json
import queue
import threading
from types import SimpleNamespace

from cuse.app.pane import Panes, enabled, to_cdp
from cuse.tools import browser
from tests.harness.test_app_runs import wait_for
from tests.harness.test_app_server import make  # noqa: F401  (the fixture)
from tests.harness.test_loop import PLAN, done, reply

META = {"deviceWidth": 1000, "deviceHeight": 500, "offsetTop": 0}


class FakeWire:
    """The pane's websocket, answering attach and startScreencast and handing out frames."""
    made = []

    def __init__(self, url):
        self.url, self.sent, self.inbox, self.closed = url, [], queue.Queue(), False
        FakeWire.made.append(self)

    def send(self, method, session=None, **params):
        self.sent.append((method, session, params))
        msg_id = len(self.sent)
        if method == "Target.attachToTarget":
            self.inbox.put({"id": msg_id, "result": {"sessionId": "S-" + params["targetId"]}})
        elif method == "Page.startScreencast":
            self.inbox.put({"id": msg_id, "result": {}})
            self.frame(session)
        elif method == "Page.screencastFrameAck":
            self.frame(session)
        return msg_id

    def frame(self, session):
        self.inbox.put({"method": "Page.screencastFrame", "sessionId": session,
                        "params": {"data": "SlBFRw==", "sessionId": len(self.sent), "metadata": META}})

    def recv(self, timeout):
        try:
            return self.inbox.get(timeout=min(timeout, 0.05))
        except queue.Empty:
            return None

    def close(self):
        self.closed = True

    def inputs(self):
        return [(m, p) for m, _, p in self.sent if m.startswith("Input.")]


def held(event):
    def item(messages, tools):
        event.wait(20)
        return reply(done())
    return item


def page(target="T1"):
    return SimpleNamespace(cdp=SimpleNamespace(url="ws://127.0.0.1:1/devtools/browser/x"), target=target)


def setup(make, pane=True):  # noqa: F811
    FakeWire.made.clear()
    hold = threading.Event()
    c = make([reply(PLAN), held(hold)])
    if not pane:
        config = c.h.config

        def off():
            cfg = config()
            cfg.browser["pane"] = False
            return cfg
        c.h.runs.config = off
    c.app.panes = Panes(c.app.runs, wire=FakeWire, fps=1000)
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    wait_for(lambda: len(c.h.drivers[0].seen) == 2)
    c.app.runs.live[sid].pane["page"] = page()
    return c, sid, hold


def frames(c, path, headers, n=2):
    conn = http.client.HTTPConnection("127.0.0.1", c.port, timeout=10)
    conn.request("GET", path, headers={"Host": f"127.0.0.1:{c.port}", **headers})
    r = conn.getresponse()
    if r.status != 200:
        status = r.status
        conn.close()
        return status, []
    got = []
    for line in r:
        line = line.decode().rstrip("\n")
        if line.startswith("data: "):
            got.append(json.loads(line[6:]))
            if len(got) >= n or got[-1].get("end"):
                break
    if conn.sock is not None:
        conn.sock.close()
    conn.close()
    return 200, got


def test_frames_are_relayed_with_the_token_in_the_header_only(make):  # noqa: F811
    c, sid, hold = setup(make)
    path = f"/api/sessions/{sid}/pane/frames"
    assert frames(c, path, {})[0] == 401
    assert frames(c, path + "?token=t0ken", {})[0] == 401
    status, got = frames(c, path, {"X-Cuse-Token": "t0ken"})
    assert status == 200 and len(got) == 2
    assert got[0]["jpeg"] == "SlBFRw==" and got[0]["w"] == 1000 and got[1]["seq"] > got[0]["seq"]
    wire = FakeWire.made[0]
    assert ("Target.attachToTarget", None, {"targetId": "T1", "flatten": True}) in wire.sent
    start = next(p for m, _, p in wire.sent if m == "Page.startScreencast")
    assert start["format"] == "jpeg" and start["maxWidth"] == 1280
    info = c.call("GET", f"/api/sessions/{sid}/pane")[1]     # research-pane.md added url, tabs, mode, input
    assert {k: info[k] for k in ("enabled", "available", "taken")} == {"enabled": True, "available": True, "taken": False}
    hold.set()


def test_the_pane_follows_a_tab_switch_and_ends_with_the_page(make):  # noqa: F811
    c, sid, hold = setup(make)
    cast = c.app.panes._cast(sid)
    wait_for(lambda: cast.frame is not None)
    c.app.runs.live[sid].pane["page"] = page("T2")
    wait_for(lambda: cast.target == "T2")
    c.app.runs.live[sid].pane.pop("page")
    wait_for(lambda: not cast.alive)
    assert FakeWire.made[0].closed
    assert c.call("GET", f"/api/sessions/{sid}/pane")[1]["available"] is False
    hold.set()


def test_input_only_while_taken_over_and_the_run_is_paused(make):  # noqa: F811
    c, sid, hold = setup(make)
    click = {"kind": "click", "x": 0.5, "y": 0.25}
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/pane/input", click)
    assert status == 409 and "Take over" in body["error"]
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/pane/take")
    assert status == 200 and body["taken"] is True
    assert c.app.runs.status(sid) == "paused"
    cast = c.app.panes.casts[sid]
    wait_for(lambda: cast.meta)
    assert c.call("POST", f"/api/sessions/{sid}/pane/input", click)[0] == 200
    sent = FakeWire.made[0].inputs()
    assert [p["type"] for _, p in sent] == ["mouseMoved", "mousePressed", "mouseReleased"]
    assert sent[1][1]["x"] == 500 and sent[1][1]["y"] == 125 and sent[1][1]["button"] == "left"
    assert c.call("POST", f"/api/sessions/{sid}/pane/input", {"kind": "eval", "code": "x"})[0] == 400
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/pane/give")
    assert status == 200 and body["taken"] is False
    assert c.app.runs.status(sid) == "running"
    assert c.call("POST", f"/api/sessions/{sid}/pane/input", click)[0] == 409
    hold.set()


def test_hand_back_does_not_resume_a_run_the_person_paused(make):  # noqa: F811
    c, sid, hold = setup(make)
    c.call("POST", f"/api/sessions/{sid}/pause")
    c.call("POST", f"/api/sessions/{sid}/pane/take")
    c.call("POST", f"/api/sessions/{sid}/pane/give")
    assert c.app.runs.status(sid) == "paused"
    c.call("POST", f"/api/sessions/{sid}/unpause")
    hold.set()


def test_typed_text_never_reaches_the_session_or_the_hub(make):  # noqa: F811
    c, sid, hold = setup(make)
    c.h.messages()
    c.call("POST", f"/api/sessions/{sid}/pane/take")
    wait_for(lambda: c.app.panes.casts[sid].meta)
    for ch in "Qz7#hunter":
        assert c.call("POST", f"/api/sessions/{sid}/pane/input", {"kind": "key", "key": ch, "code": ""})[0] == 200
    typed = "".join(p["text"] for m, p in FakeWire.made[0].inputs() if p.get("type") == "keyDown")
    assert typed == "Qz7#hunter"
    c.call("POST", f"/api/sessions/{sid}/pane/give")
    hold.set()
    c.h.finished(sid)
    log = (c.app.runs.dir(sid) / "events.jsonl").read_text(encoding="utf-8")
    assert "hunter" not in log and "Qz7" not in log and "dispatchKeyEvent" not in log
    assert not any("hunter" in json.dumps(m, default=str) for m in c.h.messages())
    run_messages = json.dumps(c.h.drivers[-1].seen, default=str)
    assert "hunter" not in run_messages


def test_the_switch_turns_the_pane_off(make):  # noqa: F811
    c, sid, hold = setup(make, pane=False)
    info = c.call("GET", f"/api/sessions/{sid}/pane")[1]
    assert {k: info[k] for k in ("enabled", "available", "taken")} == {"enabled": False, "available": False, "taken": False}
    status, got = frames(c, f"/api/sessions/{sid}/pane/frames", {"X-Cuse-Token": "t0ken"})
    assert status == 200 and got == [{"end": True}]
    assert c.call("POST", f"/api/sessions/{sid}/pane/take")[0] == 409
    assert c.app.runs.status(sid) == "running"
    assert not FakeWire.made                    # no screencast was started
    hold.set()


def test_the_setting_reads():
    on = SimpleNamespace(browser={})
    assert enabled(on) and enabled(SimpleNamespace(browser={"pane": "on"}))
    for off in (False, "off", "false", 0):
        assert not enabled(SimpleNamespace(browser={"pane": off}))


def test_keys_and_wheel_become_cdp_input():
    down, up = to_cdp({"kind": "key", "key": "Enter", "code": "Enter"}, META)
    assert down[1]["type"] == "keyDown" and down[1]["windowsVirtualKeyCode"] == 13 and down[1]["text"] == "\r"
    assert up[1]["type"] == "keyUp"
    (method, wheel), = to_cdp({"kind": "wheel", "x": 1, "y": 1, "dy": 99999}, META)
    assert wheel["type"] == "mouseWheel" and wheel["deltaY"] == 2000 and wheel["x"] == 1000
    ctrl_a = to_cdp({"kind": "key", "key": "a", "code": "KeyA", "modifiers": 2}, META)[0][1]
    assert "text" not in ctrl_a
    assert len(to_cdp({"kind": "dblclick", "x": 0, "y": 0}, META)) == 5


def test_only_a_hidden_or_isolated_tab_of_the_run_itself_is_registered():
    box = {}
    ctx = SimpleNamespace(state={"pane_box": box}, depth=0)
    tab = object()
    browser._register_pane(ctx, tab)
    assert box["page"] is tab
    browser._register_pane(SimpleNamespace(state={"pane_box": box}, depth=1), object())
    assert box["page"] is tab                   # a sub-agent's tab is not shown
    ctx.state["browser"] = tab
    browser.close(ctx)
    assert "page" not in box
