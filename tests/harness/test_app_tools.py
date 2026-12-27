"""The app_* tools: unit tests over a stand-in desktop and Window, then live ones.

The stand-ins play a small app (a counter, a name field, a size dropdown, a
button that opens a dialog) the way agent.native.window.Window reports one:
its own ids renumbered on every read, controls with UI Automation runtime ids,
a fingerprint per read. No window, no mouse, no keyboard.

The live tests (CUSE_DESKTOP_TESTS=1) open their own Notepad and Calculator,
work them in the background, and close them by handle at the end. They never
type into or close a window they did not open.
"""
import contextlib
import hashlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from cuse.config import Config
from cuse.tools import app
from cuse.tools.registry import get
from cuse.types import Context

NAMES = ["app_list", "app_open", "app_read", "app_click", "app_fill", "app_select", "app_key",
         "app_scroll", "app_click_at", "app_close"]


# ------------------------------------------------------------------ stand-ins

class El:
    """A UI Automation element as far as the tools look at one."""

    def __init__(self, rid, ct):
        self.rid, self.ControlTypeName = rid, ct

    def GetRuntimeId(self):
        return [42, self.rid]


CT = {"button": "ButtonControl", "fill": "EditControl", "select": "ComboBoxControl"}


class Model:
    """The app behind one window: rows of controls and lines of text."""

    def __init__(self, title="Counter"):
        self.title = title
        self.count = 0
        self.rows = [
            {"rid": 1, "kind": "click", "role": "button", "label": "Add"},
            {"rid": 2, "kind": "fill", "role": "textbox", "label": "Name", "value": ""},
            {"rid": 3, "kind": "select", "role": "dropdown", "label": "Size", "value": "Small",
             "options": [{"label": "Small"}, {"label": "Large"}]},
            {"rid": 4, "kind": "click", "role": "button", "label": "Open dialog"},
            {"rid": 5, "kind": "click", "role": "button", "label": "Nothing"},
        ]
        self.text = ["Count is 0"]


class FakeWindow:
    def __init__(self, hwnd, desk):
        self.hwnd, self.desk = hwnd, desk
        self.m = desk.models[hwnd]
        self.elements = {}
        self._no_posts = set()
        self._scrolls = {}
        self.calls = []
        self.rung = "pattern"           # how act() says it pressed
        self.escalated = []
        self.snapshot = 0
        self.quiet_read = True

    # reading
    def observe(self):
        self.calls.append("observe")
        self.elements = {}
        controls = []
        for n, r in enumerate(self.m.rows, 1):
            c = {k: v for k, v in r.items() if k != "rid"}
            c.update(id=str(n), where=c.get("where", "in view"), snap=self.snapshot + 1)
            self.elements[c["id"]] = El(r["rid"], CT.get(r["kind"] if r["kind"] != "click" else "button"))
            controls.append(c)
        self.snapshot += 1
        state = {"url": "", "title": self.m.title, "text": "\n".join(self.m.text), "controls": controls,
                 "dialogs": [], "popups": [], "kept_local": [], "scrollables": [], "omitted": 0}
        blob = json.dumps([state["title"], state["text"], [{k: c.get(k) for k in ("label", "value")}
                                                           for c in controls]], sort_keys=True)
        state["fingerprint"] = hashlib.sha256(blob.encode()).hexdigest()[:16]
        return state

    def _row(self, control):
        el = self.elements.get(control["id"])
        return next((r for r in self.m.rows if el and r["rid"] == el.rid), None)

    def _element(self, control):
        return self.elements.get(control["id"]), {}

    def _stale(self, control, element, read_as=None):
        row = self._row(control)
        if row is None or row["label"] != control["label"]:
            return {"why": "stale", "now": "renamed"}
        return None

    # acting: control does none of it here
    def control_fill(self, element, text):
        return None

    def real_key(self, combo):
        return False

    def real_text(self, text):
        return False

    def act(self, control, text=None, option=None):
        self.calls.append(("act", control["label"], text, option))
        row = self._row(control)
        if row is None or (stale := self._stale(control, None)):
            return False, stale or {"why": "it is no longer there"}
        if option is not None:
            labels = [o["label"] for o in row.get("options") or ()] or self.desk.hidden_options
            if option["label"] not in labels:
                return False, {"why": "the list has no it", "options": labels}
            row["value"] = option["label"]
            return True, {"value": option["label"], "rung": "pattern"}
        if row["label"] == "Add" and self.rung != "dead":
            self.m.count += 1
            self.m.text = [f"Count is {self.m.count}"]
        if row["label"] == "Open dialog":
            self.desk.add(77, "Settings", pid=self.desk.windows[self.hwnd]["pid"], owner=self.hwnd,
                          model=Model("Settings"))
        return True, {"rung": "posted" if self.rung in ("posted", "dead") else "pattern"}

    def escalate(self, control):
        self.escalated.append(control["label"])
        if self._row(control)["label"] == "Add":
            self.m.count += 1
            self.m.text = [f"Count is {self.m.count}"]
        return True, {"rung": "real"}

    def _set_text(self, el, text):
        row = next(r for r in self.m.rows if r["rid"] == el.rid)
        row["value"] = self.desk.field_filter(text)
        return True

    @contextlib.contextmanager
    def _front_kept(self, wait=0.0):
        yield

    @contextlib.contextmanager
    def _borrowed(self):
        self.calls.append("borrowed")
        yield

    def post_chars(self, text):
        self.calls.append(("chars", text))
        return True

    def _focus(self, hwnd):
        return hwnd

    def _shortcut_of(self, keys):
        return None

    def scroll_in(self, panel, way):
        return True

    def _post_click_at(self, x, y):
        self.calls.append(("post_at", x, y))
        return True, {}

    def _real_click_at(self, x, y):
        self.calls.append(("real_at", x, y))
        return True, {}

    def give_front_back(self):
        pass


class FakeDesktop:
    def __init__(self):
        self.windows = {}       # hwnd -> {title, pid, owner, app}
        self.models = {}
        self.order = []
        self.closed = []
        self.made = []
        self.surfaces = {}
        self.elevated_pids = set()
        self.is_locked = self.is_uac = False
        self.launches = []
        self.on_launch = None
        self.pix = b"a"
        self.hidden_options = []
        self.field_filter = lambda t: t
        self.user32 = None

    def add(self, hwnd, title, pid=100, owner=0, app="counter", model=None):
        self.windows[hwnd] = {"title": title, "pid": pid, "owner": owner, "app": app}
        self.models[hwnd] = model or Model(title)
        self.order.insert(0, hwnd)

    def top_windows(self):
        return [h for h in self.order if h in self.windows and not self.windows[h]["owner"]]

    def windows_of(self, pid):
        return [h for h in self.order if h in self.windows and self.windows[h]["pid"] == pid]

    def title(self, h):
        return self.windows.get(h, {}).get("title", "")

    def pid(self, h):
        return self.windows.get(h, {}).get("pid", 0)

    def exists(self, h):
        return h in self.windows

    def framed(self, h):
        return True

    def cloaked(self, h):
        return False

    def owner(self, h):
        return self.windows.get(h, {}).get("owner", 0)

    def root_owner(self, h):
        return self.owner(h) or h

    def app_of(self, h):
        return self.windows.get(h, {}).get("app", "")

    def foreground(self):
        return 0

    def post_close(self, h):
        self.closed.append(h)
        self.windows.pop(h, None)

    def rect(self, h):
        return (100, 100, 500, 400)

    def pixels(self, h):
        return self.pix

    def elevated(self, pid):
        return pid in self.elevated_pids

    def locked(self):
        return self.is_locked

    def uac(self):
        return self.is_uac

    def lock_foreground(self, on):
        self.__dict__.setdefault("locks", []).append(on)
        return True

    def start_apps(self):
        return {"Counter": "Fake.Counter_1!App", "Counter Pro": "Fake.CounterPro!App", "Notes": "Fake.Notes!App"}

    def default_app(self, suffix):
        return None

    def expected(self, h, expect):
        return True

    def launch(self, spec):
        self.launches.append(spec)
        if self.on_launch:
            self.on_launch(spec)

    def window(self, h):
        self.made.append(h)
        w = self.surfaces[h] = FakeWindow(h, self)
        return w


@pytest.fixture
def desk(monkeypatch):
    d = FakeDesktop()
    d.add(10, "Counter")
    monkeypatch.setattr(app, "DESKTOP", d)
    monkeypatch.setattr(app, "_sleep", lambda s: None)
    monkeypatch.setattr(app, "UNCHANGED_WAIT", 0)
    monkeypatch.setattr(app, "VALUE_WAIT", 0)
    monkeypatch.setattr(app, "OPEN_WAIT", 0.05)
    monkeypatch.setattr(app, "CLOSE_WAIT", 0)
    monkeypatch.setattr(app, "_in_browser", lambda el: False)
    monkeypatch.setattr(app, "_value_pattern", lambda el: None)

    def read_field(el):
        for m in d.models.values():
            for r in m.rows:
                if r["rid"] == el.rid and r["kind"] == "fill":
                    return r.get("value") or ""
        return ""
    monkeypatch.setattr(app, "_read_field", read_field)
    monkeypatch.setattr(app, "_type_real", lambda win, el, text: win.calls.append(("typed", text)))
    monkeypatch.setattr(app, "_post_key", lambda hwnd, vk: d.surfaces[10].calls.append(("key", vk)))
    monkeypatch.setattr(app, "_real_key", lambda win, combo: win.calls.append(("real_key", combo)))
    return d


def new_ctx(**config):
    return Context(goal="", session=None, workdir=Path("."), config=Config(**config), cancel=threading.Event())


@pytest.fixture
def ctx(desk):
    """A run that opened window 10 and has read it."""
    c = new_ctx()
    app._claim(c, 10)
    app._touch(c, 10)
    call(c, "app_read", window=0, mode="both")
    return c


def call(ctx, name, **args):
    return get(name).run(args, ctx)


def sid(ctx, label):
    for c in ctx.state["app_seen"]["controls"].values():
        if c["label"] == label:
            return c["sid"]
    raise AssertionError(f"no control {label!r}")


# ------------------------------------------------------------------ registry and reading

def test_ten_tools_registered_with_flat_schemas():
    for n in NAMES:
        t = get(n)
        assert t and t.toolset == "app", n
        p = t.parameters
        optional = {"since", "full"} if n == "app_read" else set()     # diff and full reads (24 Nov)
        if n in ("app_click", "app_fill", "app_select"):
            optional = {"id", "label"}                  # one or the other (speed-screen.md part 10)
        assert p["required"] == [k for k in p["properties"] if k not in optional]
        assert p["additionalProperties"] is False
    assert {n for n in NAMES if get(n).effect == "read"} == {"app_list", "app_read"}
    assert all(get(n).facts for n in ("app_open", "app_click", "app_fill", "app_select", "app_key"))


def test_read_is_the_compact_form(ctx):
    r = call(ctx, "app_read", window=0, mode="both")
    assert r.ok and r.signature
    lines = r.text.splitlines()
    assert lines[0] == 'WINDOW "Counter" (counter)'
    assert '[1] button "Add"' in lines
    assert '[3] select "Size" = "Small" {Small | Large}' in lines
    assert lines[lines.index("TEXT") + 1] == "Count is 0"
    assert ctx.state["surface_read"]().startswith('WINDOW "Counter"')


def test_read_modes(ctx):
    assert "TEXT" not in call(ctx, "app_read", window=0, mode="controls").text
    text = call(ctx, "app_read", window=0, mode="text").text
    assert "[1]" not in text and "Count is 0" in text
    assert not call(ctx, "app_read", window=0, mode="all").ok


def test_a_long_field_value_is_given_whole_in_text(ctx, desk):
    desk.models[10].rows[1]["value"] = "line one\r\n" + "x" * 200
    text = call(ctx, "app_read", window=0, mode="text").text
    assert 'FIELD [2] "Name" holds:\nline one\n' + "x" * 200 in text


def test_the_window_is_made_pinned_quiet_and_patterns_first(monkeypatch):
    made = {}

    class Recorder:
        def __init__(self, pid, **kw):
            made.update(kw, pid=pid)
    monkeypatch.setattr(app, "Window", Recorder)
    monkeypatch.setattr(app.native, "_pid", lambda h: 4242)
    w = app.Desktop.window(app.DESKTOP, 5)
    assert made == {"pid": 4242, "anchor": 5, "only_anchor": True, "quiet_read": True, "patterns_first": True}
    assert w.background is True


def test_a_quiet_read_opens_no_dropdown_and_asks_no_model(monkeypatch):
    """The real Window, quiet: a closed dropdown's options come only from the tree, and a
    region OCR finds empty is left empty, never sent to the vision model."""
    from agent.native import window as native

    class Combo:
        ControlTypeName, Name = "ComboBoxControl", "Size"

        def GetChildren(self):
            return []

    w = native.Window(0, quiet_read=True)
    w._read_options = lambda c: (_ for _ in ()).throw(AssertionError("opened the dropdown"))
    monkeypatch.setattr(native, "_pattern", lambda el, pid: None)
    c = w._control(Combo(), "ComboBoxControl", "Size", None, None, "win")
    assert c["kind"] == "select" and "options" not in c

    class Gap:
        Name = "Folders"

        class BoundingRectangle:
            left, top, right, bottom = 0, 0, 200, 200

    from PIL import Image
    w._pixels = lambda: Image.new("RGB", (400, 400))
    monkeypatch.setattr(native.vision, "list_items",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("asked the vision model")))
    assert w._fill_gap(Gap(), "listitem", None, None, start=0) == []


def test_the_default_window_still_reads_options_by_opening(monkeypatch):
    from agent.native import window as native
    w = native.Window(0)
    assert not w.quiet_read and not w.patterns_first
    opened = []
    w._read_options = lambda c: opened.append(c) or ["A"]
    monkeypatch.setattr(native, "_pattern", lambda el, pid: None)

    class Combo:
        ControlTypeName = "ComboBoxControl"
    assert w._control(Combo(), "ComboBoxControl", "Size", None, None, "win")["options"] == [{"label": "A"}]
    assert opened


def test_a_read_sends_no_input(ctx, desk):
    w = desk.surfaces[10]
    w.calls.clear()
    call(ctx, "app_read", window=0, mode="both")
    assert w.calls == ["observe"]


# ------------------------------------------------------------------ ids

def test_ids_stay_with_their_control_across_reads(ctx, desk):
    add = sid(ctx, "Add")
    desk.models[10].rows.insert(0, {"rid": 9, "kind": "click", "role": "button", "label": "New"})
    r = call(ctx, "app_read", window=0, mode="controls")
    assert f'[{add}] button "Add"' in r.text and '[6] button "New"' in r.text
    assert call(ctx, "app_click", id=add).ok
    assert desk.models[10].count == 1


def test_a_control_gone_since_the_read_is_stale(ctx, desk):
    add = sid(ctx, "Add")
    desk.models[10].rows.pop(0)
    call(ctx, "app_read", window=0, mode="controls")
    r = call(ctx, "app_click", id=add)
    assert not r.ok and "read the window again" in r.text


def test_a_renamed_control_is_refused_not_misclicked(ctx, desk):
    add = sid(ctx, "Add")
    desk.models[10].rows[0]["label"] = "Delete everything"
    r = call(ctx, "app_click", id=add)
    assert not r.ok and r.changed is False and "changed since the window was read" in r.text
    assert desk.models[10].count == 0


def test_an_unknown_id_says_to_read(ctx):
    r = call(ctx, "app_click", id=99)
    assert not r.ok and "app_read" in r.text


def test_acting_before_any_read_says_to_read(desk):
    c = new_ctx()
    app._touch(c, 10)
    r = call(c, "app_click", id=1)
    assert not r.ok and "app_read" in r.text


# ------------------------------------------------------------------ click

def test_click_that_took_effect(ctx, desk):
    r = call(ctx, "app_click", id=sid(ctx, "Add"))
    assert r.ok and r.changed is True and r.signature
    assert "it took effect (through UI Automation)" in r.text
    assert "the window now says 'Count is 1'" in r.text
    assert "borrowed" not in r.text


def test_a_blind_click_that_did_nothing_goes_up_the_ladder(ctx, desk):
    w = desk.surfaces[10]
    w.rung = "dead"                         # the posted click lands nowhere
    r = call(ctx, "app_click", id=sid(ctx, "Add"))
    assert w.escalated == [] and "check with app_read before pressing it again" in r.text   # never twice by itself
    r = call(ctx, "app_click", id=sid(ctx, "Add"))      # asked again, having looked: a rung up
    assert w.escalated == ["Add"] and r.changed is True
    assert "pointer and keyboard were borrowed" in r.text


def test_a_pattern_press_that_changed_nothing_is_not_repeated(ctx, desk):
    w = desk.surfaces[10]
    r = call(ctx, "app_click", id=sid(ctx, "Nothing"))
    assert r.ok and r.changed is False and w.escalated == []
    assert "The app took the input" in r.text


def test_a_dropdown_or_field_is_not_clicked(ctx):
    assert "app_select" in call(ctx, "app_click", id=sid(ctx, "Size")).text
    assert "app_fill" in call(ctx, "app_click", id=sid(ctx, "Name")).text


def test_a_dialog_the_click_opened_becomes_the_window_and_is_read(ctx, desk):
    r = call(ctx, "app_click", id=sid(ctx, "Open dialog"))
    assert r.ok and r.changed
    assert 'It opened a dialog "Settings"' in r.text and 'WINDOW "Settings"' in r.text
    assert ctx.state["app_current"] == 77 and 77 in ctx.state["app_windows"]
    assert call(ctx, "app_read", window=0, mode="controls").text.startswith('WINDOW "Settings"')
    desk.windows.pop(77)                    # it closed: back to the window it came from
    assert call(ctx, "app_read", window=0, mode="controls").text.startswith('WINDOW "Counter"')


def test_new_controls_are_capped_at_25(ctx, desk):
    m = desk.models[10]

    def add_many(*a, **k):
        m.rows += [{"rid": 100 + n, "kind": "click", "role": "button", "label": f"B{n}"} for n in range(30)]
        return True, {"rung": "pattern"}
    desk.surfaces[10].act = add_many
    r = call(ctx, "app_click", id=sid(ctx, "Nothing"))
    rows = [l for l in r.text.splitlines() if l.startswith("[")]
    assert "NEW CONTROLS" in r.text and len(rows) == 25 and "and 5 more" in r.text


# ------------------------------------------------------------------ fill, select

def test_fill_puts_the_text_and_says_the_field_holds_it(ctx, desk):
    r = call(ctx, "app_fill", id=sid(ctx, "Name"), text="Ada")
    assert r.ok and r.changed and 'The field holds "Ada" now.' in r.text
    assert "by a window message" in r.text and desk.models[10].rows[1]["value"] == "Ada"


def test_fill_says_when_the_field_changed_the_text(ctx, desk):
    desk.field_filter = lambda t: t[:6]
    r = call(ctx, "app_fill", id=sid(ctx, "Name"), text="Adalbert")
    assert 'holds "Adalbe", not what was typed' in r.text
    assert ("typed", "Adalbert") not in desk.surfaces[10].calls       # the keyboard would only do the same
    # speed-screen.md 16: less than half of it kept is a field that ignored the value (an address
    # bar that went back to "D:\"): the real keyboard is tried once.
    desk.field_filter = lambda t: t[:3]
    r = call(ctx, "app_fill", id=sid(ctx, "Name"), text="Adalbert")
    assert ("typed", "Adalbert") in desk.surfaces[10].calls


def test_fill_types_at_the_keyboard_only_when_nothing_else_kept_it(ctx, desk, monkeypatch):
    w = desk.surfaces[10]
    w._set_text = lambda el, text: False
    call(ctx, "app_fill", id=sid(ctx, "Name"), text="Ada")
    assert ("typed", "Ada") in w.calls


def test_fill_refuses_a_password_and_a_terminal(ctx, desk):
    desk.models[10].rows[1]["label"] = "Password"
    call(ctx, "app_read", window=0, mode="controls")
    r = call(ctx, "app_fill", id=sid(ctx, "Password"), text="hunter2")
    assert not r.ok and "ask_user" in r.text
    desk.models[10].rows[1].update(label="Shell", role="terminal")
    call(ctx, "app_read", window=0, mode="controls")
    assert "shell_run" in call(ctx, "app_fill", id=sid(ctx, "Shell"), text="dir").text


@pytest.mark.parametrize("window_class, label", [("ConsoleWindowClass", "Text Area"),
                                                 ("Chrome_WidgetWin_1", "Terminal 1, powershell")])
def test_fill_refuses_a_console_window_and_a_terminal_inside_an_app(ctx, desk, monkeypatch, window_class, label):
    """internal notes, D1: as app_type does, whatever role the control was read as."""
    monkeypatch.setattr(app, "_window_class", lambda hwnd: window_class)
    desk.models[10].rows[1]["label"] = label
    call(ctx, "app_read", window=0, mode="controls")
    r = call(ctx, "app_fill", id=sid(ctx, label), text="dir")
    assert not r.ok and "shell_run" in r.text and desk.models[10].rows[1]["value"] == ""


def test_a_form_run_by_powershell_is_still_filled(ctx, desk, monkeypatch):
    """Its program is one of the gate's TERMINAL_EXES, its window is not a terminal."""
    monkeypatch.setattr(app, "_window_class", lambda hwnd: "WindowsForms10.Window.8.app.0.1")
    assert call(ctx, "app_fill", id=sid(ctx, "Name"), text="Ada").ok


def test_select_by_a_known_option(ctx, desk):
    r = call(ctx, "app_select", id=sid(ctx, "Size"), option="large")
    assert r.ok and r.changed and desk.models[10].rows[2]["value"] == "Large"


def test_select_lists_the_options_when_none_matches(ctx):
    r = call(ctx, "app_select", id=sid(ctx, "Size"), option="Huge")
    assert not r.ok and "Small | Large" in r.text


def test_select_with_options_unread_reports_what_the_list_showed(ctx, desk):
    del desk.models[10].rows[2]["options"]
    desk.hidden_options = ["Tiny", "Medium"]
    call(ctx, "app_read", window=0, mode="controls")
    r = call(ctx, "app_select", id=sid(ctx, "Size"), option="Huge")
    assert not r.ok and "Tiny | Medium" in r.text
    r = call(ctx, "app_select", id=sid(ctx, "Size"), option="med")
    assert r.ok and desk.models[10].rows[2]["value"] == "Medium"


# ------------------------------------------------------------------ keys, scroll, point

def test_key_is_posted_in_the_background(ctx, desk, monkeypatch):
    def enter(hwnd, vk):
        desk.models[10].text = ["Entered"]
    monkeypatch.setattr(app, "_post_key", enter)
    r = call(ctx, "app_key", keys="Enter")
    assert r.ok and r.changed and "by a window message" in r.text and "borrowed" not in r.text


def test_posted_keys_that_did_nothing_go_to_the_real_keyboard(ctx, desk):
    r = call(ctx, "app_key", keys="Escape")
    w = desk.surfaces[10]
    assert ("real_key", ["escape"]) in w.calls and 10 in w._no_posts
    assert "borrowed" in r.text


def test_real_keys_after_direct_ones_have_the_field_focused(ctx, desk, monkeypatch):
    """Unified control, phase 4: End sent straight to a field shows nothing, so it is pressed for real, in that field."""
    from contextlib import nullcontext
    did = []
    call(ctx, "app_read", window=0)
    w = desk.surfaces[10]
    monkeypatch.setattr(app, "_by_control", lambda win: True)
    monkeypatch.setattr(app, "_own_window", lambda win, c: 501)
    monkeypatch.setattr(app, "_send_posted", lambda win, fh, key="", text="": did.append(("posted", fh, key)) or "posted")
    monkeypatch.setattr(app, "_real_key", lambda win, combo: did.append(("real", combo)))
    monkeypatch.setattr(app, "_focus_filled", lambda c, h, win: did.append("focus") or "")
    monkeypatch.setattr(app.primitives, "wait_for_pause", lambda: None)
    monkeypatch.setattr(w, "_front_kept", lambda wait=0.0: nullcontext(), raising=False)
    monkeypatch.setattr(w, "_focus", lambda hwnd: 501, raising=False)
    app._st(ctx)["just_filled"] = (10, {"id": "1"})
    call(ctx, "app_key", keys="End")
    assert did == [("posted", 501, "end"), "focus", ("real", ["end"])]


@pytest.mark.parametrize("keys, went", [
    ("ctrl+a Delete", ["real ctrl+a", "real delete"]),                      # Notepad dropped a posted Delete here
    ("ctrl+End Down Enter", ["real ctrl+end", "real down", "real enter"]),
    ("Down ctrl+a Delete", ["posted down", "real ctrl+a", "real delete"]),
    ("ctrl+a Delete ctrl+Delete", ["real ctrl+a", "real delete", "real ctrl+delete"]),
    ("ctrl+a 7", ["real ctrl+a", "chars 7"]),                               # a character is taken where posted keys are not
    ("Down Enter", ["posted down", "posted enter"])])
def test_keys_after_a_real_one_are_real_too(ctx, desk, monkeypatch, keys, went):
    """Issue 98: a real key takes the front and gives it back, so a key posted after it can be lost, and what the real
    one changed hides that from the check that repeats dropped keys."""
    did = []
    w = desk.surfaces[10]

    def saw(what):
        did.append(what)
        desk.models[10].text = [what]           # every key shows something in the window
    monkeypatch.setattr(app, "_send_posted", lambda win, fh, key="", text="": saw(f"posted {key or text}") or "posted")
    monkeypatch.setattr(app, "_real_key", lambda win, combo: saw("real " + "+".join(combo)))
    monkeypatch.setattr(w, "post_chars", lambda text: saw(f"chars {text}") or True, raising=False)
    r = call(ctx, "app_key", keys=keys)
    assert r.ok and did == went


def test_characters_go_as_characters_and_bad_keys_are_refused(ctx, desk):
    call(ctx, "app_key", keys="7 +")
    assert ("chars", "7") in desk.surfaces[10].calls
    assert not call(ctx, "app_key", keys="ctrl+blorp").ok
    assert not call(ctx, "app_key", keys="win+r").ok
    assert "app_close" in call(ctx, "app_key", keys="alt+F4").text


def test_scroll_with_nothing_to_scroll(ctx):
    r = call(ctx, "app_scroll", direction="down", id="0")
    assert r.ok and r.changed is False and "Nothing in this window scrolls" in r.text


def test_click_at_a_drawn_point_goes_by_message_first(ctx, desk):
    w = desk.surfaces[10]
    w._post_click_at = lambda x, y: (setattr(desk, "pix", b"b"), (True, {}))[1]
    r = call(ctx, "app_click_at", x=10, y=20)
    assert r.ok and r.changed and not any(c[0] == "real_at" for c in w.calls if isinstance(c, tuple))
    assert not call(ctx, "app_click_at", x=900, y=20).ok


def test_click_at_that_changed_nothing_uses_the_real_pointer(ctx, desk):
    r = call(ctx, "app_click_at", x=10, y=20)
    assert ("real_at", 110, 120) in desk.surfaces[10].calls and "borrowed" in r.text


def test_click_at_is_not_fooled_by_one_half_drawn_picture(ctx, desk):
    gives = [b"a", b"half", b"a"]
    desk.pixels = lambda h: gives.pop(0) if gives else b"a"
    r = call(ctx, "app_click_at", x=10, y=20)
    assert ("real_at", 110, 120) in desk.surfaces[10].calls and "nothing in the window changed" in r.text


def test_click_at_takes_no_second_picture_when_the_controls_tell(ctx, desk, monkeypatch):
    taken = []
    desk.pixels = lambda h: taken.append(h) or b"a"
    settle = app._settle
    monkeypatch.setattr(app, "_settle", lambda *a, **k: {**settle(*a, **k), "fingerprint": "another"})
    assert call(ctx, "app_click_at", x=10, y=20).changed and taken == [10]


# ------------------------------------------------------------------ who may act

def test_an_elevated_window_is_refused(ctx, desk):
    desk.elevated_pids.add(100)
    for name, args in (("app_read", {"window": 0, "mode": "both"}), ("app_click", {"id": 1})):
        r = call(ctx, name, **args)
        assert not r.ok and "administrator" in r.text and "ask_user" in r.text


def test_a_locked_screen_and_a_uac_prompt_are_refused(ctx, desk):
    desk.is_locked = True
    r = call(ctx, "app_click", id=1)
    assert not r.ok and "locked" in r.text and desk.models[10].count == 0
    desk.is_locked, desk.is_uac = False, True
    r = call(ctx, "app_read", window=0, mode="both")
    assert not r.ok and "UAC" in r.text
    assert not call(ctx, "app_open", target="Counter").ok and not desk.launches


def test_a_local_only_app_is_not_read_for_a_hosted_driver(desk, monkeypatch):
    monkeypatch.setattr(app.agent_config, "LOCAL_ONLY_APPS", ("keepass",))
    desk.add(20, "Vault", pid=200, app="KeePass")
    hosted = new_ctx(models={"driver": ["deepseek:x"]}, providers={"deepseek": {"kind": "openai",
                                                                                 "url": "https://api.deepseek.com"}})
    call(hosted, "app_list")
    n = next(k for k, h in hosted.state["app_list"].items() if h == 20)
    assert '"(title kept local)"' in call(hosted, "app_list").text
    r = call(hosted, "app_read", window=n, mode="both")
    assert not r.ok and "local-only" in r.text and "Vault" not in r.text
    local = new_ctx(models={"driver": ["ollama:q"]}, providers={"ollama": {"kind": "ollama"}})
    call(local, "app_list")
    assert call(local, "app_read", window=n, mode="both").ok


# ------------------------------------------------------------------ list, open, close

def test_list_marks_the_runs_own_windows(ctx, desk):
    desk.add(30, "Person's notes", pid=300, app="notes")
    r = call(ctx, "app_list")
    assert '"Counter" (counter) - opened by this run, last used' in r.text
    assert '"Person\'s notes" (notes)' in r.text and r.text.count("opened by this run") == 1


def test_open_starts_the_app_and_claims_only_its_new_window(desk):
    c = new_ctx()
    desk.on_launch = lambda spec: desk.add(40, "Counter", pid=400)
    r = call(c, "app_open", target="counter")
    assert r.ok and r.changed and desk.launches[0]["id"] == "Fake.Counter_1!App"
    assert c.state["app_windows"] == [40] and c.state["app_current"] == 40
    assert 'WINDOW "Counter"' in r.text


def test_open_that_brings_no_new_window_claims_nothing(desk):
    c = new_ctx()
    r = call(c, "app_open", target="Counter")
    assert not r.ok and not c.state.get("app_windows") and "already open" in r.text


def test_open_refuses_scripts_browsers_and_unknown_names(desk, tmp_path):
    c = new_ctx()
    script = tmp_path / "x.ps1"
    script.write_text("")
    assert "shell_run" in call(c, "app_open", target=str(script)).text
    assert "browser_open" in call(c, "app_open", target="Microsoft Edge").text
    assert "no installed app" in call(c, "app_open", target="Frobnicator").text
    assert not desk.launches


def test_close_refuses_a_window_the_run_did_not_open(ctx, desk):
    desk.add(30, "Person's notes", pid=300, app="notes")
    call(ctx, "app_list")
    n = next(k for k, h in ctx.state["app_list"].items() if h == 30)
    r = call(ctx, "app_close", window=n)
    assert not r.ok and "only the person closes it" in r.text and desk.closed == []


def test_close_a_window_the_run_opened(ctx, desk):
    r = call(ctx, "app_close", window=0)
    assert r.ok and desk.closed == [10] and ctx.state["app_windows"] == []


def test_end_of_run_closes_only_own_windows_by_handle(ctx, desk):
    desk.add(30, "Person's notes", pid=300, app="notes")
    desk.add(50, "Reused handle", pid=100)
    app._claim(ctx, 50)
    desk.windows[50]["pid"] = 999            # the handle now belongs to another process
    app.close(ctx)
    assert desk.closed == [10] and 30 in desk.windows and 50 in desk.windows
    assert "app_windows" not in ctx.state


# ------------------------------------------------------------------ facts

def test_facts_for_the_gate(ctx, desk, monkeypatch):
    f = get("app_click").facts({"id": sid(ctx, "Add")}, ctx)
    assert f == {"app": "counter", "role": "button", "label": "Add", "secret": False, "title": "Counter"}
    desk.models[10].rows[1]["label"] = "Password"
    call(ctx, "app_read", window=0, mode="controls")
    assert get("app_fill").facts({"id": sid(ctx, "Password"), "text": "x"}, ctx)["secret"] is True
    assert get("app_key").facts({"keys": "ctrl+s"}, ctx)["label"] == "keys ctrl+s"
    assert get("app_close").facts({"window": 0}, ctx)["label"] == "Counter"
    monkeypatch.setattr(app.surface, "ask_before_opening", lambda name: "LAUNCH: risky")
    f = get("app_open").facts({"target": "counter"}, ctx)
    assert f["app"] == "Counter" and f["path"] == "Fake.Counter_1!App" and f["kind"] == "system"
    monkeypatch.setattr(app.surface, "ask_before_opening", lambda name: None)
    assert "kind" not in get("app_open").facts({"target": "counter"}, ctx)


# ------------------------------------------------------------------ live

LIVE = pytest.mark.skipif(not os.getenv("CUSE_DESKTOP_TESTS"), reason="set CUSE_DESKTOP_TESTS=1: opens apps")


@pytest.fixture
def live(monkeypatch):
    """A run context whose windows are all closed at the end, by handle; and a check that the
    run never claims a window that was open before it."""
    before = set(app.DESKTOP.top_windows())
    c = new_ctx()
    yield c
    claimed = list(c.state.get("app_windows") or ())
    assert not set(claimed) & before, "claimed a window that was open before the test"
    app.close(c)


def _ids(ctx):
    return ctx.state["app_seen"]["controls"].values()


def _sid(ctx, label, kind=None):
    return next(c["sid"] for c in _ids(ctx) if c["label"] == label and (kind is None or c["kind"] == kind))


@LIVE
def test_live_notepad_typed_in_the_background_read_back_and_save_dialog_cancelled(live):
    front = app.DESKTOP.foreground()
    r = call(live, "app_open", target="Notepad")
    if not r.ok:
        pytest.skip(f"Notepad gave no new window of its own: {r.text}")
    hwnd = live.state["app_current"]
    print(f"\nNotepad read: {len(r.text)} chars")
    doc = next(c["sid"] for c in _ids(live) if c["kind"] == "fill")
    r = call(live, "app_fill", id=doc, text="cuse live test\nsecond line")
    assert r.ok and r.changed and "by a window message" in r.text and "borrowed" not in r.text
    text = call(live, "app_read", window=0, mode="text").text
    assert "cuse live test" in text
    r = call(live, "app_key", keys="End x")
    assert "cuse live testx" in call(live, "app_read", window=0, mode="text").text
    assert app.DESKTOP.foreground() == front or not front    # the person's window stayed in front
    r = call(live, "app_click", id=_sid(live, "File"))
    assert r.ok and r.changed
    r = call(live, "app_click", id=_sid(live, "Save as"))
    assert r.ok and "Save as" in r.text and live.state["app_current"] != hwnd
    assert "Not read, kept on this PC" in r.text           # its folders and files stay here
    cancel = _sid(live, "Cancel")
    r = call(live, "app_click", id=cancel)
    assert r.ok and r.changed and live.state["app_current"] == hwnd
    # Empty again, so it closes without asking and Notepad keeps nothing of the test.
    doc = next(c["sid"] for c in _ids(live) if c["kind"] == "fill")
    call(live, "app_fill", id=doc, text="")
    r = call(live, "app_close", window=0)
    if live.state["app_windows"]:
        call(live, "app_click", id=_sid(live, "Don't save"))
    assert not app.DESKTOP.exists(hwnd)


@LIVE
def test_live_calculator_buttons_pressed_and_result_read(live):
    r = call(live, "app_open", target="Calculator")
    if not r.ok:
        pytest.skip(f"Calculator gave no new window of its own: {r.text}")
    print(f"\nCalculator read: {len(r.text)} chars")
    for label in ("Seven", "Multiply by", "Six", "Equals"):
        r = call(live, "app_click", id=_sid(live, label))
        assert r.ok and r.changed, r.text
    assert "Display is 42" in call(live, "app_read", window=0, mode="text").text
    r = call(live, "app_key", keys="Escape")
    assert r.ok and "Display is 0" in call(live, "app_read", window=0, mode="text").text
    call(live, "app_key", keys="9 + 1 =")
    assert "Display is 10" in call(live, "app_read", window=0, mode="text").text


def test_open_locks_the_foreground_while_launching_and_releases_it(desk):
    """computer-use-next.md 7: the launching app cannot jump in front of the person's window."""
    c = new_ctx()
    seen = []
    desk.on_launch = lambda spec: (seen.append(list(desk.locks)), desk.add(41, "Counter", pid=410))
    assert call(c, "app_open", target="counter").ok
    assert seen == [[True]] and desk.locks == [True, False]


def test_a_value_of_several_lines_is_reported_line_by_line():
    from cuse.tools.browser_render import quote_value
    assert quote_value("eggs\r\nflour\nlemons") == '3 lines: "eggs", "flour", "lemons"'
    assert quote_value("one line") == '"one line"'


# ------------------------------------------------------------------ labels (speed-screen.md part 10)

class PickChecker:
    def __init__(self, key=None, p=0.95):
        self.key, self.p, self.asked = key, p, []

    def pick(self, question, facts, options):
        self.asked.append(options)
        return (self.key or next(iter(options)), self.p) if options else None


def test_a_click_by_its_exact_label_needs_no_id_and_no_model(ctx, desk):
    ctx.state["family"] = {"checker": PickChecker()}
    r = call(ctx, "app_click", label="add")
    assert r.ok and "clicked" in r.text and "Count is 1" in r.text
    assert ctx.state["family"]["checker"].asked == []


def test_a_label_no_control_matches_is_picked_by_the_decision_model_when_sure(ctx, desk):
    add = sid(ctx, "Add")
    ctx.state["family"] = {"checker": PickChecker(key=f"c{add}", p=0.93)}
    assert get("app_click").facts({"label": "the plus button"}, ctx)["label"] == "Add"
    r = call(ctx, "app_click", label="the plus button")
    assert r.ok and "Count is 1" in r.text
    assert len(ctx.state["family"]["checker"].asked) == 1      # the gate and the click share one pick


def test_an_unsure_pick_or_no_decision_model_presses_nothing(ctx, desk):
    ctx.state["family"] = {"checker": PickChecker(p=0.5)}
    assert get("app_click").facts({"label": "launch"}, ctx)["label"] == ""
    r = call(ctx, "app_click", label="launch")
    assert not r.ok and "nothing was done" in r.text
    ctx.state["family"] = {}
    assert not call(ctx, "app_click", label="something else").ok


def test_inside_a_list_the_first_read_that_shows_a_change_settles_it(ctx, desk, monkeypatch):
    slept = []
    monkeypatch.setattr(app, "_sleep", lambda s: slept.append(s))
    assert call(ctx, "app_click", id=sid(ctx, "Add")).ok and slept      # alone: a second read confirms
    slept.clear()
    ctx.state["fast_steps"] = True
    r = call(ctx, "app_click", id=sid(ctx, "Add"))
    assert r.ok and "Count is 2" in r.text and slept == []


def test_a_budgeted_settle_returns_the_read_so_far(monkeypatch):
    import time
    from cuse.tools import app
    reads = iter(range(1000))

    class Win:
        def observe(self):
            return {"fingerprint": str(next(reads)), "controls": []}      # never settles
    monkeypatch.setattr(app.DESKTOP, "exists", lambda h: True)
    monkeypatch.setattr(app, "_fill_values", lambda w, s: None)
    monkeypatch.setattr(app, "_register", lambda *a, **k: None)
    monkeypatch.setattr(app, "_sleep", lambda s: time.sleep(0.05))
    state = app._settle(None, 1, Win(), None, budget=0.2)
    assert state["cut"] is True


def test_a_settle_ends_when_the_action_opened_a_window(monkeypatch):
    """speed-screen.md 14: the window under a dialog it opened is not read until it settles."""
    from cuse.tools import app
    reads = iter(range(1000))
    opened = {"after": 0}

    class Win:
        def observe(self):
            return {"fingerprint": str(next(reads)), "controls": []}      # never settles
    monkeypatch.setattr(app.DESKTOP, "exists", lambda h: True)
    monkeypatch.setattr(app.DESKTOP, "pid", lambda h: 7)
    monkeypatch.setattr(app, "_fill_values", lambda w, s: None)
    monkeypatch.setattr(app, "_register", lambda *a, **k: None)
    monkeypatch.setattr(app, "_sleep", lambda s: None)

    def new_windows(ctx, hwnd, pid, before):
        opened["after"] -= 1
        return [99] if opened["after"] < 0 else []
    monkeypatch.setattr(app, "_new_windows", new_windows)
    ctx = __import__("types").SimpleNamespace(state={})
    state = app._settle(ctx, 1, Win(), "x", before_windows={1})
    assert state is not None and state["fingerprint"] == "0"            # one read, then it stopped
    opened["after"] = 0
    assert app._settle(ctx, 1, Win(), "x", before_windows={1})["fingerprint"] == "1"   # still one read


def test_a_bare_carriage_return_is_filled_as_a_line_break(monkeypatch):
    import re as _re
    from cuse.tools import app as app_mod
    src = open(app_mod.__file__, encoding="utf-8").read()
    assert 're.sub(r"\\r(?!\\n)", "\\n"' in src
    assert _re.sub(r"\r(?!\n)", "\n", "eggs\rflour\r\nlemons") == "eggs\nflour\r\nlemons"


def test_a_file_dialog_that_closed_says_what_is_at_the_path_typed(tmp_path):
    """speed-screen.md 16: the driver need not check the saved file with other tools."""
    import os
    import time as _t
    from cuse.tools import app
    c = Context(goal="", session=None, workdir=tmp_path, config=Config(root=tmp_path), cancel=threading.Event())
    saved = tmp_path / "shopping.txt"
    saved.write_text("eggs\nflour\nlemons\n", encoding="utf-8")
    app._st(c)["file_named"] = (7, str(saved))
    lines = app._file_after_dialog(c, 7)
    assert f"is there: {saved.stat().st_size} bytes, written just now." in lines[0] and "eggs\nflour\nlemons" in lines[1]
    assert lines[-1].startswith("This is the check") and "file_named" not in app._st(c)
    assert app._file_after_dialog(c, 7) == []                          # said once
    app._st(c)["file_named"] = (8, str(saved))
    assert app._file_after_dialog(c, 7) == []                          # another window's field
    old = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    old.write_text("secret", encoding="utf-8")
    os.utime(old, (_t.time() - 600, _t.time() - 600))
    app._st(c)["file_named"] = (7, str(old))
    lines = app._file_after_dialog(c, 7)
    assert "not written in the last minute" in lines[0] and "secret" not in "\n".join(lines)
    old.unlink()
    app._st(c)["file_named"] = (7, str(tmp_path / "missing.txt"))
    c.config.limits["app.saved_file_wait"] = 0.1
    assert "is not there" in app._file_after_dialog(c, 7)[0]
    app._st(c)["file_named"] = (7, "shopping.txt")
    assert app._file_after_dialog(c, 7) == []                          # not a full path


def test_a_saved_office_file_is_shown_as_its_paragraphs_and_styles_not_zip_bytes(tmp_path):
    """speed-screen.md 18: raw bytes sent the driver to unzip a .docx in a shell to check it."""
    import zipfile
    from cuse.tools import app
    c = Context(goal="", session=None, workdir=tmp_path, config=Config(root=tmp_path), cancel=threading.Event())
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    doc = tmp_path / "notes.docx"
    with zipfile.ZipFile(doc, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{w}"><w:body>'
                   '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Trip notes</w:t></w:r></w:p>'
                   '<w:p><w:r><w:t>Pack the tent</w:t></w:r></w:p></w:body></w:document>')
    app._st(c)["file_named"] = (7, str(doc))
    shown = "\n".join(app._file_after_dialog(c, 7))
    assert "[Heading1] Trip notes" in shown and "[Normal] Pack the tent" in shown and "PK" not in shown
    blob = tmp_path / "data.bin"
    blob.write_bytes(b"\x00\x01binary\x00")
    app._st(c)["file_named"] = (7, str(blob))
    assert "It starts" not in "\n".join(app._file_after_dialog(c, 7))     # binary: size only


def test_a_capital_letter_key_stays_a_capital():
    """speed-screen.md 16: "R e n t" was typed as "rent"."""
    from cuse.tools import app
    assert app._keys("R e n t Tab 1") == [["R"], ["e"], ["n"], ["t"], ["tab"], ["1"]]
    assert app._keys("ctrl+S") == [["ctrl", "s"]]


def test_a_new_window_is_noticed_soon_and_a_slow_one_is_looked_for_less_often(desk, monkeypatch):
    """Looked for every 200 ms, a program that started 20 ms later was noticed 200 ms later (phase 4)."""
    clock, waits = [0.0], []

    def sleep(s):
        waits.append(s)
        clock[0] += s
    monkeypatch.setattr(app, "_sleep", sleep)
    monkeypatch.setattr(app, "OPEN_WAIT", 10)
    monkeypatch.setattr(app.time, "monotonic", lambda: clock[0])
    assert app._wait_window({"expect": {}}, {10}) == (0, [])
    assert max(waits[:40]) <= 0.03 and 0.1 <= waits[-1] <= 0.2 and len(waits) < 250


def test_the_front_stays_locked_until_the_new_window_is_read(desk, monkeypatch):
    """Noticed sooner, an app may not have come forward yet: it must not do so while it is read."""
    c, seen = new_ctx(), []
    desk.on_launch = lambda spec: desk.add(41, "Counter", pid=410)
    desk.foreground = lambda: 10
    settle = app._settle
    monkeypatch.setattr(app, "_settle", lambda *a, **k: seen.append(list(desk.locks)) or settle(*a, **k))
    backs = []
    monkeypatch.setattr(FakeWindow, "give_front_back", lambda self: backs.append(list(desk.locks)))
    assert call(c, "app_open", target="counter").ok
    assert seen == [[True]] and desk.locks == [True, False]
    assert backs == [[True, False]]                 # looked at once more when it may come forward again


def test_an_app_in_front_all_the_same_is_put_back_at_once(desk, monkeypatch):
    c, backs, fronts = new_ctx(), [], [10]
    desk.on_launch = lambda spec: (desk.add(41, "Counter", pid=410), fronts.__setitem__(0, 41))
    desk.foreground = lambda: fronts[0]
    monkeypatch.setattr(FakeWindow, "give_front_back", lambda self: backs.append((list(desk.locks), len(self.calls))))
    assert call(c, "app_open", target="counter").ok
    assert backs[0] == ([True, False], 0) and desk.locks == [True, False]       # before the first read; unlocked once


# ------------------------------------------------------------------ windows through control (phase 4, part 4)

@pytest.fixture
def through(desk, monkeypatch):
    """through(**answers): a context whose windows control handles; each answer is a function in control_act's place."""
    def make(**answers):
        monkeypatch.setattr(app, "_windows_by_control", lambda ctx: True)
        for name, does in answers.items():
            monkeypatch.setattr(app.control_act, name, does)
        return new_ctx()
    return make


def Sent(**kw):
    return app.control_act.Sent(**kw)


def test_open_through_control_claims_the_new_window(desk, through):
    def launch(spec):
        desk.add(40, "Counter", pid=400)
        return Sent(ok=True, detail={"handle": "0x28"})
    c = through(launch=launch)
    r = call(c, "app_open", target="Counter")
    assert r.ok and c.state["app_windows"] == [40]
    assert desk.launches == [] and desk.locks == [True, False]      # unlocked, a Store app was in front for half a second (live, 23 Dec)


def test_open_falls_back_to_cuse_only_when_nothing_was_started(desk, through):
    desk.on_launch = lambda spec: desk.add(40, "Counter", pid=400)
    r = call(through(launch=lambda spec: Sent(by_cuse=True)), "app_open", target="Counter")
    assert r.ok and len(desk.launches) == 1


@pytest.mark.parametrize("sent, says", [
    ({"unsure": True}, "no new window"), ({"ok": True, "detail": {"already_running": True}}, "already open"),
    ({"detail": {"why": "control stopped it (killed)"}}, "was not opened")])
def test_open_through_control_is_never_started_again_by_cuse(desk, through, sent, says):
    c = through(launch=lambda spec: Sent(**sent))
    r = call(c, "app_open", target="Counter")
    assert not r.ok and says in r.text and desk.launches == [] and not c.state.get("app_windows")


def test_a_uac_prompt_is_seen_while_control_still_waits(desk, through):
    import threading
    answered = threading.Event()

    def launch(spec):
        desk.is_uac = True
        answered.wait(10)
        return Sent(ok=True)
    try:
        r = call(through(launch=launch), "app_open", target="Counter")
        assert not r.ok and "UAC prompt" in r.text and not answered.is_set()
    finally:
        answered.set()


def test_close_through_control(ctx, desk, monkeypatch):
    monkeypatch.setattr(app, "_windows_by_control", lambda ctx: True)
    monkeypatch.setattr(app.control_act, "close", lambda h: desk.windows.pop(h) and Sent(ok=True, detail={"closed": True}))
    r = call(ctx, "app_close", window=0)
    assert r.ok and desk.closed == [] and ctx.state["app_windows"] == []


def test_close_that_was_stopped_is_not_done_by_cuse(ctx, desk, monkeypatch):
    monkeypatch.setattr(app, "_windows_by_control", lambda ctx: True)
    monkeypatch.setattr(app.control_act, "close", lambda h: Sent(detail={"why": "control stopped it (killed)"}))
    r = call(ctx, "app_close", window=0)
    assert not r.ok and "killed" in r.text and desk.closed == [] and 10 in desk.windows


def test_a_close_that_is_asked_about_is_reported_at_once(ctx, desk, monkeypatch):
    monkeypatch.setattr(app, "_windows_by_control", lambda ctx: True)
    monkeypatch.setattr(app.control_act, "close", lambda h: Sent(ok=True, detail={"closed": False, "blocked_by": {"title": "Save?"}}))
    r = call(ctx, "app_close", window=0)
    assert "still open" in r.text and desk.closed == [] and 10 in ctx.state["app_windows"]
