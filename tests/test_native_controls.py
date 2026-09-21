"""Filling and choosing in native Windows controls, which do not behave like a browser's."""
import pytest
from PIL import Image

import pathlib

from agent import loop, marks, primitives

ROOT = pathlib.Path(__file__).resolve().parents[1]


class Keys:
    """Records keys instead of pressing them."""
    def __init__(self, on_key=None):
        self.log, self.on_key = [], on_key

    def hotkey(self, *keys):
        self.log.append("+".join(keys))

    def press(self, key):
        self.log.append(key)
        if self.on_key:
            self.on_key(key)

    def write(self, text, interval=0):
        self.log.append(f"type:{text}")

    def click(self, *a, **k):
        self.log.append("click")


class _Field:
    index, rect, center = 1, (0, 0, 100, 30), (50, 15)
    url = page = ""

    def __init__(self, name, kind, control=None):
        self.name, self.kind, self.control = name, kind, control


@pytest.fixture
def screen(monkeypatch):
    def ground(kind, name, control=None):
        monkeypatch.setattr(primitives, "locate_by_marks",
                            lambda img, desc: ((50.0, 15.0), _Field(name, kind, control)))
    monkeypatch.setattr(primitives, "_reached", lambda element: True)
    monkeypatch.setattr(primitives.timing, "sleep", lambda s, why=None: None)
    return ground


def test_a_native_text_box_that_ignores_ctrl_a_is_still_emptied(monkeypatch, screen):
    """A live desktop run saved "Old NameAna": WinForms ignores Ctrl+A in one-line boxes.
    The fix once depended on reading the field back, which returned nothing on
    WinForms, and the next run saved "Anald Name": it must not depend on that."""
    keys = Keys()
    monkeypatch.setattr(primitives, "pyautogui", keys)
    monkeypatch.setattr(primitives, "_in_browser", lambda: False)
    monkeypatch.setattr(primitives, "_focused_value", lambda: None)
    screen("EditControl", "Name")
    primitives.fill("the Name field", "Ana", Image.new("RGB", (8, 8)))
    assert keys.log == ["click", "ctrl+a", "delete", "ctrl+end", "ctrl+shift+home",
                        "delete", "type:Ana"]


def test_a_browser_field_is_filled_as_before(monkeypatch, screen):
    keys = Keys()
    monkeypatch.setattr(primitives, "pyautogui", keys)
    monkeypatch.setattr(primitives, "_in_browser", lambda: True)
    monkeypatch.setattr(primitives, "_focused_value", lambda: "anything")
    screen("EditControl", "Name")
    primitives.fill("the Name field", "Ana", Image.new("RGB", (8, 8)))
    assert keys.log == ["click", "ctrl+a", "delete", "type:Ana"]


def _dropdown(monkeypatch, items, start):
    """A native dropdown: Home goes to the first item, Down to the next, typing jumps."""
    state = {"i": items.index(start)}

    def on_key(key):
        if key == "home":
            state["i"] = 0
        elif key == "down":
            state["i"] = min(state["i"] + 1, len(items) - 1)

    keys = Keys(on_key)
    monkeypatch.setattr(primitives, "pyautogui", keys)
    monkeypatch.setattr(primitives, "_in_browser", lambda: False)
    monkeypatch.setattr(primitives, "_focused_value", lambda: items[state["i"]])
    return keys, state


def test_a_native_dropdown_the_typing_missed_is_walked_to_the_option(monkeypatch, screen):
    """Typing "Express" ended on "Standard", on its s's, and Enter kept it."""
    items = ["Standard", "Express"]
    keys, state = _dropdown(monkeypatch, items, start="Standard")
    screen("ComboBoxControl", "Delivery")
    primitives.select("the Delivery dropdown", "Express", Image.new("RGB", (8, 8)))
    assert items[state["i"]] == "Express"
    assert keys.log[-2:] == ["home", "down"]


def test_an_option_the_dropdown_does_not_have_stops_at_the_end(monkeypatch, screen):
    items = ["Standard", "Express"]
    keys, state = _dropdown(monkeypatch, items, start="Standard")
    screen("ComboBoxControl", "Delivery")
    primitives.select("the Delivery dropdown", "Overnight", Image.new("RGB", (8, 8)))
    assert keys.log.count("down") <= len(items), "no endless walking"


def test_a_dropdown_already_on_the_option_is_left_alone(monkeypatch, screen):
    keys, _ = _dropdown(monkeypatch, ["Standard", "Express"], start="Express")
    screen("ComboBoxControl", "Delivery")
    primitives.select("the Delivery dropdown", "Express", Image.new("RGB", (8, 8)))
    assert "home" not in keys.log and "down" not in keys.log


# --- setting a native control through UI Automation (docs/designs/native-fields.md)

class Pattern:
    """A ValuePattern. `accepts=None` takes any value; a list takes only its
    items, matched case-insensitively, the way the fixture's dropdown did.
    `stores` is what it keeps instead of what it was given."""
    def __init__(self, value="", accepts=None, read_only=False, stores=None):
        self.Value, self.IsReadOnly = value, read_only
        self.accepts, self.stores, self.set = accepts, stores, []

    def SetValue(self, value):
        self.set.append(value)
        if self.stores is not None:
            self.Value = self.stores
        elif self.accepts is None:
            self.Value = value
        else:
            self.Value = next((item for item in self.accepts
                               if item.lower() == value.lower()), self.Value)


class Control:
    def __init__(self, pattern=None, runtime_id=(1,), parent=None, kind="EditControl"):
        self.pattern, self.runtime_id, self.parent = pattern, runtime_id, parent
        self.ControlTypeName = kind

    def GetValuePattern(self):
        if self.pattern is None:
            raise LookupError("no ValuePattern")
        return self.pattern

    def GetRuntimeId(self):
        return self.runtime_id

    def GetParentControl(self):
        return self.parent


IMG = Image.new("RGB", (8, 8))
TYPED = ["click", "ctrl+a", "delete", "ctrl+end", "ctrl+shift+home", "delete", "type:Ana"]


def native_keys(monkeypatch):
    keys = Keys()
    monkeypatch.setattr(primitives, "pyautogui", keys)
    monkeypatch.setattr(primitives, "_in_browser", lambda: False)
    monkeypatch.setattr(primitives, "_focused_value", lambda: None)
    return keys


def test_a_native_text_box_is_set_through_ui_automation(monkeypatch, screen, capsys):
    """Keystrokes that select all in a browser did nothing in a WinForms box."""
    keys = native_keys(monkeypatch)
    pattern = Pattern("Old Name")
    screen("EditControl", "Name", Control(pattern))
    primitives.fill("the Name field", "Ana", IMG)
    assert keys.log == ["click"]
    assert pattern.Value == "Ana"
    assert "set through UI Automation, reads back 'Ana'" in capsys.readouterr().out


def test_a_native_text_box_without_a_value_pattern_is_typed_into(monkeypatch, screen, capsys):
    keys = native_keys(monkeypatch)
    screen("EditControl", "Name", Control(None))
    primitives.fill("the Name field", "Ana", IMG)
    assert keys.log == TYPED
    assert "could not set it (no value pattern); typing instead" in capsys.readouterr().out


def test_a_read_back_that_differs_falls_back_to_typing(monkeypatch, screen, capsys):
    keys = native_keys(monkeypatch)
    screen("EditControl", "Name", Control(Pattern("Old Name", stores="An")))
    primitives.fill("the Name field", "Ana", IMG)
    assert keys.log == TYPED
    assert "could not set it (reads back 'An')" in capsys.readouterr().out


def test_a_read_only_field_is_typed_into(monkeypatch, screen, capsys):
    keys = native_keys(monkeypatch)
    pattern = Pattern("Old Name", read_only=True)
    screen("EditControl", "Name", Control(pattern))
    primitives.fill("the Name field", "Ana", IMG)
    assert keys.log == TYPED and pattern.set == []
    assert "could not set it (read-only)" in capsys.readouterr().out


def test_a_browser_field_is_never_set_through_ui_automation(monkeypatch, screen):
    """A value set that way skips the page's own input events."""
    keys = Keys()
    monkeypatch.setattr(primitives, "pyautogui", keys)
    monkeypatch.setattr(primitives, "_in_browser", lambda: True)
    pattern = Pattern("Old Name")
    screen("EditControl", "Name", Control(pattern))
    primitives.fill("the Name field", "Ana", IMG)
    assert keys.log == ["click", "ctrl+a", "delete", "type:Ana"]
    assert pattern.set == []


def combo(value="Standard"):
    return Pattern(value, accepts=["Standard", "Express"])


def test_a_native_dropdown_is_set_without_opening_it(monkeypatch, screen, capsys):
    """A clicked dropdown stayed open and covered the next fill."""
    keys = native_keys(monkeypatch)
    monkeypatch.setattr(primitives, "_in_front", lambda element: True)
    pattern = combo()
    screen("ComboBoxControl", "Delivery", Control(pattern))
    primitives.select("the Delivery dropdown", "Express", IMG)
    assert keys.log == [] and pattern.Value == "Express"
    assert ("native dropdown: set through UI Automation, reads back 'Express'"
            in capsys.readouterr().out)
    pattern = combo()
    screen("ComboBoxControl", "Delivery", Control(pattern))
    primitives.select("the Delivery dropdown", "express", IMG)
    assert keys.log == [] and pattern.Value == "Express"


def test_an_option_the_dropdown_does_not_have_opens_it_instead(monkeypatch, screen, capsys):
    items = ["Standard", "Express"]
    keys, _ = _dropdown(monkeypatch, items, start="Standard")
    monkeypatch.setattr(primitives, "_in_front", lambda element: True)
    screen("ComboBoxControl", "Delivery", Control(combo()))
    primitives.select("the Delivery dropdown", "Overnight", IMG)
    assert keys.log[:3] == ["click", "type:Overnight", "enter"], "the old path, unchanged"
    assert ("native dropdown: UI Automation could not set it (reads back 'Standard'); "
            "opening it instead") in capsys.readouterr().out


def test_a_native_dropdown_with_something_in_front_is_reported_covered(monkeypatch, screen):
    """A value set behind a modal dialog is something a person cannot do."""
    keys = native_keys(monkeypatch)
    monkeypatch.setattr(primitives, "_in_front", lambda element: False)
    pattern = combo()
    screen("ComboBoxControl", "Delivery", Control(pattern))
    with pytest.raises(primitives.Covered) as raised:
        primitives.select("the Delivery dropdown", "Express", IMG)
    assert raised.value.label == "Delivery"
    assert pattern.set == [] and keys.log == []


def test_a_dropdown_the_hit_test_cannot_judge_is_still_set(monkeypatch, screen):
    keys = native_keys(monkeypatch)
    monkeypatch.setattr(primitives, "_in_front", lambda element: None)
    pattern = combo()
    screen("ComboBoxControl", "Delivery", Control(pattern))
    primitives.select("the Delivery dropdown", "Express", IMG)
    assert pattern.Value == "Express" and keys.log == []


def test_in_front_walks_up_from_the_control_under_the_pointer(monkeypatch):
    field = _Field("Delivery", "ComboBoxControl", Control(runtime_id=(42, 7)))
    inner = Control(runtime_id=(42, 9),
                    parent=Control(runtime_id=(42, 8), parent=Control(runtime_id=(42, 7))))
    monkeypatch.setattr(primitives.auto, "ControlFromPoint", lambda x, y: inner)
    assert primitives._in_front(field) is True
    other = Control(runtime_id=(5, 1), parent=Control(runtime_id=(5, 2)))
    monkeypatch.setattr(primitives.auto, "ControlFromPoint", lambda x, y: other)
    assert primitives._in_front(field) is False

    def broken(x, y):
        raise OSError("UIA went away")

    monkeypatch.setattr(primitives.auto, "ControlFromPoint", broken)
    assert primitives._in_front(field) is None


def test_locate_by_marks_names_the_dropdown_when_nothing_matches(monkeypatch):
    """Asked to click an option of a closed dropdown, a run was told to look for Next."""
    def page(*controls):
        found = [marks.Element(i + 1, name, kind, (0, 40 * i, 100, 40 * i + 30))
                 for i, (name, kind) in enumerate(controls)]
        monkeypatch.setattr(marks, "enumerate_elements", lambda *a, **k: found)

    def missing(description):
        img = Image.new("RGB", (primitives.SCREEN_W, primitives.SCREEN_H))
        with pytest.raises(primitives.NotThere) as raised:
            primitives.locate_by_marks(img, description)
        return raised.value.dropdown

    monkeypatch.setattr(primitives.vision, "pick_mark", lambda *a: 99)
    page(("Name", "EditControl"), ("Delivery", "ComboBoxControl"),
         ("Save changes", "ButtonControl"))
    assert missing("the Express option in the Delivery dropdown") == "Delivery"
    assert missing("the Express option") == "Delivery", "the only dropdown on the page"
    assert missing("the Save button") == "", "nothing dropdown-like: scroll for it instead"
    page(("Delivery", "ComboBoxControl"), ("Country", "ComboBoxControl"))
    assert missing("the Express option") == ""
    assert missing("the Japan option in the Country list") == "Country"


def test_a_select_with_no_dropdown_clicks_the_option_that_is_there(monkeypatch):
    """A wizard run asked to select from "the Delivery speed dropdown" on a page of
    radio buttons, twice, and reached Express only through reflection."""
    clicked = []

    def no_dropdown(img, desc):
        raise primitives.NotThere(f"nothing on screen matches {desc!r}")

    monkeypatch.setattr(primitives, "locate_by_marks", no_dropdown)
    monkeypatch.setattr(primitives, "seen_controls", lambda: [
        marks.Element(1, "Standard", "RadioButtonControl", (0, 0, 40, 30)),
        marks.Element(2, "Express", "RadioButtonControl", (50, 0, 90, 30))])
    monkeypatch.setattr(primitives, "click", lambda desc, img=None, gate=None, at="centre":
                        clicked.append(desc) or (70.0, 15.0))
    primitives.select("the Delivery speed dropdown", "Express", IMG)
    assert clicked == ["the 'Express' option"]
    # No such option on the page either: the not-on-screen path as before.
    monkeypatch.setattr(primitives, "seen_controls", lambda: [
        marks.Element(1, "Standard", "RadioButtonControl", (0, 0, 40, 30))])
    with pytest.raises(primitives.NotThere):
        primitives.select("the Delivery speed dropdown", "Overnight", IMG)


def test_set_value_refuses_a_cell(monkeypatch, screen, capsys):
    """A cell of a list item is the rename editor: the fill types instead, and the
    keystrokes go to the selected item, which does not rename it."""
    keys = native_keys(monkeypatch)
    pattern = Pattern("notes.txt")
    cell = Control(pattern, parent=Control(None, kind="ListItemControl"))
    screen("EditControl", "Name", cell)
    primitives.fill("the Name field", "probe.txt", IMG)
    assert pattern.set == [], "never set through the pattern"
    assert keys.log[0] == "click" and keys.log[-1] == "type:probe.txt"
    assert "could not set it (a list cell)" in capsys.readouterr().out


def test_a_native_dropdown_is_still_put_to_the_gate(monkeypatch, screen):
    """Nothing is clicked on this path, so the gate must be asked before the value is set."""
    native_keys(monkeypatch)
    monkeypatch.setattr(primitives, "_in_front", lambda element: True)
    pattern = combo()
    screen("ComboBoxControl", "Delivery", Control(pattern))
    with pytest.raises(primitives.Refused):
        primitives.select("the Delivery dropdown", "Express", IMG,
                          gate=lambda name, kind, url="", page="": "CONSENT")
    assert pattern.set == []


def test_window_rect_falls_back_and_clamps(monkeypatch):
    """The visible frame when DWM gives it, the outer rectangle when not, on screen or None."""
    monkeypatch.setattr(primitives, "SCREEN_W", 3200)
    monkeypatch.setattr(primitives, "SCREEN_H", 2000)
    outer = {"rect": (924, 609, 2274, 1389)}
    frame = {"rect": (935, 609, 2263, 1378)}
    monkeypatch.setattr(primitives, "_frame_rect", lambda handle: frame["rect"])
    monkeypatch.setattr(primitives, "_outer_rect", lambda handle: outer["rect"])
    assert primitives.window_rect(5) == (935, 609, 2263, 1378)
    frame["rect"] = None                                  # DWM refused
    assert primitives.window_rect(5) == (924, 609, 2274, 1389)
    outer["rect"] = (-8, -8, 3208, 1928)                   # maximised, border off screen
    assert primitives.window_rect(5) == (0, 0, 3200, 1928)
    outer["rect"] = (-32000, -32000, -31840, -31972)       # minimised
    assert primitives.window_rect(5) is None
    outer["rect"] = (10, 10, 150, 90)                      # too small to be the task
    assert primitives.window_rect(5) is None
    outer["rect"] = None
    assert primitives.window_rect(5) is None
    assert primitives.window_rect(None) is None


def test_window_image_falls_back_to_the_crop(monkeypatch):
    """PrintWindow refused (0) or drew nothing: the screenshot's crop is what there is."""
    from PIL import Image
    monkeypatch.setattr(primitives, "SCREEN_W", 320)
    monkeypatch.setattr(primitives, "SCREEN_H", 200)
    monkeypatch.setattr(primitives, "window_rect", lambda handle: (100, 50, 300, 150))
    monkeypatch.setattr(primitives, "_shown", lambda handle: True)
    frame = Image.new("RGB", (320, 200), "white")
    frame.paste((255, 0, 0), (100, 50, 300, 150))
    printed = {"it": None}
    monkeypatch.setattr(primitives, "_printed", lambda handle: printed["it"])
    crop = primitives.window_image(5, frame)
    assert crop.size == (200, 100) and crop.getcolors() == [(200 * 100, (255, 0, 0))]
    printed["it"] = (Image.new("RGB", (220, 110), "black"), (90, 45))     # blank
    assert primitives.window_image(5, frame).getcolors() == [(200 * 100, (255, 0, 0))]
    monkeypatch.setattr(primitives, "_shown", lambda handle: False)       # minimised or hidden
    assert primitives.window_image(5, frame) is None


def test_window_image_takes_printwindows_pixels_at_the_windows_own_scale(monkeypatch):
    """A DPI-unaware window (WinForms under PowerShell 5.1: 96 against the screen's 144)
    is drawn by PrintWindow at two thirds of its size, the rest of the bitmap black."""
    from PIL import Image
    monkeypatch.setattr(primitives, "SCREEN_W", 320)
    monkeypatch.setattr(primitives, "SCREEN_H", 200)
    monkeypatch.setattr(primitives, "window_rect", lambda handle: (100, 50, 250, 140))
    monkeypatch.setattr(primitives, "_shown", lambda handle: True)
    monkeypatch.setattr(primitives, "_dpi_scale", lambda handle: 2 / 3)
    bitmap = Image.new("RGB", (162, 102), "black")             # outer rect at (94, 50)
    bitmap.paste((0, 0, 255), (4, 0, 104, 60))                 # the window, drawn at 2/3
    monkeypatch.setattr(primitives, "_printed", lambda handle: (bitmap, (94, 50)))
    frame = Image.new("RGB", (320, 200), "white")              # the screen shows another window
    image = primitives.window_image(5, frame)
    assert image.size == (150, 90)
    assert image.getpixel((5, 5)) == (0, 0, 255) and image.getpixel((145, 85)) == (0, 0, 255)


# --- grounding by name (docs/designs/grounding-by-name.md) --------------------

def _walk(monkeypatch, *controls):
    found = [marks.Element(i + 1, name, kind, (0, 40 * i, 100, 40 * i + 30))
             for i, (name, kind) in enumerate(controls)]
    monkeypatch.setattr(marks, "enumerate_elements", lambda *a, **k: found)
    return Image.new("RGB", (primitives.SCREEN_W, primitives.SCREEN_H))


def test_a_control_whose_name_the_words_contain_is_found_without_the_vision_model(monkeypatch, capsys):
    """desktop-save, 18 September: the vision model picked 'Notes' for Save as…."""
    img = _walk(monkeypatch, ("Notes", "TextControl"), ("Notes", "EditControl"),
                ("Save as...", "ButtonControl"))

    def no_vision(*a):
        raise AssertionError("the name settles it; the vision model is not asked")

    monkeypatch.setattr(primitives.vision, "pick_mark", no_vision)
    point, element = primitives.locate_by_marks(img, "the Save as… button")
    assert (element.name, element.kind) == ("Save as...", "ButtonControl")
    primitives._found(element, None)
    assert "-> found the 'Save as...' ButtonControl (by its name)" in capsys.readouterr().out


def test_a_tie_without_a_kind_word_goes_to_the_vision_model(monkeypatch, capsys):
    img = _walk(monkeypatch, ("OK", "ButtonControl"), ("OK", "ButtonControl"))
    asked = []
    monkeypatch.setattr(primitives.vision, "pick_mark", lambda *a: asked.append(a) or 2)
    point, element = primitives.locate_by_marks(img, "the OK button")
    assert asked and element.index == 2
    primitives._found(element, None)
    assert "(by its name)" not in capsys.readouterr().out


def test_a_name_not_in_the_words_goes_to_the_vision_model(monkeypatch):
    img = _walk(monkeypatch, ("Search", "EditControl"), ("Go", "ButtonControl"))
    asked = []
    monkeypatch.setattr(primitives.vision, "pick_mark", lambda *a: asked.append(a) or 1)
    point, element = primitives.locate_by_marks(
        img, "the text input field containing the placeholder text 'previous query'")
    assert asked and element.name == "Search"


def test_the_gate_still_judges_a_control_found_by_name(monkeypatch):
    img = _walk(monkeypatch, ("Name", "EditControl"),
                ("Subscribe to offers", "CheckBoxControl"))
    monkeypatch.setattr(primitives.vision, "pick_mark", lambda *a: 1 / 0)
    point, element = primitives.locate_by_marks(img, "the Subscribe to offers checkbox")
    gate = loop.control_gate("fill the name as 'Ana' and save")
    with pytest.raises(primitives.Refused) as refused:
        primitives._found(element, gate)
    assert refused.value.reason == "CONSENT"



# --- drag, copy and paste (docs/designs/drag-and-clipboard.md) -----------------

class Mouse:
    """pyautogui, recording what the mouse and keys did."""

    def __init__(self):
        self.log = []

    def __getattr__(self, name):
        return lambda *a, **k: self.log.append((name, a))


def _two_controls(monkeypatch, gate_log=None):
    card = marks.Element(1, "Invoice", "CustomControl", (0, 0, 100, 40))
    column = marks.Element(2, "Done", "CustomControl", (200, 0, 300, 400))
    found = {"the 'Invoice' card": card, "the Done column": column}
    walks = []

    def locate(img, description):
        walks.append(description)
        element = found[description]
        return element.center, element
    monkeypatch.setattr(primitives, "locate_by_marks", locate)
    monkeypatch.setattr(primitives, "screenshot", lambda: Image.new("RGB", (8, 8)))
    monkeypatch.setattr(primitives.timing, "sleep", lambda s, why=None: None)
    return walks


def test_a_drag_grounds_both_ends_and_moves_through_the_way(monkeypatch):
    walks = _two_controls(monkeypatch)
    mouse = Mouse()
    monkeypatch.setattr(primitives, "pyautogui", mouse)
    judged = []
    primitives.drag("the 'Invoice' card to the Done column", Image.new("RGB", (8, 8)),
                    gate=lambda name, kind, url="", page="": judged.append(name))
    assert walks == ["the 'Invoice' card", "the Done column"]
    assert judged == ["Invoice", "Done"], "both ends are gated as clicks are"
    names = [n for n, _ in mouse.log]
    assert names[:2] == ["moveTo", "mouseDown"] and names[-1] == "mouseUp"
    assert names.count("moveTo") == 4, "to the card, then three steps to the column"


def test_a_refused_drop_puts_the_thing_back(monkeypatch):
    _two_controls(monkeypatch)
    mouse = Mouse()
    monkeypatch.setattr(primitives, "pyautogui", mouse)
    with pytest.raises(primitives.Refused):
        primitives.drag("the 'Invoice' card to the Done column", Image.new("RGB", (8, 8)),
                        gate=lambda name, kind, url="", page="": "RISKY" if name == "Done" else None)
    assert mouse.log[-2][0] == "moveTo" and mouse.log[-2][1] == (50.0, 20.0)
    assert mouse.log[-1][0] == "mouseUp"


def test_a_copy_reads_the_clipboard_and_never_writes_it(monkeypatch):
    field = marks.Element(1, "Notes", "EditControl", (0, 0, 100, 40))
    monkeypatch.setattr(primitives, "locate_by_marks", lambda img, d: (field.center, field))
    monkeypatch.setattr(primitives.timing, "sleep", lambda s, why=None: None)
    mouse = Mouse()
    monkeypatch.setattr(primitives, "pyautogui", mouse)
    changes = iter([7, 8])
    monkeypatch.setattr(primitives, "clipboard_changes", lambda: next(changes))
    monkeypatch.setattr(primitives, "clipboard_text", lambda: "a\tb\n1\t2")
    assert primitives.copy("the Notes box", Image.new("RGB", (8, 8))) == "a\tb\n1\t2"
    assert ("hotkey", ("ctrl", "a")) in mouse.log and ("hotkey", ("ctrl", "c")) in mouse.log
    source = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "agent").glob("*.py"))
    for writes in ("SetClipboardData", "EmptyClipboard", "pyperclip"):
        assert writes not in source, writes


def test_a_copy_that_copied_nothing_says_so(monkeypatch):
    field = marks.Element(1, "Notes", "EditControl", (0, 0, 100, 40))
    monkeypatch.setattr(primitives, "locate_by_marks", lambda img, d: (field.center, field))
    monkeypatch.setattr(primitives.timing, "sleep", lambda s, why=None: None)
    monkeypatch.setattr(primitives, "pyautogui", Mouse())
    monkeypatch.setattr(primitives, "clipboard_changes", lambda: 7)
    with pytest.raises(primitives.NotThere):
        primitives.copy("the Notes box", Image.new("RGB", (8, 8)))


def test_a_paste_is_gated_as_a_fill_of_the_copied_text(monkeypatch, screen):
    mouse = Mouse()
    monkeypatch.setattr(primitives, "pyautogui", mouse)
    screen("EditControl", "Password")
    gate = loop.control_gate("copy the table into the Notes box, then save")
    with pytest.raises(primitives.Refused) as refused:
        primitives.paste("the Password field", "hunter2", Image.new("RGB", (8, 8)), gate)
    assert refused.value.reason == "PRIVATE"
    assert ("hotkey", ("ctrl", "v")) not in mouse.log
