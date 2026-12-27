"""A click by sight without the real pointer (docs/designs/vision-click.md).

On cuse's own desktop (cuse/tools/own_desktop.py) real input reaches only the person's desktop,
so a point found by sight is acted on there by:

1. UI Automation: the element at the point, when it takes Invoke (or Toggle, SelectionItem);
2. a posted click: WM_LBUTTONDOWN/UP (or right, double) to the deepest child window at the
   point, in that window's client coordinates.

One rung only, never both: a posted click that changed nothing visible may still have worked
(the 21 Nov spike counted a click twice when a second rung followed). Every call here must run
on a thread attached to that desktop (the own-desktop worker).
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w

from . import own

WM = {"left": (0x0201, 0x0202, 0x0203, 0x0001), "right": (0x0204, 0x0205, 0x0206, 0x0002),
      "middle": (0x0207, 0x0208, 0x0209, 0x0010)}
CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPTRANSPARENT = 0x0004


def _u():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.WindowFromPoint.restype = w.HWND
    u.WindowFromPoint.argtypes = [w.POINT]
    u.ChildWindowFromPointEx.restype = w.HWND
    u.ChildWindowFromPointEx.argtypes = [w.HWND, w.POINT, w.UINT]
    u.ScreenToClient.argtypes = [w.HWND, ctypes.POINTER(w.POINT)]
    u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    return u


def deepest(x: int, y: int) -> tuple[int, tuple[int, int]]:
    """(the deepest visible child window at screen point x, y; that point in its client area)."""
    u = _u()
    h = u.WindowFromPoint(w.POINT(int(x), int(y)))
    if not h:
        return 0, (0, 0)
    while True:
        p = w.POINT(int(x), int(y))
        u.ScreenToClient(h, ctypes.byref(p))
        child = u.ChildWindowFromPointEx(h, p, CWP_SKIPINVISIBLE | CWP_SKIPTRANSPARENT)
        if not child or child == h:
            return int(h), (p.x, p.y)
        h = child


def lparam(cx: int, cy: int) -> int:
    return ((int(cy) & 0xFFFF) << 16) | (int(cx) & 0xFFFF)


def post_click(x: int, y: int, button: str = "left", count: int = 1) -> int:
    """Post a click at screen point (x, y) to the window there. Returns that window, 0 if none."""
    h, (cx, cy) = deepest(x, y)
    if not h:
        return 0
    own.refuse_window(h)                                # never a cuse window (app-v4.md, Safety)
    down, up, dbl, mk = WM[button]
    u, lp = _u(), lparam(cx, cy)
    u.PostMessageW(h, 0x0200, 0, lp)                    # WM_MOUSEMOVE: hover state, as a pointer would
    for i in range(count):
        u.PostMessageW(h, dbl if i == 1 else down, mk, lp)
        u.PostMessageW(h, up, 0, lp)
    return h


def uia_at(x: int, y: int):
    """The UI Automation element at screen point (x, y) and the pattern that acts on it:
    (element, "invoke" | "toggle" | "select") or (element, "") when none does."""
    import uiautomation as auto
    own.refuse_point(x, y)
    el = auto.ControlFromPoint(int(x), int(y))
    if el is None:
        return None, ""
    if own.is_own(getattr(el, "NativeWindowHandle", 0)) or own.own_pid(getattr(el, "ProcessId", 0)):
        raise own.OwnWindow()
    for name, getter in (("invoke", "GetInvokePattern"), ("toggle", "GetTogglePattern"),
                         ("select", "GetSelectionItemPattern")):
        try:
            if getattr(el, getter)():
                return el, name
        except Exception:
            continue
    return el, ""


def click(x: int, y: int, button: str = "left", count: int = 1) -> str:
    """The click at (x, y) on this thread's desktop; the route taken: "uia" or "posted", or "".
    Raises own.OwnWindow, sending nothing, when the point is on a cuse window."""
    own.refuse_point(x, y)
    if button == "left" and count == 1:
        try:
            el, how = uia_at(x, y)
            if how == "invoke":
                el.GetInvokePattern().Invoke(waitTime=0)
                return "uia"
            if how == "toggle":
                el.GetTogglePattern().Toggle(waitTime=0)
                return "uia"
            if how == "select":
                el.GetSelectionItemPattern().Select(waitTime=0)
                return "uia"
        except Exception:
            pass
    return "posted" if post_click(x, y, button, count) else ""
