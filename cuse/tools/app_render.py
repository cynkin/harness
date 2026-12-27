"""The compact window: one Window read written as the fewest lines a small model can act on.

The browser's compact page (browser_render), for a Windows app: `[id] role "label" = "value"
{options}`, at most 150 lines, then TEXT. Everything an app shows is untrusted (a document, a
chat, a file name), so it all passes through browser_render.clean.
"""
from __future__ import annotations

import re

from .. import limits
from .browser_render import clean, quote, short

# The caps are read from the limits catalogue each time they are used (Settings > Limits);
# `render.NEW_SHOWN` and the others still work for callers, as the value now.
_KEYS = {"MAX_CONTROLS": "apps.max_controls", "VALUE": "apps.value_chars", "OPTIONS": "apps.options",
         "NEW_SHOWN": "apps.new_shown", "TEXT_BOTH": "apps.text_both", "TEXT_ONLY": "apps.text_only",
         "FIELD_TEXT": "apps.field_text"}


def __getattr__(name):
    if name in _KEYS:
        return limits.get(None, _KEYS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


ICONS = re.compile("[-]")     # icon-font glyphs apps put in names: no meaning as text


def tidy(text: str) -> str:
    return ICONS.sub("", text)


def kind_word(c: dict) -> str:
    if c["kind"] == "select":
        return "select"
    if c["kind"] == "fill":
        return "password" if c.get("secret") else ("terminal" if c.get("role") == "terminal" else "fill")
    return c.get("role") or "click"


def line(c: dict, one_cover: bool = False) -> str:
    """`[12] button "Save" (off screen)`: one control, only what is set."""
    label = c.get("label") or c.get("role") or ""
    if c.get("role") == "radio" and c.get("group") and c["group"] != label:
        label = f"{c['group']}: {label}"
    out = f"[{c['sid']}] {kind_word(c)} {quote(label)}"
    value = c.get("value")
    if c["kind"] in ("fill", "select") and value and not c.get("secret"):
        out += f" = {quote(value, limits.get(None, 'apps.value_chars'))}"
    if "checked" in c and c["kind"] != "fill":
        out += " = on" if c["checked"] else " = off"
    if c["kind"] == "select" and c.get("options"):
        names = [short(clean(o["label"]), 40) for o in c["options"]]
        options = limits.get(None, "apps.options")
        more = f" | +{len(names) - options} more" if len(names) > options else ""
        out += " {" + " | ".join(names[:options]) + more + "}"
    flags = [k for k in ("selected", "pressed") if c.get(k)]
    if "expanded" in c:
        flags.append("open" if c["expanded"] else "closed")
    if c.get("secret"):
        flags.append(f"asks for {c['secret']}")
    if c.get("opens"):
        flags.append("a part of the window shown as one row: click it to list what it holds")
    if c.get("seen"):
        flags.append(c["seen"])
    if c.get("where") == "off screen":
        flags.append("off screen")
    if c.get("covered_by"):
        flags.append("covered" if one_cover else f"covered by {quote(c['covered_by'], 60)}")
    if flags:
        out += " (" + "; ".join(flags) + ")"
    return out


def kept(controls: list[dict], limit=None) -> tuple[list[dict], int]:
    """At most `limit` controls, in window order: a dialog's first, then fields and dropdowns,
    then what is on screen, then what is off it. Returns (kept, how many left out)."""
    if limit is None:
        limit = limits.get(None, "apps.max_controls")
    if limit is None or len(controls) <= limit:
        return controls, 0
    order = ([c for c in controls if c.get("inside")]
             + [c for c in controls if c["kind"] in ("fill", "select")]
             + [c for c in controls if c.get("where") != "off screen"] + controls)
    keep = set()
    for c in order:
        if len(keep) >= limit:
            break
        keep.add(id(c))
    return [c for c in controls if id(c) in keep], len(controls) - len(keep)


def control_lines(state: dict, limit=None) -> list[str]:
    rows = state.get("controls") or []
    shown, left = kept(rows, limit)
    covers = {c["covered_by"] for c in rows if c.get("covered_by")}
    one_cover = len(covers) == 1
    out = []
    layers = list(dict.fromkeys([*(state.get("dialogs") or ()), *(state.get("popups") or ()),
                                 *(c["inside"] for c in shown if c.get("inside"))]))
    for name in layers:
        members = [c for c in shown if c.get("inside") == name]
        what = "covers the window" if name in covers else "is open"
        out.append(f"LAYER {quote(name, 60)} {what}" + (":" if members else ""))
        out += ["  " + line(c) for c in members]
    if one_cover:
        out.append(f"Controls marked covered are behind {quote(next(iter(covers)), 60)}: "
                   "answer or close it first.")
    out += [line(c, one_cover) for c in shown if not c.get("inside")]
    for p in state.get("scrollables") or ():
        more = [w for w, k in (("more below", "below"), ("more above", "above")) if p.get(k)]
        if more:
            out.append(f"PANEL [{p['id']}] {quote(p['label'], 60)} scrolls ({', '.join(more)}): "
                       "app_scroll with its id")
    gone = left + int(state.get("omitted") or 0)
    if gone:
        out.append(f"... {gone} more controls left out (off screen or in large parts of the window): "
                   "click a part's row to list it, or app_scroll")
    if not out:
        out.append("(no controls UI Automation can name: `look` at the window, then app_click_at)")
    return out


def header(state: dict, app: str, others: int = 0) -> list[str]:
    head = f"WINDOW {quote(state.get('title') or '', 120)} ({app or 'unknown app'})"
    more = []
    if state.get("busy"):
        more.append("still working")
    if state.get("loading") and not state.get("busy"):
        # FF-020: the settle's cap ended the wait while the window still seemed to be loading.
        more.append(f"may still be loading ({state['loading']}): read it again before acting on it")
    if others:
        more.append(f"{others} other window{'s' if others > 1 else ''} open: app_list")
    out = [head + (" | " + ", ".join(more) if more else "")]
    for what in state.get("kept_local") or ():
        out.append(f"Not read, kept on this PC: {what}.")
    return out


def body_text(state: dict) -> str:
    """The window's text without its title lines and without lines that only repeat a
    control's label."""
    labels = {c.get("label") for c in state.get("controls") or ()}
    lines = [l for l in (state.get("text") or "").split("\n")
             if l.strip() and not l.startswith("[window] ") and l.strip() not in labels]
    return clean("\n".join(lines))


def field_texts(state: dict, cap: int) -> list[str]:
    """What long fields hold (a document's text), whole up to `cap`: the line says only the start."""
    out = []
    for c in state.get("controls") or ():
        value = c.get("value") or ""
        if c["kind"] == "fill" and not c.get("secret") and len(value) > limits.get(None, "apps.value_chars"):
            body = clean(value.replace("\r\n", "\n").replace("\r", "\n"))
            if cap and len(body) > cap:
                body = body[:cap].rstrip() + f"\n[cut at {cap:,} of {len(value):,} characters]"
            out.append(f"FIELD [{c['sid']}] {quote(c.get('label') or '', 60)} holds:\n{body}")
    return out


# ------------------------------------------------------------------ look (marks on a picture)

def mark_box(box, origin, size, cap: float = 0.9):
    """A control's screen box as a window-relative box clipped to the picture, or None when it has
    none worth a mark: no box, off the picture, under 4 px, or (a container) over `cap` of it."""
    if not box or len(box) != 4:
        return None
    try:
        left, top, right, bottom = (int(v) for v in box)
    except (TypeError, ValueError):
        return None
    left, right = left - origin[0], right - origin[0]
    top, bottom = top - origin[1], bottom - origin[1]
    left, top = max(left, 0), max(top, 0)
    right, bottom = min(right, size[0]), min(bottom, size[1])
    if right - left < 4 or bottom - top < 4:
        return None
    if (right - left) * (bottom - top) > cap * size[0] * size[1]:
        return None
    return (left, top, right, bottom)


def markable(c: dict) -> bool:
    """May this control carry a mark? Not a part-row, an off-screen or a covered control."""
    return not (c.get("opens") or c.get("where") == "off screen" or c.get("covered_by"))


def _words(text: str) -> str:
    return " ".join(re.findall(r"[\w']+", (text or "").lower()))


def ocr_in_marks(marks: list[tuple], ocr: list[tuple]) -> tuple[dict, list[str]]:
    """OCR text by mark: ({sid: its words}, the words inside no mark). `marks` is [(sid, box)],
    `ocr` is [(text, box)], all window-relative. A piece of text belongs to the first mark whose
    box holds its centre."""
    inside: dict[int, list[str]] = {}
    loose: list[str] = []
    for text, (l, t, r, b) in ocr:
        cx, cy = (l + r) / 2, (t + b) / 2
        home = next((sid for sid, (L, T, R, B) in marks if L <= cx <= R and T <= cy <= B), None)
        if home is None:
            loose.append(text)
        else:
            inside.setdefault(home, []).append(text)
    return {sid: " ".join(v) for sid, v in inside.items()}, loose


def look_text(controls: dict, marked: list[int], ocr_text: dict | None, loose: list[str] | None,
              picture: str) -> list[str]:
    """The lines after the controls of a look: what the picture is, and for a driver with no
    picture the OCR text of each mark and the words outside every mark."""
    lines = [picture]
    gap = [s for s in controls if s not in marked]
    if gap and len(gap) <= 12:
        lines.append("No mark (no box on screen, off screen or covered): " +
                     ", ".join(f"[{s}]" for s in gap))
    elif gap:
        lines.append(f"No mark on {len(gap)} controls (no box on screen, off screen or covered).")
    if ocr_text is not None:
        cap = limits.get(None, "apps.text_both")
        rows = []
        for sid in marked:
            said = ocr_text.get(sid)
            label = (controls[sid].get("label") or "")
            if said and _words(said) != _words(label):
                rows.append(f"[{sid}] {quote(said, 80)}")
        lines.append("MARK TEXT (OCR of what each numbered control shows)" + (":" if rows else ": none beyond the labels"))
        lines += rows[:60]
        if loose:
            body = clean(" | ".join(loose))
            if cap and len(body) > cap:
                body = body[:cap].rstrip() + f" [cut at {cap:,}]"
            lines += ["SEEN OUTSIDE ANY MARK (OCR): " + body]
    return lines


def compact(state: dict, mode: str = "both", app: str = "", others: int = 0,
            limit: int | None = None) -> str:
    out = header(state, app, others)
    if mode in ("controls", "both"):
        out += control_lines(state, limit)
    if mode in ("text", "both"):
        cap = limits.get(None, "apps.text_only" if mode == "text" else "apps.text_both")
        body = body_text(state)
        if cap and len(body) > cap:
            body = body[:cap].rstrip() + f"\n[cut at {cap:,} of {len(body):,} characters]"
        out += ["TEXT", body or "(no other text)"]
        out += field_texts(state, limits.get(None, "apps.field_text") if mode == "both" else cap)
    return "\n".join(out)
