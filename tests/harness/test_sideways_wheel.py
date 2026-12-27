"""Issue 89: on Windows pyautogui's hscroll turned the vertical wheel. Nothing is sent here: mouse_event is stood in."""
import ctypes
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")


@pytest.mark.parametrize("sideways,notches,event", [(True, 2, 0x1000), (True, -2, 0x1000), (False, 2, 0x0800)])
def test_the_wheel_event_is_the_one_of_its_direction(monkeypatch, sideways, notches, event):
    from agent import primitives
    sent = []
    monkeypatch.setattr(ctypes.windll.user32, "mouse_event", lambda ev, x, y, data, extra: sent.append((ev, data)))
    monkeypatch.setattr(primitives, "check_unlocked", lambda: None)
    monkeypatch.setattr(primitives.own, "check_send", lambda *a: None)
    monkeypatch.setattr(primitives.pyautogui, "FAILSAFE", False)
    primitives.wheel(notches, 100, 100, sideways=sideways)
    assert sent == [(event, 120 if notches > 0 else -120)] * 2
