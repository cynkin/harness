"""One tab of the person's own browser, read and driven through extension/.

The eyes are a CDP Page's: the same SCRIPTS (observe.js, the freshness and
cover check before input, the settle watch) run in the tab, only by the
extension instead of over a debugging port. So the engine sees the same table
of controls in the person's Chrome as in cuse's own, with none of what UI
Automation lost: depth, nameless panes, text split into pieces, values a page's
framework never heard about (internal notes, 2-4).

The hands are the person's own: a click is a real click at the control's
centre, and text is typed at the keyboard, both through Windows. The page sees
trusted input, as it would from a person, and nothing needs the debugging
protocol. The price is the one every OS-input agent pays: the window must be in
front and the person must not be using the mouse, which Run.person_active
already watches for (os_input = True).

    python -m agent.web.tab     rebuild extension/page.js after changing SCRIPTS
"""
import base64
import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

import uiautomation as auto

from .. import clipboard, panel, primitives
from ..native import stop
from .bridge import BridgeError
from .page import SCRIPTS, Dom, PageChanged

SCRIPT = Path(__file__).resolve().parents[2] / "extension" / "page.js"

if sys.platform == "win32":
    user32 = ctypes.windll.user32
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND
else:                           # the extension tab drives Windows' own windows only
    user32 = None
GA_ROOT = 2
SW_RESTORE = 9
KEYS = {"Enter": "enter", "Escape": "esc"}


def content_script():
    """extension/page.js: SCRIPTS, as the functions the extension calls by name."""
    body = ",\n".join(f"  {json.dumps(name)}: {source}" for name, source in SCRIPTS.items())
    return ("// Generated from agent/web/page.py and observe.js by `python -m agent.web.tab`.\n"
            "// Do not edit: a test fails when this falls behind them.\n"
            f"globalThis.__cuseRun = {{\n{body}\n}};\n")


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def _rect(hwnd):
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _render_widgets(hwnd):
    """The screen rectangles of the browser window's web-content panes."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(child, _):
        if _class(child) == "Chrome_RenderWidgetHostHWND" and user32.IsWindowVisible(child):
            found.append(_rect(child))
        return True
    user32.EnumChildWindows(hwnd, visit, 0)
    return found


def viewport_on_screen(panes, client, css, dpr):
    """Where the page's viewport is on screen: (left, top, pixels per CSS pixel).

    `panes`: the render-widget rectangles in the window; `client` its client
    area; `css` the page's (innerWidth, innerHeight); `dpr` its devicePixelRatio.
    The pane whose size is the viewport's is the page (a side panel or DevTools
    is another pane). Without one, the viewport is where Chrome always puts it,
    at the bottom left of the client area.
    """
    want_w, want_h = css[0] * dpr, css[1] * dpr
    best = min(panes, key=lambda r: abs(r[2] - r[0] - want_w) + abs(r[3] - r[1] - want_h),
               default=None)
    if best and abs(best[2] - best[0] - want_w) <= 8 and abs(best[3] - best[1] - want_h) <= 8:
        return best[0], best[1], (best[2] - best[0]) / css[0]
    return client[0], client[3] - want_h, dpr


def browser_window(title):
    """The browser window whose title starts with `title` (a window's title is
    its tab in front's), or None."""
    if not title:
        return None
    best = None

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        nonlocal best
        if _class(hwnd) == "Chrome_WidgetWin_1" and user32.IsWindowVisible(hwnd):
            if primitives.window_title(hwnd).startswith(title):
                best = hwnd
                return False
        return True
    user32.EnumWindows(visit, 0)
    return best


def browser_popup(browser):
    """(hwnd, name) of a menu or dialog the browser itself opened over window
    `browser`, or None: a right-click's menu ("Save image as..."), a Save As
    dialog. The page's own script cannot see them, so they are read over UI
    Automation, as any app's window is. Chrome's other owned windows (the link
    bubble, tooltips) hold no menu item and are not dialogs, and are passed by."""
    if not browser:
        return None
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if hwnd != browser and user32.IsWindowVisible(hwnd) and \
                (user32.GetWindow(hwnd, 4) == browser or user32.GetAncestor(hwnd, 3) == browser):
            found.append(hwnd)                              # GW_OWNER, GA_ROOTOWNER
        return True
    user32.GetWindow.restype = wintypes.HWND
    user32.EnumWindows(visit, 0)
    for hwnd in found:
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        if r.right - r.left < 20 or r.bottom - r.top < 20:
            continue
        if _class(hwnd) == "#32770":                        # a common dialog: Save As, Open
            return hwnd, primitives.window_title(hwnd) or "a dialog"
        try:
            control = auto.ControlFromHandle(hwnd)
            if control.MenuItemControl(searchDepth=8).Exists(0, 0):
                return hwnd, "the browser's menu"
        except Exception:
            continue
    return None


def css_on_screen(hwnd, iw, ih, dpr):
    """(left, top, pixels per CSS pixel) of the page's viewport in window `hwnd`."""
    c = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(c)) or not iw:
        return None
    origin = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    client = (origin.x, origin.y, origin.x + c.right, origin.y + c.bottom)
    return viewport_on_screen(_render_widgets(hwnd), client, (iw, ih), dpr)


class Tab(Dom):
    os_input = True

    def __init__(self, link, tab, hwnd=None):
        """`tab`: the extension's row for it. `hwnd`: its browser window, when known.

        Raises PageChanged for a page no extension may script — the new tab
        page, the browser's settings, its web store — which the caller reads
        some other way.
        """
        self.link, self.tab, self.window_id = link, tab["id"], tab["windowId"]
        self.hwnd = hwnd
        self.known = {t["id"] for t in link.call("tabs")}
        self.opened = []            # tabs this Tab opened or followed, closed with it
        self.worked = [self.tab]    # tabs the run has worked in, in order
        self.run("href")
        self.settle()

    @classmethod
    def open(cls, link, url, hwnd=None, load_timeout=15):
        """`url` in a new tab of the person's browser, in front."""
        stop.refuse()
        row = link.call("open", url=url)
        tab = cls.__new__(cls)
        tab.link, tab.tab, tab.window_id, tab.hwnd = link, row["id"], row["windowId"], hwnd
        tab.known = {t["id"] for t in link.call("tabs")}
        tab.opened = [row["id"]]
        tab.worked = [row["id"]]
        try:
            tab._wait_loaded(load_timeout)
            tab.settle()
        except stop.ControlStopped:         # the run never gets this Tab, so nobody else would close it
            tab.close()
            raise
        return tab

    def observe(self, attempts=10):
        self._shown()
        return super().observe(attempts)

    def _shown(self, wait=3.0):
        """The tab's window restored when it is minimized. A minimized window's
        page has no viewport, and observe.js reads nothing outside the viewport:
        every demo run in the person's Chrome read an empty page, because the
        window the extension opened its tabs in was minimized."""
        try:
            width, height, _ = self.run("viewport")
        except (PageChanged, TypeError, ValueError):
            return
        if width and height:
            return
        hwnd = self._window()
        if hwnd and user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            time.sleep(0.1)
            try:
                width, height, _ = self.run("viewport")
            except (PageChanged, TypeError, ValueError):
                continue
            if width and height:
                self.settle()
                return

    def run(self, fn, arg=None):
        stop.refuse()
        try:
            return self.link.call("run", tab=self.tab, fn=fn, arg=arg)
        except (BridgeError, TimeoutError) as e:
            raise PageChanged(str(e)) from None

    # ------------------------------------------------------------ the window

    def _row(self):
        return next((t for t in self.link.call("tabs") if t["id"] == self.tab), None)

    def _window(self):
        """The browser window this tab is in: kept once found, found by its title."""
        if self.hwnd and user32.IsWindow(self.hwnd):
            return self.hwnd
        row = self._row()
        if row is None:
            return None
        self.hwnd = browser_window(row["title"] or row["url"])
        return self.hwnd

    def _front(self):
        """This tab, in its window, in front: every real input needs both."""
        stop.refuse()
        self.link.call("activate", tab=self.tab)
        hwnd = self._window()
        stop.refuse()
        if hwnd and user32.GetForegroundWindow() != hwnd:
            primitives.bring_back(hwnd)
        return hwnd

    def _on_screen(self, x, y):
        """The screen point of the page's CSS point (x, y), or None."""
        hwnd = self._window()
        if not hwnd:
            return None
        at = css_on_screen(hwnd, *self.run("viewport"))
        if at is None:
            return None
        left, top, scale = at
        return round(left + x * scale), round(top + y * scale)

    # ------------------------------------------------------------ input

    def act(self, control, text=None, option=None):
        """One input on one observed control. Returns (ok, detail), as Page.act does."""
        a = {"id": control["id"], "kind": control["kind"], "guard": control["guard"]}
        if control["kind"] == "select":
            a["value"] = option["value"]
        if control["kind"] == "fill" and control.get("format") and text is not None:
            a.update(set=True, text=text)
        hwnd = self._front()
        detail = self.run("act", a)
        if not detail or not detail.get("ok"):
            return False, detail or {"why": "gone"}
        if control["kind"] == "select" or a.get("set"):
            return True, detail
        point, why = self._screen_point(detail["x"], detail["y"], hwnd)
        if point is None:
            return False, why
        missed = primitives.reach(*point, window=hwnd)
        if missed:
            return False, missed
        primitives.pyautogui.click(*point)
        if control["kind"] == "fill" and text is not None:
            time.sleep(0.05)
            stop.refuse()
            auto.SendKeys("{Ctrl}a{Del}", waitTime=0.05)
            stop.refuse()
            # Long text is pasted, as UI Automation's fill does: a reply carried
            # from a chat. So is a line break, which a chat box takes for Enter.
            if (len(text) > 40 or "\n" in text) and clipboard.write(text):
                auto.SendKeys("{Ctrl}v", waitTime=0.2)
            elif text:
                primitives.type_text(text)
            detail["value"] = self.run("value", control["id"])
        return True, detail

    def _screen_point(self, x, y, hwnd):
        """(the screen point of page point (x, y), None), or (None, why not)."""
        point = self._on_screen(x, y)
        if point is None:
            return None, {"why": "the browser window could not be found on screen"}
        # The page's own check said nothing in the page covers it; this one is
        # for another window — a notification, the terminal — lying over it.
        under = user32.WindowFromPoint(wintypes.POINT(*point))
        if under and panel.is_panel(user32.GetAncestor(under, GA_ROOT)) and panel.avoid(*point):
            # The cuse panel over the point: moved aside, never a reason to give
            # up (primitives.reach moves it too, but only after this check).
            under = user32.WindowFromPoint(wintypes.POINT(*point))
        if not under or user32.GetAncestor(under, GA_ROOT) != hwnd:
            # Named by its top-level window: the one under the point is often a
            # render widget ("Chrome Legacy Window"), which says nothing.
            top = user32.GetAncestor(under, GA_ROOT) if under else None
            name = primitives.window_title(top) if top else "the screen's edge"
            return None, {"why": "covered", "by": name or "another window"}
        return point, None

    def gesture(self, control, how, to=None):
        """A double-click, a hover or a drag, as Page.gesture checks them, made
        with the real mouse."""
        hwnd = self._front()
        detail = self.run("gesture", {"id": control["id"], "guard": control["guard"], "how": how,
                                      "to": to and {"id": to["id"], "guard": to["guard"]}})
        if not detail or not detail.get("ok") or detail.get("dropped"):
            return bool(detail and detail.get("ok")), detail or {"why": "gone"}
        point, why = self._screen_point(detail["x"], detail["y"], hwnd)
        if point is None:
            return False, why
        missed = primitives.reach(*point, window=hwnd)
        if missed:
            return False, missed
        if how == "double":
            primitives.pyautogui.doubleClick(*point)
        elif how == "triple":
            primitives.pyautogui.tripleClick(*point)
        elif how == "right":
            primitives.pyautogui.rightClick(*point)
        elif how in ("ctrl", "shift"):
            with primitives.pyautogui.hold(how):
                primitives.pyautogui.click(*point)
        elif how == "hover":
            primitives.pyautogui.moveTo(*point)
        else:
            end, why = self._screen_point(detail["x2"], detail["y2"], hwnd)
            if end is None:
                return False, why
            primitives.pyautogui.moveTo(*point)
            primitives.pyautogui.dragTo(*end, duration=0.4, button="left")
        return True, detail

    def upload(self, upload_id, paths):
        """No extension may give a page a file: only the person's pick in the
        file dialog can. Over CDP (everyday.py) the same page can."""
        return False, {"why": "a file can be given to a page over CDP only, not through the "
                              "extension: open the debugging port at chrome://inspect"}

    def key(self, name):
        if self._front():
            primitives.pyautogui.press(KEYS[name])

    def shortcut(self, keys):
        """A key or shortcut ("ctrl+s", "down") as real input, to this tab
        brought to the front: no extension can send keys to a page."""
        if self._front():
            primitives.pyautogui.hotkey(*keys.split("+"))

    def scroll(self, direction):
        self.run("scroll", direction)

    def scroll_in(self, panel, way="down"):
        """Scroll one panel (state["scrollables"]) and not the page: "down", "up",
        or "end". True if it moved."""
        return bool(self.run("scroll_in", [int(panel), way]))

    # ------------------------------------------------------------ tabs

    def follow_new_tab(self):
        """Move to a tab this one just opened, as Page.follow_new_tab does. True if it did."""
        rows = self.link.call("tabs")
        new = [t for t in rows if t["id"] not in self.known]
        self.known |= {t["id"] for t in rows}
        new = [t for t in new if t["openerTabId"] == self.tab] or \
              [t for t in new if t["windowId"] == self.window_id]
        if not new:
            return False
        self.tab, self.window_id = new[0]["id"], new[0]["windowId"]
        self.opened.append(self.tab)
        self.worked.append(self.tab)
        self._wait_loaded(15)
        self.settle()
        return True

    def open_tabs(self, every=False):
        """The tabs this run has worked in and that are still open, as
        Page.open_tabs lists them. The person's other tabs are never listed,
        unless every=True (foreign_tabs = "allow", free-mode.md)."""
        rows = {t["id"]: t for t in self.link.call("tabs")}
        order = list(self.worked) + ([t for t in rows if t not in self.worked] if every else [])
        return [{"id": t, "title": rows[t]["title"], "url": rows[t]["url"],
                 "here": t == self.tab, "ours": t in self.opened}
                for t in order if t in rows]

    def switch_tab(self, tab, every=False):
        """Work in another tab of this run's (any tab, with every=True), brought to the front."""
        row = next((t for t in self.link.call("tabs") if t["id"] == tab), None)
        if row is None or (tab not in self.worked and not every):
            return False
        if tab not in self.worked:
            self.worked.append(tab)
        self.tab, self.window_id = tab, row["windowId"]
        self.known |= {t["id"] for t in self.link.call("tabs")}     # as Page.switch_tab
        self.hwnd = None                    # found again from its title
        self._front()
        self.settle()
        return True

    def close_tab(self, every=False):
        """Close the tab worked in now, if this run opened it (any tab, with every=True), and
        go on in the tab before it, as Page.close_tab does."""
        rest = [t for t in self.open_tabs(every) if not t["here"]]
        if not rest or (self.tab not in self.opened and not every):
            return False
        stop.refuse()
        self.link.call("close", tab=self.tab)
        if self.tab in self.opened:
            self.opened.remove(self.tab)
        if self.tab in self.worked:
            self.worked.remove(self.tab)
        return self.switch_tab(rest[-1]["id"], every)

    # A window this run opened, as the engine's SWITCH_WINDOW and CLOSE_WINDOW see it.
    def is_open(self):
        try:
            return self._row() is not None
        except (BridgeError, TimeoutError):
            return False

    def show(self):
        self._front()

    def close_window(self):
        """Close the tabs this Tab opened; the person's own tab stays."""
        if not self.opened:
            return False
        self.close()
        return True

    def screenshot(self):
        stop.refuse()
        data = self.link.call("capture", windowId=self.window_id)
        return base64.b64decode(data.split(",", 1)[1])

    def app(self):
        return "msedge" if self.link.browser == "edge" else "chrome"

    def close(self, keep=None):
        """Close every tab this Tab opened or followed, and nothing else;
        `keep`: one of them left open (the page a run ends on, for the person)."""
        for tab in self.opened:
            if tab == keep:
                continue
            try:
                self.link.call("close", tab=tab)
            except (BridgeError, TimeoutError):
                pass                        # already closed by the page itself
        self.opened = [tab] if keep in self.opened else []


if __name__ == "__main__":
    SCRIPT.write_text(content_script(), encoding="utf-8")
    print(f"wrote {SCRIPT}")
