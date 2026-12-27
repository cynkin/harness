"""computer-use-next.md section 1: bulk reads, WGC fallback, diff reads, MSAA, typed refusals."""
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")


class Rect:
    def __init__(self, l, t, r, b):
        self.left, self.top, self.right, self.bottom = l, t, r, b


class Arr:
    def __init__(self, items):
        self.items = items
        self.Length = len(items)

    def GetElement(self, i):
        return self.items[i]


class FakeEl:
    """An IUIAutomationElement as the cache request returns it."""

    def __init__(self, name, ctype, kids=(), patterns=None, rect=(0, 0, 10, 10)):
        self.CachedName, self.CachedControlType = name, ctype
        self.CachedBoundingRectangle = Rect(*rect)
        self.CachedIsEnabled, self.CachedIsOffscreen, self.CachedClassName = 1, 0, "C"
        self.CachedProcessId, self.CachedNativeWindowHandle, self.CachedAutomationId = 7, 0, "a"
        self.CachedIsPassword = 0
        self.kids, self.patterns = list(kids), patterns or {}

    def GetCachedChildren(self):
        return Arr(self.kids) if self.kids else None

    def GetCachedPropertyValue(self, prop):
        from agent.native import bulk
        if prop == bulk.P.RuntimeIdProperty:
            return (42, id(self) % 1000)
        for pid, p in bulk.PATTERNS.items():
            if p == prop:
                return self.patterns.get(pid, False)
        return None


def test_bulk_tree_reads_from_the_cache_and_keeps_the_walks_names():
    import uiautomation as auto
    from agent.native import bulk
    leaf = FakeEl("Save", auto.ControlType.ButtonControl, patterns={auto.PatternId.InvokePattern: True})
    root = FakeEl("Win", auto.ControlType.WindowControl, kids=[FakeEl("pane", auto.ControlType.PaneControl, [leaf])])
    tree = bulk._build(root, [0], 100)
    assert tree.ControlTypeName == "WindowControl" and bulk.size(tree) == 3
    button = tree.GetChildren()[0].GetChildren()[0]
    assert button.Name == "Save" and button.ControlTypeName == "ButtonControl"
    assert button.BoundingRectangle.right == 10 and button.IsEnabled and not button.IsOffscreen
    assert button.GetRuntimeId()[0] == 42 and button.ProcessId == 7
    # A pattern the cache says is absent costs no call to the app.
    assert button.GetPattern(auto.PatternId.ValuePattern) is None
    assert button.GetParentControl().Name == "pane"


def test_bulk_cap_stops_the_tree():
    import uiautomation as auto
    from agent.native import bulk
    root = FakeEl("Win", auto.ControlType.WindowControl,
                  kids=[FakeEl(f"b{i}", auto.ControlType.ButtonControl) for i in range(50)])
    assert bulk.size(bulk._build(root, [0], 10)) == 10


def test_bulk_falls_back_when_off_or_failing(monkeypatch):
    from agent.native import bulk

    class Bad:
        @property
        def Element(self):
            raise RuntimeError("gone")
    assert bulk.cached(Bad()) is None and bulk.last["how"].startswith("fallback")
    monkeypatch.setattr(bulk, "ENABLED", False)
    assert bulk.cached(Bad()) is None and bulk.last["how"] == "off"


def test_bulk_times_out_to_the_walk(monkeypatch):
    import time
    from agent.native import bulk

    class Slow:
        class E:
            def BuildUpdatedCache(self, req):
                time.sleep(1.0)
        Element = E()
    monkeypatch.setattr(bulk, "request", lambda: None)
    assert bulk.cached(Slow(), wait=0.1) is None and bulk.last["how"] == "timeout"


def test_window_pixels_uses_wgc_when_printwindow_is_black(monkeypatch):
    from PIL import Image
    from agent import primitives
    monkeypatch.setattr(primitives, "_shown", lambda h: True)
    monkeypatch.setattr(primitives, "window_rect", lambda h: (100, 100, 140, 130))
    monkeypatch.setattr(primitives, "_printed", lambda h: (Image.new("RGB", (40, 30)), (0, 0)))
    seen = Image.new("RGB", (40, 30))
    seen.putpixel((3, 3), (255, 0, 0))
    from agent.native import wgc
    monkeypatch.setattr(wgc, "capture", lambda h: seen)
    image, rect = primitives.window_pixels(5)
    assert rect == (100, 100, 140, 130) and image.getpixel((3, 3)) == (255, 0, 0)
    monkeypatch.setattr(wgc, "capture", lambda h: None)
    assert primitives.window_pixels(5) is None          # the callers' screen crop follows


def test_wgc_image_is_blacked_out_by_capture(monkeypatch):
    """The password blackout runs on the WGC image as on PrintWindow's."""
    from PIL import Image
    from agent import primitives
    from agent.native import sight
    white = Image.new("RGB", (40, 30), (255, 255, 255))
    monkeypatch.setattr(primitives, "window_pixels", lambda h, **kw: (white.copy(), (100, 100, 140, 130)))
    monkeypatch.setattr(sight, "password_boxes", lambda h, wait=2.0: [(110, 110, 120, 120)])
    monkeypatch.setattr(primitives, "_shown", lambda h: True)
    monkeypatch.setattr(primitives, "window_rect", lambda h: (100, 100, 140, 130))
    monkeypatch.setattr(sight, "_pid", lambda h: 1)
    monkeypatch.setattr(sight, "_title", lambda h: "t")
    monkeypatch.setattr(sight, "dpi", lambda h: 96)
    shot = sight.capture(5)
    assert shot is not None and shot.image.getpixel((15, 15)) == (0, 0, 0)


def test_diff_lines():
    from cuse.tools.app import diff_lines
    old = {1: '[1] button "A"', 2: '[2] fill "B" = "x"', 3: '[3] button "C"'}
    new = {1: '[1] button "A"', 2: '[2] fill "B" = "y"', 4: '[4] button "D"'}
    out = diff_lines(old, new)
    assert out == ['+ [4] button "D"', '~ [2] fill "B" = "y"', "- gone: [3]"]
    assert diff_lines(old, old) == ["(no control added, changed or removed)"]


def test_typed_refusals():
    from cuse.tools import app
    r = app._refuse("x", "elevated_window")
    assert not r.ok and r.text.startswith("[refused: elevated_window]") and r.data["refusal"] == "elevated_window"
    with pytest.raises(AssertionError):
        app._refuse("x", "made_up")
    c = {"sid": 4, "label": "Go"}
    assert app._refused(c, {"why": "stale"}, None).data["refusal"] == "stale_element"
    assert app._refused(c, {"why": "covered", "by": "Save As"}, None).data["refusal"] == "blocked_by_window"
    assert app._refused(c, {"why": "the pattern timed out"}, None).data["refusal"] == "timeout"
    assert app._refusal_of("no Invoke pattern on it") == "no_pattern"
    assert set(app.REFUSALS) == {"elevated_window", "secure_desktop", "no_pattern", "stale_element",
                                 "offscreen", "blocked_by_window", "timeout"}


def test_msaa_rows_never_name_an_app(monkeypatch):
    """MSAA rows come from the window's IAccessible tree; the trigger is the read's outcome."""
    from agent.native import msaa, window
    items = [{"name": "Bold", "role": "button", "kind": "click", "box": (0, 0, 20, 20), "path": (0,),
              "enabled": True, "password": False, "value": None, "acc": None, "child": 1},
             {"name": "Secret", "role": "textbox", "kind": "fill", "box": (0, 20, 20, 40), "path": (1,),
              "enabled": True, "password": True, "value": None, "acc": None, "child": 2},
             {"name": "Label", "role": "text", "kind": "text", "box": (0, 40, 20, 60), "path": (2,),
              "enabled": True, "password": False, "value": None, "acc": None, "child": 3}]
    monkeypatch.setattr(msaa, "read", lambda hwnd, **k: items)
    w = window.Window.__new__(window.Window)
    w.elements = {}

    class Win:
        NativeWindowHandle = 1
    rows = w._msaa(Win(), "t", None, None, 0)
    assert [r["label"] for r in rows] == ["Bold", "Secret"]
    assert rows[1]["secret"] and rows[1]["value"] == ""
    assert "MSAA" in rows[0]["seen"] and w.elements["1"]["msaa"]["name"] == "Bold"
    import inspect
    src = inspect.getsource(msaa)
    assert ".exe" not in src and "soffice" not in src.lower()
