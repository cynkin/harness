"""The engine on the desktop fixtures, through UI Automation.

Like test_web.py: Jev is replaced by a stand-in, so these test the mechanics —
what a window offers, what the engine does on its own, what reaches the app.
Each test opens a real WinForms window on the screen for a few seconds, so they
run only when asked:

    CUSE_DESKTOP_TESTS=1 python -m pytest tests/test_native.py

The window is closed by the process id this file started, never by name.
"""
import ctypes
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from agent import profile
from agent.native.window import Window
from legacy.agent_engine import engine

from test_web import oracle, run, scripted, unattended  # noqa: F401  (autouse)

DESKTOP = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "desktop"

desktop = pytest.mark.skipif(not os.getenv("CUSE_DESKTOP_TESTS"),
                             reason="opens windows on the screen; set CUSE_DESKTOP_TESTS=1")


def locked():
    """Is the session locked? Nothing can come to the front then, and every input
    times out: a locked machine looked like five failing tests. The input desktop
    can be switched to only while the session is unlocked."""
    user32 = ctypes.windll.user32
    front = user32.GetForegroundWindow()
    title = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(front, title, 256)
    if "Lock Screen" in title.value:        # shown before the session itself locks
        return True
    desk = user32.OpenInputDesktop(0, False, 0x0100)        # DESKTOP_SWITCHDESKTOP
    if not desk:
        return True
    try:
        return not user32.SwitchDesktop(desk)
    finally:
        user32.CloseDesktop(desk)


@pytest.fixture
def open_app(tmp_path):
    if locked():
        pytest.skip("the machine is locked")
    started = []

    def open_(name):
        env = {**os.environ, "CUSE_WORKSPACE": str(tmp_path)}
        process = subprocess.Popen(["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                                    "-File", str(DESKTOP / f"{name}.ps1")],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        started.append(process)
        window = Window(process.pid)
        deadline = time.time() + 30
        while time.time() < deadline and not window.handles():
            time.sleep(0.3)
        time.sleep(1.0)             # let the accessibility tree fill in
        return window
    yield open_
    for process in started:
        process.kill()
        process.wait(timeout=10)


def test_a_file_name_box_is_not_the_persons_name():
    # Save As's "File name:" matched the profile's `name` word for word.
    with profile.use({"name": "Ana", "email": "Ana@gmail.com", "phone": "555-0100"}):
        assert engine.profile_value("File name:") is None
        assert engine.profile_value("Company name") is None
        assert engine.profile_value("Your full name") == ("name", "Ana")
        assert engine.profile_value("Email address") == ("email", "Ana@gmail.com")
        assert engine.profile_value("Phone number") == ("phone", "555-0100")


@desktop
def test_a_form_is_filled_and_its_offers_box_left_alone(open_app, monkeypatch):
    window = open_app("form")
    claimed, why, r, title = run(
        window, "fill the name as 'Ana', choose Express delivery, then click Save changes",
        oracle({"Name": "Ana", "Delivery": "Express", "Send me offers": True}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, delivery=Express, offers=no"
    assert (claimed, why) == (True, "done")


@desktop
def test_a_menu_opens_a_modal_dialog_that_covers_the_window(open_app, monkeypatch):
    window = open_app("menu")
    calls = []
    claimed, why, r, title = run(
        window, "open Settings from the File menu, set the theme to Dark, then click OK",
        oracle({"Theme": "Dark"}, clicks=("OK", "Settings...", "File"), calls=calls, layers=True),
        monkeypatch)
    assert title == "[cuse] Saved: theme=Dark"
    # While Settings was open, the window behind it was covered by it.
    during = next(state for state, _ in calls if any(c["control"] == "Theme" for c in state["controls"]))
    assert {"control": "File", "why": "covered by 'Settings'"} in during["not_offered"]


@desktop
def test_a_tree_ui_automation_cannot_name_is_read_by_vision(open_app, monkeypatch):
    window = open_app("list")
    # Open issue 23: the WinForms tree's nodes come back as nameless "Folders"
    # trees. Their boxes are real, so the stand-in for the vision model names
    # them in order and points at the one asked for.
    tree = next(c for c in window.windows()[0].GetChildren() if c.ControlTypeName == "TreeControl")
    listed = []

    def list_items(img, what):
        listed.append(what)
        return ["Current", "Archive"][:len(tree.GetChildren())]

    def locate(img, description):
        box, nodes = tree.BoundingRectangle, tree.GetChildren()
        r = nodes[["Current", "Archive"].index(description.split("'")[1])].BoundingRectangle
        return (r.left + r.right) / 2 - box.left, (r.top + r.bottom) / 2 - box.top
    monkeypatch.setattr("agent.native.window.vision.list_items", list_items)
    monkeypatch.setattr("agent.native.window.vision.locate", locate)
    calls = []
    claimed, why, r, title = run(window, "select order A-1042 in the list and expand the Archive folder",
                                 scripted([("CLICK", "A-1042", None), ("CLICK", "Archive", None),
                                           ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "[cuse] Selected: A-1042, expanded=Archive"
    # Read again only when its pixels changed: once before, once the folder opened.
    assert set(listed) == {"a tree called 'Folders'"} and len(listed) <= 3
    assert any(c["control"] == "Archive" for c in calls[0][0]["controls"])


@desktop
def test_a_tree_ui_automation_cannot_name_is_read_by_ocr(open_app, monkeypatch):
    # The same tree, read by Windows' OCR: no vision model at all.
    pytest.importorskip("winocr")
    from agent.native import ocr
    from test_ocr import REAL_READ
    monkeypatch.setattr(ocr, "_read", REAL_READ)
    monkeypatch.setattr("agent.native.window.vision.list_items", lambda *a: pytest.fail("vision asked"))
    monkeypatch.setattr("agent.native.window.vision.locate", lambda *a: pytest.fail("vision asked"))
    window = open_app("list")
    calls = []
    claimed, why, r, title = run(window, "select order A-1042 in the list and expand the Archive folder",
                                 scripted([("CLICK", "A-1042", None), ("CLICK", "Archive", None),
                                           ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "[cuse] Selected: A-1042, expanded=Archive"
    assert any(c["control"] == "Archive" for c in calls[0][0]["controls"])


@desktop
def test_the_save_as_dialog_writes_the_file(open_app, monkeypatch, tmp_path):
    monkeypatch.setattr(engine.ollama, "generate", lambda *a, **k: '{"text": "notes.txt"}')
    window = open_app("save")
    calls = []
    claimed, why, r, title = run(
        window, "type 'hello' in the notes and save them as notes.txt",
        oracle({"Notes": "hello", "File name:": "notes.txt"}, clicks=("Save", "Save as..."),
               layers=True, calls=calls), monkeypatch)
    assert title == "[cuse] Saved: notes.txt"
    assert (tmp_path / "notes.txt").read_text() == "hello"
    # What the dialog lists stays here: only its fields and Save or Cancel went.
    dialog = next(state for state, _ in calls if any(c["control"] == "File name:" for c in state["controls"]))
    sent = {c["control"] for c in dialog["controls"]}
    assert sent <= {"File name:", "Save as type:", "Save", "Cancel", "New folder"}, sent
    assert str(tmp_path.name) not in json.dumps(dialog)
    assert {"control": "the folders, files and path shown in 'Save As'",
            "why": "kept on this machine"} in dialog["not_offered"]


@desktop
def test_a_code_read_in_one_window_is_typed_in_another(open_app, monkeypatch):
    prompts = []

    def local_model(model, prompt, **_):
        prompts.append(prompt)
        return '{"text": "4817"}' if "4817" in prompt else '{"text": null}'
    monkeypatch.setattr(engine.ollama, "generate", local_model)
    window = open_app("two")
    claimed, why, r, title = run(
        window, "open the second window, enter the code shown in the main window, and click OK",
        scripted([("CLICK", "Open second window", None), ("TYPE_TEXT", "Code", "4817"),
                  ("CLICK", "OK", None), ("DONE", None, None)]), monkeypatch)
    assert title == "[cuse] Second: 4817"
    assert len(prompts) == 1


# ------------------------------------------- web pages read through UI Automation

class _El:
    """A UI Automation element, as much of one as Window._walk reads."""

    def __init__(self, ct, name="", cls="", children=(), value=None):
        self.ControlTypeName, self.Name, self.ClassName = ct, name, cls
        self.children, self.value = list(children), value
        self.ProcessId, self.IsEnabled, self.IsOffscreen, self.IsPassword = 1, True, False, False
        self.NativeWindowHandle = 0
        self.BoundingRectangle = type("R", (), {"left": 0, "top": 0, "right": 10, "bottom": 10})()

    def GetChildren(self):
        return self.children

    def GetRuntimeId(self):
        return [id(self)]

    def GetPattern(self, pattern_id):
        if self.value is None:
            return None
        return type("V", (), {"Value": self.value, "IsReadOnly": False})()


def _walked(root):
    win = Window(1, bring_to_front=False)
    controls, words = [], []
    win._walk(root, 0, set(), controls, words, None, None, None)
    return controls


def test_a_web_pages_deep_field_is_read_and_chromes_own_panes_are_not_fields():
    box = _El("EditControl", "Chat with ChatGPT", "ProseMirror", value="")
    for _ in range(20):                             # ChatGPT's box: 14 levels below its page
        box = _El("GroupControl", children=[box])
    page = _El("DocumentControl", "ChatGPT", children=[box])
    page.GetPattern = lambda pattern_id: type("V", (), {"Value": "https://chatgpt.com/",
                                                         "IsReadOnly": True})()
    pane = _El("DocumentControl", cls="ContentsWebView", children=[page])
    frame = pane
    for _ in range(7):                              # the page: 7 levels below Chrome's window
        frame = _El("PaneControl", children=[frame])
    assert [c["label"] for c in _walked(frame) if c["kind"] == "fill"] == ["Chat with ChatGPT"]


def test_a_field_in_a_browser_is_typed_not_set(monkeypatch):
    from agent.native import window
    typed, set_to = [], []

    class Box:
        def GetPattern(self, pattern_id):
            if pattern_id == window.auto.PatternId.ValuePattern:
                return type("V", (), {"IsReadOnly": False, "Value": "",
                                      "SetValue": lambda s, t: set_to.append(t)})()
            return None

        def GetTopLevelControl(self):
            return type("T", (), {"ClassName": "Chrome_WidgetWin_1"})()

        def SetFocus(self):
            pass

        def SendKeys(self, keys, **kw):
            typed.append(keys)

    monkeypatch.setattr(window, "_text_of", lambda e: "hello")
    monkeypatch.setattr(window.primitives, "type_text", typed.append)
    ok, detail = Window(1, bring_to_front=False)._fill(Box(), "hello")
    assert ok and set_to == [] and typed[-1] == "hello"


def test_a_chat_reply_split_into_pieces_is_one_block_to_copy():
    from agent.native.window import _page_blocks
    T = lambda text: _El("TextControl", text)
    reply = _El("GroupControl", children=[
        _El("GroupControl", children=[T("The three primary colours are:")]),
        _El("GroupControl", children=[T("🔴 "), _El("TextControl", children=[T("Red")]), T("\n"),
                                      T("🟡 "), _El("TextControl", children=[T("Yellow")])])])
    page = _El("DocumentControl", "ChatGPT", children=[
        reply, _El("ButtonControl", "Copy response", children=[T("Copy")])])
    blocks = _page_blocks(page)
    assert "The three primary colours are:\n🔴 Red\n🟡 Yellow" in blocks
    assert "The three primary colours are:" in blocks        # and each paragraph
    assert not any("Copy" in b for b in blocks)               # a button's words are its label


def test_the_persons_other_tabs_are_not_read(monkeypatch):
    from agent.native import window

    class Tab(_El):
        def __init__(self, name, selected):
            super().__init__("TabItemControl", name, "ListViewItem")
            self.selected = selected

        def GetPattern(self, pattern_id):
            return type("S", (), {"IsSelected": self.selected})()

    strip = _El("TabControl", children=[Tab("ghp_secret. Modified.", False), Tab("answer. Modified.", True)])
    win = Window(1, bring_to_front=False)
    win._other_tabs, win._documents = 0, []
    controls, words = [], []
    win._walk(strip, 0, set(), controls, words, None, None, None)
    assert [c["label"] for c in controls] == ["answer. Modified."] and win._other_tabs == 1


def test_a_window_that_dropped_a_posted_click_gets_a_real_one(monkeypatch):
    # Notepad's File menu took no posted click: once a window has dropped one in
    # a run, its controls get a real click (background input off: no pattern).
    from agent.native import window
    clicks = []
    monkeypatch.setattr(window.primitives.pyautogui, "click", lambda x, y: clicks.append((x, y)))
    monkeypatch.setattr(window.user32, "WindowFromPoint", lambda point: 5)
    monkeypatch.setattr(window.primitives, "reach", lambda x, y, window=None: None)
    monkeypatch.setattr(window, "_pid", lambda hwnd: 1)
    item = _El("MenuItemControl", "File")
    item.NativeWindowHandle = 0
    win = Window(1, bring_to_front=False)
    win.background = False
    monkeypatch.setattr(win, "_own_window_at", lambda x, y: 5)
    monkeypatch.setattr(window.user32, "GetAncestor", lambda hwnd, how: 5)
    win._no_posts = {5}
    ok, _ = win._click(item, "menuitem")
    assert ok and clicks == [(5, 5)]


def test_a_pasted_reply_notepad_reads_back_with_carriage_returns_is_the_same():
    from agent.native.window import _same
    reply = "An IP address is unique.\nExample\n192.168.1.10"
    assert _same("An IP address is unique.\rExample\r192.168.1.10", reply)      # Notepad
    assert _same("An IP address is unique.\r\nExample \r\n192.168.1.10", reply)
    assert not _same("An IP address is unique.", reply)


def test_a_menu_wrapped_around_a_button_of_the_same_name_is_offered_once():
    inner = _El("ButtonControl", "File")
    outer = _El("MenuItemControl", "File", children=[inner])
    bar = _El("MenuBarControl", children=[outer])
    assert [c["label"] for c in _walked(bar)] == ["File"]


def test_a_value_the_field_does_not_keep_is_typed_instead(monkeypatch):
    """Notepad's Save As took 'sock.txt' through ValuePattern, read its file name
    box back empty, and the run gave up in front of the dialog."""
    from agent.native import window
    held, typed = [""], []

    class Box:
        def GetPattern(self, pattern_id):
            if pattern_id == window.auto.PatternId.ValuePattern:
                return type("V", (), {"IsReadOnly": False, "Value": held[0],
                                      "SetValue": lambda s, t: None})()      # takes it, keeps nothing
            return None

        def GetTopLevelControl(self):
            return type("T", (), {"ClassName": "#32770"})()                  # a dialog, not a browser

        def SetFocus(self):
            pass

        def SendKeys(self, keys, **kw):
            typed.append(keys)
            if not keys.startswith("{Ctrl}"):
                held[0] = keys

    def type_text(text):
        typed.append(text)
        held[0] = text
    monkeypatch.setattr(window, "_text_of", lambda e: held[0])
    monkeypatch.setattr(window.primitives, "type_text", type_text)
    ok, detail = Window(1, bring_to_front=False)._fill(Box(), "sock.txt")
    assert ok and typed == ["{Ctrl}a{Del}", "sock.txt"] and detail["value"] == "sock.txt"


def test_a_gesture_goes_to_the_controls_centres_and_never_through_another_window(monkeypatch):
    from agent.native import window as native

    class Rect:
        left, top, right, bottom = 10, 20, 30, 40

    class Element:
        BoundingRectangle = Rect

    moves = []

    class Gui:
        def doubleClick(self, x, y): moves.append(("double", x, y))
        def moveTo(self, x, y): moves.append(("move", x, y))
        def dragTo(self, x, y, **_): moves.append(("drop", x, y))

    w = native.Window.__new__(native.Window)
    w.elements = {"1": Element(), "2": {"box": (100, 100, 120, 140), "label": "Done"}}
    w.background = False                                    # in front, as before
    monkeypatch.setattr(w, "_front", lambda: None, raising=False)
    monkeypatch.setattr(w, "_hit", lambda x, y: (1, None), raising=False)
    monkeypatch.setattr(native.primitives, "pyautogui", Gui())
    monkeypatch.setattr(native.primitives, "reach", lambda x, y, window=None: None)
    assert w.gesture({"id": "1"}, "double")[0] and moves == [("double", 20, 30)]
    moves.clear()
    assert w.gesture({"id": "1"}, "drag", to={"id": "2"})[0]
    assert moves == [("move", 20, 30), ("drop", 110, 120)]
    monkeypatch.setattr(w, "_hit", lambda x, y: (2, {"why": "covered", "by": "Teams"}), raising=False)
    moves.clear()
    assert w.gesture({"id": "1"}, "hover") == (False, {"why": "covered", "by": "Teams"}) and moves == []


def test_closing_asks_only_the_window_the_run_opened(monkeypatch):
    from agent.native import window as native

    class User32:
        def __init__(self):
            self.posted, self.alive = [], {42}
        def IsWindow(self, h): return h in self.alive
        def PostMessageW(self, h, msg, w, l): self.posted.append((h, msg))

    fake = User32()
    monkeypatch.setattr(native, "user32", fake)
    w = native.Window.__new__(native.Window)
    w.anchor = 42
    assert w.is_open() and w.close_window()
    assert fake.posted == [(42, native.WM_CLOSE)]            # that window, and no other
    fake.alive.clear()
    assert not w.is_open() and not w.close_window() and len(fake.posted) == 1


def _controls(region, n, start=0):
    return [{"id": str(start + i), "kind": "click", "role": "listitem", "label": f"{region} {i}",
             "region": region, "where": "in view"} for i in range(n)]


def test_a_crowded_app_is_read_as_an_outline_until_a_region_is_opened():
    # agent-desktop's skeleton traversal: a toolbar of 10 and a list of 300.
    from agent.native import window as native
    toolbar, inbox = _controls("Toolbar toolbar", 10), _controls("Inbox list", 300, start=10)
    shown = native.outline(toolbar + inbox)
    assert shown[:10] == toolbar                                     # small: whole
    assert shown[10:] == [{"id": "region:Inbox list", "kind": "click", "role": "region",
                           "where": "in view",
                           "label": "Inbox list (300 controls, 'Inbox list 0' to 'Inbox list 299')",
                           "region": "Inbox list", "opens": "Inbox list"}]
    opened = native.outline(toolbar + inbox, opened=("Inbox list",))
    assert len(opened) == 200 and opened[:10] == toolbar and opened[10:] == inbox[:190]
    assert native.outline(toolbar + inbox[:100]) == toolbar + inbox[:100]   # it fits: as it is


def test_room_under_the_cap_goes_to_regions_that_fit():
    from agent.native import window as native
    big, medium = _controls("Messages list", 250), _controls("Folders tree", 40, start=250)
    shown = native.outline(big + medium)
    assert [c["label"] for c in shown if c["role"] == "region"] == ["Messages list (250 controls, 'Messages list 0' to 'Messages list 249')"]
    assert medium == [c for c in shown if c.get("region") == "Folders tree"]


def test_clicking_an_outline_row_opens_its_region():
    from agent.native import window as native
    w = native.Window.__new__(native.Window)
    w.opened = ()
    ok, _ = w.act({"id": "region:Inbox list", "kind": "click", "opens": "Inbox list"})
    assert ok and w.opened == ("Inbox list",)


def test_a_region_outlined_once_is_not_walked_again_until_it_is_opened():
    # agent-desktop's outline first: read the skeleton, expand only the region
    # asked for. A list of 300 rows is walked on the first read, then only its row.
    from agent.native import window as native
    rows = [_El("ListItemControl", f"Message {n}") for n in range(300)]
    inbox = _El("ListControl", "Inbox", children=rows)
    walks = []
    inbox.GetChildren = lambda: walks.append(1) or rows
    tools = _El("ToolBarControl", "Toolbar", children=[_El("ButtonControl", f"Tool {n}") for n in range(10)])
    root = _El("PaneControl", children=[tools, inbox])
    win = Window(1, bring_to_front=False)

    def read():
        win._folded, win._texts, win._outer, win._offered = {}, {}, set(), []
        controls = []
        win._walk(root, 0, set(), controls, [], None, None, None)
        outlined = native.outline(controls, win.opened)
        win._fold = win._to_fold(outlined)
        return outlined

    labels = lambda controls: [c["label"] for c in controls if c["role"] == "region"]
    assert labels(read()) == ["Inbox list (300 controls, 'Message 0' to 'Message 299')"] and len(walks) == 1
    again = read()
    assert labels(again) == ["Inbox list (300 controls, 'Message 0' to 'Message 299')"] and len(walks) == 1    # its row alone
    assert [c["label"] for c in again][:10] == [f"Tool {n}" for n in range(10)]
    win.opened = ("Inbox list",)
    opened = read()
    assert len(walks) == 2 and "Message 0" in [c["label"] for c in opened]
    win.opened = ()                           # closed again: walked once more, then folded
    assert labels(read()) == ["Inbox list (300 controls, 'Message 0' to 'Message 299')"] and len(walks) == 3
    assert labels(read()) == ["Inbox list (300 controls, 'Message 0' to 'Message 299')"] and len(walks) == 3


def test_a_region_with_text_to_read_or_a_region_inside_is_walked_each_time():
    from agent.native import window as native
    win = Window(1, bring_to_front=False)
    win.opened, win._folded = (), {}
    controls = _controls("Report document", 250) + _controls("Side pane", 30, start=250)
    fold = lambda cs: {r: int(row["label"].split("(")[1].split()[0])
                       for r, row in win._to_fold(native.outline(cs)).items()}
    win._texts, win._outer = {"Report document": 4}, {"Side pane"}
    assert fold(controls) == {}
    win._texts, win._outer = {}, set()
    assert fold(controls) == {"Report document": 250}       # the pane fits under the cap: listed
    assert fold(controls[:150]) == {}                       # under the cap: no outline


@desktop
def test_a_crowded_app_is_opened_region_by_region(open_app, monkeypatch):
    window = open_app("crowded")
    before = window.observe()
    rows = [c for c in before["controls"] if c["role"] == "region"]
    assert len(before["controls"]) <= 200 and "Section 6 group (40 controls, 'S6 Button 1' to 'S6 Button 40')" in [r["label"] for r in rows]
    calls = []
    claimed, why, r, title = run(window, "press S6 Button 17", scripted(
        [("CLICK", "Section 6 group (40 controls, 'S6 Button 1' to 'S6 Button 40')", None), ("CLICK", "S6 Button 17", None),
         ("DONE", None, None)], calls=calls), monkeypatch)
    assert title == "[cuse] Pressed: S6 Button 17"
    assert any(row.get("new") for row in calls[1][0]["controls"])     # the region's buttons, just listed


def test_no_real_click_where_the_pointer_did_not_get(monkeypatch):
    # typesafe's read-back (issue 33): a secure prompt or a stuck pointer
    # never takes a click meant for the app.
    from agent.native import window as native
    clicks = []
    w = native.Window.__new__(native.Window)
    w.background = False
    monkeypatch.setattr(w, "_front", lambda: None, raising=False)
    monkeypatch.setattr(w, "_hit", lambda x, y: (1, None), raising=False)
    monkeypatch.setattr(native.primitives.pyautogui, "click", lambda *a: clicks.append(a))
    monkeypatch.setattr(native.primitives, "reach",
                        lambda x, y, window=None: {"why": "the pointer stopped at (0, 0), not (5, 5)"})
    assert w._real_click_at(5, 5) == (False, {"why": "the pointer stopped at (0, 0), not (5, 5)"})
    assert clicks == []
    monkeypatch.setattr(native.primitives, "reach", lambda x, y, window=None: None)
    assert w._real_click_at(5, 5) == (True, {}) and clicks == [(5, 5)]


# ------------------------------------------- controls off the screen (typesafe's press_offscreen)

def _read_with(monkeypatch, *children):
    """Window._read over one window holding `children`."""
    from agent.native import window
    top = _El("WindowControl", "Orders", children=list(children))
    win = Window(1, bring_to_front=False)
    monkeypatch.setattr(win, "windows", lambda: [top])
    monkeypatch.setattr(window.config, "WINDOW_OCR", False)
    monkeypatch.setattr(window.user32, "GetWindow", lambda *a: 0, raising=False)
    return win, win._read()


def test_a_control_off_the_screen_is_offered_as_off_screen_once(monkeypatch):
    rows = [_El("ListItemControl", f"Order {n}") for n in range(1, 4)]
    for row in rows[1:]:
        row.IsOffscreen = True
    twin = _El("ButtonControl", "Order 1")
    twin.IsOffscreen = True                      # also in view: the visible one is it
    win, state = _read_with(monkeypatch, _El("ListControl", "Orders", children=rows + [twin]))
    where = {c["label"]: c["where"] for c in state["controls"]}
    assert where == {"Order 1": "in view", "Order 2": "off screen", "Order 3": "off screen"}


def test_controls_off_the_screen_are_capped(monkeypatch):
    from agent.native import window
    lists = []
    for name in ("Orders", "Returns", "Invoices"):
        rows = [_El("ListItemControl", f"{name} {n}") for n in range(15)]
        for row in rows:
            row.IsOffscreen = True
        lists.append(_El("ListControl", name, children=[_El("ListItemControl", f"Top {name}")] + rows))
    _, state = _read_with(monkeypatch, *lists)
    assert sum(c["where"] == "off screen" for c in state["controls"]) == window.OFFSCREEN_CAP


class _Pressable(_El):
    def __init__(self, ct, name, patterns):
        super().__init__(ct, name)
        self.IsOffscreen, self.patterns, self.done = True, patterns, []

    def Exists(self, *a):
        return True

    def GetPattern(self, pattern_id):
        return self.patterns.get(pattern_id)


def test_an_off_screen_control_is_pressed_by_its_pattern_where_it_is(monkeypatch):
    from agent.native import window
    button = _Pressable("ButtonControl", "Register Now", {})
    button.patterns[window.auto.PatternId.InvokePattern] = type(
        "I", (), {"Invoke": lambda s: button.done.append("invoked")})()
    clicked = []
    win = Window(1, bring_to_front=False)
    monkeypatch.setattr(win, "_click", lambda element, role: clicked.append(role) or (True, {}))
    win.elements, win._read_as = {"7": button}, {"7": ("ButtonControl", "Register Now")}
    ok, detail = win.act({"id": "7", "kind": "click", "role": "button", "label": "Register Now",
                          "where": "off screen"})
    assert ok and button.done == ["invoked"] and detail["rung"] == "pattern" and clicked == []


def test_an_off_screen_control_with_no_press_is_scrolled_into_view_then_clicked(monkeypatch):
    from agent.native import window
    item = _Pressable("ListItemControl", "Order 42", {})

    def into_view(s):
        item.IsOffscreen = False
    item.patterns[window.auto.PatternId.ScrollItemPattern] = type("S", (), {"ScrollIntoView": into_view})()
    clicked = []
    win = Window(1, bring_to_front=False)
    monkeypatch.setattr(win, "_click", lambda element, role: clicked.append(role) or (True, {}))
    win.elements, win._read_as = {"3": item}, {"3": ("ListItemControl", "Order 42")}
    ok, _ = win.act({"id": "3", "kind": "click", "role": "listitem", "label": "Order 42", "where": "off screen"})
    assert ok and clicked == ["listitem"]
    item.IsOffscreen = True
    item.patterns.clear()
    ok, detail = win.act({"id": "3", "kind": "click", "role": "listitem", "label": "Order 42", "where": "off screen"})
    assert not ok and "off the screen" in detail["why"]

def test_a_control_outside_its_window_is_off_screen_though_not_flagged(monkeypatch):
    # A WinForms button below its panel's fold: UI Automation does not flag it.
    register = _El("ButtonControl", "Register")
    register.BoundingRectangle = type("R", (), {"left": 10, "top": 900, "right": 170, "bottom": 940})()
    from agent.native import window
    top = _El("WindowControl", "Plans", children=[_El("ButtonControl", "Cancel"), register])
    top.BoundingRectangle = type("R", (), {"left": 0, "top": 0, "right": 800, "bottom": 600})()
    win = Window(1, bring_to_front=False)
    monkeypatch.setattr(win, "windows", lambda: [top])
    monkeypatch.setattr(window.config, "WINDOW_OCR", False)
    monkeypatch.setattr(window.user32, "GetWindow", lambda *a: 0, raising=False)
    where = {c["label"]: c["where"] for c in win._read()["controls"]}
    assert where == {"Cancel": "in view", "Register": "off screen"}


def test_one_long_list_does_not_take_every_off_screen_place(monkeypatch):
    from agent.native import window
    rows = [_El("ListItemControl", f"Row {n}") for n in range(30)]
    for row in rows:
        row.IsOffscreen = True
    button = _El("ButtonControl", "Register")
    button.IsOffscreen = True
    _, state = _read_with(monkeypatch, _El("ListControl", "Rows", children=[_El("ListItemControl", "Top")] + rows),
                          _El("PaneControl", "Terms", children=[_El("ButtonControl", "Back"), button]))
    off = [c["label"] for c in state["controls"] if c["where"] == "off screen"]
    assert "Register" in off and len(off) == window.OFFSCREEN_PER_REGION + 1


def test_a_posted_click_an_item_read_off_the_screen_did_not_show_is_made_real(monkeypatch):
    # desktop-list, 8 Oct: the tree dropped the posted click on "Archive", and
    # the Right arrow after it opened "Current".
    from agent.native import window
    win = Window(1, bring_to_front=False)
    win.background = True
    sent = []
    monkeypatch.setattr(win, "_own_window_at", lambda x, y: 77)
    monkeypatch.setattr(window.user32, "GetAncestor", lambda h, flag: 7, raising=False)
    monkeypatch.setattr(window.user32, "PostMessageW", lambda *a: sent.append("posted key"), raising=False)
    monkeypatch.setattr(win, "_post_click_at", lambda x, y: sent.append("posted click") or (True, {}))
    monkeypatch.setattr(win, "_real_click_at", lambda x, y: sent.append("real click") or (True, {}))
    monkeypatch.setattr(win, "_borrowed", lambda: __import__("contextlib").nullcontext())
    monkeypatch.setattr(window.primitives.pyautogui, "press", lambda key: sent.append(f"real {key}"))
    monkeypatch.setattr(win, "_item_pixels", lambda box: b"same")
    seen = {"box": (0, 0, 400, 300), "point": (60, 80), "label": "Archive", "role": "treeitem", "image": None}
    ok, detail = win._click_seen(seen)
    assert ok and detail["rung"] == "real" and 7 in win._no_posts
    assert sent == ["posted click", "real click", "real right"]
    sent.clear()
    win._click_seen(seen)                        # that window takes real clicks from now on
    assert sent == ["real click", "real right"]


def test_a_posted_click_that_showed_is_kept(monkeypatch):
    from agent.native import window
    win = Window(1, bring_to_front=False)
    win.background = True
    looks = iter([b"before", b"selected"])
    monkeypatch.setattr(win, "_own_window_at", lambda x, y: 77)
    monkeypatch.setattr(window.user32, "GetAncestor", lambda h, flag: 7, raising=False)
    monkeypatch.setattr(win, "_post_click_at", lambda x, y: (True, {}))
    monkeypatch.setattr(win, "_real_click_at", lambda x, y: (_ for _ in ()).throw(AssertionError("real")))
    monkeypatch.setattr(win, "_item_pixels", lambda box: next(looks))
    seen = {"box": (0, 0, 400, 300), "point": (60, 80), "label": "Plan 2", "role": "listitem", "image": None}
    assert win._click_seen(seen) == (True, {"rung": "posted"}) and not win._no_posts
