"""MSAA (IAccessible) reads, for windows UI Automation shows as flat or hangs on.

Some windows give UI Automation one pane with nothing in it, or make its walk
hang (cua-driver's `CW/msaa.rs`: LibreOffice's VCL windows, the drop-down half
of a split button). Their IAccessible tree often still names what they show.
docs/designs/computer-use-next.md item 4.

The trigger is the read's outcome, never an app's name: Window._read calls
this only when the bulk read timed out, or the window read as a flat tree with
no control in it.

`read(hwnd)` returns items: name, role (cuse's word), kind, box, the path of
child indexes to it, and the IAccessible with its child id, so a press can call
accDoDefaultAction (no pointer, no focus). Everything runs on a thread of its
own with a time limit: a hung app gives [] instead of hanging the read.
"""
import ctypes
import threading
from ctypes import wintypes

import comtypes
import comtypes.automation
import comtypes.client

OBJID_CLIENT = -4
CHILDID_SELF = 0
STATE_INVISIBLE = 0x8000
STATE_OFFSCREEN = 0x10000
STATE_UNAVAILABLE = 0x1
STATE_PROTECTED = 0x20000000          # a password field: its value is never read


def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)

# MSAA roles, as the web engine's kinds and roles (window.ROLES).
ROLES = {
    0x2B: ("click", "button"),        # ROLE_SYSTEM_PUSHBUTTON
    0x38: ("click", "button"),        # ROLE_SYSTEM_BUTTONDROPDOWN
    0x39: ("click", "button"),        # ROLE_SYSTEM_BUTTONMENU
    0x3E: ("click", "button"),        # ROLE_SYSTEM_SPLITBUTTON
    0x2C: ("click", "checkbox"),      # ROLE_SYSTEM_CHECKBUTTON
    0x2D: ("click", "radio"),         # ROLE_SYSTEM_RADIOBUTTON
    0x0C: ("click", "menuitem"),      # ROLE_SYSTEM_MENUITEM
    0x22: ("click", "listitem"),      # ROLE_SYSTEM_LISTITEM
    0x24: ("click", "treeitem"),      # ROLE_SYSTEM_OUTLINEITEM
    0x25: ("click", "tab"),           # ROLE_SYSTEM_PAGETAB
    0x1E: ("click", "link"),          # ROLE_SYSTEM_LINK
    0x2A: ("fill", "textbox"),        # ROLE_SYSTEM_TEXT
    0x2E: ("select", "dropdown"),     # ROLE_SYSTEM_COMBOBOX
}
TEXT_ROLES = {0x29}                   # ROLE_SYSTEM_STATICTEXT

_oleacc = None


def _lib():
    global _oleacc
    if _oleacc is None:
        _oleacc = comtypes.client.GetModule("oleacc.dll")
    return _oleacc


def _accessible(hwnd):
    acc_mod = _lib()
    ptr = ctypes.POINTER(acc_mod.IAccessible)()
    hr = ctypes.oledll.oleacc.AccessibleObjectFromWindow(
        wintypes.HWND(hwnd), wintypes.DWORD(OBJID_CLIENT & 0xFFFFFFFF),
        ctypes.byref(acc_mod.IAccessible._iid_), ctypes.byref(ptr))
    if hr != 0 or not ptr:
        return None
    return ptr


def _children(acc):
    """(IAccessible or None, child id) of each child of `acc`."""
    try:
        count = acc.accChildCount
    except Exception:
        return []
    if not count:
        return []
    variants = (comtypes.automation.VARIANT * count)()
    got = ctypes.c_long()
    try:
        ctypes.oledll.oleacc.AccessibleChildren(acc, 0, count, variants, ctypes.byref(got))
    except Exception:
        return []
    out = []
    for v in variants[:got.value]:
        value = v.value
        if isinstance(value, int):
            out.append((acc, value))                      # a simple child: its parent holds it
        elif value is not None:
            try:
                out.append((value.QueryInterface(_lib().IAccessible), CHILDID_SELF))
            except Exception:
                continue
    return out


def _props(acc, child):
    try:
        name = acc.accName(child)
    except Exception:
        name = None
    try:
        role = acc.accRole(child)
    except Exception:
        role = None
    try:
        state = acc.accState(child) or 0
    except Exception:
        state = 0
    try:
        left, top, width, height = acc.accLocation(child)
        box = (left, top, left + width, top + height) if width > 0 and height > 0 else None
    except Exception:
        box = None
    value = None
    if role == 0x2A and not (state & STATE_PROTECTED):
        try:
            value = acc.accValue(child)
        except Exception:
            value = None
    return (name or "").strip(), role if isinstance(role, int) else None, int(state), box, value


def _walk(acc, child, depth, path, out, cap):
    for i, (sub, cid) in enumerate(_children(acc)):
        if len(out) >= cap:
            return
        name, role, state, box, value = _props(sub, cid)
        if state & (STATE_INVISIBLE | STATE_OFFSCREEN):
            continue
        here = path + (i,)
        if role in ROLES or (role in TEXT_ROLES and name):
            kind, word = ROLES.get(role, ("text", "text"))
            out.append({"name": name, "role": word, "kind": kind, "box": box, "path": here,
                        "enabled": not (state & STATE_UNAVAILABLE),
                        "password": bool(state & STATE_PROTECTED), "value": value,
                        "acc": sub, "child": cid})
        if cid == CHILDID_SELF and depth < _limit("apps.msaa_depth"):
            _walk(sub, cid, depth + 1, here, out, cap)


def read(hwnd, wait=None, cap=None):
    """What IAccessible names in window `hwnd`, or [] when it has nothing or
    did not answer within `wait` seconds (apps.msaa_wait); `cap` is apps.msaa_cap."""
    wait = _limit("apps.msaa_wait") if wait is None else wait
    cap = _limit("apps.msaa_cap") if cap is None else cap
    out, done = [], {}

    def run():
        comtypes.CoInitialize()
        try:
            acc = _accessible(hwnd)
            if acc is not None:
                _walk(acc, CHILDID_SELF, 0, (), out, cap)
            done["ok"] = True
        except Exception as e:
            done["why"] = str(e)
    worker = threading.Thread(target=run, name="msaa-read", daemon=True)
    worker.start()
    worker.join(wait)
    if worker.is_alive():
        return []
    return list(out)


def _at(hwnd, path):
    """(IAccessible, child id) at `path`, the child indexes from window `hwnd` down; None when it is not there."""
    acc, child = _accessible(hwnd), CHILDID_SELF
    for i in path:
        below = _children(acc) if acc is not None and child == CHILDID_SELF else []
        if i >= len(below):
            return None
        acc, child = below[i]
    return acc, child


def _located(item, hwnd):
    """`item` with its COM object. One that control read has only its path: what is there now must
    still have its name and role, or nothing is pressed."""
    if "acc" in item:
        return item["acc"], item["child"]
    at = _at(hwnd, item["path"]) if hwnd else None
    if at is None:
        raise LookupError("it is not there any more")
    name, role, *_ = _props(*at)
    if name != item["name"] or ROLES.get(role, ("", ""))[1] != item["role"]:
        raise LookupError(f"it is '{name}' now")
    return at


def press(item, wait=None, hwnd=None):
    """accDoDefaultAction on `item`: True when it returned, False when it
    refused, None when it is still waiting (a dialog it opened). `hwnd`: the window it is in."""
    wait = _limit("apps.msaa_wait") if wait is None else wait
    done = {}

    def run():
        comtypes.CoInitialize()
        try:
            acc, child = _located(item, hwnd)
            acc.accDoDefaultAction(child)
            done["ok"] = True
        except Exception as e:
            done["ok"], done["why"] = False, str(e)
    worker = threading.Thread(target=run, name="msaa-press", daemon=True)
    worker.start()
    worker.join(wait)
    return done.get("ok") if not worker.is_alive() else None
