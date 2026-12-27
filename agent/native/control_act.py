"""Input sent through control, the C# program (internal notes, phase 4).

Presses, fills and choices: only for an element control read (control_tree.Node), in the background, and always with what the gate
judged it to be: control asks the app again right before it sends, and refuses when it is something else now.
Which control to press, when to go a rung up and what to tell the model stay in agent/native/window.py.

What a failure allows is decided by one thing, whether input may have reached the app:
- control says nothing was sent, and it cannot do this one: cuse's own code does it (`Sent.by_cuse`);
- it may have arrived: never pressed again, the read that follows shows what it did (`Sent.unsure`);
- the kill switch, the person or a policy stopped it: not gone round.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field

from .. import primitives
from . import control_tree, own, stop

# Nothing was sent, and control is not the one that can: absent, too old for this call, or no background way.
CANNOT = ("not_running", "refused", "bad_answer", "unknown_action", "invalid_args", "needs_takeover", "layer_unavailable")
STOPPED = ("killed", "interrupted", "policy_denied")


class Stopped(RuntimeError):
    """Keys were not sent and must not go another way; the text says why."""


@dataclass
class Sent:
    ok: bool = False
    by_cuse: bool = False           # nothing was sent: cuse's own code has to do it
    unsure: bool = False            # it may have arrived: look, never repeat a press
    detail: dict = field(default_factory=dict)      # for a refusal, as Window's own ("why", "now", "options")
    code: str = ""


def takes(element) -> bool:
    return isinstance(element, control_tree.Node) and all(p.lstrip("-").isdigit() for p in element.facts["id"].split("."))


def send(action: str, element: "control_tree.Node", *, named: bool = True, **args) -> Sent:
    """One background action on `element`. `named`: its name is part of what was judged (not a field's,
    which may follow what it holds)."""
    hwnd, facts = element.window, element.facts
    if own.is_own(hwnd):
        raise own.OwnWindow()           # control protects nobody (C-212): the check is cuse's, right before the call
    from cuse.control_client import ControlError    # not at the top: cuse imports agent
    expect = {"window": f"0x{hwnd:X}", "role": facts["role"], **({"name": facts.get("name", "")} if named else {}),
              "is_password": bool(facts.get("password"))}
    try:
        control_tree.client().call(action, target=f'handle:0x{hwnd:X} >> rid:"{facts["id"]}"', mode="background",
                                   verify="off", expect=expect, **args)
        return Sent(ok=True)
    except ControlError as e:
        return _failed(e)


def _failed(e) -> Sent:
    if e.code == "target_changed":
        return Sent(code=e.code, detail={"why": "stale", "now": "something else than what was read"})
    if e.code in STOPPED:
        return Sent(code=e.code, detail={"why": f"control stopped it ({e.code}): {stop.WHY if e.code == 'killed' else e}", "delivered": e.delivered is not False})
    if e.delivered is False or e.code == "invalid_args":
        if e.code in CANNOT:
            return Sent(by_cuse=True, code=e.code)
        if e.code == "element_disabled":
            return Sent(code=e.code, detail={"why": "it is no longer there or not enabled"})
        if e.code == "not_found":
            return Sent(code=e.code, detail={"why": "it is no longer there", **_options(e)})
        return Sent(code=e.code, detail={"why": f"control could not do it: {e}"})
    if e.code == "not_found" and e.error.get("candidates"):
        return Sent(code=e.code, detail=_options(e))        # a list was opened, the option was not in it
    return Sent(unsure=True, code=e.code)


def _options(e) -> dict:
    listed = e.error.get("candidates")
    return {"options": list(listed)} if listed else {}


def post(focus: int, **what) -> Sent:
    """One key (`keys`) or characters (`text`) as window messages to window `focus`, the control the caller found to have
    the keyboard and checked. Never to a top-level window: control would look for the focus in it again, and that may
    have moved since the check. Characters are not sent when it is a password box by now."""
    root = ctypes.windll.user32.GetAncestor(focus, 2) or 0          # GA_ROOT
    if not root or root == focus:
        return Sent(by_cuse=True)
    if own.is_own(root):
        raise own.OwnWindow()
    from cuse.control_client import ControlError
    expect = {"window": f"0x{root:X}", **({"is_password": False} if "text" in what else {})}
    try:
        control_tree.client().call("type" if "text" in what else "key", mode="background", layer="posted-input", verify="off",
                                   target=f'handle:0x{root:X} >> rid:"42.{ctypes.c_int32(focus).value}"', expect=expect, **what)
        return Sent(ok=True)
    except ControlError as e:
        if e.code == "not_found" and e.delivered is False:
            return Sent(by_cuse=True, code=e.code)      # UI Automation does not know this window by its handle
        return _failed(e)


def real(action: str, **what) -> Sent:
    """One action with the real pointer or keyboard. Only from Window._borrowed and screen._by_hand: cuse waits for the person's pause, checks the
    lock and its own windows, and gives the window in front and the pointer back; control drives, and stops when the person moves
    the mouse or types. The takeover lasts until `release`."""
    from cuse.control_client import ControlError
    try:
        with own.acting():
            layer = {} if action == "move_pointer" else {"layer": "real-input"}     # it has one way only, and takes no layer
            control_tree.client().call(action, mode="takeover", verify="off", **layer, **what)
        return Sent(ok=True)
    except ControlError as e:
        return _failed(e)


def release() -> None:
    """The takeover's end: control's hooks go, and whatever it still held down is let go."""
    from cuse.control_client import ControlError
    try:
        control_tree.client().call("release")
    except ControlError:
        pass        # gone or stopped: it holds nothing then


def _window(action: str, hwnd: int, **args) -> Sent:
    """One action on a whole window. control's data is in `detail` when it answered."""
    if own.is_own(hwnd):
        raise own.OwnWindow()
    from cuse.control_client import ControlError
    try:
        return Sent(ok=True, detail=control_tree.client().call(action, window=f"handle:0x{hwnd:X}", **args).get("data") or {})
    except ControlError as e:
        if e.code == "not_found" and e.delivered is False:
            return Sent(by_cuse=True, code=e.code)      # a window control does not list
        return _failed(e)


def place(hwnd: int, action: str, x=0, y=0, width=0, height=0) -> Sent:
    """Minimise, restore, move or resize, never bringing the window forward. cuse's own code maximises (Windows activates such a
    window), minimises the window in front (the next one must come forward), and moves one that is minimised or maximised."""
    u = ctypes.windll.user32
    if action == "maximize" or action == "minimize" and u.GetForegroundWindow() == hwnd:
        return Sent(by_cuse=True)
    if action in ("minimize", "restore"):
        return _window("move_window", hwnd, state="minimized" if action == "minimize" else "normal")
    # The whole window's box, as SetWindowPos takes it: primitives.window_rect is what shows of it, cut at the screen's edge.
    box = None if u.IsIconic(hwnd) or u.IsZoomed(hwnd) else primitives._outer_rect(hwnd)
    if box is None:
        return Sent(by_cuse=True)
    left, top, right, bottom = box
    rect = {"x": x, "y": y, "w": right - left, "h": bottom - top} if action == "move" else {"x": left, "y": top, "w": width, "h": height}
    return _window("move_window", hwnd, rect=rect)


def close(hwnd: int) -> Sent:
    """Asks a window to close, no more: the caller watches what becomes of it. A dialog that already holds it is named (blocked_by)."""
    return _window("close_window", hwnd, verify="off")


def launch(spec: dict) -> Sent:
    """Starts an app without bringing it forward. A program or a Store app only: a file in its default app, and a Start menu id
    that is no Store app's, are cuse's. Once control may have started it, it is never started again."""
    app = spec["path"] if spec["how"] in ("exe", "name") else spec.get("id", "") if spec["how"] == "start" else ""
    if not app or spec["how"] == "start" and "!" not in app:
        return Sent(by_cuse=True)
    from cuse.control_client import ControlError
    line = control_tree.client().another()      # the caller reads the new window while control still watches the start
    try:
        return Sent(ok=True, detail=line.call("launch_app", app=app, new_instance=True).get("data") or {})
    except ControlError as e:
        if e.code == "not_found" and e.delivered is not True:       # also a Windows prompt answered with No: not asked twice
            return Sent(code=e.code, detail={"why": f"control could not start it: {e}"})
        return _failed(e)
    finally:
        line.close()


def press(element: "control_tree.Node", role: str) -> Sent | None:
    """`element` pressed by its own pattern, or None when control would not press it as cuse does."""
    facts = element.facts
    # A button that is a window itself is pressed, as cuse presses it (BM_CLICK): the file dialog's Open says "collapsed" for its menu.
    split = facts["role"] in ("Button", "SplitButton") and facts.get("hwnd") and facts.get("invokable")
    if facts.get("expand") == "collapsed" and not split:
        return send("expand", element, state="expanded")        # opened, not invoked: an Invoke may wait on what it opens
    if role in ("radio", "listitem", "tab", "treeitem") and facts.get("invokable"):
        return None                     # control invokes first, cuse selects
    if not (facts.get("invokable") or "checked" in facts or "selected" in facts):
        return None                     # no pattern: a posted click, still cuse's
    return send("click", element)
