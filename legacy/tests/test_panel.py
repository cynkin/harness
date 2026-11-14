"""agent/panel: the window always on screen, and policy.toml's [approval].

The server runs headless here (no window): a run's events reach it, the person's
answers come back, and nothing without the token gets in.
"""
import json
import threading
import time

import pytest
import requests

from agent import commands, config, loop, panel, policy, surface, usage
from legacy.agent_engine import engine_graph
from agent.panel.server import Hub, serve


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """A panel server on a free port, and this process connected to it."""
    h = Hub("t0ken")
    server = serve(h)
    info = tmp_path / "panel.json"
    info.write_text(json.dumps({"url": f"http://127.0.0.1:{server.server_port}", "token": "t0ken"}))
    monkeypatch.setattr(panel, "INFO", info)
    monkeypatch.setattr(config, "UNATTENDED", False)
    monkeypatch.setenv("CUSE_PANEL", "1")
    assert panel.connect(start=False)
    yield h
    panel._gone()
    panel._depth[0] = 0
    server.shutdown()


def kinds_seen(h, kind, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        found = [e for e in h.since(0) if e["kind"] == kind]
        if found:
            return found
        time.sleep(0.05)
    return []


def test_a_runs_events_reach_the_panel_and_only_the_outer_run_resets_it(hub):
    assert panel.begin("find the weather", "plan", max_steps=20)
    assert not panel.begin("a step of the plan", "screen")      # a plan's step: not a new run
    panel.now("CLICK", '"Search"')
    panel.plan(["app: open Edge", "read: the weather"], 1)
    usage.add("deepseek", {"prompt_tokens": 100, "completion_tokens": 20})
    panel.end(False, True, "step done")                         # the inner run: no end event
    panel.answer("21 degrees")
    panel.end(True, True, "all 2 steps of the plan done")
    run = kinds_seen(hub, "run")
    assert [r["goal"] for r in run] == ["find the weather"]
    assert kinds_seen(hub, "now")[0]["action"] == "CLICK"
    assert kinds_seen(hub, "plan")[0]["at"] == 1
    assert kinds_seen(hub, "stats")[-1]["tokens"]["hosted"] == 120
    ends = kinds_seen(hub, "end")
    assert len(ends) == 1 and ends[0]["answer"] == "21 degrees" and ends[0]["claimed"]


def test_a_question_is_answered_in_the_panel(hub):
    def person():
        asked = kinds_seen(hub, "ask")[0]
        hub.reply(asked["id"], True, remember=True)
    threading.Thread(target=person).start()
    request = {"kind": "approval", "reason": "RISKY", "verb": "click", "arg": "Place order"}
    assert panel.put(request) is True
    asked = kinds_seen(hub, "ask")[0]["request"]
    assert asked["category"] == "purchase" and asked["mode"] == "ask"
    assert panel.remembers(request)                 # "don't ask again", for this run


def test_no_answer_in_time_is_timed_out_and_no_panel_is_nobody(hub):
    started = time.time()
    got = panel.put({"kind": "approval", "reason": "LAUNCH", "verb": "launch", "arg": "Chrome"}, timeout=0.5)
    assert got is panel.TIMED_OUT and time.time() - started < 3
    assert kinds_seen(hub, "answered")[0]["auto"]
    edge = __import__("agent.panel.edge", fromlist=["state_of"])
    assert edge.state_of({"kind": "ask"}, "working", True) == ("waiting", True)
    assert edge.state_of({"kind": "answered"}, "waiting", True) == ("working", True)
    assert edge.state_of({"kind": "end"}, "working", True) == (None, False)
    panel._gone()
    panel.INFO.unlink()                             # the panel was closed
    assert panel.put({"kind": "question", "question": "which?"}) is panel.NOBODY


def test_a_typed_password_is_handed_over_once_and_never_shown(hub):
    def person():
        hub.reply(kinds_seen(hub, "ask")[0]["id"], "hunter2")
    threading.Thread(target=person).start()
    assert panel.put({"kind": "secret", "question": "password?"}) == "hunter2"
    assert "hunter2" not in json.dumps(hub.since(0))
    assert not hub.asks


def test_the_stop_reaches_the_run(hub):
    panel.begin("goal", "screen")
    assert kinds_seen(hub, "run")                   # a new run clears the last one's Stop
    hub.stop = True
    end = time.time() + 3
    while not panel.stopped() and time.time() < end:
        time.sleep(0.05)
    assert panel.stopped()                          # primitives.stop_asked() reads this (conftest stubs it)
    panel.end(True, False, "stopped")


def test_the_runs_token_cannot_answer_for_the_person(tmp_path):
    """A shell command can read runs/panel.json; with its token it still cannot say yes."""
    h = Hub("run-token", page_token="page-token")
    server = serve(h)
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        h.ask("q1", {"kind": "approval", "verb": "click", "arg": "Place order"})
        say = lambda token, route, body: requests.post(url + route, json=body, timeout=2,
                                                       headers={"X-Cuse-Token": token}).status_code
        assert say("run-token", "/reply", {"id": "q1", "answer": True}) == 403
        assert say("run-token", "/stop", {}) == 403
        assert say("run-token", "/policy", {"kind": "purchase", "mode": "allow"}) == 403
        assert say("run-token", "/cancel", {"id": "q1", "note": "yes"}) == 200
        assert h.answer("q1", 0) == {"answered": True, "answer": None, "remember": False, "auto": True}
        h.ask("q2", {"kind": "approval"})
        assert say("page-token", "/reply", {"id": "q2", "answer": True}) == 200
        assert h.answer("q2", 0)["answer"] is True
    finally:
        server.shutdown()


def test_nothing_gets_in_without_the_token(hub):
    url = json.loads(panel.INFO.read_text())["url"]
    assert requests.post(url + "/reply", json={"id": "x", "answer": True}, timeout=2).status_code == 403
    assert requests.get(url + "/snapshot", timeout=2).status_code == 403
    assert requests.get(url + "/", timeout=2).status_code == 200          # the page itself is not secret


def test_the_terminal_lines_go_to_the_log(hub, capsys):
    tee = panel._Tee(__import__("sys").stdout)
    tee.write("\x1b[32mDONE\x1b[0m: all done\npart")
    assert [e["text"] for e in kinds_seen(hub, "log")] == ["DONE: all done"]


def test_the_fronts_ask_the_panel_first(monkeypatch):
    monkeypatch.setattr(config, "UNATTENDED", False)
    asked = []
    monkeypatch.setattr(panel, "put", lambda r, timeout=None: asked.append(r) or "report.pdf")
    got = engine_graph._choose({"kind": "choice", "question": "which?", "options": ["report.pdf", "b"]})
    assert got == "report.pdf" and asked
    monkeypatch.setattr(panel, "put", lambda r, timeout=None: panel.TIMED_OUT)
    assert engine_graph._approve({"kind": "approval", "reason": "LAUNCH", "verb": "launch", "arg": "Edge",
                                  "yes_after": 1}) is True


# ----------------------------------------------------------- [approval]

def load(tmp_path, text):
    f = tmp_path / "policy.toml"
    f.write_text(text, encoding="utf-8")
    return policy.load(f), f


def test_a_kind_allowed_asks_nothing_and_one_blocked_is_never_offered(tmp_path, monkeypatch):
    got, _ = load(tmp_path, '[approval]\npurchase = "allow"\ndelete = "block"\nmessage = "ask"\n')
    assert "buy" not in got["words"]["ask"] and "send" in got["words"]["ask"]
    assert "send" not in got["words"]["goal_can_allow"]                 # "ask": the goal is no yes
    monkeypatch.setattr(policy, "POLICY", got)
    rule = policy.rule_for({"kind": "click"}, "Delete account")
    assert rule["action"] == "deny" and "block" in rule["why"]
    assert policy.rule_for({"kind": "click"}, "Buy now") is None


def test_every_kind_allowed_matches_no_word(tmp_path, monkeypatch):
    got, _ = load(tmp_path, "[approval]\n" + "".join(f'{k} = "allow"\n' for k in policy.WORD_KINDS))
    monkeypatch.setattr(policy, "POLICY", got)
    assert got["words"]["ask"] == [] and not policy.words("ask").search("send delete buy anything")


def test_the_panel_edits_the_file_and_keeps_its_comments(tmp_path, monkeypatch):
    _, f = load(tmp_path, '# mine\n[approval]\npurchase = "ask"   # buy, pay\n\n[apps]\n'
                          'ask_before_opening = [\n  "whatsapp",\n  "settings",\n]\n')
    monkeypatch.setattr(policy, "POLICY", policy.load(f))
    policy.set_mode("purchase", "block", f)
    policy.set_mode("risky_apps", "allow", f)
    policy.set_apps(["WhatsApp", "outlook", "outlook"], f)
    text = f.read_text(encoding="utf-8")
    assert '# mine' in text and 'purchase = "block"   # buy, pay' in text and 'risky_apps = "allow"' in text
    assert 'ask_before_opening = ["whatsapp", "outlook"]' in text
    again = policy.load(f)
    assert again["approval"]["purchase"] == "block" and again["apps"]["ask_before_opening"] == ["whatsapp", "outlook"]
    with pytest.raises(ValueError):
        policy.set_mode("purchase", "maybe", f)


def test_launching_apps_follows_the_approval_modes(monkeypatch):
    monkeypatch.setitem(policy.POLICY, "approval", {**policy.POLICY["approval"], "risky_apps": "allow"})
    assert surface.ask_before_opening("WhatsApp") is None                # "not risky today"
    monkeypatch.setitem(policy.POLICY, "approval", {**policy.POLICY["approval"], "apps": "ask"})
    assert surface.ask_before_opening("Notepad")
    monkeypatch.setitem(policy.POLICY, "approval", {**policy.POLICY["approval"], "risky_apps": "block"})
    assert surface.launch_blocked("WhatsApp") and not surface.launch_blocked("Notepad")


@pytest.mark.parametrize("mode, goal, verdict", [
    ("ask", "delete the old logs", "ask"),          # the default: asked, whatever the goal says
    ("goal", "delete the old logs", "run"),
    ("goal", "tidy the logs", "ask"),
    ("allow", "tidy the logs", "run"),
    ("block", "delete the old logs", "refuse"),
])
def test_shell_deletes_follow_the_delete_mode(monkeypatch, mode, goal, verdict):
    monkeypatch.setitem(policy.POLICY, "approval", {**policy.POLICY["approval"], "delete": mode})
    assert commands.gate("Remove-Item old.log", goal)[0] == verdict


def test_the_defaults_ask_as_before():
    assert commands.gate("Remove-Item old.log", "delete the old logs")[0] == "ask"
    assert commands.gate("Move-Item a.txt Reports", "move a.txt into Reports")[0] == "run"
    assert commands.gate("Move-Item a.txt Reports", "list my files")[0] == "ask"
    assert loop.needs_approval("click", "Place order", goal="buy the book") == "RISKY"
    assert loop.needs_approval("click", "Send", goal="type hi and send it") is None


def test_the_edge_light_runs_on_round_each_corner_on_any_screen(monkeypatch):
    """The owner, 28 Sept: fit any screen and scaling; a light that flows."""
    from agent.panel import edge
    monkeypatch.setattr(edge.Strip, "__init__", lambda self, side, rect, depth, base, way, cls: self.__dict__.update(
        side=side, x=rect[0], y=rect[1], w=rect[2], h=rect[3], depth=depth, base=base, way=way,
        length=rect[2] if side in ("top", "bottom") else rect[3]))
    for screen in [(0, 0, 1920, 1080, 1.0), (1920, -200, 3200, 2000, 1.5), (0, 0, 2560, 1600, 2.0)]:
        x, y, w, h, scale = screen
        strips, period = edge.strips_for(screen, "c")
        top, right, bottom, left = strips
        assert top.depth == int(22 * scale) and (top.x, top.y, top.w) == (x, y, w)
        assert (right.x + right.w, right.h) == (x + w, h) and bottom.y + bottom.h == y + h
        t = 1234.5

        def seen(s, u):                    # the band's strength at pixel u of strip s, after t px
            off = int((s.way * (s.base - t)) % period)
            return edge.band(s.way * (u + off), period)
        # Where one strip ends the next begins: the band is the same on both sides of a corner.
        assert abs(seen(top, w - 1) - seen(right, 0)) < 0.05
        assert abs(seen(right, h - 1) - seen(bottom, w - 1)) < 0.05
        assert abs(seen(bottom, 0) - seen(left, h - 1)) < 0.05
        assert abs(seen(left, 0) - seen(top, 0)) < 0.05


def test_an_edge_bitmap_is_the_size_its_window_shows(monkeypatch):
    from agent.panel import edge
    data = edge.glow(500, 33, "left", (94, 230, 192), lambda u: edge.band(u, 200))
    assert len(data) == 500 * 33 * 4
    data = edge.glow(500, 33, "top", (94, 230, 192), lambda u: 0.5)
    assert len(data) == 500 * 33 * 4 and data[3] > data[-1]        # brightest at the screen's edge


def test_take_over_holds_the_run_until_handed_back(hub):
    """The owner, 29 Sept: take over for a sign-in, then hand back."""
    panel.begin("goal", "screen")
    assert kinds_seen(hub, "run")
    hub.held = True
    end = time.time() + 3
    while not panel.held() and time.time() < end:
        time.sleep(0.05)
    assert panel.held()
    threading.Timer(0.6, lambda: setattr(hub, "held", False)).start()
    started = time.time()
    took = panel.wait_while_held(log=lambda *_: None)
    assert 0.4 < took < 4 and not panel.held() and time.time() - started >= 0.4
    assert panel.wait_while_held(log=lambda *_: None) == 0.0        # not held: no wait
    panel.end(True, True, "done")


def test_a_note_steers_the_run_and_a_new_run_starts_without_them(hub):
    panel.begin("save the report in Documents", "screen")
    assert kinds_seen(hub, "run")
    r = requests.post(f"http://127.0.0.1:{hub_port(hub)}/steer", headers={"X-Cuse-Token": "t0ken"},
                      json={"text": "use the Downloads folder instead"})
    assert r.json()["ok"]
    end = time.time() + 3
    while not panel.notes() and time.time() < end:
        time.sleep(0.05)
    assert panel.notes() == ["use the Downloads folder instead"]
    assert kinds_seen(hub, "note")[0]["text"] == "use the Downloads folder instead"
    panel.end(True, True, "done")
    hub.push({"kind": "run", "goal": "another"})
    assert hub.notes == [] and not hub.held


def hub_port(h):
    return json.loads(panel.INFO.read_text())["url"].rsplit(":", 1)[1]


def test_where_the_run_acts_goes_to_the_corners_and_is_never_kept(hub):
    shown = []
    hub.on_event = shown.append
    panel.target((10.4, 20, 110, 60))
    end = time.time() + 3
    while not shown and time.time() < end:
        time.sleep(0.05)
    assert shown and shown[0]["box"] == [10, 20, 110, 60]
    assert not [e for e in hub.since(0) if e["kind"] == "target"]      # not replayed to the page


def test_the_corners_close_in_on_the_box_at_any_scale():
    from agent.panel import edge
    for scale in (1.0, 1.5, 2.0):
        arm, thick, halo = round(20 * scale), round(3 * scale), round(3 * scale)
        data, size = edge.bracket(arm, thick, halo, (94, 230, 192))
        assert len(data) == size * size * 4
        c = halo + thick / 2
        at = lambda x, y: data[(y * size + x) * 4 + 3]            # alpha
        assert at(int(c), int(c)) == 255 and at(int(c) + arm - 2, int(c)) == 255   # on the L
        assert at(size - 1, size - 1) == 0                        # inside the corner: nothing
        box = (100, 200, 300, 260)
        spots = edge.corners_at(box, 3 * scale, size, c)
        # Each bracket's corner sits 3 px (at 100%) outside the box's own corner.
        assert spots[(False, False)] == (100 - 3 * scale - c, 200 - 3 * scale - c)
        right, top = spots[(True, False)]
        assert right + (size - c) == 300 + 3 * scale and top == 200 - 3 * scale - c
    assert edge.state_of({"kind": "held"}, "working", True) == ("waiting", True)
    assert edge.state_of({"kind": "released"}, "waiting", True) == ("working", True)
    assert edge.scale_at([(0, 0, 1920, 1080, 1.0), (1920, 0, 2560, 1440, 1.5)], (2000, 10, 2100, 50)) == 1.5



def test_the_move_goes_with_where_it_acts(hub):
    shown = []
    hub.on_event = shown.append
    panel.target((10, 20, 110, 60), "click 'Save changes'")
    end = time.time() + 3
    while not shown and time.time() < end:
        time.sleep(0.05)
    assert shown and shown[0]["says"] == "click 'Save changes'"


def test_the_pointer_glides_to_the_control_and_slows_as_it_arrives():
    from agent.panel import edge
    data, (w, h), tip = edge.pointer_image("type 'Ana' into 'Name'", 1.5, (94, 230, 192))
    assert len(data) == w * h * 4 and w > h                       # the caption beside the arrow
    assert data[((tip[1] + 3) * w + tip[0] + 1) * 4 + 3] > 0      # the tip is drawn where it says
    bare, (bw, bh), _ = edge.pointer_image("", 1.0, (94, 230, 192))
    assert bw < w and len(bare) == bw * bh * 4
    long, (lw, _), _ = edge.pointer_image("x" * 200, 1.0, (94, 230, 192))
    assert lw < 1000                                              # cut to CAPTION characters
    start, end = (0, 0), (100, 50)
    assert edge.glide(start, end, 0) == start and edge.glide(start, end, edge.GLIDE) == end
    half = edge.glide(start, end, edge.GLIDE / 2)
    assert half[0] > 50                                           # eased out: past halfway at half time


def test_the_move_in_words_never_shows_a_password():
    from legacy.agent_engine import engine
    assert engine.intent("CLICK", "Save changes", None) == "click 'Save changes'"
    assert engine.intent("TYPE_TEXT", "Name", "Ana") == "type 'Ana' into 'Name'"
    assert engine.intent("TYPE_TEXT", "Password", "hunter2", {"secret": "a password"}) ==         "type your password into 'Password'"
    assert engine.intent("SELECT", "Theme", "Dark") == "choose 'Dark' in 'Theme'"


def test_the_pointers_lead_is_only_for_someone_watching(monkeypatch):
    from legacy.agent_engine import engine
    run = engine.Run.__new__(engine.Run)
    run.page = None
    slept, sent = [], []
    monkeypatch.setattr(engine.time, "sleep", slept.append)
    monkeypatch.setattr(engine, "box_on_screen", lambda page, control: (1, 2, 30, 40))
    monkeypatch.setattr(engine.panel, "target", lambda box, says="": sent.append(says))
    monkeypatch.setattr(engine.panel, "connected", lambda: False)
    run.show_where({"id": "1"}, "click 'OK'")
    assert slept == [] and sent == []
    monkeypatch.setattr(engine.panel, "connected", lambda: True)
    run.show_where({"id": "1"}, "click 'OK'")
    assert sent == ["click 'OK'"] and slept == [engine.config.INTENT_LEAD]

def test_a_panel_older_than_its_code_is_retired_and_started_again(hub, monkeypatch):
    closed = []
    hub.on_window = lambda body: closed.append(body) or True
    info = json.loads(panel.INFO.read_text())
    panel._gone()
    panel.INFO.write_text(json.dumps({**info, "code": 1}))       # started before the code changed
    started = []
    monkeypatch.setattr(panel, "_start_panel", lambda: started.append(1))
    monkeypatch.setattr(panel, "_alive", lambda i: not closed)
    monkeypatch.setattr(panel, "available", lambda: True)
    panel.connect(wait=0.3)
    assert closed == [{"do": "close"}] and started == [1]


def test_jev_is_tried_again_after_a_dropped_connection(monkeypatch):
    from agent import jev
    calls = []

    class Reply:
        ok, status_code, headers = True, 200, {}
    def post(*a, **k):
        calls.append(1)
        raise requests.ConnectionError("reset") if len(calls) < 3 else RuntimeError("answered")
    monkeypatch.setattr(jev._HTTP, "post", post)
    monkeypatch.setattr(jev.time, "sleep", lambda s: None)
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    with pytest.raises(RuntimeError):                  # the third try got through
        jev.ask({}, {})
    assert len(calls) == 3


def test_a_stop_is_for_its_own_run_never_a_later_one(hub):
    # 8 Oct: Stop pressed once on a run; four later runs that only asked their
    # questions in the open panel each stopped at their first one.
    hub.push({"kind": "run", "goal": "first"})
    hub.stop = True
    hub.push({"kind": "end"})
    assert hub.stop is False