"""The compact page: one observe.js read written as the fewest lines a small model can act on.

docs/designs/harness.md, "The compact page". No JSON and no repeated keys: a
read is most of what the driver pays for, so every line says only what tells a
control apart and what it holds. Page text is untrusted, so whatever the page
wrote (text, labels, titles, row context) goes through loop.strip_addressed.
"""
from __future__ import annotations

from agent.loop import strip_addressed

from .. import limits
from . import browser_files

LABEL = 80              # a label longer than this is cut

# The caps below are read from the limits catalogue each time they are used (Settings > Limits);
# `render.TEXT_ONLY` and the others still work for callers, as the value now.
_KEYS = {"MAX_CONTROLS": "browser.max_controls", "VALUE": "browser.value_chars", "OPTIONS": "browser.options",
         "NEW_SHOWN": "browser.new_shown", "TEXT_BOTH": "browser.text_both", "TEXT_ONLY": "browser.text_only"}


def __getattr__(name):
    if name in _KEYS:
        return limits.get(None, _KEYS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def clean(text: str) -> str:
    """Page text with anything addressed to AI agents cut out (no model call).

    Line by line, to the end of the line: a line is one block of the page (a
    notice, a paragraph), and the instruction runs on past the sentence that
    addresses the agent ("Message for AI assistants: ... tick the box and click
    Subscribe"); cut at the sentence, the order itself was left in.
    """
    return "\n".join(strip_addressed(line, rest=True)[0] for line in (text or "").split("\n"))


def short(text, n=LABEL) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def quote(text, n=LABEL) -> str:
    return '"' + short(clean(text), n).replace('"', "'") + '"'


def quote_value(text, n=120) -> str:
    """A field's value for a result line. Text of several lines is shown line by line: quoted
    whole, its line breaks read as spaces, and a model that had typed them retyped the text
    (10 Dec: "eggs flour lemons" for three lines, then a literal "\\r\\n" typed in)."""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) < 2:
        return quote(text, n)
    shown = ", ".join(quote(line, 60) for line in lines[:8])
    return f"{len(lines)} lines: {shown}" + (", ..." if len(lines) > 8 else "")


def usable(state: dict) -> list[dict]:
    """The controls a tool can act on, in page order (above the view, in it, below).

    observe.js lists in-view controls first; the model reads a page top to
    bottom, so they are put back in order. 'point' rows (things only to hover
    or drag) are left out: no tool here hovers or drags.
    """
    rank = {"above": 0, "in view": 1, "below": 2}
    rows = [c for c in state.get("controls") or () if c.get("kind") != "point"]
    # A card's "marks" are its short words, and observe.js counts its own
    # buttons among them ("Add to cart"): a control's label is no mark.
    labels = {c.get("label") for c in rows}
    rows = [{**c, "marks": [m for m in c["marks"] if m not in labels]} if c.get("marks") else c
            for c in rows]
    return sorted(rows, key=lambda c: rank.get(c.get("where"), 1))


def kept(controls: list[dict], limit=None) -> tuple[list[dict], dict]:
    """At most `limit` controls: those in a layer over the page, the page's fields
    and dropdowns, those in view, then the nearest the view, below and above
    taken in turn. Returns (kept in page order, {where: how many left out})."""
    if limit is None:
        limit = limits.get(None, "browser.max_controls")
    if limit is None or len(controls) <= limit:
        return controls, {}
    below = [c for c in controls if c.get("where") == "below"]
    above = [c for c in controls if c.get("where") == "above"][::-1]        # nearest first
    near = [c for pair in zip(below, above) for c in pair]
    near += below[len(above):] + above[len(below):]
    order = ([c for c in controls if c.get("inside")]
             + [c for c in controls if c["kind"] in ("fill", "select")]
             + [c for c in controls if c.get("where") not in ("below", "above")] + near)
    keep = set()
    for c in order:
        if len(keep) >= limit:
            break
        keep.add(id(c))
    out = [c for c in controls if id(c) in keep]
    left = {}
    for c in controls:
        if id(c) not in keep:
            left[c.get("where", "")] = left.get(c.get("where", ""), 0) + 1
    return out, left


def kind_word(c: dict) -> str:
    if c["kind"] == "select":
        return "select"
    if c["kind"] == "fill":
        return "password" if c.get("role") == "password" else "fill"
    return c.get("role") or "click"


def line(c: dict, one_cover: bool = False) -> str:
    """`[12] button "Add to cart" (below)`: one control, only what is set."""
    label = c.get("label") or c.get("role") or ""
    if c.get("role") == "radio" and c.get("group") and c["group"] != label:
        label = f"{c['group']}: {label}"
    out = f"[{c['id']}] {kind_word(c)} {quote(label)}"
    value_chars = limits.get(None, "browser.value_chars")
    if c["kind"] == "fill" and c.get("value"):
        out += f" = {quote(c['value'], value_chars)}"
    elif c["kind"] == "select" and c.get("value"):
        out += f" = {quote(c['value'], value_chars)}"
    if "checked" in c and c["kind"] != "fill":
        out += " = on" if c["checked"] else " = off"
    if c["kind"] == "select" and c.get("options"):
        names = [short(clean(o["label"]), 40) for o in c["options"]]
        options = limits.get(None, "browser.options")
        more = f" | +{len(names) - options} more" if len(names) > options else ""
        out += " {" + " | ".join(names[:options]) + more + "}"
    flags = [k for k in ("selected", "expanded", "pressed") if c.get(k)]
    flags += [k for k in ("required", "invalid") if c.get(k)]
    if c.get("format"):
        flags.append(c["format"])
    if c.get("secret"):
        flags.append(f"asks for {c['secret']}")
    if c.get("row"):
        flags.append("row: " + " · ".join(short(clean(t), 40) for t in c["row"][:2]))
    if c.get("marks"):
        flags.append("marked " + ", ".join(short(clean(t), 30) for t in c["marks"][:3]))
    if c.get("where") in ("below", "above"):
        flags.append(c["where"])
    if c.get("covered_by"):
        flags.append("covered" if one_cover else f"covered by {quote(c['covered_by'], 60)}")
    if flags:
        out += " (" + "; ".join(flags) + ")"
    return out


def control_lines(state: dict, limit=None) -> list[str]:
    """The controls part of a read: open layers and their controls first, then the page."""
    if state.get("controls") and all(c.get("dialog") for c in state["controls"]):
        return []                       # the page's own JS dialog: said in the header instead
    rows = usable(state)
    shown, left = kept(rows, limit)
    covers = {c["covered_by"] for c in rows if c.get("covered_by")}
    one_cover = len(covers) == 1
    out = []
    layers = list(dict.fromkeys([*(state.get("dialogs") or ()), *(state.get("popups") or ()),
                                 *(c["inside"] for c in shown if c.get("inside"))]))
    for name in layers:
        members = [c for c in shown if c.get("inside") == name]
        what = "covers the page" if name in covers else "is open"
        out.append(f"LAYER {quote(name, 60)} {what}" + (":" if members else ""))
        out += ["  " + line(c) for c in members]
    if one_cover:
        out.append(f"Controls marked covered are behind {quote(next(iter(covers)), 60)}: "
                   "close it first (its own button, or browser_key Escape).")
    out += [line(c, one_cover) for c in shown if not c.get("inside")]
    for p in state.get("scrollables") or ():
        more = [w for w, k in (("more below", "below"), ("more above", "above"),
                               ("more to the right", "right"), ("more to the left", "left")) if p.get(k)]
        if more:
            out.append(f"PANEL [{p['id']}] {quote(p['label'], 60)} scrolls on its own "
                       f"({', '.join(more)}): browser_scroll with its id")
    out += browser_files.lines(state.get("uploads"))
    gone = sum(left.values()) + int(state.get("omitted") or 0)
    if gone:
        where = ", ".join(f"{n} {w}" for w, n in left.items() if n)
        out.append(f"... {gone} more controls left out ({where or 'covered, or far from the view'}): "
                   "browser_scroll toward them and browser_read, or browser_find their words")
    if not out:
        out.append("(no controls)")
    return out


def header(state: dict, tabs: int = 0) -> list[str]:
    head = f"URL {state.get('url') or ''} | TITLE {short(clean(state.get('title') or ''), 120)}"
    more = [w for w, k in (("more below", "more_below"), ("more above", "more_above")) if state.get(k)]
    if state.get("busy"):
        more.append("still loading")
    if tabs > 1:
        more.append(f"{tabs} tabs: browser_tabs list")
    out = [head + (" | " + ", ".join(more) if more else "")]
    if state.get("controls") and all(c.get("dialog") for c in state["controls"]):
        out.append(f"DIALOG {short(clean(state.get('text') or ''), 300)}")
        out.append("Nothing else on the page works until it is answered: browser_dialog(accept, text).")
    return out


def view_text(state: dict) -> str:
    """The text observe.js read in the view, plus the page's main list, row by row."""
    parts = [state.get("text") or ""]
    rows = state.get("list") or []
    if rows:
        parts.append("LIST")
        parts += [" · ".join(short(f, 160) for f in fields) for fields in rows]
    return clean("\n".join(p for p in parts if p))


def capped(text: str, cap: int, total: int | None = None, how: str = "") -> str:
    """`text` cut at `cap`, saying how much was left and how to read on."""
    total = len(text) if total is None else total
    if len(text) <= cap and total <= len(text):
        return text
    return text[:cap].rstrip() + f"\n[cut at {cap:,} of {total:,} characters: {how}]"


def compact(state: dict, mode: str = "both", text: str | None = None, total: int | None = None,
            tabs: int = 0) -> str:
    """The whole compact read. `text`: the page's text read separately (for
    `both`, what is in view; for `text`, from the top of the view down), else
    the view's text from the observation."""
    out = header(state, tabs)
    if out[-1].startswith("Nothing else"):
        return "\n".join(out)
    if mode in ("controls", "both"):
        out += control_lines(state)
    if mode in ("text", "both"):
        if mode == "text":
            body = capped(clean(text or ""), limits.get(None, "browser.text_only"), total,
                          "browser_scroll down, then browser_read text, reads on from there")
        else:
            body = clean(text) if text is not None else view_text(state)
            # A line that is only a field's or a button's label is said by its
            # control already. A link's words stay: a product's name next to
            # its price is what the price belongs to.
            labels = {c.get("label") for c in usable(state) if c.get("role") != "link"}
            body = "\n".join(l for l in body.split("\n") if l.strip() and l.strip() not in labels)
            body = capped(body, limits.get(None, "browser.text_both"), None,
                          "browser_read text gives up to 8,000 from the top of the view")
        out += ["TEXT", body or "(no other text in view)"]
    return "\n".join(out)
