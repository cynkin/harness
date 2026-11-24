"""computer-use-next.md section 5: scan-code keys, relative moves, screen_watch."""
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows input")


def test_scan_events_press_in_order_and_release_in_reverse():
    from agent import primitives as p
    codes = {0x11: 0x1D, 0x53: 0x1F, 0x25: 0x4B}
    ev = p.scan_events([0x11, 0x25], map_vk=codes.get)
    assert ev == [(0x1D, p.KEYEVENTF_SCANCODE), (0x4B, p.KEYEVENTF_SCANCODE | p.KEYEVENTF_EXTENDEDKEY),
                  (0x4B, p.KEYEVENTF_SCANCODE | p.KEYEVENTF_EXTENDEDKEY | p.KEYEVENTF_KEYUP),
                  (0x1D, p.KEYEVENTF_SCANCODE | p.KEYEVENTF_KEYUP)]
    with pytest.raises(ValueError):
        p.scan_events([0xFF], map_vk=lambda vk: 0)


def test_relative_steps_add_up():
    from agent import primitives as p
    for dx, dy, n in ((10, -7, 3), (0, 0, 1), (-500, 333, 7), (1, 1, 10)):
        steps = p.relative_steps(dx, dy, n)
        assert len(steps) == n and sum(x for x, _ in steps) == dx and sum(y for _, y in steps) == dy


def test_input_structures_are_the_size_windows_expects():
    import ctypes
    from agent import primitives as p
    assert ctypes.sizeof(p._MouseEvent) == ctypes.sizeof(p._Input) == 40


def test_vks_for_game_keys():
    from cuse.tools import screen
    assert screen._vks(["ctrl", "w"]) == [0x11, 0x57]
    assert screen._vks(["space"]) == [0x20] and screen._vks(["left"]) == [0x25]
    assert screen._vks(["A"])[0] == 0x10         # a capital needs shift


def _ctx(shot):
    from cuse.config import Config
    from cuse.types import Context
    ctx = Context(goal="", session=None, workdir=".", config=Config())
    ctx.state["screen"] = {"shot": shot}
    return ctx


def test_game_input_waits_for_the_person_and_refuses_when_they_have_the_pc(monkeypatch):
    from agent import primitives
    from cuse.tools import screen
    shot = SimpleNamespace(hwnd=5, pid=1, title="Game", image=Image.new("RGB", (10, 10)))
    order = []
    monkeypatch.setattr(screen, "_own", lambda: False)
    monkeypatch.setattr(screen, "_front", lambda h: True)
    monkeypatch.setattr(screen, "_where", lambda s: "Game")
    monkeypatch.setattr(screen, "_after", lambda c, s, box=None: (s, False, True))
    monkeypatch.setattr(primitives, "check_unlocked", lambda: order.append("unlocked"))
    monkeypatch.setattr(primitives, "check_turn", lambda: order.append("turn"))
    monkeypatch.setattr(primitives, "wait_for_pause", lambda *a, **k: order.append("pause"))
    monkeypatch.setattr(primitives, "move_relative", lambda dx, dy, steps=1: order.append(("move", dx, dy, steps)))
    monkeypatch.setattr(primitives, "send_scan_chord", lambda vks: order.append(("keys", tuple(vks))))
    r = screen.screen_move({"dx": 30, "dy": -10, "steps": 3}, _ctx(shot))
    assert r.ok and order.index("pause") < order.index(("move", 30, -10, 3))
    order.clear()
    r = screen.screen_key({"keys": "w", "scancode": True}, _ctx(shot))
    assert r.ok and ("keys", (0x57,)) in order and order.index("pause") < order.index(("keys", (0x57,)))

    def busy():
        raise RuntimeError("the person is using the PC")
    monkeypatch.setattr(primitives, "check_turn", busy)
    order.clear()
    r = screen.screen_move({"dx": 1, "dy": 1, "steps": 1}, _ctx(shot))
    assert not r.ok and "nothing was sent" in r.text and not [o for o in order if isinstance(o, tuple)]


def test_watch_done_rules():
    from cuse.tools import screen
    a, b = Image.new("RGB", (40, 40)), Image.new("RGB", (40, 40), (255, 255, 255))
    assert screen.watch_done("change", a, b, 0, "") == "it changed"
    assert screen.watch_done("change", a, a, 0, "") == ""
    assert screen.watch_done("still", a, a, 1.2, "") and not screen.watch_done("still", a, a, 0.3, "")
    assert screen.watch_done("text:Game over", a, a, 0, "GAME  OVER, score 4") == "'Game over' shows"
    asked = []
    assert screen.watch_done("the dialog closes", a, b, 0, "", ask=lambda f: asked.append(1) or True)
    assert screen.watch_done("the dialog closes", a, a, 0, "", ask=lambda f: asked.append(1) or True) == ""
    assert asked == [1]                       # the model is asked only about a frame that changed


def test_screen_watch_returns_when_the_region_changes(monkeypatch):
    from cuse.tools import screen
    frames = [Image.new("RGB", (40, 40)), Image.new("RGB", (40, 40)), Image.new("RGB", (40, 40), (250, 250, 250))]
    shot = SimpleNamespace(hwnd=5, pid=1, title="Game", image=frames[0])
    monkeypatch.setattr(screen, "_where", lambda s: "Game")
    monkeypatch.setattr(screen, "_capture", lambda c, h: SimpleNamespace(image=frames.pop(0) if frames else shot.image))
    r = screen.screen_watch({"region": "", "until": "change", "every_ms": 100, "max_seconds": 5}, _ctx(shot))
    assert r.ok and r.data["met"] and r.data["frames"] == 3
    r = screen.screen_watch({"region": "0,0,10,10", "until": "change", "every_ms": 100, "max_seconds": 1}, _ctx(shot))
    assert r.ok and not r.data["met"]
