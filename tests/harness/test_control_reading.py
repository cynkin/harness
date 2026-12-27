"""Unified control, phase 3: a Window read from control's facts (agent/native/control_tree.py).
control is faked at its client; nothing here looks at a real window or sends input."""
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

HWND = 0x1A2B


def el(depth, role, name="", box=(10, 10, 110, 40), **facts):
    el.n += 1
    return {"id": f"42.{el.n}", "depth": depth, "role": role, "box": list(box), **({"name": name} if name else {}), **facts}


el.n = 0


def form():
    return [
        el(0, "Window", "Orders", (0, 0, 800, 600), pid=7, hwnd=HWND, **{"class": "Form"}),
        el(1, "Text", "Customer:"),
        el(1, "Edit", "Name", value="Rent"),
        el(1, "Edit", "Secret", password=True),
        el(1, "Edit", "Total", value="12", readonly=True),
        el(1, "Document", "Notes", text="line one"),
        el(1, "Group", "Colour"),
        el(2, "RadioButton", "Red", selected=True),
        el(2, "RadioButton", "Blue", selected=False),
        el(1, "CheckBox", "Agree", checked="on"),
        el(1, "ComboBox", "Size", value="M", expand="collapsed"),
        el(2, "List"),
        el(3, "ListItem", "S", offscreen=True, selected=False),
        el(3, "ListItem", "M", offscreen=True, selected=True),
        el(1, "Button", "Save", invokable=True, shortcut="Ctrl+S"),
        el(1, "Button", "Off", disabled=True, invokable=True),
        el(1, "Button", "Below", (10, 700, 60, 720), invokable=True, offscreen=True),
        el(1, "Button", "", (200, 200, 260, 230), invokable=True),
    ]


class Client:
    """control's client: `answers[action]` is the data to give, or an exception to raise."""

    def __init__(self, **answers):
        self.answers, self.calls = answers, []

    def call(self, action, **args):
        self.calls.append((action, args))
        got = self.answers.get(action)
        if isinstance(got, Exception):
            raise got
        if got is None:
            raise AssertionError(f"not expected: {action}")
        return {"ok": True, "data": got}


def tree(elements, **more):
    return {"window": {}, "uia": "ok", "elements": elements, **more}


def words(*items):
    return {"items": [{"text": t, "box": list(b)} for t, b in items], "parts": 1, "reused": 0}


@pytest.fixture
def reading(monkeypatch):
    """window(client) -> a Window on HWND that reads through `client`; any use of the Python reader fails the test."""
    from agent.native import bulk, control_tree, msaa, ocr, window

    def forbidden(*a, **k):
        raise AssertionError("cuse's own reader was used")

    def make(client):
        monkeypatch.setattr(control_tree, "_client", client)
        monkeypatch.setattr(control_tree, "_down_until", 0.0)
        for where, name in ((bulk, "cached"), (msaa, "read"), (ocr, "items"), (ocr, "bands")):
            monkeypatch.setattr(where, name, forbidden)
        monkeypatch.setattr(window.auto, "ControlFromHandle", forbidden)
        monkeypatch.setattr(window.Window, "handles", lambda self: [HWND])
        monkeypatch.setattr(window.Window, "_pixels", forbidden)
        monkeypatch.setattr(window.Window, "_enabled", staticmethod(lambda w: True))
        monkeypatch.setattr(window.Window, "_top_own_at", lambda self, x, y: HWND)
        win = window.Window(7, bring_to_front=False, quiet_read=True)
        win.background, win.reads = True, "control"
        return win
    return make


def by(state, label):
    return next(c for c in state["controls"] if c["label"] == label)


def test_a_window_is_read_from_controls_facts(reading):
    client = Client(read_tree=tree(form()), read_screen_text=words(("Print", (205, 205, 250, 225))))
    win = reading(client)
    state = win.observe()
    assert state["title"] == "Orders" and win.read_how == "control"
    assert by(state, "Name")["value"] == "Rent"
    assert by(state, "Red")["checked"] is True and by(state, "Blue")["checked"] is False
    assert by(state, "Red")["group"] == "Colour"
    assert by(state, "Agree")["checked"] is True
    assert by(state, "Size")["options"] == [{"label": "S"}, {"label": "M"}]
    assert by(state, "Below")["where"] == "off screen"
    assert "Customer:" in state["text"]
    labels = [c["label"] for c in state["controls"]]
    assert "Off" not in labels and "Total" not in labels        # disabled; read-only
    action, args = client.calls[0]
    assert (action, args["window"], args["msaa"]) == ("read_tree", "handle:0x1A2B", True)


def test_a_password_box_says_so_and_nothing_more(reading):
    state = reading(Client(read_tree=tree(form()), read_screen_text=words())).observe()
    assert by(state, "Secret")["secret"] == "a password" and by(state, "Secret")["value"] == ""
    assert state["passwords"] == 1


def test_a_button_without_a_name_gets_the_words_control_reads_on_it(reading):
    state = reading(Client(read_tree=tree(form()), read_screen_text=words(("Print", (205, 205, 250, 225))))).observe()
    assert by(state, "Print")["seen"].startswith("labelled by OCR")


def test_text_no_control_holds_is_marked_and_read_once(reading):
    client = Client(read_tree=tree(form()), read_screen_text=words(("Print", (205, 205, 250, 225)), ("Overdue 3 days", (300, 300, 420, 320))))
    state = reading(client).observe()
    assert "[ocr] Overdue 3 days" in state["text"] and "[ocr] Print" not in state["text"]
    assert [a for a, _ in client.calls].count("read_screen_text") == 1


def test_an_empty_list_becomes_rows_of_the_words_in_it(reading):
    elements = [el(0, "Window", "Services", (0, 0, 800, 600), pid=7, hwnd=HWND), el(1, "Button", "OK"),
                el(1, "List", "All", (100, 100, 500, 400))]
    client = Client(read_tree=tree(elements), read_screen_text=words(("Spooler", (110, 110, 180, 125))))
    state = reading(client).observe()
    row = by(state, "Spooler")
    # Read by itself: with the whole window, two buttons side by side became one row (Electron, 23 Dec).
    assert [100, 100, 500, 400] in [args.get("region") for a, args in client.calls if a == "read_screen_text"]
    assert (row["role"], row["seen"]) == ("listitem", "by OCR, not UI Automation")


def test_the_older_tree_fills_a_flat_window(reading):
    flat = [el(0, "Window", "Writer", (0, 0, 800, 600), pid=7, hwnd=HWND), el(1, "Pane", "", (0, 0, 800, 600))]
    rows = [{"path": [0, 2], "role": "Button", "name": "Bold", "box": [5, 5, 25, 25]},
            {"path": [1], "role": "Edit", "name": "Pin", "box": [5, 50, 90, 70], "password": True},
            {"path": [2], "role": "Text", "name": "just text", "box": [5, 80, 90, 90]}]
    win = reading(Client(read_tree=tree(flat, msaa=rows), read_screen_text=words()))
    state = win.observe()
    assert by(state, "Bold")["seen"].startswith("by MSAA") and by(state, "Pin")["secret"] == "a password"
    assert "just text" not in [c["label"] for c in state["controls"]]
    assert win.elements[by(state, "Bold")["id"]]["msaa"]["path"] == (0, 2)


@pytest.mark.parametrize("code", ["not_running", "timeout", "bad_answer", "refused", "policy_denied"])
def test_when_control_cannot_read_cuse_does(reading, monkeypatch, code):
    from agent.native import bulk, control_tree, window
    from cuse.control_client import ControlError
    client = Client(read_tree=ControlError(code, "no"), read_screen_text=ControlError(code, "no"))
    win = reading(client)
    own = control_tree.build(tree(form()), HWND)            # what cuse's own reader would find
    monkeypatch.setattr(window.auto, "ControlFromHandle", lambda h: own)
    monkeypatch.setattr(bulk, "cached", lambda w, cap=0: own)
    monkeypatch.setattr(window.Window, "_pixels", lambda self: None)
    assert by(win.observe(), "Save")
    assert win.read_how != "control" and win.control_why == code
    win.observe()
    assert win.control_why == code                          # still why, not that it was not asked again
    asked = [a for a, _ in client.calls].count("read_tree")
    assert asked == (2 if code in ("timeout", "policy_denied") else 1)     # not there, or no session for cuse: not asked at every read


def test_the_python_reader_stays_the_default(reading):
    from agent.native import window
    assert window.Window(7, bring_to_front=False).reads == "python"


# ---------------------------------------------------------------- the elements themselves

def node(elements, name):
    from agent.native import control_tree
    todo = [control_tree.build(tree(elements), HWND)]
    while todo:
        n = todo.pop()
        if n.Name == name:
            return n
        todo += n.GetChildren()
    raise AssertionError(name)


def test_tree_order_parents_and_processes():
    from agent.native import control_tree
    elements = [el(0, "Window", "Frame", pid=1), el(1, "Pane", "a", pid=2), el(2, "Button", "b"), el(1, "Pane", "c")]
    root = control_tree.build(tree(elements), HWND)
    a, c = root.GetChildren()
    b, = a.GetChildren()
    assert (a.Name, b.Name, c.Name) == ("a", "b", "c")
    assert (a.ProcessId, b.ProcessId, c.ProcessId) == (2, 2, 1)
    assert b.GetParentControl() is a and b.GetTopLevelControl() is root
    assert b.GetRuntimeId()[0] == 42


def test_after_the_read_an_element_answers_for_itself_again(monkeypatch):
    """What control reported is only for the read: an action must see the app as it is now."""
    import uiautomation as auto
    from agent.native import control_tree, window
    field = node(form(), "Name")
    value = auto.PatternId.ValuePattern
    assert field.GetPattern(value).Value == "Rent"
    live = SimpleNamespace(GetPattern=lambda p: SimpleNamespace(Value="typed since"), Name="Renamed", ControlTypeName="EditControl",
                           GetChildren=lambda: ["new"])
    monkeypatch.setattr(control_tree.Node, "live", property(lambda self: live))
    field.close()
    assert field.GetPattern(value).Value == "typed since" and field.GetChildren() == ["new"]
    assert field.fresh() is live
    # A pattern the app does not have costs no call.
    assert field.GetPattern(auto.PatternId.TogglePattern) is None
    button = node(form(), "Save")
    win = window.Window.__new__(window.Window)
    live.ControlTypeName = "ButtonControl"
    assert win._stale({"id": "1", "kind": "click"}, button, {"1": ("ButtonControl", "Save")}) == {"why": "stale", "now": "'Renamed' now"}


def test_an_element_that_is_gone_does_not_exist(monkeypatch):
    from agent.native import control_tree

    def gone(self):
        raise control_tree.Gone("gone")
    monkeypatch.setattr(control_tree.Node, "_find", gone)
    button = node(form(), "Save")
    button.close()
    assert button.Exists(0, 0) is False


def test_the_live_element_among_several_with_one_id():
    """A WinForms menu item has its parent's runtime id: kind, name and place tell them apart."""
    from agent.native import control_tree
    import uiautomation as auto

    def com(name, ctype, box):
        return SimpleNamespace(CurrentName=name, CurrentControlType=ctype,
                               CurrentBoundingRectangle=SimpleNamespace(left=box[0], top=box[1], right=box[2], bottom=box[3]))
    menu = auto.ControlType.MenuItemControl
    file, open_ = com("File", menu, (0, 0, 40, 20)), com("Open", menu, (0, 20, 90, 40))
    n = node([el(0, "Window", "w"), el(1, "MenuItem", "Open", (0, 20, 90, 40))], "Open")
    assert n._pick([file, open_]) is open_
    assert n._pick([file]) is file              # renamed since: found, and _stale says so
    with pytest.raises(control_tree.Gone):
        n._pick([])


def test_an_element_only_the_raw_view_shows_is_found_again(monkeypatch):
    """control reads the raw view. A plain FindAll searches the control view, so what only the raw view has was never found
    again while it was on the screen (4 groups of the NVIDIA overlay, 23 Dec)."""
    import uiautomation as auto
    from uiautomation import uiautomation as lib
    from agent.native import control_tree
    button = SimpleNamespace(CurrentName="Save", CurrentControlType=auto.ControlType.ButtonControl)

    def among(*found):
        return SimpleNamespace(Length=len(found), GetElement=lambda i: found[i])
    raw = [button]
    top = SimpleNamespace(FindAll=lambda scope, cond: among(),
                          FindAllBuildCache=lambda scope, cond, request: among(*(raw if request.TreeFilter == "raw" else ())))
    uia = SimpleNamespace(ElementFromHandle=lambda hwnd: top, RawViewCondition="raw", CreatePropertyCondition=lambda what, value: (what, list(value)),
                          CreateTrueCondition=lambda: None,
                          CreateCacheRequest=lambda: SimpleNamespace(TreeFilter="control", AddProperty=lambda p: None))
    monkeypatch.setattr(lib._AutomationClient, "instance", classmethod(lambda cls: SimpleNamespace(IUIAutomation=uia)))
    n = node(form(), "Save")
    assert n._find() is button
    raw.clear()
    with pytest.raises(control_tree.Gone):
        n._find()


def test_two_that_could_both_be_it_are_neither():
    """Neither stands where the read saw it, and nothing else tells them apart: the wrong one could be pressed."""
    from agent.native import control_tree
    import uiautomation as auto

    def com(name, left):
        return SimpleNamespace(CurrentName=name, CurrentControlType=auto.ControlType.ButtonControl,
                               CurrentBoundingRectangle=SimpleNamespace(left=left, top=0, right=left + 40, bottom=20))
    n = node([el(0, "Window", "w"), el(1, "Button", "Save", (0, 0, 40, 20))], "Save")
    with pytest.raises(control_tree.Gone):
        n._pick([com("Save", 100), com("Save", 200)])
    there = com("Save", 0)
    assert n._pick([com("Save", 100), there]) is there
    moved = com("Save", 300)
    assert n._pick([com("File", 100), moved]) is moved
    assert n._pick([moved, com("Save", 300)]) is moved      # the raw view can give one element twice


# ---------------------------------------------------------------- the switch

def test_the_setting_chooses_the_reader(monkeypatch):
    from cuse import schema
    from cuse.tools import app
    assert schema.TABLES["desktop"]["reads"][1] == ("python", "control")
    made = []

    class Desk:
        def window(self, hwnd):
            made.append(SimpleNamespace(reads="python", own_desktop=hwnd == 2))
            return made[-1]
    monkeypatch.setattr(app, "DESKTOP", Desk())

    def ctx(**desktop):
        return SimpleNamespace(state={}, config=SimpleNamespace(desktop=desktop, manifest=None))
    assert app._surface(ctx(), 1).reads == "python"
    assert app._surface(ctx(reads="control"), 1).reads == "control"
    assert app._surface(ctx(reads="control"), 2).reads == "python"     # cuse's hidden desktop: control is not there yet (phase 4)


def test_a_projects_own_file_cannot_switch_it(tmp_path):
    from cuse import config
    (tmp_path / ".cuse").mkdir()
    (tmp_path / ".cuse" / "cuse.toml").write_text('[desktop]\nreads = "control"\n', encoding="utf-8")
    assert (config.load(workdir=tmp_path).desktop or {}).get("reads") != "control"


def test_the_survey_reads_menus_and_shortcuts_from_control(monkeypatch):
    from agent.native import control_tree
    from cuse.tools import app
    elements = [el(0, "Window", "Paint", pid=7, hwnd=HWND), el(1, "MenuBar"), el(2, "MenuItem", "File", access_key="Alt+F"),
                el(3, "MenuItem", "Save", shortcut="Ctrl+S"), el(1, "Button", "Undo", shortcut="Ctrl+Z")]
    monkeypatch.setattr(control_tree, "_client", Client(read_tree=tree(elements)))
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    desk = app.Desktop.__new__(app.Desktop)
    assert desk.survey(HWND, reads="control") == {
        "menus": [{"name": "File", "key": "Alt+F", "items": [{"name": "Save", "key": "Ctrl+S"}]}], "shortcuts": [("Undo", "Ctrl+Z")]}


def test_a_text_area_without_a_value_is_filled_in_from_the_same_read(reading, monkeypatch):
    from cuse.tools import app
    win = reading(Client(read_tree=tree(form()), read_screen_text=words()))
    state = win.observe()
    monkeypatch.setattr(app, "_read_field", lambda e: pytest.fail("asked the app again"))
    app._fill_values(win, state)
    assert by(state, "Notes")["value"] == "line one"


# ---------------------------------------------------------------- pressing what the older tree named

class Acc:
    """An IAccessible with children."""

    def __init__(self, name, role, *kids):
        self.name, self.role, self.kids, self.pressed = name, role, kids, 0

    def accDoDefaultAction(self, child):
        self.pressed += 1


@pytest.fixture
def older(monkeypatch):
    from agent.native import msaa
    bold = Acc("Bold", 0x2B)
    monkeypatch.setattr(msaa, "_accessible", lambda hwnd: Acc("", 0x0A, Acc("bar", 0x16, Acc("Italic", 0x2B), bold)))
    monkeypatch.setattr(msaa, "_children", lambda acc: [(k, 0) for k in acc.kids])
    monkeypatch.setattr(msaa, "_props", lambda acc, child: (acc.name, acc.role, 0, None, None))
    return bold


def test_an_item_control_named_is_found_by_its_path_and_pressed(older):
    from agent.native import msaa
    assert msaa.press({"name": "Bold", "role": "button", "path": (0, 1)}, hwnd=HWND) is True
    assert older.pressed == 1


@pytest.mark.parametrize("item", [{"name": "Bold", "role": "button", "path": (0, 0)},       # another one is there now
                                  {"name": "Bold", "role": "link", "path": (0, 1)},
                                  {"name": "Bold", "role": "button", "path": (0, 7)}])
def test_an_item_that_is_something_else_now_is_not_pressed(older, item):
    from agent.native import msaa
    assert msaa.press(item, hwnd=HWND) is False
    assert older.pressed == 0


@pytest.mark.parametrize("fails", [False, True])
def test_a_read_ends_with_observe_also_when_it_fails(reading, monkeypatch, fails):
    from agent.native import window
    win = reading(Client(read_tree=tree(form()), read_screen_text=words()))
    if fails:
        monkeypatch.setattr(window.Window, "_fill_gap", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("broke")))
        monkeypatch.setattr(window.Window, "_ocr_lines", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("broke")))
    try:
        win.observe()
    except Exception:
        assert fails
    root = win._control_reads[HWND].root
    assert root._tree.reading is False


# ---- a window whose tree is too big or broken for one search (Word after its start screen, 23 Dec)

class Com:
    """An element of the app. `search`: what a search of everything below it does, as Word's window did: nothing found and no error,
    though its children, asked for level by level, are all there."""

    def __init__(self, name, rid, *kids, box=(0, 0, 9, 9), listing=None, search=None):
        import uiautomation as auto
        self.CurrentName, self.rid, self.kids, self.listing, self.search = name, rid, kids, listing, search
        self.CurrentControlType = auto.ControlType.ButtonControl
        self.CurrentBoundingRectangle = SimpleNamespace(**dict(zip(("left", "top", "right", "bottom"), box)))
        self.listed = 0

    def GetCachedPropertyValue(self, prop):
        return self.rid

    def FindAllBuildCache(self, scope, cond, request):
        assert request.TreeFilter == "raw", "control reads the raw view"
        if scope == 7:
            if self.search:
                raise self.search
            return None
        assert scope == 2
        self.listed += 1
        if self.listing:
            raise self.listing
        return SimpleNamespace(Length=len(self.kids), GetElement=lambda i: self.kids[i])


def com_error(code=-2147467259):
    from _ctypes import COMError
    return COMError(code, "Unspecified error", (None, None, None, 0, None))


def looked_up(monkeypatch, top, name="Save", rid="7.2"):
    from uiautomation import uiautomation as lib
    uia = SimpleNamespace(ElementFromHandle=lambda hwnd: top, RawViewCondition="raw", CreatePropertyCondition=lambda what, value: None,
                          CreateTrueCondition=lambda: None, CreateCacheRequest=lambda: SimpleNamespace(TreeFilter="control", AddProperty=lambda p: None))
    monkeypatch.setattr(lib._AutomationClient, "instance", classmethod(lambda cls: SimpleNamespace(IUIAutomation=uia)))
    return node([el(0, "Window", "w"), {**el(1, "Button", name, (0, 0, 9, 9)), "id": rid}], name)


@pytest.mark.parametrize("search", [None, com_error()])
def test_what_a_search_misses_is_found_level_by_level(monkeypatch, search):
    """Word's Save: read by levels, "no longer there" for every search of the whole window. A branch that cannot be listed is passed over."""
    save = Com("Save", (7, 2))
    top = Com("w", (1,), Com("dead", (5,), listing=com_error()), Com("ribbon", (6,), Com("other", (7, 1)), save), search=search)
    n = looked_up(monkeypatch, top)
    assert n._find() is save and n._live is None


def test_what_is_gone_is_gone_after_the_levels_too(monkeypatch):
    from agent.native import control_tree
    top = Com("w", (1,), Com("ribbon", (6,), Com("other", (7, 1))))
    n = looked_up(monkeypatch, top)
    with pytest.raises(control_tree.Gone):
        n._find()
    assert n.Exists() is False and top.listed == 2        # asked anew each time, nothing kept


def test_a_window_that_is_gone_is_not_an_error(monkeypatch):
    from agent.native import control_tree
    top = Com("w", (1,), listing=com_error(-2147220991), search=com_error(-2147220991))
    with pytest.raises(control_tree.Gone):
        looked_up(monkeypatch, top)._find()


def test_two_in_different_places_found_by_levels_are_neither(monkeypatch):
    from agent.native import control_tree
    top = Com("w", (1,), Com("Save", (7, 2), box=(20, 0, 29, 9)), Com("pane", (6,), Com("Save", (7, 2), box=(40, 0, 49, 9))))
    with pytest.raises(control_tree.Gone, match="more than one"):
        looked_up(monkeypatch, top)._find()


@pytest.mark.parametrize("limit, value", [("LEVELS_MOST", 3), ("LEVELS_FOR", -1.0)])
def test_the_walk_ends_and_one_found_until_then_is_not_taken(monkeypatch, limit, value):
    """A second one could be in the part that was not looked at."""
    from agent.native import control_tree
    monkeypatch.setattr(control_tree, limit, value, raising=False)
    top = Com("w", (1,), Com("Save", (7, 2)), *(Com("more", (8, i)) for i in range(9)))
    with pytest.raises(control_tree.Gone, match="too much"):
        looked_up(monkeypatch, top)._find()
