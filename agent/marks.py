"""Numbered boxes drawn on a picture of a window: app_read's `look` (cuse/tools/app.py)."""
from PIL import ImageDraw

_PALETTE = ["#ff3b30", "#34c759", "#0a84ff", "#ff9f0a", "#bf5af2", "#00c7be"]

# Top-level window classes of browsers: Chrome, Edge and Electron apps, and Firefox.
_BROWSER_CLASSES = ("Chrome_WidgetWin", "MozillaWindowClass")


class Element:
    __slots__ = ("index", "name", "kind", "rect")

    def __init__(self, index, name, kind, rect):
        self.index, self.name, self.kind, self.rect = index, name, kind, rect

    def __repr__(self):
        return f"<{self.index}: {self.kind} {self.name!r} {self.rect}>"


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
