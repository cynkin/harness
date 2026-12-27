"""Which control of an app's window a key or a click at a point presses, for the gate (docs/designs/harness.md, "The gate" 4):
as browser_press.py for pages. A point is looked up in the read already made; a key asks the window which control has the
keyboard, only when Enter or Space is among the keys and the focus is no text field, document or grid."""
from __future__ import annotations

from .. import judged
from ..types import Context

UNSURE = "the control that other keys moved the keyboard to"
UNREAD = "a control that could not be read"
TYPED_IN = {"edit", "textbox", "combobox", "dropdown", "terminal"}      # Enter and Space there are typing


def combos_of(text: str) -> list[list[str]]:
    """The keys that typing `text` presses, as app._keys gives them."""
    from .app import _type_parts
    out = []
    for part in _type_parts(text):
        out += [["tab" if part == "\t" else "enter"]] if part in "\t\n" else [["space"] if c == " " else [c] for c in part]
    return out


def _presses(combo: list[str]) -> bool:
    return combo[-1] in ("enter", "space") and not {"alt", "win"} & set(combo[:-1])


def by_keys(ctx: Context, hwnd: int, combos: list[list[str]], focus: dict, app: str, title: str) -> dict | None:
    """The facts app_click would have for the control that `combos` press in window `hwnd`, {} for none, None when the
    window does not say what has the keyboard (often one that is not in front). `focus`: what app.focus_of says has it.
    Which control Tab or an arrow moves to is not known before they are pressed."""
    from . import app as tools
    first = next((n for n, c in enumerate(combos) if _presses(c)), None)
    if first is None or not hwnd:
        return {}
    role = str(focus.get("role") or "")
    if focus.get("grid") or focus.get("multiline") or (
            role == "document" and tools.NATIVE_TEXT_CLASS.match(str(focus.get("cls") or ""))):
        return {}
    unsure = _unknown(app, title, f"{UNSURE} (keys: {judged.keys(['+'.join(c) for c in combos])})")
    if role in TYPED_IN and not _after_tab(combos):
        return {}
    el = tools._focused_element(hwnd)
    if role in TYPED_IN:                            # Tab leaves a field, but in a sheet it only goes to the next cell
        return {} if el is not None and tools._in_sheet(el) else unsure
    if el is None:
        return None
    kind, named = tools.native.ROLES.get(el.ControlTypeName, ("", ""))
    if el.ControlTypeName in ("DocumentControl", "DataItemControl"):
        return {} if tools._in_front(hwnd) else None
    if kind != "click":                             # a field drawn in a larger surface, or a pane, a list, a picture
        if _after_tab(combos) and not tools._in_sheet(el):
            return unsure
        return {} if kind or tools._in_front(hwnd) else None
    if first:
        return unsure if _after_tab(combos) or ["tab"] not in combos[:first] else {}
    if named == "link" and combos[0][-1] == "space":
        return {}
    out = _known(ctx, hwnd, el) or {"role": named, "label": tools.clean(el.Name or ""), "secret": False}
    out.update(app=app, title=title)
    if any(map(_presses, combos[1:])):
        out["then"] = judged.keys(["+".join(c) for c in combos[1:]])
    ctx.state["app_pressed"] = (el, el.Name)
    return out


def changed(ctx: Context, name: str, args: dict, hwnd: int, combos: list[list[str]]) -> str:
    """"" when the keys still press what the gate judged, else what to tell the model. No look when Enter and Space are not among
    them. A window that lost the front to the person's answer may not say what has the keyboard: then the control that was
    judged is looked at, for a new name, and the rest waits until the window is in front (changed_in_front)."""
    was, kept = judged.take(name, args, ctx), ctx.state.pop("app_pressed", None)
    ctx.state.pop("app_unread", None)
    if was is None or not any(map(_presses, combos)):
        return ""
    from . import app as tools
    app, title, unread = was.get("app") or "", was.get("title") or "", []

    def press():
        found = by_keys(ctx, hwnd, combos, tools._focus_now(ctx, hwnd), app, title)
        if found is None:
            unread.append(True)
        return found
    now = told(app, title, press)
    if not unread:
        return judged.changed(was, now)
    if kept and was.get("press"):
        try:
            renamed = kept[0].Name != kept[1]
        except Exception:  # noqa: BLE001            it is gone
            renamed = True
        if renamed:
            return judged.changed(was, {"press": _unknown(app, title, UNREAD)})
    if was.get("press"):
        ctx.state["app_unread"] = was
    return ""


def changed_in_front(ctx: Context, hwnd: int, combos: list[list[str]]) -> str:
    """`changed` once more, with the window in front, when it could not say before what has the keyboard; asked just before the
    first real key. A window that still does not say it holds something else than what was judged."""
    was = ctx.state.pop("app_unread", None)
    if was is None:
        return ""
    from . import app as tools
    app, title, found = was.get("app") or "", was.get("title") or "", []

    def press():
        found[:] = [by_keys(ctx, hwnd, combos, tools._focus_now(ctx, hwnd), app, title)]
        return found[0]
    now = {}

    def said() -> bool:
        now.clear()
        now.update(told(app, title, press))
        return bool(now) or found != [None]
    tools._until(said, tools.FOCUS_MOVE_WAIT)       # the keyboard comes back to it a moment after the window does
    return judged.changed(was, now if now or found != [None] else {"press": _unknown(app, title, UNREAD)})


def _unknown(app: str, title: str, what: str) -> dict:
    """A press on a control that cannot be told: judged as a button without a name."""
    return {"app": app, "role": "control", "label": "", "secret": False, "title": title, "unsure": what}


def told(app: str, title: str, press) -> dict:
    """{"press": what `press()` gives}, {} for none. A window that cannot be read is no reason to press unasked; arguments
    that make no sense are refused by the call itself."""
    try:
        found = press()
    except (ValueError, TypeError):
        return {}
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "ControlStopped":
            raise
        found = _unknown(app, title, UNREAD)
    return {"press": found} if found else {}


def _after_tab(combos: list[list[str]]) -> bool:
    """Does Enter or Space come after a Tab, which leaves a field? Not when characters are typed between: they are for a
    field, the next one or (code, a list) the same."""
    left = False
    for c in combos:
        plain = not {"ctrl", "alt", "win"} & set(c[:-1])
        if _presses(c):
            if left:
                return True
        elif plain and c[-1] == "tab":
            left = True
        elif plain and len(c[-1]) == 1:
            left = False
    return False


def _known(ctx: Context, hwnd: int, el) -> dict:
    """app_click's facts of element `el` when the last read has it under the name it has now, else {}."""
    from . import app as tools
    seen = tools._st(ctx).get("app_seen") or {}
    win = tools._st(ctx)["app_surfaces"].get(hwnd)
    if seen.get("hwnd") != hwnd or win is None:
        return {}
    rid = tuple(el.GetRuntimeId())
    for sid, c in seen["controls"].items():
        try:
            read, read_as = win._element(c)
            if c["kind"] != "click" or isinstance(read, dict) or tuple(read.GetRuntimeId()) != rid:
                continue
        except Exception:  # noqa: BLE001            a row that is no element
            continue
        was, now = (read_as.get(c["id"]) or ("", ""))[1], tools.clean(el.Name or "")
        if now and now not in (tools.clean(was or ""), tools.clean(c.get("label") or "")):
            return {}                               # renamed since: judged by what it says now
        return tools.control_facts({"id": sid}, ctx)
    return {}


def at_point(ctx: Context, x, y) -> dict:
    """The facts app_click would have for the control at (x, y) of the window last used, {} for none there. The window is read
    again only when it was not read yet, or moved, or that control is no longer what was read."""
    from . import app as tools
    hwnd, win, refused = tools._here(ctx)
    box = None if refused or win is None else tools.DESKTOP.rect(hwnd)
    if box is None:
        return {}
    x, y = box[0] + int(x), box[1] + int(y)
    for again in (False, True):
        seen = tools._st(ctx).get("app_seen") or {}
        if again or seen.get("hwnd") != hwnd or seen.get("rect") != box:
            tools._observe(ctx, hwnd, win)
            seen = tools._st(ctx)["app_seen"]
        sid = _smallest_at(win, seen["controls"], x, y)
        c = seen["controls"].get(sid)
        if c is None or c["kind"] != "click":
            return {}
        if again or not _changed(win, c):
            return tools.control_facts({"id": sid}, ctx)
    return {}


def _changed(win, c: dict) -> bool:
    try:
        el, read_as = win._element(c)
        return not isinstance(el, dict) and bool(win._stale(c, el, read_as))
    except Exception:  # noqa: BLE001                it is gone
        return True


def _smallest_at(win, controls: dict, x: int, y: int):
    """The id of the smallest control in view whose box holds the point, by the boxes of the read; None for none."""
    best = None
    for sid, c in controls.items():
        if c.get("covered_by") or c.get("where") == "off screen":
            continue
        try:
            el = win._element(c)[0]
            r = None if isinstance(el, dict) else el.BoundingRectangle
            left, top, right, bottom = el["box"] if r is None else (r.left, r.top, r.right, r.bottom)
        except Exception:  # noqa: BLE001            a row that stands for a folded part has no box
            continue
        size = (right - left) * (bottom - top)
        if left <= x < right and top <= y < bottom and (best is None or size <= best[0]):
            best = (size, sid)
    return best and best[1]
