"""cuse.sdk: run is loop.run with a callback approver; device lists the device tools."""
from cuse import sdk
from cuse.config import Config
from cuse.tools import registry

from .test_loop import (PLAN, Checker, Driver, Gate, Strong, add, done, reply,  # noqa: F401
                       only_core_and_test_tools)


def _go(tmp_path, approve):
    add("send", effect="external")
    drv = Driver(reply(PLAN), reply(("send", {"text": "hi"})), reply(done()))
    events = []
    out = sdk.run("find the answer", workdir=tmp_path, config=Config(root=tmp_path), toolsets=["test"],
                  driver=drv, gate=Gate({"send": "ask"}), checker=Checker(True), strong=Strong(),
                  approve=approve, on_event=events.append)
    return out, events


def _sent(events):
    return [e for e in events if e["type"] == "tool" and e["name"] == "send"]


def test_approve_callback_is_consulted(tmp_path):
    asked = []

    def approve(question, facts):
        asked.append(facts)
        return True
    out, events = _go(tmp_path, approve)
    assert out.status == "done" and asked and asked[0]["tool"] == "send"
    assert _sent(events) and _sent(events)[0]["ok"]


def test_default_refuses_everything_that_asks(tmp_path):
    out, events = _go(tmp_path, None)
    assert _sent(events) and not _sent(events)[0]["ok"]


def test_refusing_callback_refuses(tmp_path):
    out, events = _go(tmp_path, lambda q, f: False)
    assert not _sent(events)[0]["ok"]


def test_device_lists_tools(tmp_path, monkeypatch):
    from cuse import mcp_device
    registry.load()
    monkeypatch.setattr(mcp_device, "_com_thread", lambda: None)
    d = sdk.device(root=tmp_path)
    try:
        names = d.tools()
        assert isinstance(names, list) and names == sorted(names)
        assert not d.call("no_such_tool", {}).ok
    finally:
        d.close()
