"""Unified control, phase 4: a Window's clicks, fills and choices sent through control (agent/native/control_act.py).
control is faked at its client; nothing here looks at a real window or sends input."""
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

HWND = 0x1A2B
OK = {"ok": True, "data": {}}


class Client:
    def __init__(self, *answers):
        self.answers, self.calls, self.closed = list(answers), [], 0

    def another(self):
        return self

    def close(self):
        self.closed += 1

    def call(self, action, **args):
        self.calls.append((action, args))
        got = self.answers.pop(0) if self.answers else OK
        if isinstance(got, Exception):
            raise got
        return got


def error(code, delivered=False, **more):
    from cuse.control_client import ControlError, TargetChanged
    return (TargetChanged if code == "target_changed" else ControlError)(code, f"control says {code}", delivered, {"code": code, **more})


def node(role="Button", name="Save", **facts):
    from agent.native import control_tree
    root = control_tree.build({"elements": [
        {"id": "42.1", "depth": 0, "role": "Window", "box": [0, 0, 800, 600], "name": "Orders", "pid": 7},
        {"id": "42.7", "depth": 1, "role": role, "box": [10, 10, 110, 40], **({"name": name} if name else {}), **facts}]}, HWND)
    root.close()
    return root.GetChildren.__self__._children[0]


@pytest.fixture
def acting(monkeypatch):
    """acting(client) -> a Window that acts through `client`. `win.own` lists what cuse's own code was asked to do."""
    from agent.native import control_act, control_tree, own, window

    def make(client):
        monkeypatch.setattr(control_tree, "_client", client)
        monkeypatch.setattr(control_tree, "_down_until", 0.0)
        monkeypatch.setattr(own, "is_own", lambda hwnd: False)
        monkeypatch.setattr(control_act.own, "is_own", lambda hwnd: False)
        win = window.Window(7, bring_to_front=False, quiet_read=True, patterns_first=True)
        win.background, win.reads, win.acts = True, "control", "control"
        win.own = []
        monkeypatch.setattr(control_tree.Node, "Exists", lambda self, *a: True)
        monkeypatch.setattr(win, "_stale", lambda c, e, r=None: None)
        from contextlib import nullcontext
        monkeypatch.setattr(win, "_front_kept", lambda wait=0.0: nullcontext())
        monkeypatch.setattr(win, "_press_kept", lambda e, r: (win.own.append(("press", r)), (True, {}))[1])
        monkeypatch.setattr(win, "_select_from_list", lambda c, o: (win.own.append(("select", o)), (True, {"value": o}))[1])
        monkeypatch.setattr(win, "_choose_by_message", lambda c, o: None)
        return win
    return make


def press(win, element, role):
    """One decision, as app_click hands it over."""
    win.elements, win._read_as = {1: element}, {}
    return win.act({"id": 1, "kind": "click", "role": role})


def choose(win, element, label):
    win.elements, win._read_as = {1: element}, {}
    return win.act({"id": 1, "kind": "select", "role": "dropdown"}, option={"label": label})


ADDRESS = 'handle:0x1A2B >> rid:"42.7"'


def test_a_button_is_pressed_by_control_as_the_gate_judged_it(acting):
    client = Client()
    win = acting(client)
    assert press(win, node(invokable=True), "button") == (True, {"rung": "pattern"})
    assert client.calls == [("click", {"target": ADDRESS, "mode": "background", "verify": "off", "expect": {
        "window": "0x1A2B", "role": "Button", "name": "Save", "is_password": False}})]
    assert win.own == []


def test_a_button_without_a_name_is_expected_without_one(acting):
    client = Client()
    press(acting(client), node(name="", invokable=True), "button")
    assert client.calls[0][1]["expect"]["name"] == ""


def test_something_closed_is_opened_not_invoked(acting):
    client = Client()
    press(acting(client), node("MenuItem", "File", invokable=True, expand="collapsed"), "menuitem")
    action, args = client.calls[0]
    assert action == "expand" and args["state"] == "expanded"


@pytest.mark.parametrize("role, hwnd, action", [("Button", 99, "click"), ("SplitButton", 99, "click"), ("SplitButton", 0, "expand"), ("MenuItem", 99, "expand")])
def test_a_split_button_with_a_window_of_its_own_is_pressed_not_opened(acting, role, hwnd, action):
    """The Open of Windows' file dialog says it is collapsed; opening it shows its menu and opens no file (live, 23 Dec)."""
    client = Client()
    press(acting(client), node(role, "Open", invokable=True, expand="collapsed", **({"hwnd": hwnd} if hwnd else {})), "button")
    assert client.calls[0][0] == action


@pytest.mark.parametrize("role, facts", [
    ("Button", {}),                                             # no pattern: a posted click is cuse's own
    ("ListItem", {"selected": False, "invokable": True}),       # control would invoke it, cuse selects it
])
def test_what_control_would_press_otherwise_stays_cuses(acting, role, facts):
    client = Client()
    win = acting(client)
    press(win, node(role, **facts), "listitem" if role == "ListItem" else "button")
    assert client.calls == [] and len(win.own) == 1


def test_a_changed_target_is_stale_and_never_pressed_another_way(acting):
    win = acting(Client(error("target_changed")))
    ok, detail = press(win, node(invokable=True), "button")
    assert not ok and detail["why"] == "stale" and win.own == []


@pytest.mark.parametrize("code", ["not_running", "unknown_action", "needs_takeover", "layer_unavailable", "invalid_args"])
def test_when_control_sent_nothing_and_cannot_cuse_does_it(acting, code):
    win = acting(Client(error(code)))
    assert press(win, node(invokable=True), "button")[0]
    assert win.own == [("press", "button")] and win.control_why == code


@pytest.mark.parametrize("code, delivered", [("timeout", True), ("unverified", True), ("connection_lost", None), ("bad_answer", None)])
def test_a_press_that_may_have_arrived_is_never_repeated(acting, code, delivered):
    win = acting(Client(error(code, delivered)))
    ok, detail = press(win, node(invokable=True), "button")
    assert ok and detail["waiting"] and win.own == []


@pytest.mark.parametrize("code", ["killed", "interrupted", "policy_denied"])
def test_a_stop_is_not_gone_round(acting, code):
    win = acting(Client(error(code)))
    ok, detail = press(win, node(invokable=True), "button")
    assert not ok and code in detail["why"] and win.own == []


@pytest.mark.parametrize("code, says", [("not_found", "no longer there"), ("element_disabled", "not enabled")])
def test_a_control_that_is_gone_or_disabled_says_so(acting, code, says):
    ok, detail = press(acting(Client(error(code))), node(invokable=True), "button")
    assert not ok and says in detail["why"]


def test_cuses_own_window_is_never_sent_to_control(acting, monkeypatch):
    from agent.native import control_act, own
    client = Client()
    win = acting(client)
    monkeypatch.setattr(control_act.own, "is_own", lambda hwnd: True)
    with pytest.raises(own.OwnWindow):
        press(win, node(invokable=True), "button")
    assert client.calls == []


@pytest.mark.parametrize("acts, background", [("python", True), ("control", False)])
def test_cuse_acts_itself_by_default_and_in_front(acting, acts, background):
    client = Client()
    win = acting(client)
    win.acts, win.background = acts, background
    press(win, node(invokable=True), "button")
    assert client.calls == [] and len(win.own) == 1


# ---------------------------------------------------------------- filling

def test_a_field_is_filled_by_control_whatever_its_name_is_now(acting):
    client = Client()
    win = acting(client)
    assert win.control_fill(node("Edit", "Total", value="1"), "12") == (True, {"value": "12", "rung": "pattern"})
    action, args = client.calls[0]
    assert action == "type" and args["text"] == "12" and args["clear"] is True
    assert args["expect"] == {"window": "0x1A2B", "role": "Edit", "is_password": False}      # its name may follow its value


def test_a_field_that_became_a_password_box_is_refused(acting):
    ok, detail = acting(Client(error("target_changed"))).control_fill(node("Edit", "Code"), "12")
    assert not ok and detail["why"] == "stale"


def test_filling_again_does_no_harm_so_cuse_may_go_on(acting):
    assert acting(Client(error("unverified", True))).control_fill(node("Edit", "Total"), "12") is None


@pytest.mark.parametrize("answer, held, typed", [(OK, "1", False), ("unverified", "1", True)])
def test_a_field_control_could_not_fill_gets_the_keyboard(acting, monkeypatch, answer, held, typed):
    from cuse.tools import app
    field, real = node("Edit", "Total", value="1"), []
    win = acting(Client(answer if answer is OK else error(answer, True)))
    monkeypatch.setattr(win, "_element", lambda c: (field, {}))
    monkeypatch.setattr(win, "_stale", lambda c, e, r=None: None)
    monkeypatch.setattr(app, "_in_browser", lambda e: False)
    reads = iter(["1"])
    monkeypatch.setattr(app, "_read_field", lambda e: next(reads, held))
    monkeypatch.setattr(app, "_lim", lambda key, value: 0)
    monkeypatch.setattr(win, "_set_text", lambda e, t: False)
    monkeypatch.setattr(app, "_value_pattern", lambda e: None)
    monkeypatch.setattr(app, "_type_real", lambda w, e, t: real.append(t))
    ok, detail = app._fill_field(win, {"sid": 1, "kind": "fill"}, "12")
    assert ok and (real == ["12"]) is typed
    assert detail["rung"] == ("real" if typed else "pattern")


def test_a_field_in_a_web_page_is_never_filled_through_control(acting, monkeypatch):
    """It is typed at the keyboard, by cuse's own ways to fill a page's field."""
    from cuse.tools import app
    client, field, real = Client(), node("Edit", "Total"), []
    win = acting(client)
    monkeypatch.setattr(win, "_element", lambda c: (field, {}))
    monkeypatch.setattr(app, "_in_browser", lambda e: e is field)
    held = iter([""])
    monkeypatch.setattr(app, "_read_field", lambda e: next(held, "12"))
    monkeypatch.setattr(app, "_type_real", lambda w, e, t: real.append(t))
    ok, detail = app._fill_field(win, {"sid": 1, "kind": "fill"}, "12")
    assert ok and detail["rung"] == "real" and real == ["12"] and client.calls == []


# ---------------------------------------------------------------- choosing

def test_an_option_is_chosen_by_control(acting):
    client = Client()
    win = acting(client)
    assert choose(win, node("ComboBox", "Size", value="S", expand="collapsed"), "M") == (True, {"value": "M", "rung": "pattern"})
    assert client.calls[0][0] == "select" and client.calls[0][1]["item"] == "M" and win.own == []


def test_a_missing_option_names_the_ones_there(acting):
    win = acting(Client(error("not_found", True, candidates=["S", "L"])))
    ok, detail = choose(win, node("ComboBox", "Size", expand="collapsed"), "M")
    assert not ok and detail["options"] == ["S", "L"] and win.own == []


def test_a_choice_that_is_not_sure_is_made_cuses_way(acting):
    win = acting(Client(error("unverified", True)))
    assert choose(win, node("ComboBox", "Size", expand="collapsed"), "M")[0]
    assert win.own == [("select", "M")]


def test_what_control_does_is_not_looked_up_by_cuse_too(acting, monkeypatch):
    """A lookup goes through the whole window (44 ms on a small form), and control's `expect` is the same check."""
    from agent.native import control_tree
    win = acting(Client())
    for name in ("_find", "Exists"):
        monkeypatch.setattr(control_tree.Node, name, lambda self, *a: pytest.fail("looked up"))
    monkeypatch.setattr(win, "_stale", lambda *a: pytest.fail("looked up"))
    assert press(win, node(invokable=True), "button")[0]
    assert choose(win, node("ComboBox", "Size", expand="collapsed"), "M")[0]
    assert win.control_fill(node("Edit", "Total"), "12")[0]


# ---------------------------------------------------------------- the switch

def test_the_setting_chooses_who_acts(monkeypatch):
    from cuse import schema
    from cuse.tools import app
    assert schema.TABLES["desktop"]["acts"][1] == ("python", "control")
    monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(window=lambda hwnd: SimpleNamespace(reads="", acts="", own_desktop=hwnd == 2)))

    def ctx(**desktop):
        return SimpleNamespace(state={}, config=SimpleNamespace(desktop=desktop, manifest=None))
    assert app._surface(ctx(), 1).acts == "python"
    assert app._surface(ctx(reads="control"), 1).acts == "python"
    assert app._surface(ctx(reads="control", acts="control"), 1).acts == "control"
    assert app._surface(ctx(reads="control", acts="control"), 2).acts == "python"


def test_a_projects_own_file_cannot_switch_it(tmp_path):
    from cuse import config
    (tmp_path / ".cuse").mkdir()
    (tmp_path / ".cuse" / "cuse.toml").write_text('[desktop]\nacts = "control"\n', encoding="utf-8")
    assert (config.load(workdir=tmp_path).desktop or {}).get("acts") != "control"


# ---------------------------------------------------------------- keys and typing (part 2)

FIELD = 0x2C2C          # the child window that has the keyboard
FIELD_ADDRESS = f'handle:0x{HWND:X} >> rid:"42.{FIELD}"'


@pytest.fixture
def posting(acting, monkeypatch):
    """posting(client) -> a Window whose keyboard focus is in FIELD. `win.own` lists what cuse posted itself."""
    from agent.native import control_act
    from cuse.tools import app

    def make(client, root=HWND):
        win = acting(client)
        monkeypatch.setattr(control_act.ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(GetAncestor=lambda h, how: root)))
        monkeypatch.setattr(win, "_focus", lambda hwnd: FIELD)
        monkeypatch.setattr(app, "DESKTOP", SimpleNamespace(root_owner=lambda h: h))
        monkeypatch.setattr(app, "_post_key", lambda h, vk: win.own.append(("key", h, vk)))
        monkeypatch.setattr(app, "_post_chars_to", lambda h, text: win.own.append(("text", h, text)))
        monkeypatch.setattr(app, "_real_key", lambda w, combo: win.own.append(("real", combo)))
        monkeypatch.setattr(win, "post_chars", lambda text: win.own.append(("middle", text)) or True)
        return win
    return make


def combo(win, *keys, **more):
    from cuse.tools import app
    return app._press_combo(win, HWND, list(keys), **more)


def test_a_key_goes_to_the_control_with_the_keyboard(posting):
    client = Client()
    win = posting(client)
    assert combo(win, "enter") == "posted" and win.own == []
    assert client.calls == [("key", {"target": FIELD_ADDRESS, "mode": "background", "layer": "posted-input", "verify": "off",
                                     "expect": {"window": "0x1A2B"}, "keys": "enter"})]


def test_typed_text_is_never_sent_to_a_password_box(posting):
    from cuse.tools import app
    client = Client(error("target_changed"))
    win = posting(client)
    with pytest.raises(app.control_act.Stopped, match="changed"):
        app._send_posted(win, FIELD, text="Rent")
    action, args = client.calls[0]
    assert action == "type" and args["text"] == "Rent" and args["expect"] == {"window": "0x1A2B", "is_password": False}
    assert win.own == []


@pytest.mark.parametrize("code", ["not_running", "needs_takeover", "not_found", "invalid_args"])
def test_keys_control_cannot_post_are_posted_by_cuse(posting, code):
    win = posting(Client(error(code)))
    assert combo(win, "tab") == "posted" and win.own == [("key", FIELD, 0x09)]


@pytest.mark.parametrize("delivered", [None, True])
def test_a_key_that_may_have_arrived_is_not_sent_again(posting, delivered):
    win = posting(Client(error("connection_lost", delivered)))
    assert combo(win, "enter") == "message" and win.own == []       # not "posted": app_key repeats only those


@pytest.mark.parametrize("code", ["killed", "interrupted", "policy_denied"])
def test_a_stopped_key_goes_no_other_way(posting, code):
    from cuse.tools import app
    win = posting(Client(error(code)))
    with pytest.raises(app.control_act.Stopped):
        combo(win, "enter")
    assert win.own == []


def test_a_window_with_the_keyboard_itself_stays_cuses(posting):
    client = Client()
    win = posting(client, root=FIELD)       # control would look for the focus again, which may have moved
    assert combo(win, "enter") == "posted" and win.own == [("key", FIELD, 0x0D)] and client.calls == []


def test_a_character_after_a_fill_goes_to_that_field(posting):
    client = Client()
    win = posting(client)
    assert combo(win, "R", field=FIELD) == "posted" and win.own == []
    assert client.calls[0][0] == "type" and client.calls[0][1]["text"] == "R" and client.calls[0][1]["target"] == FIELD_ADDRESS
    combo(win, "7")
    assert win.own == [("middle", "7")]     # Calculator has no field: as before


def test_a_shortcut_is_the_control_that_names_it(posting):
    client = Client()
    win = posting(client)
    win.elements = {1: node(name="Save", invokable=True, shortcut="Ctrl+S")}
    assert combo(win, "ctrl", "s") == "pattern" and win.own == []
    assert client.calls[0][0] == "click" and client.calls[0][1]["target"] == ADDRESS
    assert combo(win, "ctrl", "p") == "real" and win.own == [("real", ["ctrl", "p"])]


def test_a_stopped_shortcut_is_not_pressed_on_the_real_keyboard(posting):
    from cuse.tools import app
    win = posting(Client(error("killed")))
    win.elements = {1: node(name="Save", invokable=True, shortcut="Ctrl+S")}
    with pytest.raises(app.control_act.Stopped):
        combo(win, "ctrl", "s")
    assert win.own == []


def test_with_acts_python_nothing_is_asked_of_control(posting):
    client = Client()
    win = posting(client)
    win.acts = "python"
    assert combo(win, "enter") == combo(win, "R") == "posted"
    assert client.calls == [] and win.own == [("key", FIELD, 0x0D), ("middle", "R")]


@pytest.fixture
def field(posting, monkeypatch):
    """field(own) -> (win, ctx, did): a field just clicked in a window that is behind; `own`: it is a window itself."""
    import contextlib

    from cuse.tools import app
    did = []

    def make(own):
        win = posting(Client())
        ctx = SimpleNamespace(state={})
        app._st(ctx)["just_filled"] = (HWND, {"id": 1})
        monkeypatch.setattr(app, "_own_window", lambda w, c: FIELD if own else 0)
        monkeypatch.setattr(app, "_focus_filled", lambda c, h, w: did.append("focus") or "")
        monkeypatch.setattr(app.primitives, "check_turn", lambda: None)
        monkeypatch.setattr(app.primitives, "wait_for_pause", lambda: did.append("pause"))

        @contextlib.contextmanager
        def kept(wait=0.0):
            did.append("front noted")
            yield
            did.append("front given back")
        monkeypatch.setattr(win, "_front_kept", kept)
        return win, ctx, did
    return make


def test_keys_for_a_field_with_its_own_window_leave_the_front_alone(field):
    from cuse.tools import app
    win, ctx, did = field(own=True)
    with app._keyboard_in_field(ctx, HWND, win, direct=True) as got:
        assert got == ("", FIELD)
    assert did == [] and app._st(ctx)["just_filled"][0] == HWND


@pytest.mark.parametrize("own, direct", [(True, False), (False, True)])
def test_other_keys_have_the_app_in_front_only_while_they_are_sent(field, own, direct):
    from cuse.tools import app
    win, ctx, did = field(own)
    with app._keyboard_in_field(ctx, HWND, win, direct) as got:
        assert got == ("", 0)
        did.append("keys")
    assert did == ["pause", "front noted", "focus", "keys", "front given back"]


def test_the_front_is_given_back_when_the_keys_fail(field):
    import contextlib

    from cuse.tools import app
    win, ctx, did = field(own=False)

    @contextlib.contextmanager
    def kept(wait=0.0):
        try:
            yield
        finally:
            did.append("front given back")
    win._front_kept = kept
    with pytest.raises(ValueError):
        with app._keyboard_in_field(ctx, HWND, win, True):
            raise ValueError
    assert did[-1] == "front given back"


@pytest.mark.parametrize("comes", [True, False])
def test_a_field_whose_focus_comes_a_moment_later_is_waited_for(field, monkeypatch, comes):
    """EventProbe, 23 Dec: right after SetFocus the app was not in front yet, and the typing was refused."""
    from cuse.tools import app
    win, ctx, did = field(own=False)
    looks = []

    def has(w, c):
        looks.append(1)
        return comes and len(looks) > 3
    monkeypatch.setattr(app, "_has_focus", has)
    monkeypatch.setattr(app, "_focus_filled", lambda c, h, w: "[1] fill \"Page\"")
    monkeypatch.setattr(app, "FOCUS_MOVE_WAIT", 0.1)
    with app._keyboard_in_field(ctx, HWND, win, True) as (missed, _):
        assert missed == ("" if comes else "[1] fill \"Page\"")
    assert len(looks) > 3


# ---------------------------------------------------------------- real input as one short takeover (part 3)

@pytest.fixture
def real(acting, monkeypatch):
    """real(client) -> a Window that may borrow the mouse and keyboard. `win.did`: everything in order, control's calls too."""
    from contextlib import contextmanager

    from agent import primitives
    from agent.native import own, window

    def make(client):
        win = acting(client)
        win.did = did = []
        call = client.call

        def noted(action, **args):
            did.append(action)
            return call(action, **args)
        client.call = noted

        @contextmanager
        def kept(wait=0.0):
            yield
            did.append("front given back")
        monkeypatch.setattr(win, "_front_kept", kept)
        monkeypatch.setattr(win, "_front_for_real_input", lambda: did.append("app in front"))
        monkeypatch.setattr(win, "_hit", lambda x, y, front=True: (FIELD, None))
        monkeypatch.setattr(win, "_reach", lambda p: None)
        monkeypatch.setattr(window, "user32", SimpleNamespace(GetForegroundWindow=lambda: HWND, GetAncestor=lambda h, how: HWND))
        monkeypatch.setattr(own, "refuse_keys", lambda: None)
        monkeypatch.setattr(own, "refuse_point", lambda x, y: None)
        spots = iter([(1, 1), (50, 60)])
        for name, does in {"check_unlocked": lambda: None, "check_turn": lambda: None, "screen_locked": lambda: False,
                           "wait_for_pause": lambda: did.append("pause"), "pointer": lambda: next(spots, (50, 60)),
                           "put_pointer": lambda at: did.append(f"pointer back to {at}"),
                           "put_whole": lambda t: False,
                           "type_text": lambda t: did.append(("cuse typed", t))}.items():
            monkeypatch.setattr(primitives, name, does)
        monkeypatch.setattr(primitives, "pyautogui", SimpleNamespace(
            click=lambda *a: did.append("cuse clicked"), press=lambda k: did.append(("cuse pressed", k)),
            hotkey=lambda *k: did.append(("cuse pressed", *k)), scroll=lambda *a: did.append("cuse scrolled")))
        return win
    return make


def test_a_real_click_is_one_short_takeover(real):
    client = Client()
    win = real(client)
    assert win._real_click_at(50, 60) == (True, {})
    assert client.calls == [("click", {"target": {"x": 50, "y": 60}, "expect": {"window": "0x1A2B"}, "mode": "takeover",
                                       "layer": "real-input", "verify": "off"}), ("release", {})]
    assert win.did == ["pause", "app in front", "click", "release", "pointer back to (1, 1)", "front given back"]


@pytest.mark.parametrize("code", ["not_running", "layer_unavailable", "invalid_args"])
def test_real_input_control_cannot_send_is_sent_by_cuse(real, code):
    win = real(Client(error(code)))
    assert win._real_click_at(50, 60)[0] and "cuse clicked" in win.did
    assert "release" in win.did


@pytest.mark.parametrize("code, delivered", [("interrupted", False), ("interrupted", True), ("killed", False), ("target_changed", False)])
def test_a_stopped_click_is_not_made_by_cuse(real, code, delivered):
    win = real(Client(error(code, delivered)))
    ok, why = win._real_click_at(50, 60)
    assert not ok and why["stopped"] and "cuse clicked" not in win.did
    assert win.did[-3:] == ["release", "pointer back to (1, 1)", "front given back"]


def test_a_real_click_that_may_have_arrived_is_not_repeated(real):
    win = real(Client(error("connection_lost", None)))
    assert win._real_click_at(50, 60)[0] and "cuse clicked" not in win.did


def test_a_point_covered_at_the_last_moment_is_not_clicked(real, monkeypatch):
    client = Client()
    win = real(client)
    hits = iter([(FIELD, None), (99, {"why": "covered", "by": "Mail (olk)"})])
    monkeypatch.setattr(win, "_hit", lambda x, y, front=True: next(hits))
    ok, why = win._real_click_at(50, 60)
    assert not ok and "Mail" in why["why"] and client.calls == []


def test_real_keys_go_only_to_the_window_that_is_in_front_now(real):
    from cuse.tools import app
    client = Client()
    win = real(client)
    app._real_key(win, ["ctrl", "s"])
    assert client.calls[0] == ("key", {"keys": "ctrl+s", "expect": {"window": "0x1A2B"}, "mode": "takeover", "layer": "real-input",
                                       "verify": "off"})
    assert client.calls[1:] == [("release", {})]


def test_long_text_goes_in_parts(real):
    client = Client()
    win = real(client)
    with win._borrowed():
        assert win.real_text("a" * 70)
    assert [len(c[1]["text"]) for c in client.calls[:-1]] == [32, 32, 6] and client.calls[-1][0] == "release"


def test_a_page_that_takes_the_text_whole_gets_no_keys_from_control(real, monkeypatch):
    """Notepad loses keys, control's as well (issue 102)."""
    from agent import primitives
    client = Client()
    win = real(client)
    monkeypatch.setattr(primitives, "put_whole", lambda t: win.did.append(("whole", t)) or True)
    with win._borrowed():
        assert win.real_text("a" * 70)
    assert client.calls == []
    assert win.did[:3] == ["pause", "app in front", ("whole", "a" * 70)]


def test_a_page_that_stopped_reading_gets_no_keys_from_control_either(real, monkeypatch):
    from agent import primitives

    def stuck(text):
        raise TimeoutError("may not have arrived")
    client = Client()
    win = real(client)
    monkeypatch.setattr(primitives, "put_whole", stuck)
    with pytest.raises(TimeoutError):
        win.real_text("abc")
    assert client.calls == []


@pytest.mark.parametrize("text", ["one\ntwo", "a\tb"])
def test_line_breaks_and_tabs_in_a_text_are_not_pressed_as_keys(real, text):
    client = Client()
    win = real(client)
    assert win.real_text(text) is False and client.calls == []


@pytest.mark.parametrize("answers", [(OK, error("not_running")), (error("connection_lost", None),), (error("interrupted", True),)])
def test_text_cut_short_is_not_typed_again(real, answers):
    from agent.native import control_act
    win = real(Client(*answers))
    with pytest.raises(control_act.Stopped):
        win.real_text("a" * 70)


@pytest.mark.parametrize("how, action, more", [("double", "click", {"count": 2}), ("triple", "click", {"count": 3}),
                                               ("right", "click", {"button": "right"})])
def test_other_clicks_go_through_control(real, monkeypatch, how, action, more):
    client = Client()
    win = real(client)
    win.elements, win._read_as = {1: {"point": (50, 60), "box": (0, 0, 9, 9)}}, {}
    assert win.gesture({"id": 1}, how) == (True, {"rung": "real"})
    assert client.calls[0][0] == action and more.items() <= client.calls[0][1].items()


def test_a_drag_and_the_wheel_go_through_control(real):
    client = Client()
    win = real(client)
    win.elements = {1: {"point": (50, 60), "box": (0, 0, 9, 9)}, 2: {"point": (70, 80), "box": (0, 0, 9, 9)}}
    win._read_as = {}
    assert win.gesture({"id": 1}, "drag", {"id": 2})[0]
    assert client.calls[0][1]["from"] == {"x": 50, "y": 60} and client.calls[0][1]["to"] == {"x": 70, "y": 80}
    win._scrolls = {"s": ((0, 0, 100, 100), "List")}
    assert win.scroll_in("s", "down") and client.calls[2][0] == "scroll" and client.calls[2][1]["dy"] == -5
    assert "cuse scrolled" not in win.did


def test_with_acts_python_real_input_is_all_cuses(real):
    from cuse.tools import app
    client = Client()
    win = real(client)
    win.acts = "python"
    assert win._real_click_at(50, 60)[0]
    app._real_key(win, ["ctrl", "s"])
    assert client.calls == [] and "cuse clicked" in win.did and ("cuse pressed", "ctrl", "s") in win.did


# ---------------------------------------------------------------- windows and opening apps (part 4)

@pytest.fixture
def sends(monkeypatch):
    """sends(client): control_act with `client` as control and a normal window at (-8, 20), 400 x 300."""
    from agent.native import control_act, control_tree

    def make(client, front=0, small=False):
        monkeypatch.setattr(control_tree, "_client", client)
        monkeypatch.setattr(control_act.own, "is_own", lambda hwnd: False)
        monkeypatch.setattr(control_act.primitives, "_outer_rect", lambda h: (-8, 20, 392, 320))
        u = SimpleNamespace(GetForegroundWindow=lambda: front, IsIconic=lambda h: small, IsZoomed=lambda h: False)
        monkeypatch.setattr(control_act.ctypes, "windll", SimpleNamespace(user32=u))
        return control_act
    return make


@pytest.mark.parametrize("action, nums, args", [
    ("minimize", {}, {"state": "minimized"}), ("restore", {}, {"state": "normal"}),
    ("move", {"x": 5, "y": 6}, {"rect": {"x": 5, "y": 6, "w": 400, "h": 300}}),
    ("resize", {"width": 640, "height": 480}, {"rect": {"x": -8, "y": 20, "w": 640, "h": 480}})])
def test_a_window_is_placed_by_control_with_its_whole_box(sends, action, nums, args):
    client = Client()
    assert sends(client).place(HWND, action, **nums).ok
    assert client.calls == [("move_window", {"window": "handle:0x1A2B", **args})]


@pytest.mark.parametrize("action, how", [("maximize", {}), ("minimize", {"front": HWND}), ("move", {"small": True})])
def test_what_needs_the_window_in_front_stays_cuses(sends, action, how):
    client = Client()
    assert sends(client, **how).place(HWND, action).by_cuse and client.calls == []


def test_cuses_own_window_is_never_placed_or_closed(sends, monkeypatch):
    client = Client()
    act = sends(client)
    monkeypatch.setattr(act.own, "is_own", lambda hwnd: True)
    for does in (lambda: act.place(HWND, "restore"), lambda: act.close(HWND)):
        with pytest.raises(act.own.OwnWindow):
            does()
    assert client.calls == []


def test_a_window_action_that_may_have_arrived_is_not_cuses_to_repeat(sends):
    assert sends(Client(error("unverified", True))).close(HWND).unsure
    assert sends(Client(error("not_found"))).close(HWND).by_cuse
    assert "killed" in sends(Client(error("killed"))).place(HWND, "restore").detail["why"]


def test_control_starts_programs_and_store_apps_only(sends):
    client = Client()
    act = sends(client)
    assert act.launch({"how": "exe", "path": "C:/a/b.exe"}).ok and act.launch({"how": "start", "id": "Fake.App!App", "path": "x"}).ok
    assert client.calls == [("launch_app", {"app": "C:/a/b.exe", "new_instance": True}),
                            ("launch_app", {"app": "Fake.App!App", "new_instance": True})]
    assert act.launch({"how": "file", "path": "C:/a/b.txt"}).by_cuse and act.launch({"how": "start", "id": "Office.EXCEL"}).by_cuse
    assert len(client.calls) == 2 and client.closed == 2       # each on a connection of its own, closed again


def test_a_close_is_only_sent(sends):
    client = Client()
    assert sends(client).close(HWND).ok
    assert client.calls == [("close_window", {"window": "handle:0x1A2B", "verify": "off"})]


@pytest.mark.parametrize("failure, by_cuse, unsure", [
    (error("not_running"), True, False), (error("timeout", True), False, True), (error("connection_lost", None), False, True),
    (error("not_found", None), False, False), (error("policy_denied"), False, False)])
def test_a_launch_is_never_done_twice(sends, failure, by_cuse, unsure):
    sent = sends(Client(failure)).launch({"how": "name", "path": "notepad.exe"})
    assert (sent.by_cuse, sent.unsure) == (by_cuse, unsure) and (by_cuse or unsure or sent.detail["why"])


# ---------------------------------------------------------------- Window decides itself (internal notes, job 4)

NOT_CONTROLS = {"cuse acts": {"acts": "python"}, "in front": {"background": False}, "cuse read it": {}}


@pytest.mark.parametrize("why", NOT_CONTROLS)
@pytest.mark.parametrize("does", [lambda w, e: w.control_fill(e, "12"), lambda w, e: w._press_by_control(e, "button")], ids=["fill", "press"])
def test_what_is_not_controls_is_handed_back_unsent(acting, why, does):
    client = Client()
    win = acting(client)
    for name, value in NOT_CONTROLS[why].items():
        setattr(win, name, value)
    element = SimpleNamespace(ControlTypeName="ButtonControl") if why == "cuse read it" else node(invokable=True)
    assert does(win, element) is None and client.calls == []


@pytest.fixture
def decides():
    """decides(done) -> a window that says itself whether control did it; it has no setting a tool could ask for."""
    from contextlib import nullcontext

    def make(done):
        said = []

        def tell(name, yes, no):
            return lambda *a: (said.append(name), yes if done else no)[1]
        return SimpleNamespace(said=said, _borrowed=nullcontext, control_why="", _no_posts=set(),
                               real_key=tell("key", True, False), real_text=tell("text", True, False),
                               control_fill=tell("fill", (True, {"rung": "pattern"}), None),
                               _press_by_control=tell("press", (True, {"rung": "pattern"}), None),
                               _click=lambda e, r: (said.append("cuse clicks"), (True, {"rung": "posted"}))[1])
    return make


@pytest.mark.parametrize("done", [True, False])
def test_the_tools_leave_a_real_key_and_a_real_text_to_the_window(decides, monkeypatch, done):
    from cuse.tools import app
    win, cuse = decides(done), []
    field = SimpleNamespace(SetFocus=lambda: None, SendKeys=lambda *a, **k: cuse.append("empties"))
    monkeypatch.setattr(app.primitives, "type_text", lambda t: cuse.append("types"))
    monkeypatch.setattr(app.primitives, "pyautogui", SimpleNamespace(press=lambda k: cuse.append("presses")))
    app._type_real(win, field, "Rent")
    app._real_key(win, ["enter"])
    assert cuse == ([] if done else ["empties", "types", "presses"])
    assert win.said == (["key", "key", "text", "key"] if done else ["key", "text", "key"])


@pytest.mark.parametrize("done, rung, said", [(True, "pattern", ["press"]), (False, "posted", ["press", "cuse clicks"])])
def test_a_shortcuts_control_is_pressed_by_whom_the_window_says(decides, done, rung, said):
    from cuse.tools import app
    win = decides(done)
    win._shortcut_of = lambda keys: SimpleNamespace(ControlTypeName="ButtonControl")
    assert app._press_combo(win, HWND, ["ctrl", "s"]) == rung and win.said == said


def test_a_stop_of_an_earlier_action_does_not_stop_a_shortcut_cuse_presses(decides):
    from cuse.tools import app
    win = decides(False)
    win.control_why = "killed"
    win._shortcut_of = lambda keys: SimpleNamespace(ControlTypeName="ButtonControl")
    assert app._press_combo(win, HWND, ["ctrl", "s"]) == "posted"


def test_a_field_is_filled_by_whom_the_window_says(decides, monkeypatch):
    from cuse.tools import app
    monkeypatch.setattr(app, "_in_browser", lambda e: False)
    win = decides(True)
    win._element = lambda c: (object(), {})
    assert app._fill_field(win, {"sid": 1, "kind": "fill"}, "12") == (True, {"rung": "pattern"}) and win.said == ["fill"]
