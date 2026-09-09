"""Set-of-marks grounding: label the real controls, then let the VLM pick one.

Asking a VLM for a pixel coordinate is a regression problem, and an 8B model is
bad at it. Windows exposes the actual control tree through UI Automation, so we
can enumerate real elements, draw a numbered box over each, and ask the model to
choose a number instead. That turns grounding into classification, which is a far
easier question, and the coordinates come from the OS rather than the model.

Not every window cooperates — a canvas app or a remote desktop is one opaque
element — so callers fall back to pixel prediction when this returns nothing.

Chromium is the important special case. Chrome, Edge and Electron apps expose
only their window chrome until renderer accessibility is switched on, so a
browser tab looks like seven buttons and no page. Start the browser with
--force-renderer-accessibility to get the real tree. See the README.
"""
import uiautomation as auto
from PIL import ImageDraw

from . import config

# Control types worth clicking. Anything else is layout scaffolding.
CLICKABLE = {
    "ButtonControl", "CheckBoxControl", "ComboBoxControl", "EditControl",
    "HyperlinkControl", "ListItemControl", "MenuItemControl", "RadioButtonControl",
    "SplitButtonControl", "TabItemControl", "TreeItemControl", "ImageControl",
    "TextControl", "DocumentControl", "CustomControl",
}

_PALETTE = ["#ff3b30", "#34c759", "#0a84ff", "#ff9f0a", "#bf5af2", "#00c7be"]


class Element:
    __slots__ = ("index", "name", "kind", "rect")

    def __init__(self, index, name, kind, rect):
        self.index, self.name, self.kind, self.rect = index, name, kind, rect

    @property
    def center(self):
        left, top, right, bottom = self.rect
        return ((left + right) / 2, (top + bottom) / 2)

    def __repr__(self):
        return f"<{self.index}: {self.kind} {self.name!r} {self.rect}>"


def _usable(rect, screen_w, screen_h):
    """Drop elements that are offscreen, zero-area, or the size of the whole window."""
    left, top, right, bottom = rect
    w, h = right - left, bottom - top
    if w < config.MARK_MIN_SIZE or h < config.MARK_MIN_SIZE:
        return False
    if right <= 0 or bottom <= 0 or left >= screen_w or top >= screen_h:
        return False
    # A control covering nearly everything is a container, not a target.
    return (w * h) < (screen_w * screen_h * 0.9)


def enumerate_elements(screen_w, screen_h, limit=None, max_depth=None, root=None):
    """Walk a window and return clickable Elements, in reading order.

    Defaults to the foreground window. Pass `root` to inspect a specific one
    without stealing focus, which is how the debug script and tests use it.
    """
    limit = limit or config.MARK_LIMIT
    max_depth = max_depth or config.MARK_MAX_DEPTH

    if root is None:
        try:
            root = auto.GetForegroundControl()
        except Exception:
            return []
    if root is None:
        return []

    found, seen = [], set()
    saw_document = found_inside_document = False
    stack = [(root, 0, False)]
    while stack and len(found) < limit * 4:
        node, depth, in_document = stack.pop()
        if depth > max_depth:
            continue
        try:
            children = node.GetChildren()
        except Exception:
            continue
        for child in children:
            try:
                if child.IsOffscreen:
                    continue
                rect = child.BoundingRectangle
                box = (rect.left, rect.top, rect.right, rect.bottom)
                kind, name = child.ControlTypeName, (child.Name or "").strip()
            except Exception:
                continue

            if kind == "DocumentControl":
                saw_document = True
            stack.append((child, depth + 1, in_document or kind == "DocumentControl"))

            if kind not in CLICKABLE or not _usable(box, screen_w, screen_h):
                continue
            key = (box, name)
            if key in seen:
                continue
            seen.add(key)
            if in_document:
                found_inside_document = True
            found.append((box, name, kind))

    # A document that contains nothing clickable means the content area is opaque
    # to UIA — a browser with renderer accessibility off. What is left is window
    # chrome, so the model would be forced to choose a close button or the address
    # bar when asked for something on the page. That is worse than not using marks
    # at all, so give up and let the caller predict a pixel instead.
    if saw_document and not found_inside_document:
        return []

    # Reading order: top to bottom, then left to right. Keeps the numbering
    # intuitive, so "#3" tends to sit near "#2" on screen.
    found.sort(key=lambda e: (e[0][1], e[0][0]))
    return [Element(i + 1, name, kind, box)
            for i, (box, name, kind) in enumerate(found[:limit])]


def annotate(img, elements):
    """Draw a numbered box over each element. Returns a new image."""
    marked = img.copy()
    d = ImageDraw.Draw(marked)
    for el in elements:
        colour = _PALETTE[el.index % len(_PALETTE)]
        left, top, right, bottom = el.rect
        left, top = max(left, 0), max(top, 0)
        right, bottom = min(right, marked.width), min(bottom, marked.height)
        d.rectangle([left, top, right, bottom], outline=colour, width=3)

        # Keep the label inside its own box. Putting it above overlaps the
        # neighbouring label whenever controls are packed tightly, such as a
        # row of window buttons.
        label = str(el.index)
        tw, th = 9 * len(label) + 10, 20
        lx = min(left, marked.width - tw)
        ly = min(top, marked.height - th)
        d.rectangle([lx, ly, lx + tw, ly + th], fill=colour)
        d.text((lx + 5, ly + 4), label, fill="white")
    return marked


def describe_elements(elements):
    """A compact numbered list to send alongside the marked image."""
    lines = []
    for el in elements:
        name = el.name[:60] or "(no label)"
        lines.append(f"{el.index}. {name}  [{el.kind.replace('Control', '')}]")
    return "\n".join(lines)
