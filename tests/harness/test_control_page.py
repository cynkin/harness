"""UC6: a page driven through control (agent/web/control_page.py), with a made-up control. No browser, no window."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import agent.browser
import agent.web.cdp
from agent.web import control_page, everyday, hidden, page_scripts
from agent.web.cdp import CDPError
from agent.web.control_page import ControlPage
from agent.web.page import Page, PageChanged, fingerprint
from cuse import config as config_module
from cuse.config import Config
from cuse.control_client import ControlError
from cuse.tools import browser as tools
from cuse.tools import browser_devtools, browser_sight
from cuse.types import Context

CONTROL = {"id": 3, "guard": "g", "kind": "click", "role": "button", "label": "Save"}
SEEN = {"url": "https://a.test/", "title": "A", "text": "hello", "controls": [dict(CONTROL)], "scrollables": [], "blocks": {}}


class FakeControl:
    """Answers as control does; `answers[action or "action op"]` is the extra data, an exception, or a function of the arguments."""

    def __init__(self, **answers):
        self.answers, self.calls, self.closed = answers, [], 0
        self.state = {"tab": "t1", "opened": ["t1"], "dialog": None}

    def call(self, action, **args):
        self.calls.append((action, args))
        for key in (f"{action} {args.get('op') or args.get('do')}", action):
            if key in self.answers:
                got = self.answers[key]
                break
        else:
            got = {"page_open": {"page": "p1", "ws": "ws://127.0.0.1:1/x", "scripts": page_scripts.digest()},
                   "page_read": {"state": {**SEEN, "controls": [dict(CONTROL)]}, "frames": []}, "page_go": {"done": True},
                   "page_act": {"result": {"ok": True}}}.get(action, {})
        got = got(args) if callable(got) else got
        if isinstance(got, Exception):
            raise got
        return {"ok": True, "data": {**self.state, **got}}

    def close(self):
        self.closed += 1

    def last(self):
        action, args = self.calls[-1]
        return action, {k: v for k, v in args.items() if k != "page"}


@pytest.fixture(autouse=True)
def alone(monkeypatch):
    monkeypatch.setattr(control_page, "_down_until", 0.0)
    monkeypatch.setattr(hidden, "password_facts", lambda: {"os_password_blank": False, "os_password_last_changed": "13"})
    monkeypatch.setattr(everyday, "_connections", {})


def page(**answers):
    client = FakeControl(**answers)
    return ControlPage(client, "https://a.test/", visible=False), client


# ------------------------------------------------ opening

def test_a_throwaway_page_says_who_it_is_for_and_seeds_the_profile():
    _, client = page()
    action, args = client.calls[0]
    assert action == "page_open" and args["browser"] == "throwaway" and args["owner_pid"] == os.getpid()
    assert args["expect_scripts"] == page_scripts.digest()
    assert args["password_facts"] == {"blank": False, "last_changed": "13"}
    assert not {"ws", "visible", "shared"} & set(args)


def test_a_running_browser_is_named_and_gets_no_password_facts():
    client = FakeControl()
    p = ControlPage(client, "https://a.test/", ws="ws://127.0.0.1:9/b", visible=True, shared=True)
    args = client.calls[0][1]
    assert (args["browser"], args["ws"], args["visible"], args["shared"]) == ("running", "ws://127.0.0.1:9/b", True, True)
    assert "password_facts" not in args and "alone" not in args
    assert p.cdp.url == "ws://127.0.0.1:1/x"


@pytest.mark.parametrize("error, ends", [
    (ControlError("not_running", "x", False), None),
    (ControlError("bad_answer", "an older control", None), None),
    (ControlError("unknown_action", "an older control", False), None),
    (ControlError("layer_unavailable", "no seed", False), None),
    (ControlError("conflict", "one at a time", False), hidden.Busy),
    (ControlError("layer_unavailable", "Cannot navigate to invalid URL"), CDPError),
    (ControlError("connection_lost", "x"), CDPError),
])
def test_cuse_does_it_itself_only_when_control_started_nothing(monkeypatch, error, ends):
    client = FakeControl(page_open=error)
    monkeypatch.setattr(control_page, "_client", lambda: client)
    if ends:
        with pytest.raises(ends):
            control_page.open_page("https://a.test/")
    else:
        assert control_page.open_page("https://a.test/") is None
    assert client.closed == 1


def test_a_control_that_is_not_there_is_not_asked_at_every_page(monkeypatch):
    client = FakeControl(page_open=ControlError("not_running", "x", False))
    monkeypatch.setattr(control_page, "_client", lambda: client)
    control_page.open_page("https://a.test/")
    control_page.open_page("https://a.test/")
    assert len(client.calls) == 1


# ------------------------------------------------ reading

def test_a_read_is_the_same_state_and_fingerprint_as_cuses_own():
    p, _ = page()
    state = p.observe()
    assert state["fingerprint"] == fingerprint(SEEN)


def test_frames_are_merged_as_cuse_merges_them():
    inner = {"text": "card", "controls": [{"id": 1, "guard": "f", "kind": "fill", "covered_by": "x"}]}
    p, client = page(page_read={"state": {**SEEN, "controls": [dict(CONTROL)]}, "frames": [{"frame": "F", "state": inner}]})
    state = p.observe()
    assert state["text"] == "hello\ncard"
    assert state["controls"][-1] == {"id": 100_001, "own_id": 1, "guard": "f", "kind": "fill", "frame": "F"}
    assert state["fingerprint"] == fingerprint({k: v for k, v in state.items() if k != "fingerprint"})
    p.act(state["controls"][-1], text="4111")
    assert client.last() == ("page_act", {"do": "use", "id": 1, "guard": "f", "kind": "fill", "frame": "F", "text": "4111"})


def test_the_pages_own_dialog_is_read_as_controls_and_answered():
    p, client = page()
    p.observe()
    client.state["dialog"] = {"type": "prompt", "message": "Name?"}
    client.answers["page_read"] = {"state": None, "frames": []}
    state = p.observe()
    assert [c["id"] for c in state["controls"]] == ["dialog:text", "dialog:ok", "dialog:cancel"] and state["title"] == "A"
    n = len(client.calls)
    assert p.act(state["controls"][0], text="Ada") == (True, {"value": "Ada"}) and len(client.calls) == n     # kept until OK
    client.state["dialog"] = None
    assert p.act(state["controls"][1])[0]
    assert client.last() == ("page_act", {"do": "dialog", "accept": True, "text": "Ada"}) and p.dialog() is None


# ------------------------------------------------ input

@pytest.mark.parametrize("control, how, sent", [
    ({}, {}, {}),
    ({"kind": "fill"}, {"text": ""}, {"kind": "fill", "text": ""}),
    ({"kind": "fill", "format": "date"}, {"text": "2026-12-23"}, {"kind": "fill", "text": "2026-12-23", "set": True}),
    ({"kind": "select"}, {"option": {"value": "in", "label": "India"}}, {"kind": "select", "option": "in"}),
])
def test_an_act_names_the_control_as_it_was_read(control, how, sent):
    p, client = page()
    assert p.act({**CONTROL, **control}, **how) == (True, {"ok": True})
    assert client.last() == ("page_act", {"do": "use", "id": 3, "guard": "g", "kind": "click", **sent})


def test_a_refusal_says_why():
    p, _ = page(page_act={"result": {"ok": False, "why": "covered", "by": "a banner"}})
    assert p.act(CONTROL) == (False, {"ok": False, "why": "covered", "by": "a banner"})
    assert p.gesture(CONTROL, "double")[0] is False


def test_gestures_scrolls_and_keys():
    p, client = page()
    p.gesture(CONTROL, "drag", {**CONTROL, "id": 4})
    assert client.last() == ("page_act", {"do": "drag", "id": 3, "guard": "g", "to": {"id": 4, "guard": "g"}})
    p.key("Enter")
    assert client.last() == ("page_act", {"do": "keys", "keys": "enter"})
    assert p.scroll_in("7", "end") is True
    assert client.last() == ("page_act", {"do": "scroll", "panel": 7, "way": "end"})


def test_fields_that_did_not_keep_the_text_come_back_not_ok():
    p, client = page(page_act={"results": [{"ok": True, "value": "a"}, {"ok": True, "value": "cut"}]})
    pairs = [({**CONTROL, "id": n}, t) for n, t in ((1, "a"), (2, "bb"), (3, "c"))]
    assert [ok for ok, _ in p.fill_many(pairs)] == [True, False, False]
    n = len(client.calls)
    assert p.fill_many([]) == [] and len(client.calls) == n


def test_an_input_whose_answer_was_lost_is_not_sent_again():
    p, client = page(page_act=ControlError("connection_lost", "it may have been done"))
    ctx = Context(goal="", session=None, workdir=Path("."), config=Config())
    ctx.state["browser_seen"] = SEEN
    with pytest.raises(CDPError):
        tools._perform(ctx, p, lambda: p.act(CONTROL))
    assert [a for a, _ in client.calls].count("page_act") == 1


def test_a_press_that_opened_a_dialog_meanwhile_counts_as_done():
    p, client = page(page_act=ControlError("page_changed", "the page's own dialog is open"))
    client.state["dialog"] = {"type": "alert", "message": "Saved"}
    ctx = Context(goal="", session=None, workdir=Path("."), config=Config())
    assert tools._perform(ctx, p, lambda: p.act(CONTROL)) == (True, {"dialog": "Saved"})
    assert [a for a, _ in client.calls].count("page_act") == 1


def test_a_page_that_changed_is_page_changed():
    p, _ = page(page_script=ControlError("page_changed", "gone"))
    with pytest.raises(PageChanged):
        p.evaluate("1")


# ------------------------------------------------ tabs, the log, the pointer

def test_the_runs_list_of_tabs_stays_the_same_list_and_a_new_tab_has_its_own_log():
    p, client = page()
    kept, before = p.opened, p.session
    client.state.update(tab="t2", opened=["t1", "t2"])
    assert p.follow_new_tab() and p.target == "t2" and kept == ["t1", "t2"] and kept is p.opened
    assert p.session != before
    before = p.session
    p.switch_tab("t2")                      # attached again: control's log is off in the new session
    assert p.session != before
    p.close()
    assert kept == [] and client.calls[-1][0] == "page_close" and client.closed == 1


def test_a_page_closes_its_session_even_when_control_is_gone():
    p, client = page(page_close=ControlError("not_running", "x", False))
    p.close()
    assert client.closed == 1


def test_the_developer_tools_read_controls_log():
    log = [{"method": "Runtime.consoleAPICalled", "params": {"type": "log", "args": [{"type": "string", "value": "hi there"}], "timestamp": 1}}]
    p, client = page(**{"page_look log": {"value": log}, "page_script": {"value": 0}})
    ctx = Context(goal="", session=None, workdir=Path("."), config=Config())
    ctx.state["browser"] = p
    from cuse.tools.registry import get
    assert "Capture is on" in get("browser_devtools").run({"action": "console"}, ctx).text
    assert "hi there" in get("browser_devtools").run({"action": "console"}, ctx).text
    assert browser_devtools._events(p) == log


def test_pointing_at_a_place_is_the_same_raw_events():
    p, client = page()
    for a in (("mouseMoved", 1, 2), ("mousePressed", 1, 2), ("mouseMoved", 3, 4, True), ("mouseReleased", 3, 4)):
        browser_sight._mouse(p, *a)
    assert [{k: v for k, v in a.items() if k != "page"} for _, a in client.calls[1:]] == [
        {"do": "mouse", "event": "move", "x": 1, "y": 2, "count": 1, "held": False},
        {"do": "mouse", "event": "press", "x": 1, "y": 2, "count": 1, "held": False},
        {"do": "mouse", "event": "move", "x": 3, "y": 4, "count": 1, "held": True},
        {"do": "mouse", "event": "release", "x": 3, "y": 4, "count": 1, "held": False}]


def test_a_raw_call_control_does_not_know_is_refused_not_dropped():
    p, _ = page()
    with pytest.raises(CDPError):
        p.call("Input.insertText", text="x")
    with pytest.raises(CDPError):
        p.cdp.call("Storage.getCookies")


def test_the_frames_addresses_for_the_sign_in_check():
    p, _ = page(**{"page_go tabs": {"done": True, "tabs": [{"id": "t1", "title": "A", "url": "u", "here": True, "ours": True}]},
                   "page_look frames": {"value": [{"frame": "F", "url": "https://bank.test/"}]}})
    rows = {r["targetId"]: r for r in p.cdp.call("Target.getTargets")["targetInfos"]}
    assert rows["F"]["url"] == "https://bank.test/" and rows["t1"]["type"] == "page"


def test_the_pointer_costs_nothing_when_off_and_never_stops_a_step():
    p, client = page()
    p.set_pointer("on")
    p.point_step("x")
    assert p.pointer is None and len(client.calls) == 1
    shown = ControlPage(FakeControl(page_look=ControlError("layer_unavailable", "x")), "u", ws="ws://127.0.0.1:1/", visible=True)
    shown.set_pointer("fast")
    shown.point_step("Clicking")
    with shown.pointer_hidden():
        pass
    assert shown.pointer == "fast"


def test_nothing_of_page_reaches_the_browser_another_way():
    """Every method of Page that uses its own CDP connection is replaced, or goes through call(), which refuses what it does not know."""
    import inspect
    own = {n for n, f in vars(Page).items() if inspect.isfunction(f) and ("self.cdp" in inspect.getsource(f) or "_pointer" in inspect.getsource(f))}
    private = {"_cross_origin_frames", "_frame_session", "_frame_run", "_frame_origin", "_act_in_frame", "_pointer_install", "_pointer_eval", "_pointer",
               "_pointer_at"}               # used by replaced methods only
    assert own - private <= set(vars(ControlPage)), own - private - set(vars(ControlPage))


# ------------------------------------------------ the switch

def _ctx(**browser):
    config = Config()
    config.browser = browser
    return Context(goal="", session=None, workdir=Path("."), config=config)


@pytest.fixture
def world(monkeypatch):
    """No browser can start: cuse's own ways are recorded instead."""
    import contextlib
    used = []

    class Own(Page):
        def __init__(self, cdp, url, visible=True, shared=False, **k):
            used.append("cuse")
            self.visible, self.opened, self.session, self.cdp, self.target = visible, ["x"], None, cdp, "x"

        def close(self, keep=None):
            pass
    monkeypatch.setattr(tools, "Page", Own)
    monkeypatch.setattr(agent.browser, "is_set_up", lambda name: True)
    monkeypatch.setattr(agent.browser, "start", lambda *a, **k: "ws://127.0.0.1:5/own")
    monkeypatch.setattr(agent.browser, "find", lambda *a, **k: "chrome.exe")
    monkeypatch.setattr(agent.web.cdp, "CDP", lambda ws, **k: object())
    monkeypatch.setattr(hidden, "browser", lambda *a, **k: contextlib.nullcontext(object()))
    monkeypatch.setattr(hidden, "isolated", lambda *a, **k: contextlib.nullcontext(object()))
    client = FakeControl()
    monkeypatch.setattr(control_page, "_client", lambda: client)
    return used, client


@pytest.mark.parametrize("use", ["own", "headless"])
def test_cuse_drives_unless_the_switch_says_control(world, use):
    used, client = world
    tools._open_link(_ctx(use=use), "https://a.test/")
    assert used == ["cuse"] and client.calls == []


@pytest.mark.parametrize("use, args", [("own", {"browser": "running", "ws": "ws://127.0.0.1:5/own", "visible": True}), ("headless", {"browser": "throwaway", "alone": False})])
def test_with_the_switch_control_drives(world, use, args):
    used, client = world
    ctx = _ctx(use=use, drives="control")
    p = tools._open_link(ctx, "https://a.test/")
    assert used == [] and isinstance(p, ControlPage) and args.items() <= client.calls[0][1].items()
    assert ctx.state["browser_opened"] is p.opened
    tools.close(ctx)
    assert client.calls[-1][0] == "page_close"


def test_the_isolated_browser_is_one_at_a_time(world):
    used, client = world
    p = tools._open_isolated(_ctx(drives="control"), "https://a.test/")
    assert isinstance(p, ControlPage) and client.calls[0][1]["alone"] is True
    client.answers["page_open"] = ControlError("conflict", "one at a time", False)
    with pytest.raises(hidden.Busy):
        tools._open_isolated(_ctx(drives="control"), "https://a.test/")
    assert used == []


@pytest.mark.parametrize("use", ["own", "headless"])
def test_without_control_cuse_does_it(world, use):
    used, client = world
    client.answers["page_open"] = ControlError("not_running", "x", False)
    tools._open_link(_ctx(use=use, drives="control"), "https://a.test/")
    assert used == ["cuse"]


def test_a_project_file_cannot_set_it(tmp_path):
    (tmp_path / "home.toml").write_text("", encoding="utf-8")
    (tmp_path / ".cuse").mkdir()
    (tmp_path / ".cuse" / "cuse.toml").write_text('[browser]\ndrives = "control"\n', encoding="utf-8")
    cfg = config_module.load(tmp_path / "home.toml", workdir=tmp_path)
    assert "drives" not in cfg.browser and any("browser" in i for i in cfg.ignored)


# ------------------------------------------------ the person's own Chrome

@pytest.fixture
def chrome(world, monkeypatch):
    """The person's Chrome with its debugging box ticked; `asked` is every time a question could show, `up` whether one is left on screen."""
    used, client = world
    asked, up = [], []

    class Watching:
        def set(self):
            asked.append("done")
    monkeypatch.setattr(everyday, "endpoint", lambda *a, **k: "ws://127.0.0.1:7/theirs")
    monkeypatch.setattr(everyday, "_watch_prompt", lambda *a: asked.append("watch") or Watching())
    monkeypatch.setattr(everyday, "prompt_open", lambda b: up[-1] if up else None)
    monkeypatch.setattr(everyday, "connect", lambda b, **k: asked.append("cuse") or object())
    monkeypatch.setattr(tools, "_extension_link", lambda *a: None)
    client.answers["page_connect"] = lambda a: {"connected": a["ask"]}
    return used, client, asked, up


def test_the_question_is_watched_only_while_control_connects(chrome):
    used, client, asked, _ = chrome
    ctx = _ctx(use="everyday", drives="control")
    p = tools._open_link(ctx, "https://a.test/")
    assert isinstance(p, ControlPage) and used == [] and asked == ["watch", "done"] and ctx.state["browser_route"] == "cdp"
    assert [a for a, _ in client.calls][:3] == ["page_connect", "page_connect", "page_open"]
    assert client.calls[2][1]["shared"] is True
    client.answers["page_connect"] = {"connected": True}            # it is in already: nobody is asked again
    tools._open_link(ctx, "https://a.test/")
    assert asked == ["watch", "done"]


def test_a_refusal_is_not_asked_again_by_either(chrome):
    used, client, asked, _ = chrome

    def no(a):
        if a["ask"]:
            raise ControlError("layer_unavailable", "nobody allowed it", False)
        return {"connected": False}
    client.answers["page_connect"] = no
    for _ in range(2):
        with pytest.raises(RuntimeError, match="lets cuse in neither way"):
            tools._open_link(_ctx(use="everyday", drives="control"), "https://a.test/")
    assert asked == ["watch", "done"] and used == []


def test_a_control_that_cannot_leaves_it_to_cuse_with_nobody_asked(chrome):
    used, client, asked, _ = chrome
    client.answers["page_connect"] = ControlError("layer_unavailable", "other scripts", False)
    tools._open_link(_ctx(use="everyday", drives="control"), "https://a.test/")
    assert used == ["cuse"] and asked == ["cuse"]


# ------------------------------------------------ the scripts

def test_the_copy_of_the_scripts_is_written_as_hashed(tmp_path):
    subprocess.run([sys.executable, "-m", "agent.web.page_scripts", str(tmp_path)], check=True, capture_output=True,
                   cwd=Path(__file__).resolve().parents[2])
    import hashlib
    assert hashlib.sha256((tmp_path / page_scripts.PLACE).read_bytes()).hexdigest() == page_scripts.digest()


def test_the_password_facts_are_the_two_values_only(tmp_path, monkeypatch):
    monkeypatch.undo()
    donor = tmp_path / "Local State"
    donor.write_text('{"password_manager": {"os_password_blank": false, "os_password_last_changed": "13", "other": 1}}', encoding="utf-8")
    monkeypatch.setattr(hidden, "DONORS", [tmp_path / "none", donor])
    (tmp_path / "new").mkdir()
    assert hidden.seed_profile(tmp_path / "new") is True
    assert (tmp_path / "new" / "Local State").read_text(encoding="utf-8") == '{"password_manager": {"os_password_blank": false, "os_password_last_changed": "13"}}'
    monkeypatch.setattr(hidden, "DONORS", [tmp_path / "none"])
    assert hidden.password_facts() is None and hidden.seed_profile(tmp_path / "new") is False
