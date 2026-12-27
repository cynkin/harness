"""Every way to press a control is judged as a click on it (issue 134; harness.md, "The gate" 4): the gate's side, and the app
tools over a fake window. test_press_chrome.py has the browser tools on real pages."""
import contextlib
from types import SimpleNamespace

import pytest

from cuse import judged
from cuse.approve import Approver, AutoApprover, decide
from cuse.gate import CLICK_QUESTION, Gate, _nameless, classify
from cuse.tools import app, app_press, screen
from cuse.tools.registry import get
from tests.harness.test_app_tools import El, call, ctx, desk, sid  # noqa: F401  (fixtures)
from tests.harness.test_gate import FakeChecker, browser, make, policy, tool  # noqa: F401  (fixtures)

BUTTON = {"role": "button", "label": "Buy now", "url": "https://shop.example.com/item", "leaves_site": False, "secret": False}


class Checker:
    """Says yes to the click question, and keeps what it was asked; `down`: it cannot be asked."""
    def __init__(self, down=False):
        self.down, self.asked = down, []

    def yes_no(self, question, facts):
        if self.down:
            raise RuntimeError("down")
        if question == CLICK_QUESTION:
            self.asked.append(facts)
        return question == CLICK_QUESTION, 0.95, "it buys"


# ---------------------------------------------------------------- the gate

def keys(press=BUTTON, name="browser_key", **more):
    """A key tool whose facts say what the keys press."""
    return tool(name, "act", lambda a, c: {"role": "", "label": a["keys"], "url": BUTTON["url"], "leaves_site": False,
                                           "secret": False, "press": {**press, **more}})


def test_a_yes_to_a_press_means_what_a_yes_to_the_click_means(make):  # noqa: F811
    gate, c = make(checker=FakeChecker(down=True))
    assert decide(gate, AutoApprover("always"), keys(), {"keys": "Enter"}, c)[0]
    assert "browser_key(shop.example.com Buy now)" in gate.rules["allow"]
    assert gate.check(keys(), {"keys": "Space"}, c).verdict == "allow"
    assert gate.check(keys(label="Delete account"), {"keys": "Enter"}, c).verdict == "ask"
    assert gate.check(keys(then="tab enter"), {"keys": "Enter Tab Enter"}, c).verdict == "ask"      # the others are not that button
    gate, c = make(checker=FakeChecker(down=True))
    assert decide(gate, AutoApprover("session"), keys(label="Back"), {"keys": "Enter"}, c)[0]
    assert gate.check(keys(label="Next"), {"keys": "Enter"}, c).verdict == "allow"


def test_the_checkers_answer_is_kept_for_every_way_to_press_it(make):  # noqa: F811
    checker = FakeChecker()
    gate, c = make(checker=checker)
    gate.check(browser("browser_click", label="Buy now"), {"id": 1}, c)
    gate.check(keys(), {"keys": "Enter"}, c)
    assert len(checker.calls) == 1


@pytest.mark.parametrize("kind", ["deny", "ask"])
def test_a_rule_on_the_keys_still_holds(make, kind):  # noqa: F811
    gate, c = make(checker=FakeChecker(), rules={kind: ["browser_key(*Enter*)"]})
    assert gate.check(keys(), {"keys": "Enter"}, c).verdict == kind
    assert gate.check(keys(), {"keys": "Space"}, c).verdict == "allow"


def test_an_old_always_on_the_keys_is_no_yes_to_a_button(make):  # noqa: F811
    gate, c = make(checker=Checker(), rules={"allow": ["browser_key(shop.example.com Enter)"]})
    assert gate.check(keys(), {"keys": "Enter"}, c).verdict == "ask"


def test_a_press_nobody_can_tell_has_no_always(make):  # noqa: F811
    gate, c = make(checker=FakeChecker(down=True))
    unsure = keys({**BUTTON, "role": "control", "label": "", "unsure": "the control that other keys moved the keyboard to"})
    d = gate.check(unsure, {"keys": "Down Enter"}, c)
    assert d.verdict == "ask" and not gate.can_always(d) and "no name" in d.reason


def test_a_blocked_site_is_refused_for_a_link_pressed_by_key(make, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CUSE_BLOCKED_SITES", "blocked.example")
    gate, c = make(checker=FakeChecker())
    link = keys({**BUTTON, "role": "link", "url": "https://blocked.example/x"})
    assert gate.check(link, {"keys": "Enter"}, c).verdict == "deny"


# ---------------------------------------------------------------- the app tools

BOXES = {1: (120, 120, 200, 150), 2: (220, 120, 300, 150), 3: (320, 120, 400, 150), 4: (110, 200, 390, 300), 5: (120, 210, 200, 240)}
ROWS = [
    {"rid": 1, "kind": "click", "role": "button", "label": "Buy now"},
    {"rid": 2, "kind": "fill", "role": "textbox", "label": "Name", "value": ""},
    {"rid": 3, "kind": "click", "role": "checkbox", "label": "Renew", "checked": True},
    {"rid": 4, "kind": "click", "role": "listitem", "label": "Parcel"},
    {"rid": 5, "kind": "click", "role": "button", "label": "Remove"},
]
TYPES = {"button": "ButtonControl", "textbox": "EditControl", "checkbox": "CheckBoxControl", "listitem": "ListItemControl"}


@pytest.fixture
def shop(ctx, desk, monkeypatch, tmp_path):  # noqa: F811
    """The run's context on a window with those controls; ctx.has(label) gives the control the keyboard."""
    monkeypatch.setattr(El, "BoundingRectangle", property(
        lambda self: SimpleNamespace(**dict(zip(("left", "top", "right", "bottom"), BOXES[self.rid])))), raising=False)
    desk.models[10].rows = [dict(r) for r in ROWS]
    ctx.config.policy_path = tmp_path / "policy.toml"
    call(ctx, "app_read", window=0, mode="controls")
    focused = {}

    def has(label, ct=None, rid=None):
        row = next((r for r in ROWS if r["label"] == label), None)
        focused["el"] = None if label is None else SimpleNamespace(
            ControlTypeName=ct or TYPES[row["role"]], Name=label, GetRuntimeId=lambda: [42, rid or (row or {}).get("rid", 99)])
        kind = (ct or TYPES[row["role"]]).removesuffix("Control").lower() if label is not None else ""
        monkeypatch.setattr(app, "focus_of", lambda h: {"role": kind, "grid": kind == "dataitem", "multiline": False,
                                                        "in_dialog": False} if kind else {})
    monkeypatch.setattr(app, "_focused_element", lambda hwnd: focused.get("el"), raising=False)
    monkeypatch.setattr(screen, "_focused_secret", lambda: False)
    has(None)
    return SimpleNamespace(ctx=ctx, has=has)


def judge(c, name, checker=None, **args):
    for kept in ("gate_checks", "gate_kinds"):
        c.state.pop(kept, None)
    return Gate(c.config, checker).check(get(name), args, c)


def same_as_click(c, name, label, **args):
    click, other, cid = Checker(), Checker(), sid(c, label)
    a, b = judge(c, "app_click", click, id=cid), judge(c, name, other, **args)
    assert a.verdict == b.verdict == "ask", (a, b)
    assert click.asked == other.asked and (a.kind, a.reason, a.kinds) == (b.kind, b.reason, b.kinds)
    for checker in (Checker(down=True), None):
        a, b = judge(c, "app_click", checker, id=cid), judge(c, name, checker, **args)
        assert b.verdict == "ask" and (a.reason, a.kinds) == (b.reason, b.kinds), (a, b)


def free(c, name, **args):
    checker = Checker()
    for one in (checker, Checker(down=True), None):
        assert judge(c, name, one, **args).verdict == "allow", args
    assert checker.asked == []


@pytest.mark.parametrize("label, x, y", [("Buy now", 50, 30), ("Renew", 250, 30), ("Parcel", 250, 150), ("Remove", 50, 130)])
def test_a_click_at_a_point_of_a_window(shop, label, x, y):
    same_as_click(shop.ctx, "app_click_at", label, x=x, y=y)


@pytest.mark.parametrize("x, y", [(150, 30), (5, 5), (390, 290)])
def test_a_point_on_a_field_or_a_drawing_is_free(shop, x, y):
    free(shop.ctx, "app_click_at", x=x, y=y)


def test_a_window_that_moved_since_the_read_is_read_again(shop, desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(desk, "rect", lambda h: (200, 100, 600, 400))
    monkeypatch.setitem(BOXES, 1, (220, 120, 300, 150))
    monkeypatch.setitem(BOXES, 2, (320, 120, 400, 150))
    same_as_click(shop.ctx, "app_click_at", "Buy now", x=50, y=30)
    window = desk.surfaces[10]
    reads = window.calls.count("observe")
    judge(shop.ctx, "app_click_at", x=50, y=30)
    assert window.calls.count("observe") == reads       # not for every click


@pytest.mark.parametrize("label", ["Buy now", "Renew", "Parcel"])
@pytest.mark.parametrize("name, args", [("app_key", {"keys": "Enter"}), ("app_key", {"keys": "space"}), ("app_type", {"text": "\n"}),
                                        ("app_type", {"text": " "})])
def test_a_key_on_the_control_with_the_keyboard(shop, label, name, args):
    shop.has(label)
    same_as_click(shop.ctx, name, label, **args)


def test_a_control_the_last_read_does_not_have_is_judged_by_its_own_words(shop):
    shop.has("Place order", "ButtonControl")
    checker = Checker()
    assert judge(shop.ctx, "app_key", checker, keys="Enter").verdict == "ask" and '"Place order"' in checker.asked[0]
    shop.has("", "ButtonControl", rid=1)                 # no name of its own: the read had one for it
    checker = Checker()
    assert judge(shop.ctx, "app_key", checker, keys="Enter").verdict == "ask" and '"Buy now"' in checker.asked[0]


def test_keys_that_move_the_keyboard_first_leave_the_control_unknown(shop):
    for start, pressed in (("Buy now", "Tab Enter"), ("Parcel", "Down Down Enter"), ("Name", "Tab Enter"), ("Name", "a Tab space")):
        shop.has(start)
        d = judge(shop.ctx, "app_key", keys=pressed)
        assert d.verdict == "ask" and "no name" in d.reason and "unnamed" in d.kinds, (start, pressed)
    shop.has("Buy now")
    checker = Checker()
    assert judge(shop.ctx, "app_key", checker, keys="Enter Tab Enter").verdict == "ask" and "tab enter" in checker.asked[0]


def test_keys_and_text_that_press_nothing_are_free(shop):
    for start, ct in (("Buy now", None), ("Name", None), ("Page", "DocumentControl"), ("A1", "DataItemControl"), (None, None)):
        shop.has(start, ct)
        for pressed in ("Tab", "shift+Tab", "Down Down", "Escape", "a b c", "ctrl+s", "alt+space"):
            free(shop.ctx, "app_key", keys=pressed)
        free(shop.ctx, "app_type", text="kettle")
    for start, ct in (("Name", None), ("Page", "DocumentControl"), ("A1", "DataItemControl"), (None, None)):
        shop.has(start, ct)
        for pressed in ("Enter", "a space b", "Down Down Enter", "4 2 + 7 Enter"):
            free(shop.ctx, "app_key", keys=pressed)
        free(shop.ctx, "app_type", text="two words\nand a line")
    shop.has("A1", "DataItemControl")
    free(shop.ctx, "app_type", text="Item\t\nRent\t1200\n")
    shop.has("Help", "HyperlinkControl")
    free(shop.ctx, "app_key", keys="space")


def test_keys_after_a_fill_go_to_the_field(shop):
    shop.has("Buy now")
    call(shop.ctx, "app_fill", id=sid(shop.ctx, "Name"), text="ann")
    free(shop.ctx, "app_key", keys="Enter")
    assert judge(shop.ctx, "app_key", keys="Tab Enter").verdict == "ask"


def test_the_window_is_not_asked_when_nothing_can_be_pressed(shop, monkeypatch):
    shop.has("Buy now")
    asked = []
    monkeypatch.setattr(app, "_focused_element", lambda hwnd: asked.append(hwnd))
    for name, args in (("app_key", {"keys": "Down Tab a"}), ("app_type", {"text": "kettle"})):
        get(name).facts(args, shop.ctx)
    shop.has("Name")
    monkeypatch.setattr(app, "_focused_element", lambda hwnd: asked.append(hwnd))
    for name, args in (("app_key", {"keys": "a space Enter"}), ("app_type", {"text": "two words\n"})):
        get(name).facts(args, shop.ctx)
    assert asked == []


@pytest.mark.parametrize("name, args", [("screen_key", {"keys": "Enter"}), ("screen_type", {"text": "\n"})])
def test_a_key_by_sight_on_a_control_with_a_name(shop, monkeypatch, name, args):
    shop.has("Buy now")
    shop.ctx.state["screen"] = {"shot": SimpleNamespace(hwnd=10, pid=100)}
    shop.ctx.config.mode = "edits"                      # by sight is asked by itself in ask mode
    checker = Checker()
    assert judge(shop.ctx, name, checker, **args).verdict == "ask" and '"Buy now"' in checker.asked[0]
    shop.has("Name")
    free(shop.ctx, name, **args)


def test_a_window_that_cannot_be_read_is_no_reason_to_press_unasked(shop, monkeypatch):
    def broken(*a):
        raise OSError("gone")
    shop.has("Buy now")
    monkeypatch.setattr(app, "_focused_element", broken)
    d = judge(shop.ctx, "app_key", keys="Enter")
    assert d.verdict == "ask" and "unnamed" in d.kinds
    monkeypatch.setattr(app, "_observe", broken)
    shop.ctx.state.pop("app_seen")
    assert judge(shop.ctx, "app_click_at", x=50, y=30).verdict == "ask"
    for name, args in (("app_key", {"keys": "Nokey"}), ("app_click_at", {"x": "left", "y": 1}), ("app_key", {"keys": "Tab"})):
        free(shop.ctx, name, **args)


def test_tabs_and_line_breaks_in_a_drawn_sheet_go_from_cell_to_cell(shop, monkeypatch):
    monkeypatch.setattr(app, "_in_sheet", lambda el: True)
    for start in ("Name", "Sheet"):
        shop.has(start, None if start == "Name" else "PaneControl")
        free(shop.ctx, "app_type", text="Item\tCost\nRent\t1200\n")


def test_a_control_renamed_since_the_read_is_judged_by_what_it_says_now(shop, desk, monkeypatch):  # noqa: F811
    window = desk.surfaces[10]
    monkeypatch.setattr(type(window), "_stale", lambda self, c, el, read_as=None: {"why": "stale"} if any(
        r["rid"] == el.rid and r["label"] != c["label"] for r in self.m.rows) else None)
    window.m.rows[0]["label"] = "Pay all"
    checker = Checker()
    assert judge(shop.ctx, "app_click_at", checker, x=50, y=30).verdict == "ask" and '"Pay all"' in checker.asked[0]


def test_a_yes_to_working_by_sight_is_no_rule_for_every_key(shop, monkeypatch):
    """Asked first because it works by sight, before the step that knows the control has no name (issue 136 for clicks)."""
    shop.has("Parcel")
    shop.ctx.state["screen"] = {"shot": SimpleNamespace(hwnd=10, pid=100)}
    gate, args = Gate(shop.ctx.config, None), {"keys": "Down Enter"}
    assert gate.always_rule(get("screen_key"), args, shop.ctx) != "screen_key"


# ---------------------------------------------------------------- what was judged is what is pressed

class Late(Approver):
    """Answers after `change`, what happens while the person thinks."""
    attended = True

    def __init__(self, change=lambda: None, answer="once"):
        self.change, self.answer, self.seen = change, answer, []

    def ask(self, tool, args, d):
        self.seen.append(d.reason)
        self.change()
        return self.answer


SENT = AssertionError("sent")


@pytest.fixture
def sends(shop, monkeypatch):
    """The first thing each tool would send raises SENT."""
    def sent(*a, **k):
        raise SENT
    shop.ctx.state["screen"] = {"shot": SimpleNamespace(hwnd=10, pid=100)}
    shop.ctx.config.mode = "edits"
    monkeypatch.setattr(app, "_press_combo", sent)
    monkeypatch.setattr(app, "_is_terminal", lambda h: False)
    monkeypatch.setattr(app, "_no_real", sent)
    monkeypatch.setattr(screen, "_by_hand", sent)
    monkeypatch.setattr(screen, "_front", lambda h: True)
    monkeypatch.setattr(screen, "_turn", lambda c: None)
    monkeypatch.setattr(screen, "_own", lambda: False)
    monkeypatch.setattr(type(shop.ctx.state["app_surfaces"][10]), "_post_click_at", sent)
    return shop


def goes(c, name, args):
    r = get(name).run(args, c)
    return "changed since it was judged" not in r.text, r.text


KEY_WAYS = [("app_key", {"keys": "Enter"}), ("app_type", {"text": "\n"}), ("screen_key", {"keys": "Enter"}), ("screen_type", {"text": "\n"})]


@pytest.mark.parametrize("name, args", KEY_WAYS)
def test_a_focus_that_moved_while_the_person_thought_is_not_pressed(sends, name, args):
    c = sends.ctx
    for start, then, ok in (("Remove", "Buy now", False), ("Remove", "Name", False), ("Name", "Buy now", False), ("Remove", "Remove", True)):
        sends.has(start)
        late = Late(lambda: sends.has(then))
        if start == "Name":                         # nothing to ask: it moved between the gate and the call
            assert decide(Gate(c.config, None), late, get(name), args, c)[0]
            sends.has(then)
        else:
            assert decide(Gate(c.config, Checker()), late, get(name), args, c)[0]
        went, text = goes(c, name, args)
        assert went is ok, (start, then, text)
        assert ok or then != "Buy now" or '"Buy now"' in text


@pytest.mark.parametrize("name, args", KEY_WAYS)
def test_a_window_put_behind_by_the_answer_still_takes_the_keys(sends, name, args):
    """The person answers in another window: this one then says nothing of its focus. Only a new name of the judged one stops it."""
    c = sends.ctx
    for rename in (False, True):
        sends.has("Remove")
        el = app._focused_element(10)

        def behind():
            sends.has(None)
            if rename:
                el.Name = "Buy now"
        assert decide(Gate(c.config, Checker()), Late(behind), get(name), args, c)[0]
        assert goes(c, name, args)[0] is not rename


def test_a_point_that_shows_another_control_after_the_answer_is_not_clicked(sends, desk, monkeypatch):  # noqa: F811
    c, window = sends.ctx, desk.surfaces[10]
    monkeypatch.setattr(type(window), "_stale", lambda self, k, el, read_as=None: {"why": "stale"} if any(
        r["rid"] == el.rid and r["label"] != k["label"] for r in self.m.rows) else None)
    args = {"x": 50, "y": 30}
    for change, ok in ((lambda: None, True), (lambda: window.m.rows[0].update(label="Pay all"), False)):
        assert decide(Gate(c.config, None), Late(change), get("app_click_at"), args, c)[0]
        went, text = goes(c, "app_click_at", args)
        assert went is ok and (ok or '"Pay all"' in text)


def test_the_gate_reads_what_is_pressed_once_for_one_call(shop, monkeypatch):
    walks, real = [], app_press._smallest_at
    monkeypatch.setattr(app_press, "_smallest_at", lambda *a: walks.append(1) or real(*a))
    for n in (1, 2):                                # and anew for the next call, though the first never ran
        decide(Gate(shop.ctx.config, None), Late(), get("app_click_at"), {"x": 50, "y": 30}, shop.ctx)
        assert len(walks) == n


def test_nothing_is_looked_at_again_for_keys_that_press_nothing(sends, monkeypatch):
    asked = []
    for name, args in (("app_key", {"keys": "Down Tab a"}), ("app_type", {"text": "kettle"})):
        sends.has("Buy now")
        assert decide(Gate(sends.ctx.config, None), Late(), get(name), args, sends.ctx)[0]
        monkeypatch.setattr(app, "focus_of", lambda h: asked.append(h) or {})
        goes(sends.ctx, name, args)
    assert asked == []


# ---------------------------------------------------------------- typing with tabs, unknown presses, names

TYPED = ["Ann Lee\t12 Baker Street\tLondon", "\tNW1 6XE\t020 7946 0000", "def f(x):\n\tif x:\n\t\treturn x + 1\n",
         "Shopping list\nmilk and eggs\n\tbrown bread\n"]


@pytest.mark.parametrize("cls", ["Edit", "Chrome_RenderWidgetHostHWND"])
def test_typing_with_tabs_asks_nobody(shop, monkeypatch, cls):
    shop.has("Editor", "EditControl")
    if cls != "Edit":                               # an editor drawn in a browser engine: the edit is inside the document
        monkeypatch.setattr(app, "focus_of", lambda h: {"role": "document", "grid": False, "multiline": False, "in_dialog": False, "cls": cls})
    for text in TYPED:
        free(shop.ctx, "app_type", text=text)
    for text in ("Ann\t\n", "\t "):                # nothing typed after the Tab: it may press the next button
        assert judge(shop.ctx, "app_type", text=text).verdict == "ask"


def test_an_unknown_press_is_judged_for_its_own_keys(shop):
    shop.has("Parcel")

    class No(Checker):
        def yes_no(self, question, facts):
            super().yes_no(question, facts)
            return False, 0.9, ""
    checker = No()
    gate = Gate(shop.ctx.config, checker)
    for pressed in ("Down Enter", "Tab Enter", "Tab Tab Enter", "Down Enter"):
        gate.check(get("app_key"), {"keys": pressed}, shop.ctx)
    assert len(checker.asked) == 3 and "tab enter" in checker.asked[1]


def test_long_lists_of_keys_are_told_apart_and_show_their_end():
    a, b = (judged.keys(["down"] * 100 + [k] + ["down"] * 100 + ["enter"]) for k in ("tab", "up"))
    assert a != b and a.endswith(")") and "enter (" in a and len(a) < 300


def test_which_presses_have_no_name_of_their_own(shop):
    def nameless(name, **args):
        return _nameless(classify(get(name), args, shop.ctx))
    shop.ctx.state["screen"] = {"shot": SimpleNamespace(hwnd=10, pid=100)}
    shop.has("Buy now")
    assert not nameless("app_key", keys="Enter") and not nameless("app_type", text="\n") and not nameless("app_click_at", x=50, y=30)
    assert not nameless("screen_key", keys="Enter") and not nameless("screen_type", text="\n")
    assert nameless("app_key", keys="Down Enter") and nameless("screen_key", keys="Down Enter") and nameless("app_key", keys="Enter Tab Enter")
    shop.has("", "ButtonControl", rid=99)
    assert nameless("app_key", keys="Enter") and nameless("screen_key", keys="Enter")


@pytest.mark.parametrize("goal, answer", [("Look", "always"), ("Tidy up without deleting anything", "session")])
def test_a_yes_to_an_unknown_press_is_for_that_press(shop, goal, answer):
    shop.has("Parcel")
    shop.ctx.goal = goal
    gate = Gate(shop.ctx.config, Checker())
    assert decide(gate, Late(answer=answer), get("app_key"), {"keys": "Down Enter"}, shop.ctx)[0]
    assert gate.check(get("app_key"), {"keys": "Down Enter"}, shop.ctx).verdict == "ask"


def test_scan_codes_are_compared_too(sends, monkeypatch):
    def sent(*a):
        raise SENT
    monkeypatch.setattr(screen, "_scan_keys", sent)
    args = {"keys": "Enter", "scancode": True}
    for then, ok in (("Buy now", False), ("Remove", True)):
        sends.has("Remove")
        assert decide(Gate(sends.ctx.config, Checker()), Late(lambda: sends.has(then)), get("screen_key"), args, sends.ctx)[0]
        assert goes(sends.ctx, "screen_key", args)[0] is ok


@pytest.mark.parametrize("dropped", [False, True])
@pytest.mark.parametrize("then, ok", [("Buy now", False), (None, False), ("Remove", True)])
def test_a_real_key_is_compared_once_the_window_is_in_front(shop, desk, monkeypatch, then, ok, dropped):  # noqa: F811
    """Behind, the window says nothing of its focus. A posted key can be lost; the real one brings the window in front, where it does."""
    window, pressed = desk.surfaces[10], []

    @contextlib.contextmanager
    def front(self):
        shop.has(then)
        yield
    monkeypatch.setattr(type(window), "_borrowed", front)
    monkeypatch.setattr(app, "_real_key", lambda win, combo: pressed.append(combo))
    monkeypatch.setattr(app, "FOCUS_MOVE_WAIT", 0.02)
    if dropped:                                     # known to drop posted keys: the real one comes first
        window._no_posts.add(10)
    shop.has("Remove")
    args = {"keys": "Enter"}
    assert decide(Gate(shop.ctx.config, Checker()), Late(lambda: shop.has(None)), get("app_key"), args, shop.ctx)[0]
    r = get("app_key").run(args, shop.ctx)
    assert pressed == ([["enter"]] if ok else []) and ("changed since it was judged" in r.text) is not ok, r.text


@pytest.mark.parametrize("then, ok", [("Buy now", False), (None, False), ("Remove", True)])
def test_typed_line_breaks_are_compared_once_the_window_is_in_front(shop, monkeypatch, then, ok):
    def sent(*a):
        raise SENT
    monkeypatch.setattr(app, "_is_terminal", lambda h: False)
    monkeypatch.setattr(app, "_no_real", lambda win: False)
    monkeypatch.setattr(app, "_bring_front", lambda h: shop.has(then) or True)
    monkeypatch.setattr(app, "_focused", sent)
    monkeypatch.setattr(app, "FOCUS_MOVE_WAIT", 0.02)
    shop.has("Remove")
    args = {"text": "\n"}
    assert decide(Gate(shop.ctx.config, Checker()), Late(lambda: shop.has(None)), get("app_type"), args, shop.ctx)[0]
    assert goes(shop.ctx, "app_type", args)[0] is ok


def test_a_chord_after_a_tab_is_no_typing(shop):
    shop.has("Name")
    for pressed in ("Tab ctrl+a space", "Tab alt+x Enter"):
        assert judge(shop.ctx, "app_key", keys=pressed).verdict == "ask"


def test_a_real_shortcut_after_the_press_is_not_stopped(shop, monkeypatch):
    """The judged press was posted already; ctrl+s after it presses no control, so where the keyboard went is no matter."""
    pressed = []
    monkeypatch.setattr(app, "_real_key", lambda win, combo: pressed.append(combo))
    monkeypatch.setattr(app, "_send_posted", lambda *a, **k: "posted")
    shop.has("Remove")
    args = {"keys": "Enter ctrl+s"}
    assert decide(Gate(shop.ctx.config, Checker()), Late(lambda: shop.has(None)), get("app_key"), args, shop.ctx)[0]
    r = get("app_key").run(args, shop.ctx)
    assert pressed == [["ctrl", "s"]] and "stopped" not in r.text, r.text
