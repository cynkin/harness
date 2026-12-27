"""A window as control, the C# program, reads it (internal notes, phase 3).

control gives every raw fact of a window in one answer (`read_tree`), the older accessibility tree when
UI Automation shows nothing, and the words on the window's picture (`read_screen_text`). `read` makes
of that the same kind of tree agent/native/bulk.py makes, so Window's walk, which decides what is offered
and how it is worded, is one piece of code for both readers.

During a read an element answers from the facts. After it (`close`) whatever can change is asked of the
app itself: actions still go through cuse's own code until phase 4, and `live` finds the element for them.

control not running, too old or too slow never fails a read: `read` says why, and cuse's own reader does it. Control stopped by the
person does: nothing is read then (stop.py).
"""
from __future__ import annotations

import array
import threading
import time
from dataclasses import dataclass, field

import uiautomation as auto
from _ctypes import COMError

from . import stop
from .bulk import Rect
from .msaa import ROLES as MSAA_ROLES

DOWN_FOR = 30.0         # seconds control is not asked again once it was not there (a refused connection costs time)
DOWN = ("not_running", "bad_answer", "refused")
TREE_SCOPE_CHILDREN, TREE_SCOPE_SUBTREE = 2, 7
LEVELS_MOST, LEVELS_FOR = 5000, 2.0     # elements and seconds a search level by level gets (Node._by_levels)
PID = auto.PatternId
FIELDS = ("Edit", "Document", "ComboBox")       # the roles control gives a value for

_client = None
_on = None              # runs a function on the thread whose desktop has the windows; None: any thread can see them
_down_until = 0.0
_down_why = "not_running"       # what the call that found it down got: said for those not made since
_lock = threading.Lock()


class Gone(LookupError):
    """The element is not in its window any more."""


def client():
    """Everything asked of control goes through this one, so from the first time on the display stays on until the run ends."""
    global _client
    from cuse import awake
    awake.keep_display()
    with _lock:
        if _client is None:
            from cuse.control_client import Control     # not at the top: cuse imports agent
            _client = Control()
        return _client


def use(client, on=None):
    """From now on `client` is asked instead: the control on cuse's own desktop, whose windows the person's cannot see. `on(fn)` runs
    a lookup on a thread of that desktop. Gives back what was used before, to hand to `use` again."""
    global _client, _on, _down_until
    with _lock:
        before = (_client, _on)
        _client, _on = client if isinstance(client, tuple) else (client, on)
        _down_until = 0.0               # what was not there says nothing of this one
        return before


def _ask(action: str, line=None, **args) -> tuple[dict | None, str]:
    """control's data for one read, or None and why not. `line`: a connection of its own, for a read that may take long."""
    global _down_until, _down_why
    from cuse.control_client import ControlError
    stop.refuse()
    if stop.without_control():          # not remembered as down: it may be started again at once
        return None, "not_running"
    if time.monotonic() < _down_until:
        return None, _down_why
    asked = line or client()
    try:
        return asked.call(action, **args)["data"], ""
    except ControlError as e:
        if e.code == "killed":          # also before the event shows it
            raise stop.ControlStopped() from None
        if e.code in DOWN:
            # An action may have found it down before: its 30 s end then, they do not start again here.
            now, until = time.monotonic(), getattr(asked, "down_until", 0.0)
            _down_until, _down_why = until if until > now else now + DOWN_FOR, e.code
        return None, e.code


@dataclass
class Read:
    root: "Node | None" = None      # None: cuse's own reader has to do it
    why: str = ""                   # then: control's error code
    timed_out: bool = False         # UI Automation did not answer control in time
    msaa: list | None = None        # items as agent/native/msaa.py gives them; None: not asked for


def _handle(hwnd: int) -> str:
    return f"handle:0x{hwnd:X}"


def read(hwnd: int, cap: int = 5000, terminal_lines: int | None = 0, wait: float | None = None) -> Read:
    """Window `hwnd` with everything in it."""
    more = {} if wait is None else {"timeout_ms": max(1, int(wait * 1000))}
    data, why = _ask("read_tree", window=_handle(hwnd), max_elements=cap, terminal_lines=10000 if terminal_lines is None else min(terminal_lines, 10000),
                     msaa=True, **more)
    if data is None:
        return Read(why=why, timed_out=why == "timeout")
    items = None if data.get("msaa") is None else [_msaa(i) for i in data["msaa"]]
    if data["uia"] == "timeout" or not data["elements"]:
        return Read(why="timeout", timed_out=True, msaa=items)
    return Read(root=build(data, hwnd), msaa=items)


def words(hwnd: int, region: tuple | None = None) -> list | None:
    """[(text, (left, top, right, bottom))] on window `hwnd`, as agent/native/ocr.py's `items`; None: control cannot say.
    `region`: only that part, read by itself, so that what lies beside it does not run into it."""
    data, _ = _ask("read_screen_text", window=_handle(hwnd), **({"region": list(region)} if region else {}))
    return None if data is None else [(i["text"], tuple(i["box"])) for i in data["items"]]


def _msaa(item: dict) -> dict:
    """An item of the older tree, as msaa.read gives it but without its COM object: msaa.press finds that by the path."""
    kind, word = _KINDS.get(item["role"], ("text", "text"))
    return {"name": item["name"], "role": word, "kind": kind, "box": tuple(item["box"]) if item.get("box") else None,
            "path": tuple(item["path"]), "enabled": not item.get("disabled"), "password": bool(item.get("password")),
            "value": item.get("value")}


# control's words for the older tree's roles, as cuse's kinds and roles.
_KINDS = {name: MSAA_ROLES[number] for name, number in (
    ("Button", 0x2B), ("CheckBox", 0x2C), ("RadioButton", 0x2D), ("MenuItem", 0x0C), ("ListItem", 0x22), ("TreeItem", 0x24),
    ("TabItem", 0x25), ("Hyperlink", 0x1E), ("Edit", 0x2A), ("ComboBox", 0x2E))}


# ---------------------------------------------------------------- the tree

@dataclass
class _Tree:
    hwnd: int
    reading: bool = True


@dataclass
class _Says:
    """A pattern as the read found it: only the properties the walk reads."""
    facts: dict = field(default_factory=dict)

    def __getattr__(self, name):
        try:
            return self.__dict__["facts"][name]
        except KeyError:
            raise AttributeError(name) from None


def _listed(array) -> list:
    return [array.GetElement(i) for i in range(array.Length)] if array else []


def _known_type(role: str) -> str:
    name = f"{role}Control"
    return name if hasattr(auto.ControlType, name) else "CustomControl"


def _state(facts: dict, pattern_id: int):
    """(does the read know about this pattern, the pattern or None when the element has none)."""
    if pattern_id == PID.TogglePattern:
        is_ = {"off": 0, "on": 1, "mixed": 2}.get(facts.get("checked"))
        return True, None if is_ is None else _Says({"ToggleState": is_})
    if pattern_id == PID.SelectionItemPattern:
        return True, _Says({"IsSelected": facts["selected"]}) if "selected" in facts else None
    if pattern_id == PID.ExpandCollapsePattern:
        is_ = {"collapsed": 0, "expanded": 1, "partial": 2, "leaf": 3}.get(facts.get("expand"))
        return True, None if is_ is None else _Says({"ExpandCollapseState": is_})
    if pattern_id == PID.ScrollPattern:
        at = facts.get("scroll")
        # One that scrolls only sideways is not told apart from none: the walk wants up and down.
        return True, None if at is None else _Says({"VerticallyScrollable": True, "VerticalScrollPercent": at})
    if pattern_id == PID.ValuePattern and facts["role"] in FIELDS and not facts.get("password"):
        return True, _Says({"Value": facts["value"], "IsReadOnly": bool(facts.get("readonly"))}) if "value" in facts else None
    if pattern_id == PID.TextPattern and "text" in facts:
        return True, _Says({"DocumentRange": _Says({"GetText": lambda most=-1: facts["text"]})})
    return False, None


class Node:
    """One element, with the names agent/native/window.py's walk uses."""

    def __init__(self, tree: _Tree, facts: dict, parent: "Node | None"):
        self._tree, self._facts, self._parent = tree, facts, parent
        self._children: list[Node] = []
        self._live = None
        self._pid = facts.get("pid", parent._pid if parent is not None else 0)

    facts = property(lambda self: self._facts)      # as control gave them: what an action expects it still to be
    window = property(lambda self: self._tree.hwnd)

    # ---- as it was read
    Name = property(lambda self: self._facts.get("name", ""))
    ClassName = property(lambda self: self._facts.get("class", ""))
    AutomationId = property(lambda self: self._facts.get("automation_id", ""))
    AcceleratorKey = property(lambda self: self._facts.get("shortcut", ""))
    AccessKey = property(lambda self: self._facts.get("access_key", ""))
    ControlTypeName = property(lambda self: _known_type(self._facts["role"]))
    ControlType = property(lambda self: getattr(auto.ControlType, self.ControlTypeName))
    BoundingRectangle = property(lambda self: Rect(*self._facts["box"]))
    IsEnabled = property(lambda self: not self._facts.get("disabled"))
    IsOffscreen = property(lambda self: bool(self._facts.get("offscreen")))
    IsPassword = property(lambda self: bool(self._facts.get("password")))
    NativeWindowHandle = property(lambda self: self._facts.get("hwnd", 0))
    ProcessId = property(lambda self: self._pid)
    text_as_read = property(lambda self: self._facts.get("text"))   # a text area's words when it has no value; None: not read

    def GetRuntimeId(self):
        rid = self._facts["id"]
        try:
            return [int(p) for p in rid.split(".")]
        except ValueError:
            return [rid]                # control made one up: the app gives this element none

    def GetParentControl(self):
        return self._parent if self._parent is not None else self.live.GetParentControl()

    def GetTopLevelControl(self):
        node = self
        while node._parent is not None:
            node = node._parent
        return node

    # ---- as it was read during the read, then as it is
    def close(self):
        """The read is over: from now on what can change is asked of the app."""
        self._tree.reading = False

    def GetChildren(self):
        return list(self._children) if self._tree.reading else self.live.GetChildren()

    def GetPattern(self, pattern_id):
        known, says = _state(self._facts, pattern_id)
        if known and (says is None or self._tree.reading):
            return says                 # not there: no call to the app
        if pattern_id == PID.InvokePattern and not self._facts.get("invokable"):
            return None
        return self.live.GetPattern(pattern_id)

    # ---- the element itself
    def fresh(self):
        """The live element, for a check of what it is now (Window._stale)."""
        return self.live

    def Exists(self, *a, **k):
        try:
            return self.live.Exists(*a, **k)
        except Gone:
            return False

    @property
    def live(self):
        if self._live is None:
            self._live = _on(self._look_up) if _on is not None else self._look_up()
        return self._live

    def _look_up(self):
        return auto.ControlConstructors.get(self.ControlType, auto.Control)(element=self._find())

    @property
    def Element(self):
        return self.live.Element

    def _find(self):
        """The app's own element: the one with this runtime id in the window."""
        from uiautomation.uiautomation import _AutomationClient
        uia = _AutomationClient.instance().IUIAutomation
        try:
            top = uia.ElementFromHandle(self._tree.hwnd)
            if self._parent is None:
                return top
            rid = self.GetRuntimeId()
            if not all(isinstance(p, int) for p in rid):
                raise Gone("the app gives this element no id")
            same = uia.CreatePropertyCondition(auto.PropertyId.RuntimeIdProperty, array.array("l", rid))
            # In the raw view, which control read. A plain FindAll searches the control view, and what only the raw view has is
            # "gone" then while it is on the screen (seen in the NVIDIA overlay, 23 Dec).
            raw = uia.CreateCacheRequest()
            raw.TreeFilter = uia.RawViewCondition
            raw.AddProperty(auto.PropertyId.RuntimeIdProperty)
            try:
                found = _listed(top.FindAllBuildCache(TREE_SCOPE_SUBTREE, same, raw))
            except COMError:
                found = []                      # too much for one request, as it was for the read
            return self._pick(found or self._by_levels(uia, top, rid, raw))
        except (COMError, OSError) as e:        # the window or the app went away
            raise Gone(str(e)) from e

    def _by_levels(self, uia, top, rid, raw):
        """The same search, the children of each element in turn: how control reads a window that is too much for one request. In
        such a window UI Automation's search of everything finds nothing and says no error (Word, once a document came up from its
        start screen, 23 Dec). A branch that cannot be listed is passed over, as the read does."""
        every, found, seen, left = uia.CreateTrueCondition(), [], 1, [top]
        end = time.monotonic() + LEVELS_FOR
        while left:
            if time.monotonic() > end:
                raise Gone(f"there is too much in the window to find '{self.Name}' again")
            try:
                kids = _listed(left.pop().FindAllBuildCache(TREE_SCOPE_CHILDREN, every, raw))
            except COMError:
                continue
            seen += len(kids)
            if seen > LEVELS_MOST:              # also when one was found: a second one could be in the rest
                raise Gone(f"there is too much in the window to find '{self.Name}' again")
            found += [k for k in kids if list(k.GetCachedPropertyValue(auto.PropertyId.RuntimeIdProperty) or ()) == rid]
            left += kids
        return found

    def _pick(self, found):
        if not found:
            raise Gone(f"'{self.Name}' is not there any more")
        if len(found) == 1:
            return found[0]

        def place(e):
            r = e.CurrentBoundingRectangle
            return [r.left, r.top, r.right, r.bottom]

        def alike(e):
            return e.CurrentControlType == self.ControlType, (e.CurrentName or "") == self.Name, place(e) == list(self._facts["box"])
        best = max(found, key=alike)
        if any(alike(e) == alike(best) and place(e) != place(best) for e in found):
            raise Gone(f"more than one could be '{self.Name}' now")
        return best

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self.live, name)

    def __repr__(self):
        return f"<Node {self.ControlTypeName} {self.Name!r}>"


def build(data: dict, hwnd: int) -> Node:
    """control's elements, in tree order with their depth, as a tree. The window comes first."""
    tree, above = _Tree(hwnd), []
    for facts in data["elements"]:
        del above[facts["depth"]:]
        node = Node(tree, facts, above[-1] if above else None)
        if above:
            above[-1]._children.append(node)
        above.append(node)
    return above[0]
