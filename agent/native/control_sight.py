"""One look at a window through control, the C# program (internal notes, phase 5), and watching one.

control draws the window, paints its password fields black, reads its words and finds the shapes in it, and writes the pixels into
memory made here: nothing is packed or put on disk. What a region is called, which one is meant and whether a picture may leave the PC
stay cuse's (agent/native/sight.py, cuse/tools/screen.py).

`capture`, `settled` and `watch` answer None when control cannot do it (not running, too old, no picture, or the window moved or changed
size meanwhile): cuse's own code looks.
"""
from __future__ import annotations

import contextlib
import mmap
import threading
import time
import uuid
from dataclasses import dataclass

from PIL import Image

from . import control_tree, sight, stop

STOPPED = "stopped"


@contextlib.contextmanager
def _memory(size: tuple, image: Image.Image | None = None):
    """(name, memory) for a picture of this size, with `image` in it. Nobody else can know the name, and it is gone afterwards."""
    name = f"Local\\control-look-{uuid.uuid4().hex}"
    with mmap.mmap(-1, size[0] * size[1] * 4, tagname=name) as pixels:
        if image is not None:
            pixels[:] = image.convert("RGBA").tobytes("raw", "BGRA")
        yield name, pixels


def _rect(hwnd: int) -> tuple | None:
    from agent import primitives
    return primitives.window_rect(hwnd) if primitives._shown(hwnd) else None


def _size(rect: tuple) -> tuple:
    return rect[2] - rect[0], rect[3] - rect[1]


def _here(box, rect: tuple) -> tuple:
    return box[0] - rect[0], box[1] - rect[1], box[2] - rect[0], box[3] - rect[1]


def _shot(hwnd: int, data: dict, pixels, censor: bool = True, **more) -> sight.Shot:
    rect = tuple(data["box"])
    image = Image.frombytes("RGB", _size(rect), pixels, "raw", "BGRX")
    secrets = data.get("passwords") if censor else []
    # control has painted them already; the picture is not shown to anyone on its word alone.
    blacked = sight.blackout(image, secrets, origin=rect[:2], pad=0)
    return sight.Shot(hwnd=int(hwnd), pid=sight._pid(hwnd), title=sight._title(hwnd), rect=rect, dpi=data["dpi"], image=image,
                      blacked=blacked, checked=secrets is not None, censored=censor, at=time.monotonic(),
                      words=[(i["text"], _here(i["box"], rect)) for i in data["items"]] if "items" in data else None,
                      shapes=[_here(b, rect) for b in data["shapes"]] if "shapes" in data else None, **more)


def _uncensored(censor: bool) -> dict:
    """Said only when it is so: a control from before contract 0.71.0 does not know the word, and cuse then looks itself."""
    return {} if censor else {"censor": False}


def capture(hwnd: int, words: bool = True, censor: bool = True) -> sight.Shot | None:
    """Window `hwnd` as sight.capture gives it, with its words and shapes too unless `words` is False."""
    rect = _rect(hwnd)
    if rect is None:
        return None
    with _memory(_size(rect)) as (name, pixels):
        more = {} if words else {"text": False, "shapes": False}
        data, _ = control_tree._ask("look", window=control_tree._handle(hwnd), region=list(rect), pixels_to=name, **more, **_uncensored(censor))
        if data is None or tuple(data["box"]) != tuple(rect):
            return None
        return _shot(hwnd, data, pixels, censor)


def settled(before: sight.Shot, seconds: float, every: float, censor: bool = True) -> sight.Shot | None:
    """The window of `before` after an action: once it looks different and two pictures in a row agree, else after `seconds`. `since` says
    what changed; its words and shapes are read when something did."""
    rect = _rect(before.hwnd)
    if rect is None or _size(rect) != before.image.size:
        return None
    with _memory(before.image.size, before.image) as (was, _), _memory(before.image.size) as (name, pixels):
        data, _ = control_tree._ask("watch", window=control_tree._handle(before.hwnd), region=list(rect), until="settled", before_from=was,
                                    pixels_to=name, words=True, shapes=True, every_ms=_every(every), timeout_ms=max(1, int(seconds * 1000)), **_uncensored(censor))
        if data is None or data.get("resized"):
            return None
        box = data.get("changed_box")
        return _shot(before.hwnd, data, pixels, censor, since=(data["changed"], _here(box, data["box"]) if box else None))


def _every(seconds: float) -> int:
    return min(60000, max(15, int(seconds * 1000)))


@dataclass
class Watched:
    met: bool
    changed: bool
    frames: int
    resized: bool = False       # the window has another size now, or is partly off the screen: nothing was seen after that
    words: str = ""             # what it shows, for until "text"


def watch(hwnd: int, region: tuple, until: str, seconds: float, every: float, text: str = "", before: Image.Image | None = None,
          cancelled=lambda: False, censor: bool = True) -> tuple[Watched | None, str]:
    """The part `region` (screen pixels) of a window watched until "changed", "still" (for a second) or "text", or None and why not: control's
    error code, or STOPPED when `cancelled` said so. `before`: what "changed" counts against, instead of the first picture."""
    from cuse.control_client import ControlError
    if stop.without_control():
        return None, "not_running"
    got: list = []

    def ask():
        try:
            got.append(control_tree._ask("watch", line, **what))
        except stop.ControlStopped as e:        # raised where the caller is
            got.append(e)
    with _memory(before.size, before) if before is not None else contextlib.nullcontext((None, None)) as (was, _):
        what = {"window": control_tree._handle(hwnd), "region": list(region), "until": until, "every_ms": _every(every),
                "timeout_ms": max(1, int(seconds * 1000)), **({"text": text} if until == "text" else {}),
                **({"still_ms": 1000} if until == "still" else {}), **({"before_from": was} if was else {}), **_uncensored(censor)}
        try:
            line = control_tree.client().another()      # the other calls of the run go on meanwhile
        except ControlError as e:
            return None, e.code
        line.timeout = seconds + 30
        try:
            asking = threading.Thread(target=stop.carried(ask), daemon=True, name="control-watch")
            asking.start()
            while asking.is_alive():
                asking.join(0.05)
                if cancelled():
                    for _ in range(20):                 # it may not have connected yet
                        line.hang_up()
                        asking.join(0.05)
                        if not asking.is_alive():
                            break
                    return None, STOPPED
        finally:
            if not asking.is_alive():
                line.close()
    if got and isinstance(got[0], stop.ControlStopped):
        raise got[0]
    data, why = got[0] if got else (None, "bad_answer")
    if data is None:
        return None, why
    return Watched(data["met"], data["changed"], data["frames"], bool(data.get("resized")), " ".join(i["text"] for i in data.get("items") or ())), ""
