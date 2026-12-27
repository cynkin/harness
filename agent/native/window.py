"""One Windows app, read and driven the way agent/web/page.py drives a tab.

A Window is every top-level window of one process: the main window, a modal
dialog it opened (Settings, Save As), a second window, a menu's dropdown. One
observation reads them all through UI Automation into the web engine's state —
controls with a kind, a role, a label, a value, and what covers them — so the
web engine's loop, gates and questions run on it unchanged.

Acting goes through UI Automation's patterns where they cannot block: Value to
set a field, Toggle for a checkbox, SelectionItem for a list row or a radio
button, ExpandCollapse for a tree node. Everything that is pressed — buttons,
menu items, links — gets a mouse click posted to the window under the control.
Not Invoke: Invoke on a control that opens a modal dialog does not return until
the dialog closes, and every UI Automation call to the app times out meanwhile
(probed on desktop-menu's Settings...). A posted click returns at once, needs no
focus, and leaves the person's mouse where it is.

What covers what: a window disabled by a modal dialog has its controls marked
covered by that dialog, and a click is hit-tested with WindowFromPoint first.

Where the tree has a gap — a tree, a list or a custom-drawn area that UI
Automation shows as empty although it is on screen — Windows' OCR reads the
text in that region (agent/native/ocr.py, as cua's visual regions do), each
piece a row clicked at its centre. A button with no name is labelled by the
text OCR finds on it. A region with no text at all goes to the vision model,
and what it lists joins the controls like any other row:
Jev chooses from it, the gates judge it, and a click on it is posted at the
point the vision model finds (desktop-list's folders, open issue 23). The run is
still judged by what the app reports, never by what the vision model says.
"""
import ctypes
import comtypes
import hashlib
import json
import re
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes

import uiautomation as auto
from PIL import ImageGrab

from .. import clipboard, config, marks, ollama, primitives, timing, vision
from ..web.page import PageChanged
from . import bulk, control_act, control_tree, msaa, ocr, own, stop



def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)


_LIMIT_NAMES = {"TERMINAL_LINES": "apps.terminal_lines", "MAX_DEPTH": "apps.max_depth",
                "PAGE_DEPTH": "apps.page_depth", "MAX_CONTROLS": "apps.max_controls",
                "FULL_CONTROLS": "apps.full_controls", "OFFSCREEN_CAP": "apps.offscreen_cap",
                "OFFSCREEN_PER_REGION": "apps.offscreen_per_region", "SNAPSHOTS_KEPT": "apps.snapshots_kept",
                "PATTERN_WAIT": "apps.pattern_wait"}


def __getattr__(name):
    """`window.SNAPSHOTS_KEPT` and the other old names answer with the limit's value now."""
    if name in _LIMIT_NAMES:
        return _limit(_LIMIT_NAMES[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

user32 = ctypes.windll.user32
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.restype = wintypes.HWND
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetWindow.restype = wintypes.HWND
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
GW_OWNER = 4
GA_ROOTOWNER = 3            # the window a dialog or a menu belongs to
GA_ROOT = 2                 # the top-level window a child window is part of

WM_KEYDOWN, WM_KEYUP, WM_CHAR = 0x100, 0x101, 0x102
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x200, 0x201, 0x202
MK_LBUTTON = 1
WM_CLOSE, SW_RESTORE = 0x10, 9
CWP_SKIPINVISIBLE, CWP_SKIPTRANSPARENT = 0x1, 0x4
BM_CLICK, WM_SETTEXT, SMTO_ABORTIFHUNG = 0x00F5, 0x000C, 0x0002
CB_FINDSTRINGEXACT, CB_SETCURSEL, CBN_SELCHANGE, WM_COMMAND = 0x0158, 0x014E, 1, 0x0111
user32.GetParent.restype = wintypes.HWND
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_wchar_p,
                                       wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
user32.ChildWindowFromPointEx.restype = wintypes.HWND
KEYS = {"Enter": 0x0D, "Escape": 0x1B, "Tab": 0x09}

# UI Automation control types, as the web engine's kinds and roles.
ROLES = {
    "EditControl": ("fill", "textbox"),
    "DocumentControl": ("fill", "textbox"),     # Notepad's page, a rich text area
    "ComboBoxControl": ("select", "dropdown"),
    "ButtonControl": ("click", "button"),
    "SplitButtonControl": ("click", "button"),
    "CheckBoxControl": ("click", "checkbox"),
    "RadioButtonControl": ("click", "radio"),
    "MenuItemControl": ("click", "menuitem"),
    "ListItemControl": ("click", "listitem"),
    "DataItemControl": ("click", "listitem"),
    "TreeItemControl": ("click", "treeitem"),
    "TabItemControl": ("click", "tab"),
    "HyperlinkControl": ("click", "link"),
    # Windows Terminal's text area: UI Automation calls it text, but it is typed
    # into. Read as "TermControl" (its class), never filled: app_fill refuses it.
    "TermControl": ("fill", "terminal"),
}
# Window chrome and scrolling: never the task's.
SKIP = {"TitleBarControl", "ScrollBarControl", "ThumbControl"}
# A row's cells are part of the row. Offering one as a field renamed a file in
# a Save As list (open issue 18).
LEAVES = {"ListItemControl", "DataItemControl", "ComboBoxControl", "HyperlinkControl",
          "ButtonControl", "CheckBoxControl", "RadioButtonControl"}
# A web page's tree runs deeper than an app's: ChatGPT's prompt box is 14 levels
# below its page, and 22 below Chrome's window, so a live run never saw it.
# Inside a document the walk goes this far below the document instead.
# typesafe's press_offscreen: a control UI Automation knows but that is off the
# screen (a row parked below a list's fold, a button scrolled out of a pane)
# is offered as such, at most this many a read, never one already in view.
# What opens to show what it holds: a menu, a split button, a tree node. A menu
# item off the screen is in a closed menu: reached by opening the menu, never
# offered on its own (pressed shut, its Invoke waits on what it opens).
OPENS = {"MenuItemControl", "SplitButtonControl", "TreeItemControl", "MenuBarControl"}
# agent-desktop's skeleton traversal: over MAX_CONTROLS, an app is read as an
# outline. A region is the nearest named container of these types; one of at
# most SMALL_REGION controls (a toolbar, a menu, a dialog) is listed whole, a
# larger one as one row until it is opened (Window.act on that row).
# Outline first: a large region the last read outlined is not walked again
# (Window._fold) until it is opened; only its row is read, with its last size.
REGIONS = {"PaneControl": "pane", "GroupControl": "group", "ToolBarControl": "toolbar",
           "ListControl": "list", "TreeControl": "tree", "TabControl": "tabs",
           "DataGridControl": "table", "TableControl": "table", "MenuBarControl": "menu bar",
           "DocumentControl": "document"}
SMALL_REGION = 20
# agent-desktop's snapshot-stamped refs: each control carries the read it came
# from ("snap"), and an input on it finds the element that read saw, never what
# holds its number in a later one. The last few reads are kept for that.
WM_LBUTTONDBLCLK = 0x203
VK_RIGHT = 0x27
SW_SHOWNOACTIVATE = 4
# UI Automation control types that drop a list or a menu down when expanded.
DROPS_DOWN = {"ComboBoxControl", "SplitButtonControl", "MenuItemControl", "ButtonControl"}
# A pattern that has not returned by then is waiting on what it opened (a
# WinForms Invoke on "Settings..." waits until the dialog closes): it is left
# to finish on its own thread, and the run reads what it opened.

# Controls that hold items. Shown on screen with nothing usable or readable in
# the tree, they are a gap only the vision model can fill. An empty list that
# says so ("No items match your search") has text, so it is not one.
# Containers that may scroll on their own, for SCROLL_IN.
SCROLL_TYPES = {"ListControl", "TreeControl", "DataGridControl", "TableControl", "DocumentControl",
                "PaneControl"}
GAP_TYPES = {"TreeControl": "treeitem", "ListControl": "listitem", "DataGridControl": "listitem",
             "TableControl": "listitem", "CustomControl": "button"}
GAP_MIN = (80, 60)          # smaller than this, it is a separator or an icon


# In a file dialog only these are sent to TypeSafe: what it lists — folders,
# files, the path in its address box, its search — stays on this machine.
FILE_DIALOG_BUTTONS = {"save", "open", "cancel", "ok", "yes", "no", "replace", "new folder"}
FILE_DIALOG_FIELDS = ("file name", "save as type", "files of type", "file type", "encoding")

# A chat still writing its reply shows a Stop button: the page is busy until it goes.
STILL_WRITING = re.compile(r"^stop (generating|streaming|responding|response|answering)\b", re.I)


def process_name(pid):
    """The executable's file name for process `pid`, lower case, or ""."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _progress_value(element):
    """A progress bar's value through its RangeValue pattern, or None (an indeterminate bar,
    or one that does not say)."""
    try:
        rv = element.GetPattern(auto.PatternId.RangeValuePattern)
        return None if rv is None else round(float(rv.Value), 2)
    except Exception:
        return None


def _pattern(element, pattern_id):
    try:
        return element.GetPattern(pattern_id)
    except Exception:
        return None


def _collapsed(element):
    """Is `element` closed (its ExpandCollapse state Collapsed)? False when unknown."""
    try:
        pattern = _pattern(element, auto.PatternId.ExpandCollapsePattern)
        return pattern is not None and pattern.ExpandCollapseState == auto.ExpandCollapseState.Collapsed
    except Exception:
        return False


def _clean(name):
    """A name without the invisible direction marks Explorer puts in its paths."""
    return (name or "").replace("‎", "").replace("‏", "").strip()


def terminal_tail(element):
    """A terminal's last apps.terminal_lines lines that hold anything."""
    lines = (_text_of(element) or "").rstrip().splitlines()
    return "\n".join(line.rstrip() for line in lines[-_limit("apps.terminal_lines"):])


def _await_value(combo, label, cap=0.2):
    """Wait until the dropdown reads `label`, at most `cap` seconds (the pause it replaces)."""
    def shows():
        value = _pattern(combo, auto.PatternId.ValuePattern)
        return value is not None and value.Value == label
    return primitives.wait_for(shows, cap)


def _text_of(element):
    """What a text area holds, from whichever pattern answers: its TextPattern,
    its value, or the old MSAA one.

    Notepad's Save As reports its file name box empty through both of the first
    two, whatever it holds, so a typed 'sock.txt' looked like nothing at all.
    """
    for read in (lambda: _pattern(element, auto.PatternId.TextPattern).DocumentRange.GetText(-1),
                 lambda: _pattern(element, auto.PatternId.ValuePattern).Value,
                 lambda: _pattern(element, auto.PatternId.LegacyIAccessiblePattern).Value):
        try:
            text = read()
        except Exception:
            continue
        if text:
            return text
    return ""


def _browser_pane(c, ct):
    """Chrome's or Edge's own pane a web page is drawn in (WebView, ContentsWebView,
    NewTabFooterWebView): a nameless document, never a field. Offered as one, it
    took a live run's typing; the keys reached ChatGPT's box, the read-back read the pane."""
    return ct == "DocumentControl" and (c.ClassName or "").endswith("WebView")


def _other_tab(c, ct):
    """A tab of the app's own tab strip that is not the one in front: Chrome's or
    Edge's tabs ("Tab"), Notepad's or Terminal's (a XAML "ListViewItem").
    A web page's own tabs are its content, and are kept."""
    if ct != "TabItemControl" or c.ClassName not in ("Tab", "EdgeTab", "ListViewItem"):
        return False
    selection = _pattern(c, auto.PatternId.SelectionItemPattern)
    return selection is not None and not selection.IsSelected


# The text pieces a web page's paragraph is split into, as Chrome hands them to
# UI Automation: "🔴 ", "Red", "\n". Joined inline; paragraphs joined by lines.
_NOT_TEXT = {"ButtonControl", "HyperlinkControl", "EditControl", "ComboBoxControl",
             "CheckBoxControl", "RadioButtonControl", "MenuItemControl", "ImageControl"}


def _page_blocks(document, limit=30):
    """Blocks of a web page's text that may be copied, the way observe.js offers
    them over CDP: each paragraph, and each group of them — a chat's whole reply.

    Through UI Automation a reply came as separate pieces, and a live run copied
    'The three primary colours are:' without the colours.
    """
    blocks = []

    def text_of(e, depth):
        if depth > _limit("apps.page_depth"):
            return ""
        try:
            if e.ControlTypeName in _NOT_TEXT or e.IsOffscreen:
                return ""
            children = e.GetChildren()
            if not children:
                return (e.Name or "") if e.ControlTypeName == "TextControl" else ""
            parts, inline = [], ""
            for ch in children:
                t = text_of(ch, depth + 1)
                if ch.ControlTypeName == "TextControl":
                    inline += t                  # a piece of the same paragraph
                elif t:
                    parts += [inline, t] if inline.strip() else [t]
                    inline = ""
            if inline.strip():
                parts.append(inline)
            text = "\n".join(p.strip("\n") for p in parts if p.strip())
        except Exception:
            return ""
        if e.ControlTypeName != "TextControl" and len(text.strip()) >= 3:
            blocks.append((depth, text.strip()))
        return text

    text_of(document, 0)
    # Outer blocks first, as a page reads: the reply before its paragraphs.
    ordered = [t for _, t in sorted(blocks, key=lambda b: b[0])]
    return list(dict.fromkeys(ordered))[:limit]


def _is_browser(hwnd):
    """Is window `hwnd` a browser's (Chrome, Edge, Firefox, an Electron app)?"""
    name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, name, 256)
    return name.value.startswith(marks._BROWSER_CLASSES)


def _on_desktop(element):
    """Is `element` an icon on the Windows desktop (Progman / WorkerW)?"""
    try:
        top = element.GetTopLevelControl()
        return bool(top) and (top.ClassName or "") in ("Progman", "WorkerW")
    except Exception:
        return False


def _in_browser(element):
    """Is `element` in a browser's window (Chrome, Edge, Firefox, an Electron app)?"""
    try:
        top = element.GetTopLevelControl()
        return bool(top) and (top.ClassName or "").startswith(marks._BROWSER_CLASSES)
    except Exception:
        return False


def _lines(text):
    """`text` as an app's own line breaks leave it: \\r\\n, \\r or \\n, no trailing spaces."""
    return "\n".join(line.rstrip() for line in
                     (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


def _same(now, text):
    """Does a field hold `text`? Notepad reads a pasted reply's line breaks back as
    \\r, and a live run called a paste that had worked not done."""
    return _lines(now) == _lines(text)


def _centre(element):
    r = element.BoundingRectangle
    return (r.left + r.right) // 2, (r.top + r.bottom) // 2


def _middle(box):
    left, top, right, bottom = box
    return (left + right) // 2, (top + bottom) // 2


def outline(controls, opened=(), cap=..., small=SMALL_REGION):
    """`controls` under `cap`, as an outline: each region (control["region"])
    whole when it is small or `opened`, else one row standing for it, which
    opens it when clicked. Room left under the cap goes to the closed regions
    that fit, in the page's order. Unchanged when all of them fit (or no cap is set:
    apps.max_controls is off)."""
    if cap is ...:
        cap = _limit("apps.max_controls")
    if cap is None or len(controls) <= cap:
        return controls
    regions = {}
    for c in controls:
        regions.setdefault(c.get("region") or "", []).append(c)
    whole = {r for r, cs in regions.items() if r in opened or len(cs) <= small}
    room = cap - sum(len(regions[r]) for r in whole) - (len(regions) - len(whole))
    for r, cs in regions.items():
        if r not in whole and len(cs) - 1 <= room:
            whole.add(r)
            room -= len(cs) - 1
    out = []
    for r, cs in regions.items():
        out += cs if r in whole else [region_row(r, cs)]
    return out[:cap]


def region_row(region, controls):
    """The one row an outline gives a region it does not list: clicked, it
    opens. It names the region's first and last controls, so a goal that names
    one inside ("press S6 Button 17") can be matched to the row that holds it."""
    span = f", '{controls[0]['label'][:40]}' to '{controls[-1]['label'][:40]}'" if len(controls) > 1 else ""
    return {"id": f"region:{region}", "kind": "click", "role": "region", "where": "in view",
            "label": f"{region} ({len(controls)} controls{span})", "region": region, "opens": region}


def _squash(text):
    """Text as OCR and UI Automation can agree on it: lower case, letters and
    digits, single spaces."""
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _keys(shortcut):
    """A shortcut as a set of key names, however it is written: "Ctrl+S",
    "ctrl + s" and "S+Ctrl" are one; "Control" is "ctrl"."""
    names = {"control": "ctrl", "ctl": "ctrl", "del": "delete", "esc": "escape", "return": "enter"}
    return frozenset(names.get(k, k) for k in (p.strip().lower() for p in shortcut.split("+")) if k)


def _screen_origin():
    """Where a grab of all screens starts: a screen left of the main one is at
    negative x."""
    return user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)   # SM_X/YVIRTUALSCREEN


REAL_CLICKS = {"double": {"count": 2}, "triple": {"count": 3}, "right": {"button": "right"}}    # hover, ctrl, shift: cuse's own
REAL_TEXT_PART = 32         # characters typed through control between two looks at the lock and the window in front


class Window:
    """Every top-level window of process `pid`, as one page."""

    # Clicks and keys go through the OS, as the person's do (Run.person_active).
    os_input = True

    def __init__(self, pid, bring_to_front=True, anchor=None, only_anchor=None, quiet_read=False,
                 patterns_first=False):
        # cuse's own windows (its approval, its panel, its main window) are never read or acted on
        # (docs/designs/app-v4.md, Safety): no Window is made for them, so no UI Automation
        # pattern, posted message or key of this class can reach them.
        if own.own_pid(pid) or (anchor and own.is_own(anchor)):
            raise own.OwnWindow()
        self.pid = pid
        self.bring_to_front = bring_to_front
        self.background = config.BACKGROUND_INPUT
        # The window the run works in, when it is known. A browser's windows are
        # all one process, so without it a live run read three Edge windows as
        # one page: 196 controls, with another window's sign-in among them.
        # only_anchor=True holds any app to its anchor and what it owns (the
        # harness: Notepad's windows, and every Store app's frame, share one
        # process with the person's own); None keeps it to browsers.
        self.anchor = anchor
        self._pinned = bool(anchor) and bool(only_anchor)
        self._only_anchor = bool(anchor) and (_is_browser(anchor) if only_anchor is None else bool(only_anchor))
        # quiet_read: a read sends no input and asks no model (the harness's
        # app_read): a dropdown's options only as UI Automation lists them
        # closed, and a region OCR finds empty stays empty.
        self.quiet_read = quiet_read
        # patterns_first: a press tries the control's own UI Automation pattern
        # before a posted click (the harness's ladder: patterns, then window
        # messages, then the real pointer).
        self.patterns_first = patterns_first
        self.elements = {}          # control id -> UI Automation element
        self._read_as = {}          # control id -> (control type, name) as it was read
        self._options = {}          # (window, label) -> a dropdown's options, read once
        self._known = set()         # top-level windows already seen, for follow_new_tab
        self._gaps = []             # regions the tree leaves empty, in the current read
        self._offered = []          # (name, rect) of the controls offered in the current read
        self._hidden = []           # controls off the screen in the current read (_off_screen)
        self._closed = 0            # how many closed menus or nodes the walk is inside
        self._other_tabs = 0        # the person's other tabs, whose names are kept local
        self._documents = []        # the web pages in the window, for the blocks to copy
        self._seen = {}             # a region's pixels -> what the vision model listed in it
        self._tops = set()          # top-level windows in the current read
        self._guests = set()        # processes drawing inside this app's frame (_walk)
        self._scrolls = {}          # "s1" -> a panel that scrolls (SCROLL_IN), in the current read
        self._screen_text = None    # OCR of the screen, in the current read, when needed
        self._drawn = None          # the screen with this app's windows drawn over it, in the current read
        self._ocr_seen = {}         # the screen's pixels -> what OCR read on it
        self._bands = {}            # window -> its OCR bands, reused while unchanged
        self.text_sources = {}      # how many lines UIA, OCR or both read, last read
        self.opened = ()            # the region the run opened in an outline (outline())
        self.snapshot = 0           # the number of the latest read (SNAPSHOTS_KEPT)
        self._snapshots = {}        # a read's number -> (elements, read_as) as it left them
        self._fold = {}             # region -> its outline row: outlined last read, not walked now
        self._folded = {}           # the regions the current read did not walk, and their rows
        self._texts = {}            # region -> lines of text read inside it, in the current read
        self._outer = set()         # regions with a region inside them, in the current read
        self._rung = None           # how the last click was made: pattern, posted or real
        self.front_returned = 0     # times this app came forward and the person's window was put back
        self._owed = None           # the person's window to put back once a menu the run opened closes
        self._owed_at = 0.0         # when it became owed: the person's own input since cancels it
        self._no_posts = set()      # windows that dropped a posted click, this run (escalate)
        self.bulk = config.BULK_READS   # one cache request per window (bulk.py), the walk as fallback
        self.cap_elements = 5000    # elements a bulk read fetches at most
        self.read_how = ""          # how the last read was made: control, bulk, walk, timeout, fallback:...
        self.reads = "python"       # who reads: "control" (agent/native/control_tree.py), with this class as fallback
        self.acts = "python"        # who presses, fills and chooses: "control" (agent/native/control_act.py), for what it read
        self.control_why = ""       # why control did not make the last read or action, when it was asked to
        self._control_reads = {}    # window -> control's Read, in the current read
        self._control_words = {}    # window -> the words control read on it, in the current read

    # ------------------------------------------------- the person's front kept

    def _mine(self, hwnd):
        """Is top-level-or-child window `hwnd` one of this app's?"""
        if not hwnd:
            return False
        root = user32.GetAncestor(hwnd, GA_ROOT)
        return _pid(hwnd) == self.pid or root in self._known or root in self.handles()

    @contextmanager
    def _front_kept(self, wait=0.0):
        """Whatever runs inside may bring this app forward (some apps'
        patterns do, a dropdown's list needs it): afterwards, the window the
        person had in front is put back. Nothing when the app was in front
        already, or when background input is off.

        Not while a menu, list or flyout the run opened is still open: it closes
        when its app loses the front (Paint's File menu, 8 Oct), and the next
        move is into it. The person's window is owed until it has closed.

        `wait`: how long the app may take to come forward after the call has
        returned (Paint's menu opened, then came forward, 8 Oct)."""
        before = user32.GetForegroundWindow()
        if before and not self._mine(before):
            self._owed, self._owed_at = before, time.time()
        try:
            yield
        finally:
            end = time.monotonic() + (wait if self._owed else 0)
            while time.monotonic() < end and not self._mine(user32.GetForegroundWindow()):
                time.sleep(0.05)
            # Owed still when the app comes forward later: Paint came forward
            # again after its window had been given back (8 Oct). The next
            # input, or the run's end, gives it back then.
            if self.background and self._owed and self._mine(user32.GetForegroundWindow()) \
                    and not self._menu_open():
                self.give_front_back()

    def give_front_back(self):
        """The person's window in front again, when this app came forward over
        it; never once the person has clicked or typed since (they chose what
        is in front: the debt is dropped)."""
        owed = self._owed
        if not owed or not self._mine(user32.GetForegroundWindow()):
            return
        acted = primitives.person_input_at()
        if not user32.IsWindow(owed) or (acted is not None and acted > self._owed_at):
            self._owed = None
            return
        primitives.bring_back(owed)
        self.front_returned += 1

    @staticmethod
    def _menu_open():
        """Is the keyboard focus in a menu, or on a control whose list is open?
        Read off the focused control and a few of its parents: a property of
        what is open, not of the app."""
        try:
            element = auto.GetFocusedControl()
            for depth in range(6):
                if element is None:
                    return False
                kind = element.ControlTypeName
                if kind == "MenuControl":                   # a menu dropped down
                    return True
                if kind == "MenuBarControl":                # the bar itself: nothing open
                    return False
                # Expanded: the focused control, or one that drops a list or a
                # menu down. A panel that stays expanded keeps nothing open.
                if depth == 0 or kind in DROPS_DOWN:
                    expand = _pattern(element, auto.PatternId.ExpandCollapsePattern)
                    if expand is not None and kind != "TreeItemControl" \
                            and expand.ExpandCollapseState == auto.ExpandCollapseState.Expanded:
                        return True
                element = element.GetParentControl()
        except Exception:
            return False
        return False

    @contextmanager
    def _borrowed(self):
        """Real input, for a moment: after the person's own clicking or typing
        pauses, the app in front and the input sent, then the person's window
        and pointer put back where they were."""
        primitives.check_headless()
        if getattr(self, "no_real_input", False):
            # The run's capability manifest allows background input only (computer-use-next.md 8).
            from cuse.tools.own_desktop import NoRealInput
            raise NoRealInput("this control takes only the real mouse or keyboard, and the run's capability "
                              "manifest allows background input only")
        if getattr(self, "own_desktop", False):
            # Real input reaches only the person's desktop (internal notes).
            from cuse.tools.own_desktop import NoRealInput
            raise NoRealInput("this control takes only the real mouse or keyboard, which cannot reach "
                              "cuse's own desktop; use another control, the keyboard by a field, or ask "
                              "the person to turn [desktop] own off for this app")
        primitives.check_unlocked()     # keys sent behind the lock go into its password box
        primitives.check_turn()         # the person has the PC: nothing is sent (core-next C1)
        if not self.background or getattr(self, "real_first", False):        # real_first: the person watches it work
            self._front_for_real_input()
            stop.refuse()
            yield
            return
        primitives.wait_for_pause()
        primitives.check_unlocked()
        at = primitives.pointer()
        with self._front_kept():
            self._front_for_real_input()
            try:
                stop.refuse()           # that took a while: before the focus and the keys the guard does not see
                yield
            finally:
                if getattr(self, "_took_over", False):
                    self._took_over = False
                    control_act.release()       # before the give back: control would take that for the person's input
                if primitives.pointer() != at and not primitives.screen_locked():
                    primitives.put_pointer(at)

    @property
    def _settle(self):
        """How long a pattern's app may take to come forward: a moment, once an
        app of this run has shown it takes input only from the OS."""
        return 0.6 if getattr(self, "_no_posts", None) else 0.0

    def _drops_posts(self, element):
        """Did the window `element` is in drop a posted click earlier in this run?"""
        if not getattr(self, "_no_posts", None):
            return False
        try:
            host = self._own_window_at(*_centre(element))
        except Exception:
            return False
        return bool(host) and user32.GetAncestor(host, GA_ROOT) in self._no_posts

    @staticmethod
    def _in_time(call, seconds=None):
        """`call()` on a thread of its own, waited for `seconds`. True when it
        returned, False when it raised; None when it is still waiting (on a
        dialog it opened): it carries on there."""
        stop.refuse()
        out = {}

        def run():
            auto.InitializeUIAutomationInCurrentThread()
            try:
                call()
                out["ok"] = True
            except Exception as e:
                out["ok"], out["why"] = False, str(e)
            finally:
                auto.UninitializeUIAutomationInCurrentThread()
        worker = threading.Thread(target=run, name="uia-pattern", daemon=True)
        worker.start()
        worker.join(_limit("apps.pattern_wait") if seconds is None else seconds)
        return out.get("ok") if not worker.is_alive() else None

    # ---------------------------------------------------------------- reading

    def handles(self):
        """This process's shown top-level windows, in z-order: the top one first.

        From Win32, not UI Automation: UI Automation files a dialog under the
        window that owns it, so a modal Settings looked like part of the page
        it disables.
        """
        found = []

        def each(hwnd, _):
            if user32.IsWindowVisible(hwnd) and _pid(hwnd) == self.pid and self._ours(hwnd):
                found.append(hwnd)
            return True
        user32.EnumWindows(EnumWindowsProc(each), 0)
        return found

    def _ours(self, hwnd):
        """Is `hwnd` part of what the run works in?

        In a browser, only the window the run is in and what it owns — its
        dialogs and menus. The person's other browser windows are theirs. In any
        other app every window counts: a second window it opened, or a Save As
        dialog, is part of the task.
        """
        if not self._only_anchor:
            return True
        if not user32.IsWindow(self.anchor):        # they closed it: read what is left
            if getattr(self, "_pinned", False):
                return False                        # pinned: the rest of the process is not ours
            self.anchor = self._only_anchor = None
            return True
        return hwnd == self.anchor or user32.GetAncestor(hwnd, GA_ROOTOWNER) == self.anchor

    def windows(self):
        """The same windows as UI Automation elements, the one in front first."""
        try:
            found = [auto.ControlFromHandle(h) for h in self.handles()]
            found = [w for w in found if w is not None and not w.IsOffscreen]
        except Exception as e:
            raise PageChanged(f"the windows could not be listed: {e}") from e
        front = user32.GetForegroundWindow()
        found.sort(key=lambda w: w.NativeWindowHandle != front)
        return found

    def observe(self, attempts=3):
        # An app that came forward after its input returned (Paint, a moment
        # later) gives the person's window back at the read after it.
        if getattr(self, "_owed", None) and self.background \
                and self._mine(user32.GetForegroundWindow()) and not self._menu_open():
            self.give_front_back()
        for attempt in range(attempts):
            try:
                with timing.timed("reading controls (UIA)"):
                    state = self._read()
                break
            except PageChanged:
                if attempt == attempts - 1:
                    raise
                time.sleep(0.2)
        state["fingerprint"] = fingerprint(state)
        return state

    def _read(self):
        try:
            return self._read_open()
        finally:
            for got in getattr(self, "_control_reads", {}).values():
                if got.root is not None:
                    got.root.close()    # from here on its elements answer for themselves

    def _windows_to_read(self):
        """`windows()`; with [desktop] reads = "control", each one read whole by control. One that
        control cannot read is cuse's own to read, as before."""
        self._control_reads, self._control_words = {}, {}
        if getattr(self, "reads", "python") != "control":
            return self.windows()
        self.control_why = ""
        found = []
        for hwnd in self.handles():
            got = control_tree.read(hwnd, getattr(self, "cap_elements", 5000), _limit("apps.terminal_lines"),
                                    _limit("apps.bulk_wait"))
            self._control_reads[hwnd] = got
            self.control_why = self.control_why or got.why
            try:
                w = got.root if got.root is not None else auto.ControlFromHandle(hwnd)
                if w is not None and not w.IsOffscreen:
                    found.append(w)
            except Exception as e:
                raise PageChanged(f"the windows could not be listed: {e}") from e
        front = user32.GetForegroundWindow()
        found.sort(key=lambda w: w.NativeWindowHandle != front)
        return found

    def _words_of(self, hwnd):
        """The words control reads on window `hwnd`, once per read; None when cuse has to read them."""
        if getattr(self, "reads", "python") != "control":
            return None
        if hwnd not in self._control_words:
            self._control_words[hwnd] = control_tree.words(hwnd)
        return self._control_words[hwnd]

    def _words_shown(self):
        """The words of all this app's windows, each where its window is the top one; None as `_words_of`."""
        if getattr(self, "reads", "python") != "control":
            return None
        shown = []
        for hwnd in self.handles():
            words = self._words_of(hwnd)
            if words is None:
                return None
            shown += [(t, b) for t, b in words if self._top_own_at((b[0] + b[2]) // 2, (b[1] + b[3]) // 2) == hwnd]
        return sorted(shown, key=lambda f: (f[1][1], f[1][0]))

    def _read_open(self):
        stop.refuse()
        windows = self._windows_to_read()
        if not windows:
            raise PageChanged("the app has no window open")
        self._tops = {w.NativeWindowHandle for w in windows}
        self._guests = set()        # processes drawing inside this app's frame (_walk)
        self._scrolls = {}          # "s1" -> a panel that scrolls: its element, or a gap's box
        self._known |= self._tops
        enabled = [w for w in windows if self._enabled(w)]
        blocked = [w for w in windows if w not in enabled]
        # A disabled window is waiting on a modal dialog: the enabled window it
        # owns, or failing that any enabled window of this process.
        owned = [w for w in enabled
                 if user32.GetWindow(w.NativeWindowHandle, GW_OWNER) in
                 {b.NativeWindowHandle for b in blocked}]
        blocker = next(iter(owned), None) or next(
            (w for w in enabled if w.ControlTypeName == "WindowControl"), None)
        blocker_name = (blocker.Name or "a dialog").strip() if blocker and blocked else None
        self.elements = {}
        self._read_as = {}
        self._gaps = []
        self._passwords = 0
        self._other_tabs = 0
        self._progress = []     # the value of each progress bar in view (None: it gives none)
        self._documents = []
        self._offered = []      # (name, rect) of each control offered in this read
        self._hidden = []       # (element, type, name, window, region) of controls off the screen
        self._screen_text = None
        self._drawn = None
        self._folded = {}           # the regions this read did not walk (_fold), and their rows
        self._texts = {}            # region -> the lines of text read inside it
        self._outer = set()         # regions with a region inside them
        controls, words, popups, kept_local = [], [], [], []
        private = set()             # windows whose text stays unread: file dialogs
        for w in windows:
            stop.refuse()
            title = _clean(w.Name)
            if self._popup(w):
                popups.append(title or "a menu")
            if title and w.ControlTypeName == "WindowControl":
                words.append(f"[window] {title}")
            covered = blocker_name if w in blocked else None
            inside = blocker_name if (blocker_name and w is blocker) else None
            before, said, gaps, hidden = len(controls), len(words), len(self._gaps), len(self._hidden)
            f = w.BoundingRectangle
            self._frame = (f.left, f.top, f.right, f.bottom)
            # One cache request for the whole window (agent/native/bulk.py);
            # the live element-by-element walk when it fails or hangs.
            # A window whose large regions the last read folded is walked live: the walk skips
            # them (outline first), while one cache request would fetch them all again.
            by_control = getattr(self, "_control_reads", {}).get(w.NativeWindowHandle)
            if by_control is not None and by_control.root is not None:
                root, self.read_how = by_control.root, "control"        # read whole already
            else:
                hung = by_control is not None and by_control.timed_out  # it would only hang again: walk it
                use_bulk = getattr(self, "bulk", False) and not getattr(self, "_fold", None) and not hung
                root = bulk.cached(w, cap=getattr(self, "cap_elements", 5000)) if use_bulk else None
                self.read_how = "timeout" if hung else bulk.last["how"] if use_bulk else "walk"
            self._walk(root if root is not None else w, 0, set(), controls, words, covered, inside,
                       title, title)
            if len(controls) == before and w.ControlTypeName == "WindowControl" and not self._popup(w) \
                    and not self._file_dialog(w, controls[before:]):
                # Flat (one pane, nothing in it) or UIA hung: IAccessible may
                # still name what the window shows (agent/native/msaa.py).
                flat = root is not None and bulk.size(root) <= 3
                if flat or self.read_how == "timeout":
                    controls += self._msaa(w, title, covered, inside, len(controls))
            if covered:
                del self._hidden[hidden:]           # behind a dialog: not pressed past it
            if self._file_dialog(w, controls[before:]):
                # Its fields and its Save or Open go; the folders, files and path
                # it shows stay here (internal notes, privacy).
                controls[before:] = [c for c in controls[before:] if (
                    c["label"].lower().strip(".") in FILE_DIALOG_BUTTONS if c["kind"] == "click"
                    else c["label"].lower().startswith(FILE_DIALOG_FIELDS))]
                del words[said:]
                del self._gaps[gaps:]
                del self._hidden[hidden:]
                private.add(w.NativeWindowHandle)
                kept_local.append(f"the folders, files and path shown in '{title}'")
            if len(controls) == before and w.ControlTypeName == "WindowControl" and not self._popup(w):
                # Nothing in it UI Automation can name: all of it is a gap.
                self._gaps.append((w, "button", covered, inside))
        for gap in self._gaps:
            stop.refuse()
            controls += self._fill_gap(*gap, start=len(controls))
            # A list only OCR reads (Services') scrolls under the mouse wheel.
            r = gap[0].BoundingRectangle
            if r.bottom - r.top >= 100 and len(self._scrolls) < 8:
                self._scrolls[f"s{len(self._scrolls) + 1}"] = (
                    (r.left, r.top, r.right, r.bottom), _clean(gap[0].Name) or "the list read from the screen")
        controls += self._off_screen(controls)
        cap = _limit("apps.full_controls") if getattr(self, "full", False) else _limit("apps.max_controls")
        outlined = outline(controls, self.opened, cap=cap)
        self._fold = self._to_fold(outlined)
        controls = outlined
        if config.WINDOW_OCR:
            with timing.timed("reading text (OCR)"):
                words += self._ocr_lines(windows, private, words, controls)
        if self._other_tabs:
            kept_local.append(f"the names of {self._other_tabs} other tabs")
        front = windows[0]
        dialogs = [blocker_name] if blocker_name else []
        # What may be copied: each piece of text, and what each field holds. On
        # a web page, its paragraphs and what holds them (_page_blocks).
        texts = [w for w in words if not w.startswith("[window] ")]
        if self._documents:
            texts = [t for d in self._documents for t in _page_blocks(d)]
        texts += [c["value"] for c in controls if c["kind"] == "fill" and c.get("value")]
        blocks = [{"id": f"t{n}", "text": t} for n, t in
                  enumerate(dict.fromkeys(t.strip() for t in texts if len(t.strip()) >= 3), 1)][:30]
        self._stamp(controls)
        return {
            "url": self._address(controls), "title": (front.Name or "").strip(),
            "text": "\n".join(words)[:4000],
            "controls": controls[:cap], "omitted": max(0, len(controls) - cap),
            "dialogs": dialogs, "popups": popups, "kept_local": kept_local,
            # A password box in a dialog is the app's own sign-in, not a pop-up.
            "passwords": self._passwords, "passwords_in_layers": 0,
            "blocks": blocks,
            "more_below": False, "more_above": False,
            "scrollables": self._scrollables(),
            "busy": any(STILL_WRITING.match(c["label"]) for c in controls if c["kind"] == "click"),
            "progress": list(self._progress),
        }

    def _to_fold(self, outlined):
        """The regions the next read need not walk, each with its row: the ones
        `outlined` gave as one row, with no text of their own to read and no
        region inside them. A folded region's row is the one it had when it
        was last walked."""
        return {c["opens"]: c for c in outlined
                if c.get("opens") and not self._texts.get(c["opens"]) and c["opens"] not in self._outer}

    def _stamp(self, controls):
        """Number this read, and mark each of its controls with the number."""
        self.snapshot = getattr(self, "snapshot", 0) + 1
        for c in controls:
            c["snap"] = self.snapshot
        kept = getattr(self, "_snapshots", {})
        kept[self.snapshot] = (self.elements, self._read_as)
        for old in [n for n in kept if n <= self.snapshot - _limit("apps.snapshots_kept")]:
            del kept[old]
        self._snapshots = kept

    def _element(self, control):
        """The element `control` was read as, and what it was read as: from the
        read that offered it. A control from a read no longer kept gives
        (None, None); one with no stamp (made by hand) is looked up as it is."""
        snap = control.get("snap")
        if snap is None or snap == getattr(self, "snapshot", None):
            return self.elements.get(control["id"]), getattr(self, "_read_as", {})
        kept = getattr(self, "_snapshots", {}).get(snap)
        if kept is None:
            return None, None
        return kept[0].get(control["id"]), kept[1]

    def _address(self, controls):
        """The web address in a browser's address bar, or "" in anything else.

        Where the run is, as a page over CDP knows its url: the gates judge a
        click by it, and a run that never reached the site the goal named must
        not act as if it had.
        """
        for c in controls:
            if c["kind"] != "fill" or not c.get("value"):
                continue
            element = self.elements.get(c["id"])
            if getattr(element, "ClassName", "") == "OmniboxViewViews":   # Chrome, Edge
                return c["value"].strip()
        return ""

    @staticmethod
    def _file_dialog(window, controls):
        """An Open or Save As dialog: Windows' common dialog with a file name box."""
        return (window.ClassName == "#32770"
                and any(c["kind"] == "fill" and c["label"].lower().startswith("file name")
                        for c in controls))

    @staticmethod
    def _popup(window):
        """A menu's dropdown or a list's popup: in front of the page, closed with Escape."""
        cls = window.ClassName or ""
        return window.ControlTypeName == "MenuControl" or ".20808." in cls or cls == "ComboLBox"

    @staticmethod
    def _enabled(window):
        try:
            return bool(window.IsEnabled) and user32.IsWindowEnabled(window.NativeWindowHandle)
        except Exception:
            return True

    def _walk(self, element, depth, seen, controls, words, covered, inside, window, region=""):
        try:
            children = element.GetChildren()
        except Exception as e:
            raise PageChanged(f"the window changed while it was read: {e}") from e
        last_text = ""
        # A control named as the one holding it is that one over again: XAML
        # wraps Notepad's File menu around a File button, and a live run was
        # asked which of "File", "File (26)" and "File (27)" the goal meant.
        held_by = _clean(element.Name) if element.ControlTypeName in ROLES else ""
        for c in children:
            stop.often()
            try:
                if c.ProcessId != self.pid and c.ProcessId not in self._guests:
                    # A Store app (Calculator) draws in a window of its own
                    # process inside ApplicationFrameHost's frame: that one is
                    # the app. Anything else is not: a dropdown's list walks
                    # out to the taskbar.
                    if not (c.ControlTypeName == "WindowControl" and c.NativeWindowHandle
                            and user32.GetAncestor(c.NativeWindowHandle, GA_ROOT) in self._tops):
                        continue
                    self._guests.add(c.ProcessId)
                ct = c.ControlTypeName
                if ct == "WindowControl" and c.NativeWindowHandle in self._tops:
                    continue            # a window of its own, read on its own
                # A WinForms menu item has its parent item's runtime id: the id
                # alone hid "Settings..." under "File".
                r = c.BoundingRectangle
                identity = (tuple(c.GetRuntimeId()), ct, c.Name, r.left, r.top, r.right, r.bottom)
                if identity in seen:
                    continue
                seen.add(identity)
                if ct in SKIP:
                    continue
                if _other_tab(c, ct):
                    # The person's other tabs: their names are theirs, not the
                    # task's. Notepad's tab strip held a token in a tab's name.
                    self._other_tabs += 1
                    continue
                if ct == "DocumentControl" and not _browser_pane(c, ct) and _in_browser(c):
                    self._documents.append(c)
                name = _clean(c.Name)
                if ct == "ProgressBarControl" and not covered and not c.IsOffscreen:
                    # Not a control to act on: a sign the app is still working, for the settle
                    # after an action (internal notes, FF-020). Its value, when it has one.
                    self._progress.append(_progress_value(c))
                if ct == "ComboBoxControl":
                    # An editable dropdown is its text box: Save As's "File name:".
                    edit = next((ch for ch in c.GetChildren() if ch.ControlTypeName == "EditControl"), None)
                    if edit is not None:
                        c, ct, name = edit, "EditControl", name or _clean(edit.Name)
                if ct == "TextControl" and c.ClassName == "TermControl":
                    ct = "TermControl"
                if ct == "TextControl":
                    if name and not c.IsOffscreen:
                        words.append(name)
                        last_text = name
                    continue
                again = bool(name) and (name == held_by or self._offered_inside(name, r))
                # Off the screen: UI Automation says so, or its box is wholly
                # outside its window (a WinForms button below its panel's fold
                # is not flagged, 8 Oct).
                # Asked of controls only: a just-closed dropdown's items take
                # seconds each to answer (desktop-menu, 8 Oct: 11.7 s a read).
                off = ct in ROLES and (c.IsOffscreen or self._outside((r.left, r.top, r.right, r.bottom)))
                if ct in ROLES and ROLES[ct][0] == "click" and ct != "MenuItemControl" and name and off \
                        and not again and not self._closed \
                        and len(self._hidden) < _limit("apps.offscreen_cap") and c.IsEnabled and not _browser_pane(c, ct) \
                        and sum(h[4] == region for h in self._hidden) < _limit("apps.offscreen_per_region"):
                    self._hidden.append((c, ct, name, window, region))
                if ct in ROLES and c.IsEnabled and not off and not again \
                        and not _browser_pane(c, ct):
                    label = name or last_text.rstrip(":")
                    read = not name and not covered and ROLES[ct][0] == "click" \
                        and self._text_on((r.left, r.top, r.right, r.bottom))
                    control = self._control(c, ct, read or label, covered, inside, window)
                    if control and read:
                        control["seen"] = "labelled by OCR: UI Automation gives it no name"
                    if control:
                        control["region"] = region
                        control["id"] = str(len(controls) + 1)
                        self.elements[control["id"]] = c
                        self._read_as[control["id"]] = (ct, name)
                        controls.append(control)
                        self._offered.append((name, (r.left, r.top, r.right, r.bottom)))
                had = len(controls), len(words)
                if ct in SCROLL_TYPES and not c.IsOffscreen and len(self._scrolls) < 8:
                    try:            # never costs the element itself
                        scroll = _pattern(c, auto.PatternId.ScrollPattern)
                        if scroll is not None and scroll.VerticallyScrollable is True:
                            self._scrolls[f"s{len(self._scrolls) + 1}"] = (
                                c, name or f"{REGIONS.get(ct, 'panel')} in {window}")
                    except Exception:
                        pass
                if ct not in LEAVES and depth < _limit("apps.max_depth"):
                    deeper = _limit("apps.max_depth") - _limit("apps.page_depth") if ct == "DocumentControl" else depth + 1
                    within = f"{name} {REGIONS[ct]}" if ct in REGIONS and name else region
                    if within != region:
                        self._outer.add(region)
                        fold = getattr(self, "_fold", {})
                        if within in fold and within not in self.opened:
                            # Outline first: its row, not its thousand cells.
                            if within not in self._folded:
                                controls.append(dict(fold[within]))
                            self._folded[within] = fold[within]
                            continue
                    # Inside something closed (a menu not open, a node not
                    # expanded) is not parked off the screen: opening it is the
                    # move. A WinForms menu keeps its items while closed, and
                    # offered, its File click read as changing nothing.
                    closed = ct in OPENS and _collapsed(c)
                    self._closed += closed
                    said = len(words)
                    try:
                        self._walk(c, deeper, seen, controls, words, covered, inside, window, within)
                    finally:
                        self._closed -= closed
                    if len(words) > said:
                        self._texts[within] = self._texts.get(within, 0) + len(words) - said
                # A container that yielded nothing to use or read. desktop-list's
                # folders come back as two more trees called "Folders", nameless
                # and actionless (open issue 23).
                if ct in GAP_TYPES and not c.IsOffscreen and (len(controls), len(words)) == had:
                    r = c.BoundingRectangle
                    if r.right - r.left >= GAP_MIN[0] and r.bottom - r.top >= GAP_MIN[1]:
                        self._gaps.append((c, GAP_TYPES[ct], covered, inside))
            except (PageChanged, stop.ControlStopped):
                raise
            except Exception:
                continue            # gone between listing and reading: the next read has it

    def _outside(self, box):
        """Is `box` wholly outside the window being read (self._frame)?"""
        frame = getattr(self, "_frame", None)
        if not frame or box[2] <= box[0] or box[3] <= box[1]:
            return False                # no window known, or no box: UI Automation's word stands
        return box[2] <= frame[0] or box[0] >= frame[2] or box[3] <= frame[1] or box[1] >= frame[3]

    def _off_screen(self, controls):
        """The controls off the screen, as controls whose `where` says so, each
        once and none with the name of one in view (typesafe's dedup: an item
        visible and also listed off the screen is the visible one)."""
        shown = {c["label"] for c in controls}
        out = []
        for c, ct, name, window, _ in self._hidden:
            if name in shown:
                continue
            shown.add(name)
            control = self._control(c, ct, name, None, None, window)
            if control:
                control.update(where="off screen", id=str(len(controls) + len(out) + 1))
                self.elements[control["id"]] = c
                self._read_as[control["id"]] = (ct, name)
                out.append(control)
        return out

    def _offered_inside(self, name, r):
        """Is a control of this name already offered, with this one inside it?
        The same thing read twice: XAML's File menu holds a File button."""
        return any(other == name and left <= r.left and top <= r.top
                   and right >= r.right and bottom >= r.bottom
                   for other, (left, top, right, bottom) in self._offered)

    def _control(self, c, ct, label, covered, inside, window):
        kind, role = ROLES[ct]
        control = {"kind": kind, "role": role, "label": label, "where": "in view"}
        if ct in ("EditControl", "DocumentControl"):
            if c.IsPassword:
                # Offered only when the goal says to sign in (engine, agent/passwords.py);
                # what it holds is never read.
                self._passwords += 1
                control.update(secret="a password", value="")
                return control
            value = _pattern(c, auto.PatternId.ValuePattern)
            if value is not None:
                if value.IsReadOnly:
                    return None
                control["value"] = value.Value
        elif ct == "TermControl":
            control["value"] = terminal_tail(c)
        elif ct == "ComboBoxControl":
            value = _pattern(c, auto.PatternId.ValuePattern)
            control["value"] = value.Value if value is not None else ""
            if getattr(self, "quiet_read", False):
                options = self._listed_options(c)
                if options:
                    control["options"] = [{"label": o} for o in options]
            else:
                key = (window, label)
                if key not in self._options:
                    self._options[key] = self._read_options(c)
                control["options"] = [{"label": o} for o in self._options[key]]
        toggle = _pattern(c, auto.PatternId.TogglePattern)
        if toggle is not None and role in ("checkbox", "button"):
            control["checked"] = toggle.ToggleState == auto.ToggleState.On
        selection = _pattern(c, auto.PatternId.SelectionItemPattern)
        if selection is not None and role in ("radio", "listitem", "tab", "treeitem"):
            if role == "radio":
                control["checked"] = bool(selection.IsSelected)
                # A native radio's group is the box around it, when it has a name.
                parent = c.GetParentControl()
                if parent is not None and parent.ControlTypeName == "GroupControl" and parent.Name:
                    control["group"] = _clean(parent.Name)
            else:
                control["selected"] = bool(selection.IsSelected)
        expand = _pattern(c, auto.PatternId.ExpandCollapsePattern)
        if expand is not None and role in ("treeitem", "menuitem"):
            state = expand.ExpandCollapseState
            if state != auto.ExpandCollapseState.LeafNode:
                control["expanded"] = state == auto.ExpandCollapseState.Expanded
        if covered:
            control["covered_by"] = covered
        if inside:
            control["inside"] = inside
        return control

    def _ocr_lines(self, windows, private, words, controls):
        """typesafe's merge of OCR with the tree: the text OCR reads in this
        app's windows that UI Automation did not name, as "[ocr] ..." lines.
        Only what shows of the window being read: a window lying over it is
        read as itself or not at all, even one of this app's own (a live
        desktop-save read the folders of the Save As dialog lying over the
        main window, which a file dialog's rule keeps local). Never a file
        dialog's, never a browser's (its tab names are the person's). Counts by source are kept
        in text_sources: "ax", "ocr", "ax+ocr"."""
        if self.anchor and _is_browser(self.anchor):
            return []
        ox, oy = _screen_origin()
        named = [_squash(t) for t in [w.removeprefix("[window] ") for w in words]
                 + [c["label"] for c in controls] + [c.get("value") or "" for c in controls]]
        named = [t for t in named if len(t) >= 3]
        seen, lines, matched = set(), [], set()
        for w in windows:
            hwnd = w.NativeWindowHandle
            if hwnd in private:
                continue
            r = w.BoundingRectangle
            box = (max(r.left, ox), max(r.top, oy), r.right, r.bottom)
            if box[2] - box[0] < 8 or box[3] - box[1] < 8:
                continue
            found = self._words_of(hwnd)
            if found is None:
                screen = self._pixels()
                if screen is None:
                    return []
                image = screen.crop((box[0] - ox, box[1] - oy, box[2] - ox, box[3] - oy))
                found, _, _ = ocr.bands(image, origin=box[:2], cache=self._bands.setdefault(hwnd, {}))
            for text, (left, top, right, bottom) in found:
                x, y = (left + right) // 2, (top + bottom) // 2
                if self._top_own_at(x, y) != hwnd or text in seen:
                    continue
                seen.add(text)
                said = _squash(text)
                hits = {n for n, t in enumerate(named) if said in t or t in said}
                if hits:
                    matched |= hits
                else:
                    lines.append(f"[ocr] {text}")
        self._bands = {h: b for h, b in self._bands.items() if h in self._tops}
        self.text_sources = {"ax": len(named) - len(matched), "ax+ocr": len(seen) - len(lines),
                             "ocr": len(lines)}
        return lines

    def _text_on(self, box):
        """The text OCR reads inside screen box `box`, "" when none. The screen is
        read once per observation, and not again while its pixels are the same."""
        if box[2] <= box[0] or box[3] <= box[1]:
            return ""
        if self._screen_text is None:
            self._screen_text = self._words_shown()
        if self._screen_text is None:
            image = self._pixels()
            if image is None:
                self._screen_text = []
                return ""
            key = image.resize((96, 54)).tobytes()
            if key not in self._ocr_seen:
                self._ocr_seen = {key: ocr.items(image, origin=_screen_origin())}
            self._screen_text = self._ocr_seen[key]
        return ocr.inside(self._screen_text, box)

    def _fill_gap(self, element, role, covered, inside, start):
        """Rows for the text OCR reads in a region the tree leaves empty, or, when
        it has none, for what the vision model sees there."""
        r = element.BoundingRectangle
        box = (r.left, r.top, r.right, r.bottom)
        shown = None
        if self.background and getattr(self, "reads", "python") == "control":
            hwnd = element.GetTopLevelControl().NativeWindowHandle
            shown = control_tree.words(hwnd, box)
        if shown is not None:
            shown = [(t, b) for t, b in shown if self._top_own_at((b[0] + b[2]) // 2, (b[1] + b[3]) // 2) == hwnd]
            if shown or getattr(self, "quiet_read", False):
                return self._seen_rows([(t, _middle(b)) for t, b in shown], None, box, role, covered, inside, start)
        # The screen's pixels there are the app's only when nothing is in front
        # of it: a probe of Calculator behind this terminal read the terminal's
        # words as Calculator's buttons. The app is brought forward first, and
        # a region still covered is not read at all.
        if self.background:
            # Drawn by the app itself (PrintWindow), covered or not.
            screen = self._pixels()
            if screen is None:
                return []
            ox, oy = _screen_origin()
            image = screen.crop((box[0] - ox, box[1] - oy, box[2] - ox, box[3] - oy))
        else:
            if not self._shows(box):
                self._front()
                primitives.wait_for(lambda: self._shows(box), 0.3, "bringing the window back")
                if not self._shows(box):
                    return []
            try:
                image = ImageGrab.grab(bbox=box, all_screens=True)
            except OSError:
                return []
        # Keyed by the pixels: a region that looks the same is not read twice,
        # and one that changed (a folder opened) is.
        key = (box, image.resize((64, 48)).tobytes())
        if key not in self._seen:
            found = ocr.items(image, origin=box[:2])
            if found:
                self._seen[key] = [(text, _middle(at)) for text, at in found]
            elif getattr(self, "quiet_read", False):
                return []                   # no model asked during a read: `look` is the tool for it
            else:
                name = _clean(element.Name)
                what = f"a {role.replace('item', '')} called '{name}'" if name else "part of a window"
                try:
                    listed = vision.list_items(image, what)
                except ollama.HostDown:
                    # No vision host (gpubox off, 8 Oct): the region is read as
                    # empty this time, not the whole read lost; asked again next read.
                    return []
                self._seen[key] = [(label, None) for label in listed]
        return self._seen_rows(self._seen[key], image, box, role, covered, inside, start)

    def _seen_rows(self, items, image, box, role, covered, inside, start):
        """Rows for `items`, (label, point) each: a point when OCR read the label, None when the
        vision model listed it (it is then looked for in `image` when it is clicked)."""
        rows = []
        for n, (label, point) in enumerate(items):
            control = {"id": str(start + n + 1), "kind": "click", "role": role, "label": label,
                       "where": "in view", "seen": ("by OCR" if point else "by the vision model")
                       + ", not UI Automation"}
            if covered:
                control["covered_by"] = covered
            if inside:
                control["inside"] = inside
            self.elements[control["id"]] = {"image": image, "box": box, "label": label, "role": role,
                                            "point": point}
            rows.append(control)
        return rows

    def _msaa(self, window, title, covered, inside, start):
        """Rows for what IAccessible names in `window`, when UI Automation
        gave nothing (agent/native/msaa.py). A press is accDoDefaultAction,
        then a click at the row's centre."""
        rows = []
        got = getattr(self, "_control_reads", {}).get(window.NativeWindowHandle)
        for item in got.msaa if got is not None and got.msaa is not None else msaa.read(window.NativeWindowHandle):
            if item["kind"] == "text" or not item["name"] or not item["enabled"] or not item["box"]:
                continue
            control = {"id": str(start + len(rows) + 1), "kind": "click" if item["kind"] != "fill" else "fill",
                       "role": item["role"], "label": item["name"], "where": "in view",
                       "seen": "by MSAA (IAccessible): UI Automation gave this window nothing"}
            if item["kind"] == "fill":
                control.update(secret="a password", value="") if item["password"]                     else control.update(value=item["value"] or "")
            if covered:
                control["covered_by"] = covered
            if inside:
                control["inside"] = inside
            box = item["box"]
            self.elements[control["id"]] = {"msaa": item, "hwnd": window.NativeWindowHandle, "box": box, "label": item["name"],
                                            "role": item["role"],
                                            "point": ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)}
            rows.append(control)
            if (cap := _limit("apps.max_controls")) is not None and len(rows) >= cap:
                break
        return rows

    def _listed_options(self, combo):
        """A dropdown's options as UI Automation lists them while it is closed
        (a Win32 combo keeps its list in the tree), with no input; [] when it
        lists none."""
        try:
            return [i.Name for i in self._list_items(combo) if i.Name]
        except Exception:
            return []

    def _read_options(self, combo):
        """A closed dropdown's options: opened, read, and closed again with Escape."""
        opened = False
        try:
            self._front()
            if not self._post_click(combo)[0]:
                return []
            opened = True
            items = []
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and not items:
                time.sleep(0.1)
                items = self._list_items(combo)
            self._post_key(combo.NativeWindowHandle, "Escape")
            time.sleep(0.15)
            return [i.Name for i in items if i.Name]
        except stop.ControlStopped:
            if opened:
                self._close_list(combo)
            raise
        except Exception:
            return []

    def _close_list(self, combo):
        """The list cuse opened, closed again after a stop: no check here, it tidies up."""
        try:
            expand = _pattern(combo, auto.PatternId.ExpandCollapsePattern)
            if expand is not None:
                expand.Collapse(waitTime=0)
            else:
                user32.PostMessageW(combo.NativeWindowHandle, WM_KEYDOWN, KEYS["Escape"], 0)
                user32.PostMessageW(combo.NativeWindowHandle, WM_KEYUP, KEYS["Escape"], 0xC0000001)
        except Exception:
            pass

    def _list_items(self, combo):
        """The list items of `combo`'s open dropdown."""
        lists = [ch for ch in combo.GetChildren() if ch.ControlTypeName == "ListControl"]
        items = []
        for lst in lists:
            items += [i for i in lst.GetChildren() if i.ControlTypeName == "ListItemControl"]
        return items

    # ----------------------------------------------------------------- acting

    def act(self, control, text=None, option=None):
        """Carry out one decision on `control`. Returns (ok, detail)."""
        if control.get("covered_by"):
            return False, {"why": "covered", "by": control["covered_by"]}
        if control["role"] == "terminal" and text is not None:
            return False, {"why": "it is a terminal: run commands with shell_run, never by typing into a terminal"}
        if control.get("opens"):
            # An outline's row: its region is listed whole from the next read.
            self.opened = (control["opens"],)
            return True, {"rung": "real"}
        stop.refuse()
        element, read_as = self._element(control)
        if read_as is None:
            return False, {"why": "stale", "now": "from a read too long ago"}
        if element is None:
            return False, {"why": "it is no longer there"}
        if isinstance(element, dict):
            if element.get("msaa") is not None and control["kind"] == "click":
                if msaa.press(element["msaa"], hwnd=element.get("hwnd")) is not False:
                    return True, {"rung": "pattern", "via": "msaa"}
            if not self.background:
                self._front()
            return self._click_seen(element)
        if self._by_control(element) and control["role"] != "terminal" and control.get("where") != "off screen":
            # First, since control makes the checks below itself, on the element it is about to press.
            done = self._press_by_control(element, control["role"]) if control["kind"] == "click" else \
                self._select_by_control(element, option["label"]) if control["kind"] == "select" else None
            if done is not None:
                return done
            stop.refuse()               # control could not: cuse does it itself, unless it was stopped meanwhile
        try:
            if not element.Exists(0, 0) or not element.IsEnabled:
                return False, {"why": "it is no longer there or not enabled"}
            stale = self._stale(control, element, read_as)
            if stale:
                return False, stale
            if not self.background:
                self._front()
            if control["kind"] == "fill":
                return self._fill(element, text)
            if control["kind"] == "select":
                return self._select(element, option["label"])
            if control.get("where") == "off screen":
                return self._press_off_screen(element, control["role"])
            return self._click(element, control["role"])
        except (stop.ControlStopped, primitives.Interrupted):
            raise
        except Exception as e:
            return False, {"why": f"UI Automation refused it: {e}"}

    def _press_off_screen(self, element, role):
        """typesafe's press_offscreen: a control off the screen pressed by its
        own pattern, where it is, with no scrolling and no pointer; with no
        pattern that presses, scrolled into view and clicked as any other."""
        pressed = self._pattern_press(element)
        if pressed is not None:
            ok, detail = pressed
            return ok, {**detail, "rung": "pattern", "off_screen": True}
        scroll = _pattern(element, auto.PatternId.ScrollItemPattern)
        if scroll is None:
            return False, {"why": "it is off the screen, and neither presses nor scrolls into view"}
        self._in_time(scroll.ScrollIntoView)
        if element.IsOffscreen:
            return False, {"why": "it is off the screen and did not scroll into view"}
        return self._click(element, role)

    def _stale(self, control, element, read_as=None):
        """agent-desktop's STALE_REF: the control this id was read as is not
        what the element is now (a button renamed, a row reused for another
        item), so an input meant for the one would land on the other. The why
        says what it is now; the next read offers it as that."""
        read_as = self._read_as if read_as is None else read_as
        ct, name = read_as.get(control["id"], (None, None))
        if ct is None:
            return None
        if hasattr(element, "fresh"):
            element = element.fresh()       # read by control: what the app says now, not what was read
        now_ct, now = element.ControlTypeName, _clean(element.Name)
        if now_ct != ct and not (ct == "EditControl" and now_ct == "ComboBoxControl") \
                and not (ct == "TermControl" and now_ct == "TextControl"):
            return {"why": "stale", "now": f"a {now_ct.replace('Control', '').lower()} now"}
        # A field's name may follow what it holds: only a click's is its identity.
        if name and now != name and control["kind"] != "fill":
            return {"why": "stale", "now": f"'{now}' now" if now else "unnamed now"}
        return None

    def _fill(self, element, text, attempts=3):
        """Put `text` in the field, and see that it stays there.

        A dialog fills in its own default after it opens: Notepad's Save As put
        "#include stdio.h.txt" — the first line of the document — over the file
        name a live run had just typed, and the run gave up in front of it.
        """
        if text is None:
            stop.refuse()
            element.SetFocus()
            return True, {}
        for attempt in range(attempts):
            ok, detail = self._fill_once(element, text)
            time.sleep(0.35)                # long enough for the app to answer back
            now = _text_of(element)
            if _same(now, text):
                return True, {"value": now}
            if ok and not (now or "").strip() and attempt == attempts - 1:
                # Nothing to read at all: the keys were sent, and what they did
                # shows in what the app does next, not here.
                return True, {"value": text,
                              "unverified": "the field does not report what it holds"}
        return False, {"value": now, "why": f"it reads back as {now!r}"}

    def _fill_once(self, element, text):
        stop.refuse()
        value = _pattern(element, auto.PatternId.ValuePattern)
        if value is None or value.IsReadOnly or _in_browser(element):
            # A rich text area (Notepad's page) takes no value through UI
            # Automation, and nor does a web page's field: a value set that way
            # skips the page's own input events, and ChatGPT's box would not
            # know it had text.
            return self._type_into(element, text)
        if self._set_text(element, text) and _same(value.Value, text):
            return True, {"value": value.Value}
        stop.refuse()
        if not self.background:
            element.SetFocus()
        stop.refuse()
        with self._front_kept(self._settle):
            value.SetValue(text)
        if _same(value.Value, text):
            return True, {"value": value.Value}
        return self._type_into(element, text)      # it took the value and kept nothing

    def _set_text(self, element, text):
        """A field that is a window of its own (a Win32 or WinForms edit box, a
        RichEdit page) given its text by WM_SETTEXT, wherever the app is: UI
        Automation's SetValue gives it the focus first, which brings the app
        forward. By what the field is, not its class's name. True if sent."""
        if not self.background or not getattr(element, "NativeWindowHandle", 0) \
\
                or element.ControlTypeName not in ("EditControl", "DocumentControl"):
            return False
        stop.refuse()
        result = ctypes.c_size_t()
        return bool(user32.SendMessageTimeoutW(element.NativeWindowHandle, WM_SETTEXT, 0, ctypes.c_wchar_p(text),
                                               SMTO_ABORTIFHUNG, 1000, ctypes.byref(result)))

    def _type_into(self, element, text):
        """Empty the field and type `text` at the keyboard, into the app in front.
        Pasted when it is long — a reply carried over from a chat. Whether it
        stayed there is _fill's question, not this one's. In the background, a
        field that is a window of its own takes it by message first."""
        if not _in_browser(element) and self._set_text(element, text) and _same(_text_of(element), text):
            return True, {"value": _text_of(element)}
        with self._borrowed():      # the keyboard goes to the window in front
            stop.refuse()
            element.SetFocus()
            stop.refuse()
            element.SendKeys("{Ctrl}a{Del}", waitTime=0.05)
            stop.refuse()
            if (len(text) > 40 or "\n" in text) and clipboard.write(text):
                element.SendKeys("{Ctrl}v", waitTime=0.3)
            else:
                primitives.type_text(text)
                time.sleep(0.1)
        return True, {"value": _text_of(element)}

    def _choose_by_message(self, combo, label):
        """A Win32 or WinForms dropdown's choice made by its own messages,
        wherever the app is: the option found by its exact words, chosen, and
        the change told to the window that owns the dropdown, as a click on it
        would. None when the dropdown is not one that takes them."""
        hwnd = combo.NativeWindowHandle
        if not hwnd or "combobox" not in combo.ClassName.lower():
            return None
        stop.refuse()
        found = ctypes.c_size_t()
        if not user32.SendMessageTimeoutW(hwnd, CB_FINDSTRINGEXACT, ctypes.c_size_t(-1).value,
                                          ctypes.c_wchar_p(label), SMTO_ABORTIFHUNG, 1000,
                                          ctypes.byref(found)):
            return None
        index = ctypes.c_ssize_t(found.value).value
        if index < 0:
            return False, {"why": f"the list has no {label!r}"}
        stop.refuse()
        user32.SendMessageTimeoutW(hwnd, CB_SETCURSEL, index, None, SMTO_ABORTIFHUNG, 1000,
                                   ctypes.byref(found))
        control_id = user32.GetDlgCtrlID(hwnd)
        user32.PostMessageW(user32.GetParent(hwnd), WM_COMMAND, (CBN_SELCHANGE << 16) | (control_id & 0xFFFF),
                            hwnd)
        _await_value(combo, label)
        value = _pattern(combo, auto.PatternId.ValuePattern)
        now = value.Value if value is not None else label
        return (True, {"value": now}) if now == label else None

    def _select(self, combo, label):
        # Behind, a dropdown's list does not open to a posted click; UI
        # Automation's Expand opens it wherever the app is. When its items do
        # not come (a live run: once in five), the app is brought forward and
        # the list opened by a click, as before.
        if self.background:
            chosen = self._choose_by_message(combo, label)
            if chosen is not None:
                return chosen
        # The list may need the app in front; the person's window comes back
        # once the choice is made and the list has closed.
        with self._front_kept(self._settle):
            return self._select_from_list(combo, label)

    def _select_from_list(self, combo, label):
        opened = []
        try:
            return self._select_in_open_list(combo, label, opened)
        except (stop.ControlStopped, primitives.Interrupted):
            if opened:                  # by cuse: a list it did not open is not its to close
                self._close_list(combo)
            raise

    def _select_in_open_list(self, combo, label, opened):
        """`opened` holds something while the list cuse opened is open."""
        expand = _pattern(combo, auto.PatternId.ExpandCollapsePattern) if self.background else None
        item = None
        listed = []                 # every option the open list showed, for a refusal
        for opener in ("pattern", "click") if expand is not None else ("click",):
            stop.refuse()
            if opener == "pattern":
                opened.append(opener)
                expand.Expand(waitTime=0)
            else:
                self._front()
                ok, detail = self._post_click(combo)
                if not ok:
                    return ok, detail
                opened.append(opener)
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and item is None:
                time.sleep(0.1)
                stop.refuse()
                items = self._list_items(combo)
                listed = listed or [i.Name for i in items if i.Name]
                item = next((i for i in items if i.Name == label), None)
            if item is not None:
                break
            self._post_key(combo.NativeWindowHandle, "Escape")
            opened.clear()
            time.sleep(0.15)
        if item is None:
            return False, {"why": f"the list has no {label!r}", "options": listed}
        # Selected through UI Automation and committed with Enter. A posted
        # click on the item chose nothing: an open list follows the real cursor.
        stop.refuse()
        item.GetSelectionItemPattern().Select(waitTime=0)
        self._post_key(combo.NativeWindowHandle, "Enter")
        opened.clear()
        _await_value(combo, label)
        value = _pattern(combo, auto.PatternId.ValuePattern)
        now = value.Value if value is not None else label
        return now == label, {"value": now}

    def _click(self, element, role):
        """Press `element` on the lowest rung that works for its kind; the
        detail says which (`rung`), so a click that did nothing can go one rung
        up (escalate): cua's escalation ladder."""
        ok, detail = self._press(element, role)
        return ok, {"rung": self._rung, **detail}

    def escalate(self, control):
        """The next rung for a click that did nothing on the page: a real click
        at the control's centre, after a UI Automation pattern or a posted
        click. (False, why) when a real click was already the rung.

        In the background a posted click that did nothing goes to the control's
        own pattern first (pressed with the front kept), and the window that
        dropped it is noted for the rest of this run: its next clicks and keys
        start a rung up. Found by what the app did, not by its name or
        framework; nothing is kept past the run."""
        # The read after the first rung renumbered the controls: the element
        # is the one this control was read as (_element), and still that one.
        stop.refuse()
        element, read_as = self._element(control)
        if element is None or isinstance(element, dict) or self._rung == "real":
            return False, {"why": "no higher rung"}
        try:
            if self._stale(control, element, read_as):
                return False, {"why": "no higher rung: it changed since it was read"}
            if self._rung == "posted" and self.background:
                root = user32.GetAncestor(self._own_window_at(*_centre(element)) or 0, GA_ROOT)
                if root:
                    self._no_posts.add(root)
                with self._front_kept(self._settle):
                    pressed = self._pattern_press(element)
                if pressed is not None:
                    self._rung = "pattern"
                    return pressed[0], {"rung": "pattern", **pressed[1]}
            ok, detail = self._real_click_at(*_centre(element))
        except (stop.ControlStopped, primitives.Interrupted):
            raise
        except Exception as e:
            return False, {"why": f"UI Automation refused it: {e}"}
        self._rung = "real"
        return ok, {"rung": "real", **detail}

    def gesture(self, control, how, to=None):
        """A double-click, a hover, or a drag onto `to`, with the real mouse at
        the controls' centres, each point hit-tested as a click's is."""
        stop.refuse()
        points = []
        for c in (control, to) if how == "drag" else (control,):
            element, read_as = self._element(c)
            if read_as is None:
                return False, {"why": "stale", "now": "from a read too long ago"}
            if element is None:
                return False, {"why": "it is no longer there"}
            try:
                if not isinstance(element, dict) and (stale := self._stale(c, element, read_as)):
                    return False, stale
                points.append(element.get("point") or _middle(element["box"])
                              if isinstance(element, dict) else _centre(element))
            except Exception as e:
                return False, {"why": f"UI Automation refused it: {e}"}
        if self.background and how in ("double", "right") and not isinstance(
                element := self._element(control)[0], dict):
            quiet = self._gesture_by_pattern(element, how)
            if quiet is not None:
                return quiet
        with self._borrowed():
            for point in points:
                _, covered = self._hit(*point)
                if covered:
                    return False, covered
            try:
                if how in REAL_CLICKS and self._real_pointer("click", points[0], **REAL_CLICKS[how]) \
                        or how == "drag" and self._real_pointer("drag", *points):
                    return True, {"rung": "real"}
            except control_act.Stopped as e:
                return False, {"why": str(e), "stopped": True}
            missed = self._reach(points[0])
            if missed:
                return False, missed
            gui = primitives.pyautogui
            if how == "double":
                gui.doubleClick(*points[0])
            elif how == "triple":
                gui.tripleClick(*points[0])
            elif how == "right":
                gui.rightClick(*points[0])
            elif how in ("ctrl", "shift"):
                with gui.hold(how):
                    gui.click(*points[0])
            elif how == "hover":
                gui.moveTo(*points[0])
                # Borrowed, the pointer goes back: a hover's tip shows while it is
                # there, so it stays until the next read has seen it.
                time.sleep(0.6)
            else:
                gui.moveTo(*points[0])
                gui.dragTo(*points[1], duration=0.4, button="left")
        return True, {"rung": "real"}

    def _gesture_by_pattern(self, element, how):
        """A double-click as the control's Invoke (what opening it does), a
        right-click as its ShowContextMenu, both with the front kept; None when
        it has no such pattern."""
        with self._front_kept(self._settle):
            try:
                if how == "double":
                    invoke = _pattern(element, auto.PatternId.InvokePattern)
                    if invoke is None:
                        return None
                    done = self._in_time(invoke.Invoke)
                else:
                    from comtypes.gen.UIAutomationClient import IUIAutomationElement3
                    third = element.Element.QueryInterface(IUIAutomationElement3)
                    done = self._in_time(third.ShowContextMenu)
            except stop.ControlStopped:
                raise
            except Exception:
                return None
        if done is False:
            return None
        return True, {"rung": "pattern"}

    def _by_control(self, element):
        """Does control act on `element`? Only on what it read, in the background, with [desktop] acts = "control"."""
        return getattr(self, "acts", "python") == "control" and self.background and control_act.takes(element)

    def control_fill(self, element, text):
        """`text` put in the field by control, which says ok only once the field holds it. None: cuse fills it
        (a field may be filled again, so that is also for an answer that is not sure, and for a field that is not control's)."""
        if not self._by_control(element):
            return None
        with self._front_kept(self._settle):
            sent = control_act.send("type", element, named=False, text=text, clear=True)
        self.control_why = sent.code
        if sent.ok:
            return True, {"value": text, "rung": "pattern"}
        return None if sent.by_cuse or sent.unsure else (False, sent.detail)

    def _real_by_control(self, action, **what):
        """Real input sent by control, inside _borrowed. False: control sent nothing and cannot, so cuse sends it.
        control_act.Stopped: not sent, or not all of it, and not to be sent another way."""
        if getattr(self, "acts", "python") != "control" or not self.background:
            return False
        primitives.check_unlocked()
        keys = action in ("key", "type")
        if keys:
            own.refuse_keys()
            what["expect"] = {"window": f"0x{user32.GetForegroundWindow() or 0:X}"}     # still that one when they are sent
        self._took_over = True
        sent = control_act.real(action, **what)
        self.control_why = sent.code
        if sent.ok or (sent.unsure and not keys):       # a click that may have arrived: the next read shows it
            return True
        if sent.by_cuse:
            return False
        why = "whether all of it arrived is not known, so look before sending it again" if sent.unsure else sent.detail.get("why")
        raise control_act.Stopped("the window in front changed" if why == "stale" else why or sent.code)

    def _real_pointer(self, action, *points, **what):
        """_real_by_control at points of this app's window (checked by _hit)."""
        if getattr(self, "acts", "python") != "control" or not self.background:
            return False
        for x, y in points:
            own.refuse_point(x, y)
        at = [{"x": round(x), "y": round(y)} for x, y in points]
        if action == "drag":
            return self._real_by_control("drag", **{"from": at[0], "to": at[1]})
        hwnd, covered = self._hit(*points[0])
        if covered:
            raise control_act.Stopped(f"covered by {covered.get('by') or 'another window'}")
        root = user32.GetAncestor(hwnd, GA_ROOT) or 0
        return self._real_by_control(action, target=at[0], expect={"window": f"0x{root:X}"}, **what)

    def real_text(self, text):
        """`text` at the keyboard through control, in parts, so that the lock and cuse's own windows are looked at between
        them. False: cuse types it, also a text with line breaks or tabs, which control would press as Enter and Tab.
        A rich text page gets it whole and no keys, which Notepad loses (issue 102)."""
        if any(c in text for c in "\r\n\t") or getattr(self, "acts", "python") != "control" or not self.background:
            return False
        if primitives.put_whole(text):
            self.control_why = ""
            return True
        for n in range(0, len(text), REAL_TEXT_PART):
            if not self._real_by_control("type", text=text[n:n + REAL_TEXT_PART]):
                if n:
                    raise control_act.Stopped(f"only the first {n} characters were typed")
                return False
        return True

    def real_key(self, combo):
        """One key or shortcut at the keyboard through control; False: cuse presses it."""
        return self._real_by_control("key", keys="+".join(combo))

    def _press_by_control(self, element, role):
        """The press through control; None when cuse has to do it: nothing was sent then."""
        if getattr(self, "real_first", False) and role != "treeitem":
            return None                     # with the real pointer (_press)
        if not self._by_control(element) or (role == "listitem" and _on_desktop(element)):
            return None
        with self._front_kept(self._settle):
            sent = control_act.press(element, role)
        if sent is None:
            return None
        self.control_why = sent.code
        if sent.by_cuse:
            return None
        self._rung = "pattern"
        if sent.unsure:
            return True, {"rung": "pattern", "waiting": "the app is still answering the press"}
        return sent.ok, {"rung": "pattern", **sent.detail}

    def _select_by_control(self, combo, label):
        """The choice through control, which says ok only once it is made. None: cuse chooses (the same choice
        made twice does no harm, so that is also for an answer that is not sure)."""
        with self._front_kept(self._settle):
            sent = control_act.send("select", combo, item=label)
        self.control_why = sent.code
        if sent.ok:
            return True, {"value": label, "rung": "pattern"}
        if "options" in sent.detail:
            return False, {"why": f"the list has no {label!r}", **sent.detail}
        return None if sent.by_cuse or sent.unsure else (False, sent.detail)

    def _press(self, element, role):
        if getattr(self, "real_first", False) and role != "treeitem" and not _on_desktop(element):
            # Not headless (island.md, 4). A tree item opens by its pattern, a desktop icon by a double-click.
            stop.refuse()
            ok, detail = self._real_click_at(*_centre(element))
            if ok or detail.get("stopped"):
                self._rung = "real"
                return ok, detail
        with self._front_kept(self._settle):
            return self._press_kept(element, role)

    def _press_kept(self, element, role):
        stop.refuse()
        self._rung = "pattern"
        if role == "checkbox":
            toggle = _pattern(element, auto.PatternId.TogglePattern)
            if toggle is not None:
                toggle.Toggle(waitTime=0)
                return True, {}
        if role == "treeitem":
            expand = _pattern(element, auto.PatternId.ExpandCollapsePattern)
            if expand is not None and expand.ExpandCollapseState == auto.ExpandCollapseState.Collapsed:
                expand.Expand(waitTime=0)
                return True, {}
        if role == "listitem" and _on_desktop(element):
            # A desktop icon opens on a double-click; a click only selects it
            # (a live run clicked "Google Chrome" on the desktop twice, 27 Sept).
            invoke = _pattern(element, auto.PatternId.InvokePattern)
            if invoke is not None:
                invoke.Invoke(waitTime=0)
                return True, {}
            self._rung = "real"
            with self._borrowed():
                if not self._real_pointer("click", _centre(element), count=2):
                    primitives.pyautogui.doubleClick(*_centre(element))
            return True, {}
        if role in ("radio", "listitem", "tab", "treeitem"):
            selection = _pattern(element, auto.PatternId.SelectionItemPattern)
            if selection is not None:
                selection.Select(waitTime=0)
                return True, {}
        if self.background and element.ControlTypeName == "ButtonControl" and element.NativeWindowHandle \
                and getattr(self, "patterns_first", False):
            # A button with a window of its own (Win32, WinForms) first gets BM_CLICK, posted: it
            # returns at once. Its Invoke, when the button opens a modal dialog (Save As...), holds
            # every later UI Automation call to the app until the dialog closes (bench, 16 Nov: a
            # run hung for ten minutes on a fixture's Save As).
            self._rung = "posted"
            user32.PostMessageW(element.NativeWindowHandle, BM_CLICK, 0, 0)
            return True, {}
        if getattr(self, "patterns_first", False) and self.background:
            # The control's own pattern first, wherever the app is; a posted
            # click only when it has none or it was refused.
            pressed = self._pattern_press(element)
            if pressed is not None and pressed[0]:
                return pressed
        if not element.NativeWindowHandle and self._drops_posts(element):
            # A window that dropped a posted click earlier in this run (escalate):
            # some apps take pointer input only from the OS (Notepad's File menu,
            # Calculator's buttons, Paint's tools). The control's own pattern,
            # what a screen reader presses it with; a real click when it has
            # none, or background input is off.
            if self.background:
                pressed = self._pattern_press(element)
                if pressed is not None:
                    return pressed
            self._rung = "real"
            return self._real_click_at(*_centre(element))
        self._rung = "posted"
        button = element.ControlTypeName == "ButtonControl" and element.NativeWindowHandle
        if self.background and button:
            # A button with a window of its own (Win32, WinForms) is clicked by
            # its own message, BM_CLICK, wherever the app is: a posted mouse
            # click, covered, did nothing (a WinForms button reads where the
            # real pointer is when the button goes up).
            user32.PostMessageW(element.NativeWindowHandle, BM_CLICK, 0, 0)
            return True, {}
        return self._post_click(element)

    def _pattern_press(self, element):
        """A control pressed by its first pattern that presses:
        Invoke, Toggle, SelectionItem, then ExpandCollapse (a menu with no
        Invoke). Something closed that opens is opened first: Expand returns
        at once, where a WinForms menu's Invoke waits until the menu it opened
        closes, and every UI Automation call to the app waits behind it
        (desktop-menu, 8 Oct, hung). None when it has none of them."""
        if _collapsed(element):
            done = self._in_time(_pattern(element, auto.PatternId.ExpandCollapsePattern).Expand)
            if done is not False:
                return True, {} if done else {"waiting": "the app is still answering the press"}
        for pattern_id, press in ((auto.PatternId.InvokePattern, lambda p: p.Invoke(waitTime=0)),
                                  (auto.PatternId.TogglePattern, lambda p: p.Toggle(waitTime=0)),
                                  (auto.PatternId.SelectionItemPattern, lambda p: p.Select(waitTime=0)),
                                  (auto.PatternId.ExpandCollapsePattern, lambda p: p.Expand(waitTime=0))):
            pattern = _pattern(element, pattern_id)
            if pattern is None:
                continue
            done = self._in_time(lambda: press(pattern))
            if done is False:
                return False, {"why": "UI Automation refused it"}
            # Still waiting: on what the press opened, which the next read shows.
            return True, {} if done else {"waiting": "the app is still answering the press"}
        return None

    def _click_seen(self, seen):
        """A click on an item only OCR or the vision model saw: at the centre of
        the text OCR read, or at the point the vision model finds.

        A tree item is also expanded, as a UI Automation one is: selected, then
        the Right arrow, which opens a closed node and does nothing to an open
        one or a leaf.
        """
        left, top, right, bottom = seen["box"]
        point = seen.get("point")
        if point is None:
            # agent-desktop's AMBIGUOUS_TARGET: the vision model is asked for
            # the item by its words, and two items with those words are two
            # places it could click.
            twins = sum(1 for other in self.elements.values() if isinstance(other, dict)
                        and other["box"] == seen["box"] and other["label"] == seen["label"])
            if twins > 1:
                return False, {"why": "ambiguous", "count": twins}
            try:
                x, y = vision.locate(seen["image"], f"the item labelled '{seen['label']}'")
            except ValueError as e:
                return False, {"why": f"the vision model could not find it again: {e}"}
            point = (round(left + x), round(top + y))
        if not (left <= point[0] < right and top <= point[1] < bottom):
            return False, {"why": "the vision model put it outside its region"}
        hwnd = self._own_window_at(*point) or user32.WindowFromPoint(wintypes.POINT(*point))
        root = user32.GetAncestor(hwnd, GA_ROOT) if hwnd else 0
        real = root in self._no_posts
        # The middle of the item's own words: a selection or a press redraws
        # it; the list taking the focus redraws only the item it selects then.
        patch = (point[0] - 16, point[1] - 4, point[0] + 16, point[1] + 4)
        if not real:
            before = self._item_pixels(patch)
            ok, detail = self._post_click_at(*point)
            if not ok:
                return ok, detail
            time.sleep(0.15)
            # An item read off the screen has no UI Automation state to read
            # back: whether the click landed is whether the item looks any
            # different (selected, pressed, opened). A tree view dropped the
            # posted click, and the Right arrow after it opened the first node
            # instead (desktop-list, 8 Oct): that window takes OS input only.
            if before is not None and before == self._item_pixels(patch):
                self._no_posts.add(root)
                real = True
        if real:
            ok, detail = self._real_click_at(*point)
            if not ok:
                return ok, detail
        if seen["role"] == "treeitem":
            time.sleep(0.1)
            if real:
                with self._borrowed():
                    if not self.real_key(["right"]):
                        primitives.pyautogui.press("right")
            else:
                stop.refuse()
                user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RIGHT, 0)
                user32.PostMessageW(hwnd, WM_KEYUP, VK_RIGHT, 0xC0000001)
        return True, {"rung": "real" if real else "posted"}

    def _item_pixels(self, box):
        """The pixels of screen box `box` as the app draws it (covered or
        not), as bytes to compare, or None when they cannot be read."""
        left, top, right, bottom = box
        try:
            if self.background:
                hwnd = self._top_own_at((left + right) // 2, (top + bottom) // 2)
                drawn = primitives.window_pixels(hwnd) if hwnd else None
                if drawn is None:
                    return None
                image, (wl, wt, _, _) = drawn
                patch = image.crop((left - wl, top - wt, right - wl, bottom - wt))
                if patch.getcolors(1) is not None:      # no words where they were read: half drawn (issue 79)?
                    drawn = primitives.window_pixels(hwnd, steady=True)
                    if drawn is None:
                        return None
                    image, (wl, wt, _, _) = drawn
                    patch = image.crop((left - wl, top - wt, right - wl, bottom - wt))
                return patch.tobytes()
            return ImageGrab.grab(bbox=box, all_screens=True).tobytes()
        except stop.ControlStopped:
            raise
        except Exception:
            return None

    def _post_click(self, element):
        """A left click posted to the window under `element`'s centre."""
        return self._post_click_at(*_centre(element))

    def _own_window_at(self, x, y):
        """This app's own window at screen point (x, y), whatever lies over it:
        the top one of its windows there, then the deepest child window at the
        point. None when no window of the app is there."""
        at = wintypes.POINT(x, y)
        for top in self.handles():                  # z-order, the top one first
            box = wintypes.RECT()
            if not user32.GetWindowRect(top, ctypes.byref(box)) or not (
                    box.left <= x < box.right and box.top <= y < box.bottom):
                continue
            hwnd = top
            while True:
                inner = wintypes.POINT(at.x, at.y)
                user32.ScreenToClient(hwnd, ctypes.byref(inner))
                child = user32.ChildWindowFromPointEx(hwnd, inner, CWP_SKIPINVISIBLE | CWP_SKIPTRANSPARENT)
                if not child or child == hwnd:
                    return hwnd
                hwnd = child
        return None

    def _hit(self, x, y, front=True):
        """(the window under screen point (x, y), None) when it is this app's, or
        (it, why it is covered) when another app's window is in front of it.

        Another app's window over the point, a notification say, is given one
        chance to go: the app is brought to the front and the point tested again.
        The window is named with its process, so a refusal says whose it was: a
        live batch refused every click as "covered by 'Backstop Window'", which
        was the lock screen (explorer.exe). The engine now finds a locked screen
        before any click (primitives.screen_locked).
        """
        for attempt in range(2):
            hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
            # A Store app (Calculator) is drawn by its own process inside a frame
            # of ApplicationFrameHost's: in one of this app's windows, it is this app.
            if hwnd and (_pid(hwnd) == self.pid or user32.GetAncestor(hwnd, GA_ROOT) in self._known):
                return hwnd, None
            if attempt == 0:
                if not front:
                    break
                self._front()
                time.sleep(0.4)
        if not hwnd:
            return None, {"why": "covered", "by": "the screen's edge"}
        name = auto.ControlFromHandle(hwnd).Name or "another window"
        return hwnd, {"why": "covered", "by": f"{name} ({process_name(_pid(hwnd)) or 'another app'})"}

    def _scrollables(self):
        """Each panel that scrolls, with whether it has more below and above.
        A gap's list gives no position: both ways are offered."""
        out = []
        for sid, (target, label) in self._scrolls.items():
            below = above = True
            if not isinstance(target, tuple):
                try:
                    scroll = _pattern(target, auto.PatternId.ScrollPattern)
                    at = scroll.VerticalScrollPercent
                    below, above = at < 99.5, at > 0.5
                except Exception:
                    continue
            if below or above:
                out.append({"id": sid, "label": label, "below": below, "above": above})
        return out

    def scroll_in(self, panel, way="down"):
        """Scroll one panel "down", "up" or to its "end": its ScrollPattern, or the
        mouse wheel over a gap's list, hit-tested as a click is. True if it moved
        (a wheel: unknown, True)."""
        stop.refuse()
        down = way != "up"
        target, _ = self._scrolls.get(panel, (None, None))
        if target is None:
            return False
        if not isinstance(target, tuple):
            try:
                scroll = _pattern(target, auto.PatternId.ScrollPattern)
                before = scroll.VerticalScrollPercent
                if way == "end":
                    scroll.SetScrollPercent(-1, 100)        # -1: the other axis as it is
                else:
                    step = auto.ScrollAmount.LargeIncrement if down else auto.ScrollAmount.LargeDecrement
                    scroll.Scroll(auto.ScrollAmount.NoAmount, step)
                return scroll.VerticalScrollPercent != before
            except Exception:
                target = self._box(target)
                if target is None:
                    return False
        x, y = _middle(target)
        with self._borrowed():
            _, covered = self._hit(x, y)
            if covered:
                return False
            if self._real_pointer("scroll", (x, y), dy=-60 if way == "end" else -5 if down else 5):
                return True         # notches of the wheel; pyautogui below sends 120ths of one
            primitives.pyautogui.scroll(-60 if way == "end" else -5 if down else 5, x, y)
        return True

    @staticmethod
    def _box(element):
        try:
            r = element.BoundingRectangle
            return (r.left, r.top, r.right, r.bottom)
        except Exception:
            return None

    def _shows(self, box):
        """Is every part of `box` sampled (its middle and four points round it)
        this app's on screen, with no other window in front?"""
        left, top, right, bottom = box
        for fx, fy in ((0.5, 0.5), (0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8)):
            hwnd = user32.WindowFromPoint(wintypes.POINT(round(left + (right - left) * fx),
                                                         round(top + (bottom - top) * fy)))
            if not hwnd or (_pid(hwnd) != self.pid and
                            user32.GetAncestor(hwnd, GA_ROOT) not in self._known):
                return False
        return True

    def _post_click_at(self, x, y):
        """A left click posted to the window under screen point (x, y).

        Hit-tested first: if the point is on another process's window, the
        control is covered and nothing is sent. In the background (issue 36),
        a click posted to this app's own window under the point needs no point
        on the screen: it is sent there however the app is covered, and the
        app is not brought forward.
        """
        hwnd, covered = self._hit(x, y, front=not self.background)
        if covered and self.background:
            own = self._own_window_at(x, y)
            if own:
                hwnd, covered = own, None
        if covered:
            hwnd, covered = self._hit(x, y)
        if covered:
            return False, covered
        origin = wintypes.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(origin))
        # A DPI-unaware window (PowerShell 5.1's WinForms) is scaled by Windows:
        # its client coordinates are its own, smaller than the screen's.
        scale = primitives._dpi_scale(hwnd)
        cx, cy = round((x - origin.x) * scale), round((y - origin.y) * scale)
        lparam = (cy & 0xFFFF) << 16 | (cx & 0xFFFF)
        stop.refuse()
        # Paced like a hand: a WinForms menu posted all three at once did not
        # open (desktop-menu's File), and 80 ms apart it did.
        for message, wparam in ((WM_MOUSEMOVE, 0), (WM_LBUTTONDOWN, MK_LBUTTON), (WM_LBUTTONUP, 0)):
            user32.PostMessageW(hwnd, message, wparam, lparam)
            time.sleep(0.08)
        return True, {}

    def _real_click_at(self, x, y):
        """A real left click at screen point (x, y), hit-tested as a posted one
        is; borrowed in the background (_borrowed)."""
        with self._borrowed():
            _, covered = self._hit(x, y)
            if covered:
                return False, covered
            try:
                if self._real_pointer("click", (x, y)):
                    return True, {}
            except control_act.Stopped as e:
                return False, {"why": str(e), "stopped": True}
            missed = self._reach((x, y))
            if missed:
                return False, missed
            primitives.pyautogui.click(x, y)
        return True, {}

    def _reach(self, point):
        """The pointer at `point` and read back there, still over this app's
        window (primitives.reach), or why not: a real click is never sent to
        where the pointer did not get, nor to a window that came up over it."""
        missed = primitives.reach(*point)
        if missed:
            return missed
        return self._hit(*point)[1]

    def _post_key(self, hwnd, name):
        stop.refuse()
        user32.PostMessageW(hwnd, WM_KEYDOWN, KEYS[name], 0)
        user32.PostMessageW(hwnd, WM_KEYUP, KEYS[name], 0xC0000001)

    def key(self, name):
        """A key to the control with the keyboard focus in this app's front window:
        posted to it, unless that window dropped a posted click earlier in this
        run: it takes input only from the OS (Calculator's Escape, 8 Oct), and
        the key is borrowed real input."""
        windows = self.windows()
        if not windows:
            return
        focus = self._focus(windows[0].NativeWindowHandle) or windows[0].NativeWindowHandle
        if user32.GetAncestor(focus, GA_ROOT) in getattr(self, "_no_posts", ()):
            with self._borrowed():
                primitives.pyautogui.press(name.lower())
            return
        self._post_key(focus, name)

    def post_chars(self, text):
        """`text` posted as characters (WM_CHAR) to this app's own window under
        the middle of its front window, wherever the app is: Calculator took
        "12+30" this way from behind another window (8 Oct). Whether the app
        did anything with them is the caller's to read back. False when there
        is no window to post to."""
        windows = self.windows()
        if not windows:
            return False
        r = windows[0].BoundingRectangle
        target = self._own_window_at((r.left + r.right) // 2, (r.top + r.bottom) // 2) \
            or windows[0].NativeWindowHandle
        for ch in text:
            stop.refuse()
            user32.PostMessageW(target, WM_CHAR, ord(ch), 0)
            time.sleep(0.02)
        return True

    def shortcut(self, keys):
        """A keyboard shortcut ("ctrl+s"). In the background, the control the app
        says it is the shortcut of (UI Automation's AcceleratorKey: Paint's Save
        is "Ctrl+S") is pressed instead. Else real input, borrowed: a posted key
        has no Ctrl held down, so it would type an s."""
        if self.background:
            element = self._shortcut_of(keys)
            if element is not None:
                ok, _ = self._click(element, ROLES.get(element.ControlTypeName, ("click", "button"))[1])
                if ok:
                    return
        with self._borrowed():
            primitives.pyautogui.hotkey(*keys.split("+"))

    def _shortcut_of(self, keys):
        """The enabled control in the last read whose AcceleratorKey is `keys`."""
        want = _keys(keys)
        for element in self.elements.values():
            if isinstance(element, dict):
                continue
            try:
                if element.AcceleratorKey and _keys(element.AcceleratorKey) == want and element.IsEnabled:
                    return element
            except Exception:
                continue
        return None

    def back(self):
        """A browser's Back, Alt+Left, when the run is in a browser read through
        UI Automation. An app has no Back to press: False."""
        if not (self.anchor and _is_browser(self.anchor)):
            return False
        self.shortcut("alt+left")
        self.settle()
        return True

    @staticmethod
    def _focus(hwnd):
        class GUITHREADINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                        ("rcCaret", wintypes.RECT)]
        info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
        thread = user32.GetWindowThreadProcessId(hwnd, None)
        if user32.GetGUIThreadInfo(thread, ctypes.byref(info)):
            return info.hwndFocus
        return None

    def _front(self):
        """The app's window in front, whenever something else is.

        Checked before each input, not once: a person clicking elsewhere, or
        the terminal taking the focus back, leaves the app behind. Behind, a
        dropdown's list does not open to a posted click, and setting the focus
        waits two seconds for Windows to refuse it (desktop-form, measured).
        """
        if not self.bring_to_front or _pid(user32.GetForegroundWindow()) == self.pid:
            return
        windows = self.windows()
        if windows:
            primitives.check_interrupted()      # never over the box the person types in
            stop.refuse()
            try:
                windows[0].SetActive(waitTime=0)
            except Exception:
                pass
            if _pid(user32.GetForegroundWindow()) != self.pid:     # refused by the foreground lock
                primitives.bring_forward(windows[0].NativeWindowHandle, cap=0)
            # Ends when the app is in front, at most the library's old fixed pause.
            primitives.wait_for(lambda: _pid(user32.GetForegroundWindow()) == self.pid, 0.5,
                                "bringing the app forward")

    def _front_for_real_input(self):
        """_front, then a refusal unless this app really is in front: real keys and clicks go
        to the window in front, and that may be the person's terminal (10 Dec: once the
        person's window really came back, real input could land in it)."""
        self._front()
        # bring_to_front=False: worked at points, which go to the window under them (checked
        # by _hit), not to the one in front; nothing changes for those.
        if self.bring_to_front and not self._mine(user32.GetForegroundWindow()):
            from cuse.tools.own_desktop import NoRealInput
            raise NoRealInput("nothing was sent: " + (
                primitives.admin_in_front_note() or "the app could not be brought in front, and real "
                "input would go to the window that is (the person's)"))

    def scroll(self, direction):
        """Nothing to do: every control in a window is read, scrolled or not."""

    def settle(self, quiet=0.2, cap=2.0):
        """Wait until two reads in a row agree, bounded."""
        deadline = time.monotonic() + cap
        last = None
        while time.monotonic() < deadline:
            time.sleep(quiet)
            try:
                now = self.observe()["fingerprint"]
            except (PageChanged, OSError, comtypes.COMError):
                # The window changed under the read (Notepad's tabs, live 1 Oct:
                # a COM error ended the run): read again.
                continue
            if now == last:
                return
            last = now

    def follow_new_tab(self):
        """True when the app opened a window since the last read. Every window of
        the app is read anyway; this only lets the history say so."""
        try:
            now = {w.NativeWindowHandle for w in self.windows()}
        except PageChanged:
            return False
        new = now - self._known
        self._known |= now
        return bool(new)

    def screenshot(self):
        """The screen as the vision model sees it: in the background, with this
        app's windows drawn over whatever covers them."""
        if not self.background:
            return primitives.screenshot()
        image = self._pixels()
        if image is None:
            return primitives.screenshot()
        ox, oy = _screen_origin()
        w, h = primitives.SCREEN_W, primitives.SCREEN_H
        return image.crop((-ox, -oy, w - ox, h - oy)).convert("RGB")

    def _pixels(self):
        """All screens as they are, with each of this app's windows drawn over
        them in its own z-order (PrintWindow), so a covered app is read as
        itself: a probe of Calculator behind this terminal read the terminal's
        words as Calculator's buttons. A window PrintWindow cannot draw keeps
        what the screen shows. Once per read; None when the screen cannot be grabbed."""
        if self._drawn is not None:
            return self._drawn
        stop.refuse()
        try:
            screen = ImageGrab.grab(all_screens=True)
        except OSError:
            return None
        if self.background:
            ox, oy = _screen_origin()
            for hwnd in reversed(self.handles()):          # the bottom one first
                drawn = primitives.window_pixels(hwnd)
                if drawn is not None:
                    image, (left, top, _, _) = drawn
                    screen.paste(image, (left - ox, top - oy))
        self._drawn = screen
        return screen

    def _top_own_at(self, x, y):
        """The top one of this app's windows at screen point (x, y), or None:
        what the app shows there, whatever else covers it."""
        if not self.background:
            under = user32.WindowFromPoint(wintypes.POINT(x, y))
            return user32.GetAncestor(under, GA_ROOT) if under else None
        for top in self.handles():
            box = wintypes.RECT()
            if user32.GetWindowRect(top, ctypes.byref(box)) and box.left <= x < box.right and box.top <= y < box.bottom:
                return top
        return None

    def site(self):
        """What memory files this app's lessons under: its executable."""
        name = process_name(self.pid)
        return f"app:{name}" if name else ""

    def app(self):
        return process_name(self.pid).removesuffix(".exe")

    def close(self):
        """The app is the caller's to close: this never ends a process."""

    # A window this run opened: the engine's SWITCH_WINDOW and CLOSE_WINDOW.
    def is_open(self):
        return bool(user32.IsWindow(self.anchor)) if self.anchor else bool(self.handles())

    def show(self):
        """Its window in front again, as a person clicks it on the taskbar. In the
        background it is only shown, not brought forward: every input reaches it
        where it is."""
        stop.refuse()
        if self.anchor and user32.IsIconic(self.anchor):
            user32.ShowWindow(self.anchor, SW_SHOWNOACTIVATE if self.background else SW_RESTORE)
        if not self.background:
            self._front()

    def close_window(self):
        """Ask the window the run opened to close, as its X button does: the
        app may ask to save first, and that question is then the run's to
        answer. Never the process, never another of the app's windows."""
        if not self.anchor or not user32.IsWindow(self.anchor):
            return False
        stop.refuse()
        user32.PostMessageW(self.anchor, WM_CLOSE, 0, 0)
        return True


def fingerprint(state):
    """What the engine compares to tell whether an action changed anything."""
    # A control come into view, and a menu or list opened, are changes: a
    # WinForms File menu's items are listed (off screen) before it opens, and
    # its click read as changing nothing (desktop-menu, 8 Oct).
    keep = [{k: c.get(k) for k in ("role", "label", "value", "checked", "selected",
                                   "expanded", "covered_by", "where")} for c in state["controls"]]
    # OCR's lines stay out: two reads of one screen can differ by a letter.
    text = "\n".join(l for l in state["text"].split("\n") if not l.startswith("[ocr] "))
    blob = json.dumps([state["title"], text, keep, state.get("popups") or []], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]
