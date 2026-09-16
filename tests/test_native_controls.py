"""Filling and choosing in native Windows controls, which do not behave like a browser's."""
import pytest
from PIL import Image

from agent import primitives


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

    def __init__(self, name, kind):
        self.name, self.kind = name, kind


@pytest.fixture
def screen(monkeypatch):
    def ground(kind, name):
        monkeypatch.setattr(primitives, "locate_by_marks",
                            lambda img, desc: ((50.0, 15.0), _Field(name, kind)))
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
