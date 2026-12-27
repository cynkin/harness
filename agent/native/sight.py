"""Seeing one window: capture it, find what could be clicked in it, mark it, check the point.

docs/designs/bridge.md, section 1 ("Seeing the screen"). The pieces the `screen` tools
(cuse/tools/screen.py) put together; nothing here asks a model or decides what to click.

- `capture(hwnd)`: the window only (PrintWindow, so whatever covers it is not in the picture),
  window-relative, with every field the system marks as a password blacked out before the
  image is returned. When the password check itself fails, the shot says so (`checked` False)
  and the caller sends no image anywhere. With [screen] passwords = "uncensored" the caller asks
  for neither (`censor` False): no search, nothing black, `censored` False.
- `candidates(...)`: regions worth a number: OCR boxes, accessibility boxes, and regions found
  by edges and contrast, merged and numbered in reading order. `draw_marks` draws the numbers.
- `to_screen(shot, point)`: a window-relative point to the screen, at the moment of the action;
  `Moved` when the window moved, changed size or changed monitor scale since the look.
- `under(x, y)` and `check_point(shot, x, y)`: the window under a point, and whether it is the
  one the shot was taken of. Anything else there (a dialog that appeared, another app, a system
  prompt) and nothing may be sent.
- `changed(before, after, box)`: look, act, look: did the region change?
- `structure_poor(...)`: is a window's structure too poor to drive it by its controls?
"""
from __future__ import annotations

import ctypes
import sys
import time
from collections import deque
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

GA_ROOT = 2


def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)


EDGE_CELL = 8               # the edge finder's grid, in pixels
EDGE_LEVEL = 40             # a cell is "busy" when its strongest edge is at least this (0..255)
DIFF_LEVEL = 24             # a pixel changed when its grey value moved by more than this
CHANGE_SHARE = 0.002        # ...and a region changed when more than this share of its pixels did
PALETTE = ("#d0021b", "#0050d0", "#008a3e", "#9013fe", "#c05800", "#007c89")


class Moved(Exception):
    """The window moved, changed size or changed scale since it was looked at: look again."""


@dataclass
class Shot:
    hwnd: int
    pid: int
    title: str
    rect: tuple                 # the window's screen rectangle when it was captured
    dpi: int                    # its monitor's DPI then (96 = 100 %)
    image: Image.Image          # the window only, window-relative, passwords blacked out
    blacked: list = field(default_factory=list)     # window-relative boxes blacked out
    checked: bool = True        # False: the password search failed; no image may leave the PC
    censored: bool = True       # False: the person chose uncensored pictures; password fields were not looked for
    covered: bool = False       # PrintWindow could not draw it: a crop of the screen, overlaps and all
    at: float = 0.0
    words: list | None = None   # its OCR items and shapes when the look read them too (control_sight.py), as
    shapes: list | None = None  # `ocr_regions` and `edge_regions` give them; None: not read yet
    since: tuple | None = None  # (did it change, the changed box or None) against the picture before an action, when control compared them


@dataclass
class Region:
    n: int
    box: tuple                  # window-relative (left, top, right, bottom)
    source: str                 # "uia" | "ocr" | "edge"
    text: str = ""              # its words (OCR) or its accessible name
    kind: str = ""              # the control type, for an accessibility box

    @property
    def centre(self) -> tuple:
        return ((self.box[0] + self.box[2]) // 2, (self.box[1] + self.box[3]) // 2)


# ------------------------------------------------------------------ the window

def _user32():
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.WindowFromPoint.restype = wintypes.HWND
    u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    u.GetAncestor.restype = wintypes.HWND
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetDpiForWindow.argtypes = [wintypes.HWND]
    return u


def _pid(hwnd) -> int:
    from ctypes import wintypes
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def _title(hwnd) -> str:
    n = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def dpi(hwnd) -> int:
    try:
        return int(_user32().GetDpiForWindow(hwnd)) or 96
    except Exception:
        return 96


def root(hwnd) -> int:
    return int(_user32().GetAncestor(hwnd, GA_ROOT) or 0) if hwnd else 0


def under(x: int, y: int) -> dict:
    """The top-level window under screen point (x, y): {"hwnd", "pid", "title"}; hwnd 0 for none."""
    from ctypes import wintypes
    u = _user32()
    hit = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    top = root(hit) if hit else 0
    return {"hwnd": top, "pid": _pid(top) if top else 0, "title": _title(top) if top else ""}


def check_point(shot: Shot, x: int, y: int, at=None) -> dict | None:
    """None when screen point (x, y) shows the window `shot` was taken of; otherwise what is
    there instead, {"hwnd", "pid", "title"}, and nothing may be sent. A dialog of the same app
    is another window too: the model is told it appeared, it is not clicked through."""
    found = (at or under)(x, y)
    if found.get("hwnd") and found["hwnd"] == shot.hwnd:
        return None
    return found


def foreground() -> int:
    return root(_user32().GetForegroundWindow() or 0)


# ------------------------------------------------------------------ passwords

TREE_ELEMENT, TREE_CHILDREN, TREE_SUBTREE = 1, 2, 7
ELEMENT_GONE = -2147220991      # UIA_E_ELEMENTNOTAVAILABLE


def _every_password(top, kids, asked: int, until: float) -> list[tuple] | None:
    """The boxes of the password fields in `top` and below; None when time ran out."""
    boxes, left = [], [top]
    while left:
        if time.monotonic() > until:
            return None
        e = left.pop()
        try:
            secret = e.GetCachedPropertyValue(asked) != False   # noqa: E712
        except Exception:
            secret = True                   # it does not tell: not taken for safe
        if secret:
            r = e.CachedBoundingRectangle
            if r.right > r.left and r.bottom > r.top:
                boxes.append((r.left, r.top, r.right, r.bottom))
        found = kids(e)
        left += [found.GetElement(i) for i in range(found.Length)] if found else []
    return boxes


_no_whole: set = set()          # (window, its process) that refused the one request for everything, as Word does


def _password_fields(client, hwnd, until: float) -> list[tuple] | None:
    """The window's elements are read and each is looked at: in one request, and where that fails (Word) level by level,
    at once on later looks (the refusal alone took Word 0.12 s). Level by level reads every element too, so that a handle
    used again for another window costs time and misses nothing.
    UI Automation's own search for password fields can miss a part of such a window and say no error. None: a part
    could not be listed or time ran out, so there may be more."""
    import uiautomation as auto
    from _ctypes import COMError
    asked = auto.PropertyId.IsPasswordProperty

    def request(scope):
        r = client.CreateCacheRequest()
        r.AddProperty(asked)
        r.AddProperty(auto.PropertyId.BoundingRectangleProperty)
        r.TreeScope, r.TreeFilter = scope, client.RawViewCondition      # also what does not call itself a control
        return r
    window = (hwnd, _pid(hwnd))
    known = window in _no_whole
    if not known:
        try:
            return _every_password(client.ElementFromHandleBuildCache(hwnd, request(TREE_SUBTREE)), lambda e: e.GetCachedChildren(), asked, until)
        except COMError:
            _no_whole.add(window)
    level, every = request(TREE_ELEMENT), client.CreateTrueCondition()

    def kids(e):
        try:
            return e.FindAllBuildCache(TREE_CHILDREN, every, level)
        except COMError as why:
            if why.hresult == ELEMENT_GONE:
                return None                 # it went away meanwhile, and what was in it too
            raise
    try:
        boxes = _every_password(client.ElementFromHandleBuildCache(hwnd, level), kids, asked, until)
    except COMError:
        boxes = None
    if boxes is None and known:
        _no_whole.discard(window)       # no answer this way: the next look tries the one request again
    return boxes


def password_boxes(hwnd, wait: float | None = None) -> list[tuple] | None:
    """Screen boxes of the fields in window `hwnd` that UI Automation marks as passwords, or
    None when the search failed, took too long or could not see all of the window (then nothing captured may leave the PC).
    `wait` is sight.password_wait."""
    wait = _limit("sight.password_wait") if wait is None else wait
    if sys.platform != "win32":
        return []
    import threading
    out: dict = {}
    until = time.monotonic() + wait if wait is not None else float("inf")
    import ctypes
    # The search runs on its own thread, on the caller's desktop (cuse's own desktop, C2: a
    # thread not attached to it sees none of its windows, and the look would go unchecked).
    desk = ctypes.windll.user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())

    def search():
        try:
            if desk:
                ctypes.windll.user32.SetThreadDesktop(desk)
            import uiautomation as auto
            from uiautomation import uiautomation as u
            with auto.UIAutomationInitializerInThread():
                client = u._AutomationClient.instance().IUIAutomation
                out["boxes"] = _password_fields(client, hwnd, until)
        except Exception as e:                              # noqa: BLE001 - any failure is "unchecked"
            out["error"] = e
    worker = threading.Thread(target=search, daemon=True, name="sight-passwords")
    worker.start()
    worker.join(wait)
    return out.get("boxes")


def blackout(image: Image.Image, boxes, origin=(0, 0), pad: int = 4) -> list[tuple]:
    """Paint each screen box (shifted by `origin`, the image's top-left on the screen) black in
    `image`, in place. Returns the window-relative boxes painted."""
    draw = ImageDraw.Draw(image)
    done = []
    for left, top, right, bottom in boxes or ():
        box = (max(0, left - origin[0] - pad), max(0, top - origin[1] - pad),
               min(image.width, right - origin[0] + pad), min(image.height, bottom - origin[1] + pad))
        if box[2] > box[0] and box[3] > box[1]:
            draw.rectangle(box, fill="black")
            done.append(box)
    return done


# ------------------------------------------------------------------ capture

def capture(hwnd, extra_secret=(), steady: bool = True, censor: bool = True) -> Shot | None:
    """The window `hwnd` alone, window-relative, its password fields blacked out; None when it
    is gone, minimised or too small. `extra_secret`: more screen boxes to black out (a web
    page's own password inputs, found by the caller). `steady` False: one picture, which may be half drawn, for a caller that
    compares them itself. `censor` False: password fields are not looked for and stay as the window shows them."""
    from agent import primitives
    rect = primitives.window_rect(hwnd) if primitives._shown(hwnd) else None
    if rect is None:
        return None
    covered = False
    drawn = primitives.window_pixels(hwnd, steady=steady)
    if drawn is not None:
        image, rect = drawn[0].convert("RGB"), drawn[1]
    else:
        image = primitives.screen_crop(rect)
        covered = True
    secrets = password_boxes(hwnd) if censor else []
    checked = secrets is not None
    blacked = blackout(image, list(secrets or []) + list(extra_secret or ()), origin=rect[:2])
    return Shot(hwnd=int(hwnd), pid=_pid(hwnd), title=_title(hwnd), rect=tuple(rect), dpi=dpi(hwnd),
                image=image, blacked=blacked, checked=checked, censored=censor, covered=covered, at=time.monotonic())


def to_screen(shot: Shot, point, rect_now=None, dpi_now=None, mons=None) -> tuple:
    """Window-relative `point` of `shot` as a screen point, now. A window that only moved (to
    another place or another monitor, at another scale) has the point carried over on the virtual
    desktop (agent/native/coords.py, computer-use-next.md 6); Moved when it changed size, is gone,
    or the point is on no monitor now."""
    if rect_now is None:
        from agent import primitives
        rect_now = primitives.window_rect(shot.hwnd)
    if dpi_now is None:
        dpi_now = dpi(shot.hwnd)
    if rect_now is None:
        raise Moved("the window is gone or minimised")
    x, y = point
    if not (0 <= x < shot.image.width and 0 <= y < shot.image.height):
        raise ValueError(f"({x}, {y}) is outside the window, which is {shot.image.width} by {shot.image.height}")
    if tuple(rect_now) == tuple(shot.rect) and dpi_now == shot.dpi:
        return shot.rect[0] + int(x), shot.rect[1] + int(y)
    from . import coords
    try:
        return coords.moved_point((int(x), int(y)), shot.rect, shot.dpi, rect_now, dpi_now, mons)
    except coords.OffScreen as e:
        raise Moved(f"{e}; look again") from e


# ------------------------------------------------------------------ candidate regions

def ocr_regions(image: Image.Image) -> list[tuple]:
    """[(text, window-relative box)] for each piece of text OCR reads in `image`."""
    from . import ocr
    return ocr.items(image)


def uia_regions(hwnd, rect, limit: int = 300, depth: int = 14, root=None) -> list[tuple]:
    """[(name, kind, window-relative box)] of the controls UI Automation lists in the window
    that a person could click: named, enabled, on screen, inside the window. `root`: the window as
    control read it (control_tree.py), so that the app is not asked again."""
    from . import stop
    stop.refuse()
    import uiautomation as auto
    keep = {"ButtonControl", "CheckBoxControl", "ComboBoxControl", "EditControl", "HyperlinkControl",
            "ListItemControl", "MenuItemControl", "RadioButtonControl", "TabItemControl", "TreeItemControl",
            "SliderControl", "SplitButtonControl", "DataItemControl", "ImageControl", "TextControl"}
    out, todo = [], deque([(auto.ControlFromHandle(hwnd) if root is None else root, 0)])
    seen = 0
    while todo and seen < limit * 4 and len(out) < limit:
        element, level = todo.popleft()
        seen += 1
        stop.often()
        try:
            children = element.GetChildren() if level < depth else []
        except Exception:
            children = []
        for c in children:
            todo.append((c, level + 1))
            try:
                if c.ControlTypeName not in keep or c.IsOffscreen:
                    continue
                r = c.BoundingRectangle
                box = (r.left - rect[0], r.top - rect[1], r.right - rect[0], r.bottom - rect[1])
            except Exception:
                continue
            if box[2] - box[0] < 4 or box[3] - box[1] < 4 or box[0] < 0 or box[1] < 0 \
                    or box[2] > rect[2] - rect[0] or box[3] > rect[3] - rect[1]:
                continue
            out.append(((c.Name or "").strip()[:80], c.ControlTypeName.removesuffix("Control"), box))
    return out


def edge_regions(image: Image.Image, cell: int = EDGE_CELL, level: int = EDGE_LEVEL,
                 limit: int = 80) -> list[tuple]:
    """Window-relative boxes of things drawn in `image`, found by edges and contrast, with no
    model: the image is cut into cells; a cell whose strongest edge passes `level` is busy;
    busy cells that touch are one region. Regions that are a speck or cover most of the
    window (its frame, a whole panel) are left out."""
    import numpy as np
    grey = np.asarray(image.convert("L"), dtype=np.int16)
    h, w = grey.shape
    if h < cell * 2 or w < cell * 2:
        return []
    edge = np.zeros_like(grey)
    edge[:, 1:] = np.abs(np.diff(grey, axis=1))
    edge[1:, :] = np.maximum(edge[1:, :], np.abs(np.diff(grey, axis=0)))
    rows, cols = h // cell, w // cell
    cells = edge[:rows * cell, :cols * cell].reshape(rows, cell, cols, cell).max(axis=(1, 3)) >= level
    seen = np.zeros_like(cells, dtype=bool)
    boxes = []
    for r0 in range(rows):
        for c0 in range(cols):
            if not cells[r0, c0] or seen[r0, c0]:
                continue
            todo, top, left, bottom, right = deque([(r0, c0)]), r0, c0, r0, c0
            seen[r0, c0] = True
            while todo:
                r, c = todo.popleft()
                top, left, bottom, right = min(top, r), min(left, c), max(bottom, r), max(right, c)
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < rows and 0 <= nc < cols and cells[nr, nc] and not seen[nr, nc]:
                        seen[nr, nc] = True
                        todo.append((nr, nc))
            box = (left * cell, top * cell, (right + 1) * cell, (bottom + 1) * cell)
            bw, bh = box[2] - box[0], box[3] - box[1]
            if bw < 2 * cell and bh < 2 * cell:
                continue                            # a speck
            if bw * bh > 0.25 * w * h:
                continue                            # the frame or a whole panel
            boxes.append(box)
    boxes.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
    return boxes[:limit]


def _iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def _inside(small, big) -> bool:
    return small[0] >= big[0] and small[1] >= big[1] and small[2] <= big[2] and small[3] <= big[3]


def _mostly_in(small, big, share: float = 0.6) -> bool:
    """Is at least `share` of `small` inside `big`? (An edge region of a word's letters sticks out
    of the word's OCR box by up to a grid cell.)"""
    x0, y0, x1, y1 = max(small[0], big[0]), max(small[1], big[1]), min(small[2], big[2]), min(small[3], big[3])
    area = (small[2] - small[0]) * (small[3] - small[1])
    return area > 0 and max(0, x1 - x0) * max(0, y1 - y0) >= share * area


def candidates(ocr=(), uia=(), edges=(), limit: int | None = None) -> list[Region]:
    """The regions worth a number, merged: accessibility boxes first (they have a name and a
    kind), then OCR boxes that do not repeat one, then edge regions that hold no OCR text and
    repeat nothing. Numbered from 1 in reading order (top to bottom, then left to right).
    At most `limit` (sight.max_marks)."""
    limit = _limit("sight.max_marks") if limit is None else limit
    picked: list[Region] = []

    def clashes(box, against) -> bool:
        return any(_iou(box, r.box) > 0.5 for r in against)

    for name, kind, box in uia:
        if not clashes(box, picked):
            picked.append(Region(0, tuple(box), "uia", name, kind))
    for text, box in ocr:
        same = [r for r in picked if r.source == "uia" and (_iou(box, r.box) > 0.5 or _inside(box, r.box))
                and (not r.text or text.lower() in r.text.lower() or r.text.lower() in text.lower())]
        if same:
            for r in same:
                r.text = r.text or text
            continue
        picked.append(Region(0, tuple(box), "ocr", text))
    texts = [r.box for r in picked if r.source == "ocr"]
    for box in edges:
        if clashes(box, picked) or any(_inside(t, box) for t in texts) or any(_mostly_in(box, r.box) for r in picked):
            continue
        picked.append(Region(0, tuple(box), "edge"))
    # Reading order by row band: boxes whose middles are within half a line count as one row.
    picked.sort(key=lambda r: ((r.box[1] + r.box[3]) // 2 // 16, r.box[0]))
    picked = picked[:limit]
    for n, r in enumerate(picked, 1):
        r.n = n
    return picked


def draw_marks(image: Image.Image, regions) -> Image.Image:
    """A copy of `image` with each region outlined and its number in a filled tag, inside the
    box's top-left corner so neighbours' tags do not cover each other."""
    marked = image.convert("RGB").copy()
    d = ImageDraw.Draw(marked)
    for r in regions:
        colour = PALETTE[r.n % len(PALETTE)]
        left, top, right, bottom = r.box
        d.rectangle([left, top, right - 1, bottom - 1], outline=colour, width=2)
        label = str(r.n)
        tw, th = 8 * len(label) + 8, 16
        lx, ly = min(max(left, 0), marked.width - tw), min(max(top, 0), marked.height - th)
        d.rectangle([lx, ly, lx + tw, ly + th], fill=colour)
        d.text((lx + 4, ly + 2), label, fill="white")
    return marked


def label_near(region: Region, texts, reach: float = 2.0) -> str:
    """The nearest piece of text to a region that has none, within `reach` times the larger of
    the two heights from its edge: the word a person would call an unlabelled shape by."""
    best, found = None, ""
    for r in texts:
        if not r.text or r is region:
            continue
        h = max(region.box[3] - region.box[1], r.box[3] - r.box[1], 12)
        dx = max(0, r.box[0] - region.box[2], region.box[0] - r.box[2])
        dy = max(0, r.box[1] - region.box[3], region.box[1] - r.box[3])
        d = (dx * dx + dy * dy) ** 0.5
        if d <= reach * h and (best is None or d < best):
            best, found = d, r.text
    return found


def listing(regions, everything=None) -> str:
    """The numbered regions as text, sent with the marked picture. A region with no text of its
    own is named by the text next to it, from `everything` (the regions it was picked from)."""
    lines = []
    for r in regions:
        by = label_near(r, everything or regions) if not r.text else ""
        what = f'"{r.text[:60]}"' if r.text else (f'(no text, by "{by[:40]}")' if by else "(no text)")
        kind = f" [{r.kind}]" if r.kind else ""
        lines.append(f"{r.n}. {what}{kind} at {r.box[0]},{r.box[1]}, {r.box[2] - r.box[0]}x{r.box[3] - r.box[1]}")
    return "\n".join(lines)


# ------------------------------------------------------------------ look, act, look

def changed(before: Image.Image, after: Image.Image, box=None, level: int = DIFF_LEVEL,
            share: float = CHANGE_SHARE) -> bool:
    """Did `box` (window-relative; None for the whole image) change between the two images? A
    different size counts as changed (the window was resized or replaced)."""
    import numpy as np
    if before.size != after.size:
        return True
    if box is not None:
        box = (max(0, box[0]), max(0, box[1]), min(before.width, box[2]), min(before.height, box[3]))
        if box[2] <= box[0] or box[3] <= box[1]:
            return False
        before, after = before.crop(box), after.crop(box)
    a = np.asarray(before.convert("L"), dtype=np.int16)
    b = np.asarray(after.convert("L"), dtype=np.int16)
    moved = np.count_nonzero(np.abs(a - b) > level)
    return moved > max(1, share * a.size)


def changed_box(before: Image.Image, after: Image.Image, level: int = DIFF_LEVEL) -> tuple | None:
    """The box around every pixel that changed between the two images, or None."""
    import numpy as np
    if before.size != after.size:
        return (0, 0, after.width, after.height)
    a = np.asarray(before.convert("L"), dtype=np.int16)
    b = np.asarray(after.convert("L"), dtype=np.int16)
    ys, xs = np.nonzero(np.abs(a - b) > level)
    if not len(xs):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def grow(box, by: int, size) -> tuple:
    """`box` grown by `by` pixels on each side, inside an image of `size`."""
    return (max(0, box[0] - by), max(0, box[1] - by), min(size[0], box[2] + by), min(size[1], box[3] + by))


# ------------------------------------------------------------------ poor structure

def structure_poor(width: int, height: int, actionable: int, ocr_items: int, canvas_share: float = 0.0,
                   screen=(1920, 1080)) -> bool:
    """Is a window's structure too poor to drive it by its controls (bridge.md 1)? Decided by
    code, never by a list of apps: a large window (at least a quarter of the screen) with fewer
    than five actionable controls while OCR finds text, or a canvas or image covering more than
    half the viewport."""
    if canvas_share > 0.5:
        return True
    large = width * height >= 0.25 * screen[0] * screen[1]
    return large and actionable < 5 and ocr_items > 0
