"""Text on the screen that UI Automation does not name, read by Windows' own OCR.

cua's driver reads "visual regions" for what no accessibility tree has, and
typesafe-computer-use merges Windows.Media.Ocr with the tree into one list.
cuse does the same where the tree is blank (agent/native/window.py): a tree, a
list or a whole window with nothing named, and a button with no name. Each
piece of text becomes a row with its box, and a click on it goes to the box's
centre, with no model asked. OCR takes about 0.2 s for a whole screen; the
vision model is left for regions with no text in them at all.

On Windows it needs the `winocr` package and Windows' English OCR pack (Settings,
Time & language, Language, English, Optional features). On Linux it uses RapidOCR (`pip install cuse[ocr]`) or else Tesseract on PATH
(docs/designs/linux.md, 5d). With no engine, `items` finds nothing and the vision
model reads the region as before.
"""
import math
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

LANG = "en"
# Words further apart than this many times the line's height are two items:
# a toolbar's "File  Edit  View" is read as one line.
ITEM_GAP = 1.5
WORD = re.compile(r"[A-Za-z0-9]")

# Which engine reads (docs/designs/linux.md, 5d): "auto" tries them in ENGINES' order; "off" reads
# nothing. CUSE_OCR in the environment chooses one, as `[screen] ocr` in cuse.toml will.
ENGINES = ("windows",) if sys.platform == "win32" else ("rapidocr", "tesseract")
CHOICE = os.environ.get("CUSE_OCR", "auto").strip().lower() or "auto"
if sys.platform == "win32" and CHOICE in ("rapidocr", "tesseract"):
    CHOICE = "auto"             # Linux only since internal notes D5: an old setting must not turn OCR off
_missing: set = set()           # engines that could not load: not tried again in this process
_rapid = None                   # RapidOCR's engine, its models loaded once


def _read(image):
    """The engine's lines, as Windows OCR gives them:
    [{"words": [{"text", "bounding_rect": {x, y, width, height}}]}]; [] when no engine can read.

    On a thread of its own: winocr runs its own event loop, which cannot start
    inside the engine's (a live test read nothing at all), and RapidOCR's models
    stay loaded on that one thread.
    """
    for name in (ENGINES if CHOICE == "auto" else (CHOICE,) if CHOICE in ENGINES else ()):
        if name in _missing:
            continue
        try:
            return _worker.submit(_READERS[name], image.convert("RGB")).result(30)
        except ImportError:
            _missing.add(name)          # not installed: the next engine
        except Exception:
            return []                   # this image, or no language pack: the vision model reads it
    return []


def engine() -> str:
    """The engine `_read` uses now, or "" (for cuse doctor)."""
    for name in (ENGINES if CHOICE == "auto" else (CHOICE,) if CHOICE in ENGINES else ()):
        if name in _missing:
            continue
        try:
            _LOADERS[name]()
            return name
        except ImportError:
            _missing.add(name)
        except Exception:
            continue
    return ""


def _word(text, left, top, right, bottom):
    return {"text": str(text), "bounding_rect": {"x": float(left), "y": float(top),
                                                 "width": float(right - left), "height": float(bottom - top)}}


# ---------------------------------------------------------------- Windows OCR

def _load_windows():
    if sys.platform != "win32":
        raise ImportError("Windows OCR is Windows-only")
    import winocr
    return winocr


SMALLEST = 40                   # pixels: in a picture less high or wide Windows finds no words, and does not say so
MARGIN = 20


def _read_windows(image):
    margin = MARGIN if min(image.size) < SMALLEST else 0
    if margin:
        from PIL import ImageOps
        image = ImageOps.expand(image, margin, image.getpixel((0, 0)))
    read = _load_windows().recognize_pil_sync(image, LANG)
    angle = read["text_angle"] or 0
    if not margin and not angle:
        return read["lines"]
    return [{"words": [{"text": w["text"], "bounding_rect": _drawn_at(w["bounding_rect"], angle, image.size, margin)}
                       for w in line["words"]]} for line in read["lines"]]


def _drawn_at(r, angle, size, margin):
    """Where the word at `r` is in the picture without its margin. Windows straightens tilted text (`angle` degrees clockwise,
    now and then also for straight text) about the middle of the picture before it reads, and gives the places in that one.
    The angles are small: the word's middle goes back to its place, its size stays."""
    sin, cos = math.sin(math.radians(angle)), math.cos(math.radians(angle))
    x, y = r["x"] + (r["width"] - size[0]) / 2, r["y"] + (r["height"] - size[1]) / 2     # its middle, from the picture's
    return {"x": r["x"] + x * cos - y * sin - x - margin, "y": r["y"] + x * sin + y * cos - y - margin,
            "width": r["width"], "height": r["height"]}


# ---------------------------------------------------------------- RapidOCR (PaddleOCR models, ONNX)

def _load_rapidocr():
    global _rapid
    if _rapid is None:
        import logging
        try:
            from rapidocr import RapidOCR
        except ImportError:
            raise ImportError("rapidocr is not installed") from None   # _read moves to the next engine
        logging.getLogger("RapidOCR").setLevel(logging.ERROR)   # it logs each model it loads
        _rapid = RapidOCR()
    return _rapid


def _read_rapidocr(image):
    import numpy as np
    out = _load_rapidocr()(np.asarray(image), return_word_box=True)
    return rapid_lines(getattr(out, "boxes", None), getattr(out, "txts", None),
                       getattr(out, "word_results", None))


def rapid_lines(boxes, txts, word_results=None):
    """RapidOCR's output as Windows OCR's lines. A line's box is four corner points; its words,
    when the engine gives them, are (text, score, corners). A line with no word boxes is one word."""
    lines = []
    for n, (corners, text) in enumerate(zip(boxes if boxes is not None else (), txts or ())):
        words = []
        for item in (word_results[n] if word_results is not None and n < len(word_results) else ()) or ():
            w_text, w_corners = item[0], item[-1]
            if w_text and str(w_text).strip() and w_corners is not None and len(w_corners):
                xs, ys = [float(p[0]) for p in w_corners], [float(p[1]) for p in w_corners]
                words.append(_word(str(w_text).strip(), min(xs), min(ys), max(xs), max(ys)))
        if not words:
            xs, ys = [float(p[0]) for p in corners], [float(p[1]) for p in corners]
            words = [_word(t, min(xs), min(ys), max(xs), max(ys)) for t in [str(text).strip()] if t]
        if words:
            lines.append({"words": words})
    return lines


# ---------------------------------------------------------------- Tesseract

UPSCALE = 2                     # Tesseract reads small UI fonts poorly at screen size


def _load_tesseract():
    try:
        import pytesseract
    except ImportError:
        raise ImportError("pytesseract is not installed") from None    # _read moves to the next engine
    pytesseract.get_tesseract_version()         # raises when the program is not on PATH
    return pytesseract


def _read_tesseract(image):
    from PIL import ImageOps, ImageStat
    tess = _load_tesseract()
    grey = image.convert("L")
    if ImageStat.Stat(grey).mean[0] < 110:      # light text on a dark theme: Tesseract wants dark on light
        grey = ImageOps.invert(grey)
    big = grey.resize((grey.width * UPSCALE, grey.height * UPSCALE))
    data = tess.image_to_data(big, lang="eng", output_type=tess.Output.DICT)
    return tesseract_lines(data, UPSCALE)


def tesseract_lines(data, scale=1):
    """pytesseract's image_to_data dict as Windows OCR's lines, boxes scaled back by `scale`."""
    lines: dict = {}
    for i, text in enumerate(data.get("text", ())):
        text = str(text or "").strip()
        try:
            confident = float(data["conf"][i]) >= 30
        except (TypeError, ValueError):
            confident = False
        if not text or not confident:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        left, top = data["left"][i] / scale, data["top"][i] / scale
        lines.setdefault(key, []).append(_word(text, left, top, left + data["width"][i] / scale,
                                               top + data["height"][i] / scale))
    return [{"words": words} for _, words in sorted(lines.items())]


_READERS = {"windows": _read_windows, "rapidocr": _read_rapidocr, "tesseract": _read_tesseract}
_LOADERS = {"windows": _load_windows, "rapidocr": _load_rapidocr, "tesseract": _load_tesseract}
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
