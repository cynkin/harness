"""Text on the screen that UI Automation does not name, read by Windows' own OCR.

cua's driver reads "visual regions" for what no accessibility tree has, and
typesafe-computer-use merges Windows.Media.Ocr with the tree into one list.
cuse does the same where the tree is blank (agent/native/window.py): a tree, a
list or a whole window with nothing named, and a button with no name. Each
piece of text becomes a row with its box, and a click on it goes to the box's
centre, with no model asked. OCR takes about 0.2 s for a whole screen; the
vision model is left for regions with no text in them at all.

It needs the `winocr` package and Windows' English OCR pack (Settings, Time &
language, Language, English, Optional features). Without either, `items` finds
nothing and the vision model reads the region as before.
"""
import re
from concurrent.futures import ThreadPoolExecutor

LANG = "en"
# Words further apart than this many times the line's height are two items:
# a toolbar's "File  Edit  View" is read as one line.
ITEM_GAP = 1.5
WORD = re.compile(r"[A-Za-z0-9]")

_broken = False


def _read(image):
    """winocr's lines, [] when OCR is unavailable.

    On a thread of its own: winocr runs its own event loop, which cannot start
    inside the engine's (a live test read nothing at all).
    """
    global _broken
    if _broken:
        return []
    try:
        import winocr
    except ImportError:
        _broken = True              # not asked again
        return []
    try:
        return _worker.submit(winocr.recognize_pil_sync, image.convert("RGB"), LANG).result(10)["lines"]
    except Exception:
        return []                   # no language pack, or this image: the vision model reads it


_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")


def items(image, origin=(0, 0)):
    """[(text, (left, top, right, bottom))] for each piece of text in `image`,
    top to bottom, in screen coordinates when `origin` is where it was grabbed.

    Read as grabbed: upscaled, a tree's expand box was read as part of its
    label ("@Archive")."""
    found = []
    for line in _read(image):
        words = [(w["text"], w["bounding_rect"]) for w in line.get("words", [])]
        for group in _split(words):
            text = " ".join(t for t, _ in group).strip()
            if len(text) < 2 or not WORD.search(text):
                continue            # a close button's "x", an icon read as a letter
            left = min(r["x"] for _, r in group)
            top = min(r["y"] for _, r in group)
            right = max(r["x"] + r["width"] for _, r in group)
            bottom = max(r["y"] + r["height"] for _, r in group)
            found.append((text, tuple(round(v) + o for v, o in
                                      zip((left, top, right, bottom), origin * 2))))
    found.sort(key=lambda f: (f[1][1], f[1][0]))
    return found


def _split(words):
    """A line's words, in groups split where the gap between two is wide."""
    groups = []
    for text, r in sorted(words, key=lambda w: w[1]["x"]):
        last = groups[-1][-1][1] if groups else None
        if last and r["x"] - (last["x"] + last["width"]) <= ITEM_GAP * max(r["height"], last["height"]):
            groups[-1].append((text, r))
        else:
            groups.append([(text, r)])
    return groups


def inside(found, box):
    """The text of the items in `found` whose centre is in `box`, in reading order."""
    left, top, right, bottom = box
    return " ".join(text for text, (l, t, r, b) in found
                    if left <= (l + r) / 2 < right and top <= (t + b) / 2 < bottom)


# typesafe's changed-tile cache, as bands: a window is read in horizontal bands
# that overlap by more than a line, and a band whose pixels have not changed is
# not read again. A line belongs to the one band whose own part holds its
# middle, so a line cut by one band's edge is read whole by the next.
BAND = 240
OVERLAP = 48


def bands(image, origin=(0, 0), cache=None):
    """`items` for the whole image, a band at a time; `cache` ({} kept by the
    caller between reads) keeps each band's pixels and what was read in it.
    Returns (items, how many bands were read, how many were reused)."""
    cache = {} if cache is None else cache
    width, height = image.size
    found, read, reused = [], 0, 0
    tops = list(range(0, max(1, height - OVERLAP), BAND - OVERLAP)) or [0]
    for n, top in enumerate(tops):
        bottom = min(height, top + BAND)
        band = image.crop((0, top, width, bottom))
        key = band.resize((64, max(1, (bottom - top) // 8))).tobytes()
        if top in cache and cache[top][0] == key:
            got = cache[top][1]
            reused += 1
        else:
            got = items(band, origin=(origin[0], origin[1] + top))
            cache[top] = (key, got)
            read += 1
        own_top = top + (OVERLAP // 2 if n else 0)
        own_bottom = bottom - (OVERLAP // 2 if n < len(tops) - 1 else 0)
        for text, box in got:
            middle = (box[1] + box[3]) / 2 - origin[1]
            if own_top <= middle < own_bottom:
                found.append((text, box))
    for top in [t for t in cache if t not in tops]:
        del cache[top]                  # the window got shorter
    found.sort(key=lambda f: (f[1][1], f[1][0]))
    return found, read, reused
