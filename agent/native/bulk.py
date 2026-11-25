"""Bulk UI Automation reads: one cache request for a whole window.

The element-by-element walk (Window._walk) asks every property of every
control in its own cross-process call. Here one IUIAutomationCacheRequest with
scope Subtree fetches, in a single COM round trip, the properties the walk
reads (name, control type, box, enabled, offscreen, class, process, handle,
automation id, password, runtime id) and whether each pattern the walk uses is
there (cua-driver's `CW/uia/mod.rs`, docs/designs/computer-use-next.md item 1).

`cached(control)` returns the window as a `Cached` element: the same
attribute names the walk uses, read from the cache; anything the cache does
not hold (a pattern's value, a parent, an action) goes to the live element
underneath. The walk runs over it unchanged.

It is an addition. When the cache request fails, or takes longer than
`apps.bulk_wait`, `cached` returns None and the caller walks the live tree as
before. `last` says what happened: "bulk", "fallback:<why>" or "timeout".
"""
import threading
import time

import uiautomation as auto

P = auto.PropertyId
PROPERTIES = (P.NameProperty, P.ControlTypeProperty, P.BoundingRectangleProperty, P.IsEnabledProperty,
              P.IsOffscreenProperty, P.ClassNameProperty, P.ProcessIdProperty,
              P.NativeWindowHandleProperty, P.AutomationIdProperty, P.IsPasswordProperty,
              P.RuntimeIdProperty)
# Each pattern the walk asks for, and the property that says it is there.
PATTERNS = {
    auto.PatternId.ValuePattern: P.IsValuePatternAvailableProperty,
    auto.PatternId.TogglePattern: P.IsTogglePatternAvailableProperty,
    auto.PatternId.SelectionItemPattern: P.IsSelectionItemPatternAvailableProperty,
    auto.PatternId.ExpandCollapsePattern: P.IsExpandCollapsePatternAvailableProperty,
    auto.PatternId.ScrollPattern: P.IsScrollPatternAvailableProperty,
    auto.PatternId.InvokePattern: P.IsInvokePatternAvailableProperty,
    auto.PatternId.LegacyIAccessiblePattern: P.IsLegacyIAccessiblePatternAvailableProperty,
}
TREE_SCOPE_SUBTREE = 7          # element, children, descendants


def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)


ENABLED = True                  # [desktop] bulk_reads; tests switch it

last = {"how": "", "seconds": 0.0, "elements": 0}


class Rect:
    """The box, as uiautomation's Rect: left, top, right, bottom."""
    __slots__ = ("left", "top", "right", "bottom")

    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = int(left), int(top), int(right), int(bottom)

    def width(self):
        return self.right - self.left

    def height(self):
        return self.bottom - self.top

    def xcenter(self):
        return self.left + self.width() // 2

    def ycenter(self):
        return self.top + self.height() // 2

    def __repr__(self):
        return f"({self.left},{self.top},{self.right},{self.bottom})"


class Cached:
    """One element read from the cache. The walk's attributes come from the
    cache; everything else is the live control's (`live`)."""

    def __init__(self, element, values, children):
        self._element = element         # the cached IUIAutomationElement (Full mode: live calls work)
        self._v = values
        self._children = children
        self._live = None
        self._parent = None

    # ---- what the walk reads, from the cache
    @property
    def Name(self):
        return self._v["name"]

    @property
    def ControlType(self):
        return self._v["type"]

    @property
    def ControlTypeName(self):
        return auto.ControlTypeNames.get(self._v["type"], "CustomControl")

    @property
    def BoundingRectangle(self):
        return Rect(*self._v["rect"])

    @property
    def IsEnabled(self):
        return self._v["enabled"]

    @property
    def IsOffscreen(self):
        return self._v["offscreen"]

    @property
    def ClassName(self):
        return self._v["class"]

    @property
    def ProcessId(self):
        return self._v["pid"]

    @property
    def NativeWindowHandle(self):
        return self._v["hwnd"]

    @property
    def AutomationId(self):
        return self._v["aid"]

    @property
    def IsPassword(self):
        return self._v["password"]

    def GetRuntimeId(self):
        return list(self._v["rid"])

    def GetChildren(self):
        return list(self._children)

    def GetParentControl(self):
        return self._parent if self._parent is not None else self.live.GetParentControl()

    def GetPattern(self, pattern_id):
        if pattern_id in PATTERNS and not self._v["patterns"].get(pattern_id, True):
            return None         # the cache says it is not there: no call to the app
        return self.live.GetPattern(pattern_id)

    # ---- everything else, live
    @property
    def live(self):
        if self._live is None:
            ctor = auto.ControlConstructors.get(self._v["type"], auto.Control)
            self._live = ctor(element=self._element)
        return self._live

    @property
    def Element(self):
        return self._element

    def __getattr__(self, name):
        # Only reached for names not defined here: patterns, actions, Current*.
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self.live, name)

    def __repr__(self):
        return f"<Cached {self.ControlTypeName} {self.Name!r}>"


def _values(e):
    """The cached properties of IUIAutomationElement `e`."""
    r = e.CachedBoundingRectangle
    try:
        rid = tuple(e.GetCachedPropertyValue(P.RuntimeIdProperty) or ())
    except Exception:
        rid = ()
    patterns = {}
    for pid, prop in PATTERNS.items():
        try:
            patterns[pid] = bool(e.GetCachedPropertyValue(prop))
        except Exception:
            patterns[pid] = True        # unknown: ask the live element
    return {"name": e.CachedName or "", "type": e.CachedControlType,
            "rect": (r.left, r.top, r.right, r.bottom), "enabled": bool(e.CachedIsEnabled),
            "offscreen": bool(e.CachedIsOffscreen), "class": e.CachedClassName or "",
            "pid": e.CachedProcessId, "hwnd": e.CachedNativeWindowHandle or 0,
            "aid": e.CachedAutomationId or "", "password": bool(e.CachedIsPassword),
            "rid": rid, "patterns": patterns}


def _build(e, count, cap):
    """`e` and what is below it, as Cached elements, at most `cap` in all."""
    count[0] += 1
    kids = []
    try:
        arr = e.GetCachedChildren()
    except Exception:
        arr = None
    if arr:
        for i in range(arr.Length):
            if count[0] >= cap:
                break
            kids.append(_build(arr.GetElement(i), count, cap))
    node = Cached(e, _values(e), kids)
    for k in kids:
        k._parent = node
    return node


def request():
    """The cache request: every property the walk reads, raw view, subtree."""
    from uiautomation.uiautomation import _AutomationClient
    uia = _AutomationClient.instance().IUIAutomation
    req = uia.CreateCacheRequest()
    for prop in PROPERTIES + tuple(PATTERNS.values()):
        req.AddProperty(prop)
    req.TreeScope = TREE_SCOPE_SUBTREE
    req.TreeFilter = uia.RawViewCondition       # the walk's RawViewWalker sees the same tree
    return req


def cached(control, cap=5000, wait=None):
    """`control` (a top-level window) read in one cache request, as a Cached
    tree of at most `cap` elements, or None when the request failed or took
    longer than `wait` seconds (the caller walks the live tree instead)."""
    if not ENABLED:
        last.update(how="off", seconds=0.0, elements=0)
        return None
    wait = _limit("apps.bulk_wait") if wait is None else wait
    out = {}
    start = time.perf_counter()

    def run():
        auto.InitializeUIAutomationInCurrentThread()
        try:
            out["e"] = control.Element.BuildUpdatedCache(request())
        except Exception as e:
            out["why"] = f"{type(e).__name__}: {e}"
        finally:
            auto.UninitializeUIAutomationInCurrentThread()
    worker = threading.Thread(target=run, name="uia-bulk", daemon=True)
    worker.start()
    worker.join(wait)
    if worker.is_alive():
        last.update(how="timeout", seconds=time.perf_counter() - start, elements=0)
        return None
    if "e" not in out or not out["e"]:
        last.update(how=f"fallback:{out.get('why', 'empty')}", seconds=time.perf_counter() - start, elements=0)
        return None
    try:
        count = [0]
        tree = _build(out["e"], count, cap)
    except Exception as e:
        last.update(how=f"fallback:{type(e).__name__}", seconds=time.perf_counter() - start, elements=0)
        return None
    last.update(how="bulk", seconds=time.perf_counter() - start, elements=count[0])
    return tree


def size(node):
    """How many elements `node` holds, itself included."""
    return 1 + sum(size(k) for k in node.GetChildren())
