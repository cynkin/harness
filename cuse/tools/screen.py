"""screen_*: a window worked by looking at it (docs/designs/bridge.md, section 1).

For windows whose structure says little (canvas apps, custom-drawn windows, remote desktops):
the window is captured alone (agent/native/sight.py), and a target is found by the cheapest
route that works, moving down only when it must:

1. structure: a control UI Automation names with the target's words;
2. text: OCR of the window, a target named by its visible words, with no model call;
3. marks: candidate regions numbered on a copy of the picture; the `vision` role says which
   number (any model that sees images can: it answers a number, never a coordinate);
4. grounding: the `vision` role gives a point for a description no mark covers.

With `[screen] send = "never"`, a password field the check could not rule out, or no vision
model, only routes 1 and 2 run and no image leaves the PC.

Every action names its window (process id and title, from the look). Just before input the
window under the point is checked; another window there (a dialog that appeared, another app,
a system prompt) gets nothing, and the model is told what is there. After an action the region
is looked at again; no change is said plainly, and the same target is not clicked blind again.
"""
from __future__ import annotations

import base64
import io
import re
import sys
import time

from .. import limits
from ..types import Context, Tool, ToolResult
from . import app_press
from .registry import params, register
from .stopped import facts_unless_stopped, unless_stopped

# The caps are limits (Settings > Limits), read where used. `screen.ANSWER_TOKENS` and the others
# still answer, as the value now. SETTLE is the default of sight.settle: setting it here overrides.
_KEYS = {"MODEL_WIDTH": "sight.model_width", "LIST_MAX": "sight.list_max", "NEAR_WORDS": "gate.near_words",
         "ANSWER_TOKENS": "sight.answer_tokens", "PICK_TOKENS": "sight.pick_tokens", "UNSURE": "sight.unsure",
         "WATCH_MAX": "sight.watch_max", "WATCH_MIN_MS": "sight.watch_min_ms"}
SETTLE = limits.get_default("sight.settle")


def __getattr__(name):
    if name in _KEYS:
        return limits.get(None, _KEYS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
STOP = {"the", "a", "an", "button", "link", "tab", "icon", "field", "box", "on", "at", "in", "click", "press",
        "label", "labelled", "labeled", "named", "called", "text", "word", "words", "that", "says", "with",
        "of", "to", "item", "area", "region", "district", "menu", "option", "card", "control"}
ACTIONABLE = {"Button", "CheckBox", "ComboBox", "Edit", "Hyperlink", "ListItem", "MenuItem", "RadioButton",
              "TabItem", "TreeItem", "Slider", "SplitButton", "DataItem"}


# ------------------------------------------------------------------ state, window

def _st(ctx: Context) -> dict:
    s = ctx.state.setdefault("screen", {})
    s.setdefault("tried", {})           # (hwnd, target) -> boxes clicked that changed nothing
    s.setdefault("by_sight", {})        # hwnd -> True once the window is worked by sight
    s.setdefault("times", [])           # (route, seconds) per find, for the status file
    return s


def _turn(ctx: Context) -> ToolResult | None:
    """Whose turn is it at the mouse and keyboard (docs/designs/core-next.md, C1)? Called just
    before real input. Waits while the person has the PC; when they hand it back (the key), the
    action is not sent: what was looked at may have moved, so the model must look again.
    That wait is off unless `[desktop] handover = "on"`; while the person has the PC through the
    island, or no look came after their hand-back, the action is refused at once (island.md)."""
    from agent import primitives
    if getattr(ctx.config, "headless", None):
        return _refuse(f"nothing was sent: {primitives.HEADLESS_WHY}. app_* and browser_* tools work in the background.")
    try:
        primitives.check_interrupted()
    except primitives.Interrupted as e:
        return _refuse(f"nothing was sent: {e}.")
    desk = getattr(ctx.config, "desktop", None) or {}
    if desk.get("handover") != "on":
        return None
    from agent import presence
    h = presence.shared(str(desk.get("handover_key") or "alt+x"))
    began = time.monotonic()
    waited = h.paused or presence.hands()
    if not h.wait_turn(cancelled=ctx.cancel.is_set):
        return _refuse("nothing was sent: the run was stopped while the person had the PC.")
    if waited or h.handed_back_since(began):
        return _refuse("nothing was sent: the person was using the PC and has handed it back, so things may "
                       "have moved. Call screen_find again, then act.")
    presence.sent()
    return None


def _refuse(text: str) -> ToolResult:
    return ToolResult(text, ok=False, changed=False)


def available() -> bool:
    return sys.platform == "win32"


def _app():
    from . import app
    return app


def _browser_window(ctx: Context) -> int:
    page = ctx.state.get("browser")
    if page is None or not getattr(page, "visible", True) or not hasattr(page, "_window"):
        return 0
    try:
        return int(page._window() or 0)
    except Exception:
        return 0


def _pick_window(ctx: Context, n) -> tuple[int, ToolResult | None]:
    """The window to look at: app_list's number `n`, or for 0 the one in use: the screen tools'
    own, else the app window last used or the browser's window, whichever is in front."""
    app = _app()
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return 0, _refuse("window must be a number from app_list, or 0 for the window in use.")
    if n:
        return app._window_arg(ctx, n)
    shot = _st(ctx).get("shot")
    current = app._current(ctx)
    if shot is not None and app.DESKTOP.exists(shot.hwnd) and app.DESKTOP.pid(shot.hwnd) == shot.pid \
            and (not current or current == shot.hwnd):
        return shot.hwnd, None              # the app window used since is the one to look at instead
    found = [h for h in (app._current(ctx), _browser_window(ctx)) if h and app.DESKTOP.exists(h)]
    if not found:
        return 0, _refuse("No window is in use: call app_list and pass a window's number, or app_open or "
                          "browser_open one first.")
    if len(found) > 1:
        order = app.DESKTOP.top_windows()
        found.sort(key=lambda h: order.index(h) if h in order else len(order))
    return found[0], None


def _pointer_hidden(ctx: Context, hwnd: int):
    import contextlib
    if hwnd and hwnd == _browser_window(ctx):
        from .system import _pointer_hidden as hidden
        return hidden(ctx)
    return contextlib.nullcontext()


def _own() -> bool:
    from . import own_desktop
    return own_desktop.active()


def _on(fn, *args, **kw):
    """On cuse's own desktop every look runs on its thread (docs/designs/vision-click.md)."""
    from . import own_desktop
    return own_desktop.on(fn, *args, **kw)


def _by_control(ctx: Context) -> bool:
    """[desktop] looks = "control": the control program takes and reads the picture (internal notes, phase 5). Only with
    reads = "control", which also starts the one on cuse's own desktop; the person's cannot see that."""
    return _app()._who(ctx).looks


def censored(ctx: Context) -> bool:
    """[screen] passwords: password fields are found and blacked out in every picture, unless the person chose "uncensored"."""
    return str((getattr(getattr(ctx, "config", None), "screen", None) or {}).get("passwords")).lower() != "uncensored"


def _capture(ctx: Context, hwnd: int, words: bool = False, steady: bool = True):
    """The window's picture; `words`: read what is in it too, when control does it anyway (Shot.words, Shot.shapes). `steady`: see
    sight.capture; control's always is."""
    from agent.native import sight
    how = {} if censored(ctx) else {"censor": False}
    if _by_control(ctx):
        from agent.native import control_sight
        with _pointer_hidden(ctx, 0 if _own() else hwnd):
            shot = _on(control_sight.capture, hwnd, words, **how)
        if shot is not None:
            return shot
    if _own():
        shot = _on(sight.capture, hwnd, steady=steady, **how)
        # The screen-crop fallback would show the person's desktop, not this one: no picture instead.
        return None if shot is None or shot.covered else shot
    with _pointer_hidden(ctx, hwnd):
        return sight.capture(hwnd, steady=steady, **how)


def _where(shot) -> str:
    app = _app()
    return f"{app.quote(shot.title or '(no title)', 80)} ({app.DESKTOP.app_of(shot.hwnd) or 'app'}, process {shot.pid})"


# ------------------------------------------------------------------ the vision role

def sending(ctx: Context, shot=None) -> bool:
    """May a picture of this window go to the vision model? Not with [screen] send = "never",
    not when the password check could not run, not without a vision model."""
    cfg = ctx.config
    if str(((getattr(cfg, "screen", None) or {}).get("send") or "window")).lower() == "never":
        return False
    if shot is not None and not shot.checked:
        return False
    return bool(((getattr(cfg, "models", None) or {}).get("vision") or []))


def driver_may_see(ctx: Context, shot) -> bool:
    """May this picture go to the driver itself (computer-use-next.md 2)? Only to a driver that can
    see, never with [screen] send = "never", never when the password check could not run."""
    cfg = ctx.config
    if not ctx.state.get("driver_sees") or shot is None or not shot.checked:
        return False
    return str(((getattr(cfg, "screen", None) or {}).get("send") or "window")).lower() != "never"


def offer_image(ctx: Context, shot, data: dict) -> dict:
    """Keep the picture of `shot` for the driver: data["image_path"], data["surface"], and data["uncensored"] when its password
    fields are not blacked out."""
    if not driver_may_see(ctx, shot):
        return data
    try:
        import tempfile
        from pathlib import Path
        base = Path(getattr(getattr(ctx, "session", None), "dir", None) or tempfile.gettempdir())
        folder = base / "shots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{int(time.time() * 1000)}-{shot.hwnd}.png"
        shot.image.save(path)
        from ..gate import made_by_tool
        made_by_tool(ctx, path)
        data["image_path"] = str(path)
        if not getattr(shot, "censored", True):
            data["uncensored"] = True
        data["surface"] = f"window {shot.hwnd}"
    except Exception:
        pass
    return data


def _data_uri(image) -> str:
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def ask_vision(ctx: Context, image, prompt: str, json_reply: bool = False, max_tokens: int | None = None) -> str:
    """One question about one picture to the `vision` role's chain, read on its own (an empty
    role never falls back to the driver, which cannot see). Any provider of the chain."""
    from .. import llm
    if max_tokens is None:
        max_tokens = limits.get(ctx.config, "sight.answer_tokens")
    specs = list((getattr(ctx.config, "models", None) or {}).get("vision") or [])
    chain = llm.Chain([llm.Model(s, ctx.config) for s in specs], "vision")
    reply = chain.chat([{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": _data_uri(image)}}]}], max_tokens=max_tokens, thinking="off",
        json_mode=json_reply)
    return reply.content or ""


def _small(image):
    """The picture at most sight.model_width wide, and the factor from it back to the window."""
    width = limits.get(None, "sight.model_width")
    if image.width <= width:
        return image, 1.0
    k = image.width / width
    return image.resize((width, round(image.height / k))), k




def _pick_mark(ctx: Context, shot, regions, target: str):
    """Route 3: which numbered region is `target`? The Region, or None."""
    from agent.native import sight
    small, k = _small(shot.image)
    scaled = [sight.Region(r.n, tuple(round(v / k) for v in r.box), r.source, r.text, r.kind) for r in regions]
    marked = sight.draw_marks(small, scaled)
    raw = ask_vision(ctx, marked, (
        "Each numbered box marks a region of this window.\n" + sight.listing(regions)[:3000] +
        f"\n\nWhich number is: {target}?\nAnswer 0 unless one box is clearly it. "
        'Reply with only this JSON: {"index": <number>, "sure": <0 to 100>, "second": <the next most likely '
        'number, or 0>}.'), json_reply=True, max_tokens=limits.get(ctx.config, "sight.pick_tokens"))
    m = re.search(r'"index"\s*:\s*(\d+)', raw) or re.search(r"\d+", raw)
    n = int(m.group(1) if m and m.groups() else m.group(0)) if m else 0
    picked = next((r for r in regions if r.n == n), None) if n else None
    # Confidence (docs/designs/bridge.md, 5): an unsure choice with a rival is not acted on; the
    # two are shown and the model, or the person, picks. A reply without "sure" counts as sure,
    # so a model that cannot give a score behaves as before.
    sure = re.search(r'"sure"\s*:\s*(\d+)', raw)
    second = re.search(r'"second"\s*:\s*(\d+)', raw)
    rival = next((r for r in regions if second and r.n == int(second.group(1)) and r.n != n), None)
    _st(ctx)["last_pick"] = {"sure": int(sure.group(1)) if sure else None, "second": rival.n if rival else 0}
    if picked is not None and rival is not None and sure and int(sure.group(1)) < limits.get(ctx.config, "sight.unsure"):
        return picked, rival
    return picked, None


def _ground(ctx: Context, shot, target: str):
    """Route 4: a point for `target` from the grounding model, as a small window-relative box,
    or None. Pixels of the picture sent, or MAI-UI's 0..1000 grid when the picture is larger."""
    small, k = _small(shot.image)
    raw = ask_vision(ctx, small, (
        f"This picture is {small.width} by {small.height} pixels. Where is: {target}? "
        'Reply with only {"x": <int>, "y": <int>} for its centre, or {"x": -1, "y": -1} if it is not there.'),
        max_tokens=limits.get(ctx.config, "sight.pick_tokens"))
    try:
        from agent.vision import _extract_xy
        x, y = _extract_xy(raw)
    except Exception:
        return None
    if x < 0 or y < 0:
        return None
    # A grounding model that answers on a fixed grid (MAI-UI: 0..1000) says so in settings:
    # `[screen] grid = 1000`. Then every answer is on that grid, whatever the picture's size.
    # Without the setting the old guess stands: a grid only when the picture is larger than it.
    grid = (getattr(ctx.config, "screen", None) or {}).get("grid")
    if isinstance(grid, int) and grid > 0:
        if x > grid or y > grid:
            return None
        x, y = x / grid * small.width, y / grid * small.height
    elif x <= 1000 and y <= 1000 and (small.width > 1000 or small.height > 1000):
        x, y = x / 1000 * small.width, y / 1000 * small.height
    x, y = round(x * k), round(y * k)
    if not (0 <= x < shot.image.width and 0 <= y < shot.image.height):
        return None
    return (max(0, x - 6), max(0, y - 6), x + 6, y + 6)


def _checker(ctx: Context):
    """The run's checker (Jev first), else one made from settings once per run."""
    c = ((ctx.state or {}).get("family") or {}).get("checker")
    if c is not None and hasattr(c, "jev_ask"):
        return c
    s = _st(ctx)
    if "jev_checker" not in s:
        from .. import llm
        try:
            s["jev_checker"] = llm.checker(ctx.config)
        except Exception:
            s["jev_checker"] = None
    return s["jev_checker"]


def _jev_on(ctx: Context) -> bool:
    """Jev finds targets (speed-screen.md part 11): the switch is on and the checker has Jev."""
    if not limits.get(ctx.config, "sight.jev"):
        return False
    c = _checker(ctx)
    return bool(c is not None and getattr(c, "has_jev", lambda: False)())


def _jev_ask(ctx: Context, state: dict, questions: dict, images: dict | None = None) -> dict:
    return _checker(ctx).jev_ask(state, questions, images=images)


def _picture_may_leave(ctx: Context, shot) -> bool:
    """`sending` without the need for a vision model: [screen] send is not "never" and the
    password check ran."""
    if str(((getattr(ctx.config, "screen", None) or {}).get("send") or "window")).lower() == "never":
        return False
    return shot is not None and shot.checked


def _jev_list(ctx: Context, regions, target: str):
    """Jev picks `target` among the listed regions, no picture. (Region, p) or (None, p)."""
    from agent.native import sight
    regs = list(regions)[:limits.get(ctx.config, "sight.max_marks")]
    if not regs:
        return None, 0.0
    crit = {f"m{r.n}": f"region {r.n}" + (f': "{r.text[:80]}"' if r.text else f" ({r.source} {r.kind})".rstrip())
            for r in regs}
    crit["none"] = "none of these regions is it"
    ans = _jev_ask(ctx, {"window": sight.listing(regs)[:6000]}, {"q": {
        "type": "choice", "criteria": crit,
        "instructions": f"The window's regions are listed in `window`. Which one is: {target}?"}})
    key = ans["q"]["choice"]
    p = float((ans["q"].get("probabilities") or {}).get(key, 0))
    return next((r for r in regs if f"m{r.n}" == key), None), p


def _jev_box(ctx: Context, shot, target: str):
    """Jev's Box on the window's picture; on a window larger than Jev takes, again on a close-up
    around the first answer (its answer is in hundredths of the picture). (box, p) or (None, p)."""
    import uuid
    from agent import jev
    image = shot.image

    def ask(img):
        ref = str(uuid.uuid4())
        ans = _jev_ask(ctx, {"screen": ref}, {"q": {"type": "box", "instructions": f"Where in `screen` is: {target}?"}},
                       images={ref: img})
        b = ans["q"]["box"]
        return ((b["left"] + b["right"]) / 2 * img.width, (b["top"] + b["bottom"]) / 2 * img.height,
                (b["right"] - b["left"]) * img.width, (b["bottom"] - b["top"]) * img.height,
                float(ans["q"].get("confidence") or 0))
    x, y, w, h, p = ask(image)
    if max(image.width, image.height) > jev.IMAGE_MAX:
        side = max(300, min(image.width, image.height) // 3)
        left = int(min(max(0, x - side / 2), max(0, image.width - side)))
        top = int(min(max(0, y - side / 2), max(0, image.height - side)))
        crop = image.crop((left, top, min(image.width, left + side), min(image.height, top + side)))
        cx, cy, cw, ch, p2 = ask(crop)
        if p2 >= 0.3:
            x, y, w, h, p = left + cx, top + cy, cw, ch, p2
    half_w, half_h = max(4, min(w, 400) / 2), max(4, min(h, 400) / 2)
    box = (max(0, round(x - half_w)), max(0, round(y - half_h)),
           min(image.width, round(x + half_w)), min(image.height, round(y + half_h)))
    return box, p


def _jev_find(ctx: Context, shot, regions, target: str):
    """Steps 2-3 of part 11, asked at once (one waits only for the slower): the list's pick
    when sure, else Box's when sure. (Region, route) or (None, "")."""
    from concurrent.futures import ThreadPoolExecutor
    from agent.native import sight
    sure = float(limits.get(ctx.config, "sight.jev_sure"))
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cuse-jev-box")
    try:
        box_job = pool.submit(_jev_box, ctx, shot, target) if _picture_may_leave(ctx, shot) else None
        picked, p = _jev_list(ctx, regions, target)
        if picked is not None and p >= sure:
            return picked, "jev-list"           # Box's answer, if it comes, is not waited for
        if box_job is not None:
            box, p = box_job.result()
            if box is not None and p >= sure:
                return sight.Region(0, box, "jev", ""), "jev-box"
        return None, ""
    finally:
        pool.shutdown(wait=False)


# ------------------------------------------------------------------ looking

def _look(ctx: Context, hwnd: int) -> tuple[object, list, list, ToolResult | None]:
    """(shot, OCR items, accessibility boxes, refusal) for window `hwnd`, after the guard."""
    app = _app()
    if (r := app._guard(ctx, hwnd)):
        return None, [], [], r
    shot = _capture(ctx, hwnd, words=True)
    if shot is None:
        return None, [], [], _refuse("the window is minimised, hidden or too small to look at: restore it first.")
    from agent.native import sight, stop
    ocr = shot.words
    if ocr is None and getattr(ctx.config, "adaptive", {}).get("strategies"):
        import hashlib
        key = (hwnd, shot.rect, shot.image.mode, shot.image.size,
               hashlib.sha256(shot.image.tobytes()).digest())
        old, words = ctx.state.get("ocr_frame", (None, None))
        ocr = words if key == old else sight.ocr_regions(shot.image)
        ctx.state["ocr_frame"] = key, ocr
    elif ocr is None:
        ocr = sight.ocr_regions(shot.image)
    try:
        uia = _on(_controls, ctx, shot)
    except stop.ControlStopped:
        raise
    except Exception:
        uia = []
    return shot, ocr, uia, None


def _controls(ctx: Context, shot) -> list:
    """What UI Automation lists in the window: from control's read when control took the picture."""
    from agent.native import sight
    if shot.words is not None:
        from agent.native import control_tree
        root = control_tree.read(shot.hwnd).root
        if root is not None:
            return sight.uia_regions(shot.hwnd, shot.rect, root=root)
    return sight.uia_regions(shot.hwnd, shot.rect)


def _core(target: str) -> str:
    words = re.findall(r"[\w'&.-]+", target.lower())
    return " ".join(w for w in words if w not in STOP).strip()


def parse_target(target: str) -> tuple[str, object]:
    """("mark", n) | ("point", (x, y)) | ("exact", text) | ("words", text)."""
    t = (target or "").strip()
    m = re.fullmatch(r"@\s*(\d{1,5})\s*,\s*(\d{1,5})", t)
    if m:
        return "point", (int(m.group(1)), int(m.group(2)))
    m = re.fullmatch(r"(?:mark|number|#)?\s*(\d{1,3})", t, re.I)
    if m:
        return "mark", int(m.group(1))
    m = re.fullmatch(r"[\"“'](.+?)[\"”']", t)
    if m:
        return "exact", m.group(1).strip()
    return "words", t


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[\w'&.-]+", (text or "").lower()))


def match_text(regions, how: str, want: str) -> list:
    """Regions whose words are the target: equal first, then the target's words containing a
    region's whole text or the other way round (three letters at least)."""
    texts = [r for r in regions if r.text]
    if how == "exact":
        w = _norm(want)
        return [r for r in texts if _norm(r.text) == w] or [r for r in texts if w and w in _norm(r.text)]
    core = _core(want)
    if not core:
        return []
    equal = [r for r in texts if _norm(r.text) == core]
    if equal:
        return equal
    pattern = lambda s: re.compile(rf"(?<![\w]){re.escape(s)}(?![\w])")    # noqa: E731
    return [r for r in texts if len(_norm(r.text)) >= 3 and
            (pattern(_norm(r.text)).search(core) or pattern(core).search(_norm(r.text)))]


def _find(ctx: Context, hwnd: int, target: str, avoid=(), look=None) -> dict:
    """Look at `hwnd` and find `target`. {"shot", "regions", "found" (Region|None), "route",
    "many" (several equal matches), "refusal", "seconds", "poor"}. `look`: what `_look` gave, when it has looked already."""
    from agent.native import sight
    started = time.monotonic()
    shot, ocr, uia, r = look or _look(ctx, hwnd)
    if r:
        return {"refusal": r}
    shapes = sight.edge_regions(shot.image) if shot.shapes is None else shot.shapes
    regions = sight.candidates(ocr, uia, shapes)
    s = _st(ctx)
    actionable = sum(1 for _, kind, _ in uia if kind in ACTIONABLE)
    from agent import primitives
    poor = sight.structure_poor(shot.image.width, shot.image.height, actionable, len(ocr),
                                screen=(primitives.SCREEN_W, primitives.SCREEN_H))
    newly_poor = poor and not s["by_sight"].get(hwnd)
    if poor:
        s["by_sight"][hwnd] = True
    out = {"shot": shot, "regions": regions, "found": None, "route": "", "many": [], "poor": newly_poor,
           "counts": (actionable, len(ocr))}
    s.update(shot=shot, regions=regions, ocr=ocr, shapes=shapes, named=[(tuple(b), n) for n, _, b in uia if n], stale=False)
    if not target:
        out["seconds"] = time.monotonic() - started
        return out
    how, want = parse_target(target)
    usable = [x for x in regions if tuple(x.box) not in avoid]
    if how == "mark":
        out["refusal"] = _refuse("a mark number belongs to the last screen_find; name the target in words here.")
        return out
    hits = match_text([x for x in usable if x.source == "uia"], how, want)
    route = "structure"
    if not hits:
        hits, route = match_text([x for x in usable if x.source != "uia"], how, want), "text"
    hits = _shape_by_label(hits, regions, want) if how == "words" else hits
    # Part 11: a hit that only shares words with the ask is checked by Jev first, and a miss
    # goes to Jev before any vision model.
    partial = how == "words" and bool(hits) and all(_norm(h.text) != _core(want) for h in hits)
    jev_hit = None
    if how == "words" and (not hits or partial) and _jev_on(ctx):
        try:
            jev_hit, jev_route = _jev_find(ctx, shot, usable, want)
        except Exception as e:              # Jev unreachable: the other routes stand
            out["jev_error"] = f"{type(e).__name__}: {str(e)[:120]}"
    if jev_hit is None and not hits and look is None:
        # The picture may have been half drawn (issue 79): another one, and only when it differs all of it again.
        second = _look(ctx, hwnd)
        if second[3] is None and second[0].image.tobytes() != shot.image.tobytes():
            return {**(again := _find(ctx, hwnd, target, avoid, look=second)), "poor": newly_poor or again.get("poor", False)}
    if jev_hit is not None:
        out.update(found=jev_hit, route=jev_route)
    elif len(hits) == 1:
        out.update(found=hits[0], route=route)
    elif len(hits) > 1:
        out.update(many=hits, route=route)
    elif how == "words" and sending(ctx, shot):
        try:
            picked, rival = _pick_mark(ctx, shot, usable, want)
            if picked is not None and rival is not None:        # unsure: show both, click neither
                out.update(many=[picked, rival], route="marks", unsure=True)
            elif picked is not None:
                out.update(found=picked, route="marks")
            else:
                box = _ground(ctx, shot, want)
                if box is not None:
                    out.update(found=sight.Region(0, box, "grounding", ""), route="grounding")
        except Exception as e:              # the vision host is down: the text routes stand
            out["vision_error"] = f"{type(e).__name__}: {str(e)[:120]}"
    hit = out["found"]
    if hit is not None and any(b[0] <= hit.centre[0] < b[2] and b[1] <= hit.centre[1] < b[3] for b in avoid):
        out.update(found=None, route="")    # the place clicked before with no change: never blind again
    out["seconds"] = time.monotonic() - started
    s["times"].append((out["route"] or "none", round(out["seconds"], 2)))
    return out


HOW = ("a mark number is a target for screen_click, screen_drag and screen_scroll; a mark \"(no text, by X)\" "
       "is a drawn shape next to the text X")


def _listing(regions, limit: int | None = None) -> str:
    if limit is None:
        limit = limits.get(None, "sight.list_max")
    from agent.native import sight
    named = [r for r in regions if r.text]
    shown = sorted((named + [r for r in regions if not r.text])[:limit], key=lambda r: r.n)
    more = len(regions) - len(shown)
    return sight.listing(shown, regions) + (f"\n(+{more} more regions without text)" if more > 0 else "")


def _poor_line(found: dict) -> str:
    if not found.get("poor"):
        return ""
    a, w = found["counts"]
    return (f"This window's structure is poor ({a} actionable controls, {w} pieces of text read): it is "
            "worked by sight for the rest of the run.\n")


# ------------------------------------------------------------------ resolving a target for an action

def _resolve(ctx: Context, target: str, hwnd: int | None = None) -> tuple[object, object, str, ToolResult | None]:
    """(shot, Region, route, refusal) for an action's `target`, in the window in use."""
    s = _st(ctx)
    how, want = parse_target(target)
    if how == "mark":
        shot = s.get("shot")
        if shot is None or not s.get("regions"):
            return None, None, "", _refuse("there are no marks yet: call screen_find first.")
        region = next((r for r in s["regions"] if r.n == want), None)
        if s.get("stale"):
            stale_msg = "the window changed since the marks were made: call screen_find again."
            text = _norm(region.text) if region is not None else ""
            if not text:
                return None, None, "", _refuse(stale_msg)
            found = _find(ctx, shot.hwnd, "")       # the same look the tool would do
            if found.get("refusal"):
                return None, None, "", _refuse(stale_msg)
            same = [r for r in found["regions"] if _norm(r.text) == text]
            if len(same) != 1:
                return None, None, "", _refuse(stale_msg)
            if same[0].n != want:
                s["renumbered"] = f'mark {want} "{region.text}" is now {same[0].n}'
            return found["shot"], same[0], "mark", None
        if region is None:
            return None, None, "", _refuse(f"there is no mark {want} in the last screen_find.")
        return shot, region, "mark", None
    if how == "point":
        return _point_region(s, want)
    if hwnd is None:
        hwnd, r = _pick_window(ctx, 0)
        if r:
            return None, None, "", r
    tried = s["tried"].get((hwnd, _norm(target)), [])
    found = _find(ctx, hwnd, target, avoid=tuple(tried))
    if found.get("refusal"):
        return None, None, "", found["refusal"]
    if found["found"] is not None:
        return found["shot"], found["found"], found["route"], None
    if found["many"]:
        return None, None, "", _refuse(
            f"{len(found['many'])} places match {target!r}: pick one by its mark number.\n" + _listing(found["many"]))
    if tried:
        return None, None, "", _refuse(
            f"{target!r} was already clicked with no visible change, and no other place matches. Not clicked "
            "blind again: screen_read the window, or name the target another way.")
    return None, None, "", _refuse(f"nothing in the window matches {target!r}. What it shows:\n" +
                                   _listing(found["regions"]))


def _point_region(s: dict, point) -> tuple:
    """(shot, Region, route, refusal) for an exact point of the last look (point-click.md 1)."""
    from agent.native import sight
    shot = s.get("shot")
    if shot is None:
        return None, None, "", _refuse("a point needs a look first: call screen_find on the window.")
    x, y = point
    if not (0 <= x < shot.image.width and 0 <= y < shot.image.height):
        return None, None, "", _refuse(f"@{x},{y} is outside the window, which is "
                                       f"{shot.image.width} by {shot.image.height}")
    return shot, sight.Region(n=0, box=(x, y, x + 1, y + 1), source="point"), "point", None


def _screen_point(ctx: Context, shot, region) -> tuple[tuple | None, ToolResult | None]:
    """The region's centre on the screen now; a window that moved is looked at again by the
    caller (Moved is raised through)."""
    from agent.native import sight
    try:
        return _on(sight.to_screen, shot, region.centre), None
    except ValueError as e:
        return None, _refuse(str(e))


def _admin_note() -> str:
    """The administrator window in front, as a sentence to add to a refusal, else "" (issue 74)."""
    from agent import primitives
    note = primitives.admin_in_front_note()
    return f" {note[0].upper()}{note[1:]}." if note else ""


def _covered(shot, point) -> ToolResult | None:
    """Nothing is sent when another window is at the point."""
    from agent.native import sight
    other = _on(sight.check_point, shot, *point)
    if other is None:
        return None
    app = _app()
    if other.get("hwnd") and other.get("pid") != shot.pid:
        # speed-screen.md 16: a window of the same program in another process that this one owns (a popup
        # host, a flyout) is the app's own surface. Both are needed: a second copy of the program has the
        # same name and was not judged (open issue 71), and Windows' own sign-in and file dialogs are
        # owned by the window that asked. Any other window over the point is moved behind, as a person
        # would bring the window forward: the point is checked again after.
        name = app.DESKTOP.app_of(other["hwnd"])
        if name and name == app.DESKTOP.app_of(shot.hwnd) and app._belongs(other["hwnd"], shot.hwnd):
            return None
        if _front(shot.hwnd):
            other = _on(sight.check_point, shot, *point)
            if other is None:
                return None
    what = (f"{app.quote(other['title'] or '(no title)', 80)} ({app.DESKTOP.app_of(other['hwnd']) or 'another app'}, "
            f"process {other['pid']})") if other.get("hwnd") else "nothing (the edge of the screen)"
    same = other.get("pid") == shot.pid and other.get("hwnd")
    if not same and (note := _admin_note()):
        return _refuse(f"nothing was sent: at that point is {what}, not {_where(shot)}.{note}")
    return _refuse(f"nothing was sent: at that point is {what}, not {_where(shot)}"
                   + (" — a window of the same app that appeared, likely a dialog: read it (screen_read or app_read) "
                      "and answer it first." if same else ". Bring the right window forward or deal with that one first."))


def _front(hwnd: int) -> bool:
    """The window in front, for keys; True when it is."""
    from agent import primitives
    from agent.native import sight
    if sight.foreground() == hwnd:
        return True
    primitives.bring_forward(hwnd)
    return sight.foreground() == hwnd


def _point(p) -> dict:
    return {"x": round(p[0]), "y": round(p[1])}


def _by_hand(ctx: Context, shot, calls: list, points=(), whole: str = "") -> tuple[int, ToolResult | None]:
    """Real input sent through control, as one takeover ([desktop] acts = "control"): `calls` are (action, arguments), at `points`
    of the screen, or without them for the window in front. How many of them are done, and the refusal when it was stopped: then
    nothing is sent another way. The calls after the done ones are cuse's to send: control sent nothing of them and cannot.
    `whole`: the text the calls type, put in by one message instead where the field takes that (primitives.put_whole)."""
    if not calls or not _app()._who(ctx).hand:
        return 0, None
    from agent import primitives
    from agent.native import control_act, own, sight
    expect = {"window": f"0x{shot.hwnd:X}"}
    # Before the wait: the person may be moving the window. control moves the points with it (its C-230).
    frame = primitives._frame_rect(shot.hwnd) if points else None
    if frame:
        expect |= {"frame": list(frame), "dpi": sight.dpi(shot.hwnd)}
    primitives.wait_for_pause()             # control stops at the person's own input
    done, took_over = 0, False
    try:
        for action, what in calls:
            primitives.check_unlocked()
            primitives.check_turn()
            if primitives.stop_asked():
                raise primitives.FailSafeException("the emergency stop")
            for x, y in points:
                own.refuse_point(x, y)
            if not points:
                own.refuse_keys()
                if sight.foreground() != shot.hwnd:
                    return done, _refuse(f"stopped: {_where(shot)} is no longer in front, so "
                                         + ("the rest was not sent." if done else "nothing was sent.") + _admin_note())
                if whole and not done and primitives.put_whole(whole):
                    return len(calls), None
            took_over = True
            sent = control_act.real(action, expect=expect, **what)
            if sent.ok or (sent.unsure and points):     # a click that may have arrived: the look after it shows it
                done += 1
                continue
            if sent.by_cuse:
                return done, None
            arrived = sent.unsure or sent.detail.get("delivered", False) or done > 0
            why = "it is not known whether all of it arrived" if sent.unsure else \
                "another window is there now" if sent.detail.get("why") == "stale" else sent.detail.get("why") or sent.code
            if arrived:
                _st(ctx)["stale"] = True
            return done, _refuse(f"stopped: {why}. Look (screen_read) before sending any of it again." if arrived
                                 else f"nothing was sent: {why}.")
        return done, None
    finally:
        if took_over:
            control_act.release()           # before cuse sends anything itself: control would take that for the person's


def _settled(ctx: Context, before):
    """The window after an action, once it has settled (speed-screen.md part 2): captured every
    sight.poll seconds; done when two captures in a row agree and differ from `before`. While it
    still looks as it did before, it is given the whole sight.settle (a slow app may not have
    started drawing yet), which was the old fixed pause. None when it cannot be captured."""
    from agent.native import sight
    cap = SETTLE if SETTLE != limits.get_default("sight.settle") else limits.get(ctx.config, "sight.settle")
    poll = max(0.01, float(limits.get(ctx.config, "sight.poll")))
    st = _st(ctx) if isinstance(getattr(ctx, "state", None), dict) else {}
    st.pop("loading", None)
    if _by_control(ctx):
        from agent.native import control_sight
        with _pointer_hidden(ctx, 0 if _own() else before.hwnd):
            shot = _on(control_sight.settled, before, cap, poll, **({} if censored(ctx) else {"censor": False}))       # one call, with the words of the picture it ends with
        if shot is not None:
            return shot
    signals = bool(limits.get(ctx.config, "sight.settle_signals"))
    start, prev, turning, spot = time.monotonic(), None, 0, None
    while True:
        time.sleep(min(poll, max(0.0, cap - (time.monotonic() - start))) or 0.0)
        shot = _capture(ctx, before.hwnd, steady=False)     # two that agree are waited for here
        if shot is not None and prev is not None and signals:
            # Act or wait (internal notes, FF-020): a small square area that changed since the
            # last capture may be a spinner, so two captures agree only without one; changing at
            # the same place SPINNER_REPEATS captures in a row, it is one still turning.
            box = _small_square(sight.changed_box(prev.image, shot.image), shot.image.size)
            turning = turning + 1 if box and (spot is None or _overlap(box, spot)) else 0
            spot = box
        if shot is None or time.monotonic() - start >= cap:
            if shot is not None and turning >= SPINNER_REPEATS - 1:
                st["loading"] = True
            return shot
        if prev is not None and not _moved(prev.image, shot.image, signals) \
                and _moved(before.image, shot.image, signals) and not turning:
            return shot
        prev = shot


# FF-020: a changed box this thin (px) is a caret or a focus line, not the window moving; one this
# small and square, changing at the same place in SPINNER_REPEATS captures in a row, is a spinner.
# The shapes and numbers are Freefall's (src/freefall/brain/settle.py, MIT; THIRD_PARTY_NOTICES.md).
CARET_PX = 4
SPINNER_SHARE = 0.01
SPINNER_REPEATS = 3


def _thin(box) -> bool:
    return bool(box) and min(box[2] - box[0], box[3] - box[1]) <= CARET_PX


def _moved(a, b, signals: bool = True) -> bool:
    """Did the window change between two pictures, a caret's blink aside (with the signals on)?"""
    from agent.native import sight
    if not sight.changed(a, b):
        return False
    return not (signals and a.size == b.size and _thin(sight.changed_box(a, b)))


def _small_square(box, size):
    """`box` when it is a spinner's shape: not a caret, at most SPINNER_SHARE of the picture,
    near square."""
    if not box or _thin(box):
        return None
    w, h = box[2] - box[0], box[3] - box[1]
    if w * h > SPINNER_SHARE * size[0] * size[1] or not 0.5 <= w / h <= 2:
        return None
    return box


def _overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _after(ctx: Context, before, box=None) -> tuple[object, bool, bool]:
    """Look, act, look: (the new shot, did the region change, did the window change)."""
    from agent.native import sight
    after = _settled(ctx, before)
    if after is None:
        return None, True, True
    if after.since is None and _by_control(ctx) and sight.changed(before.image, after.image):
        after = _capture(ctx, before.hwnd, words=True) or after     # control reads the words of its own picture: one more look
    region = sight.grow(box, 40, before.image.size) if box else None
    whole = after.since[0] if after.since else sight.changed(before.image, after.image)
    there = sight.changed(before.image, after.image, region) if region else whole
    s = _st(ctx)
    s["shot"] = after
    s["change"] = ""
    if whole:
        s["stale"] = True
        try:
            ocr_after = sight.ocr_regions(after.image) if after.words is None else after.words
            box = after.since[1] if after.since else sight.changed_box(before.image, after.image)
            s["change"] = change_summary(box, s.get("ocr") or [], ocr_after)
            s["ocr"] = ocr_after
        except Exception:
            pass
        if s.pop("loading", None):
            s["change"] += (" A small area was still turning when this was taken (likely loading): "
                            "look again before acting on it.")
    return after, there, whole


def change_summary(box, ocr_before, ocr_after, moved_by: int = 20) -> str:
    """What changed, in words, so the model need not check pixels itself: where (the box of the
    changed pixels), and the text that appeared, went, or moved (by its centre)."""
    if not box:
        return ""
    centre = lambda b: ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)     # noqa: E731
    before, after = {}, {}
    for text, b in ocr_before:
        before.setdefault(text, []).append(centre(b))
    for text, b in ocr_after:
        after.setdefault(text, []).append(centre(b))
    parts = []
    for text, places in after.items():
        if text not in before:
            parts.append(f'new "{text[:60]}" at {places[0][0]},{places[0][1]}')
        elif len(places) == len(before[text]) == 1:
            (x0, y0), (x1, y1) = before[text][0], places[0]
            if abs(x1 - x0) + abs(y1 - y0) > moved_by:
                parts.append(f'"{text[:60]}" moved from {x0},{y0} to {x1},{y1}')
    parts += [f'"{t[:60]}" is gone' for t in before if t not in after]
    line = f" Changed area: {box[0]},{box[1]} to {box[2]},{box[3]}."
    return line + (" Text: " + "; ".join(parts[:8]) + "." if parts else " No text changed.")


def _renumbered(ctx: Context, result):
    """Say in the result that a stale mark was found again under a new number."""
    note = _st(ctx).pop("renumbered", "")
    if note and isinstance(result, ToolResult):
        result.text = f"({note}.) " + result.text
    return result


def _with_moved(ctx: Context, target: str, act):
    """Run `act(shot, region, route)`; if the window moved since the look, look again once
    (a target by mark number cannot be found again: the model is told to find it again)."""
    from agent.native import sight
    _st(ctx).pop("renumbered", None)
    shot, region, route, r = _resolve(ctx, target)
    if r:
        return r
    try:
        return _renumbered(ctx, act(shot, region, route))
    except sight.Moved as e:
        if parse_target(target)[0] in ("mark", "point"):
            return _refuse(f"{e}: call screen_find again.")
        shot, region, route, r = _resolve(ctx, target, hwnd=shot.hwnd)
        if r:
            return r
        try:
            return act(shot, region, route)
        except sight.Moved as e2:
            return _refuse(f"{e2}, twice: wait for it to settle, then screen_find again.")


SHAPES = re.compile(r"\b(dot|circle|shape|square|triangle|rectangle|star|point|marker|handle|swatch|"
                    r"pin|node|knob)s?\b", re.I)


def _shape_by_label(hits, regions, want: str) -> list:
    """A target that names a shape by the text next to it ("the dot labelled Start"): the matched
    words' region swapped for the region without text that those words label, when there is one."""
    if not SHAPES.search(want or ""):
        return hits
    from agent.native import sight
    out = []
    for h in hits:
        shape = next((r for r in regions if not r.text and r.source == "edge"
                      and sight.label_near(r, regions) == h.text), None)
        out.append(shape or h)
    return out


def _what(region, regions=None) -> str:
    if region.source == "point":
        return f"the point @{region.box[0]},{region.box[1]}"
    if region.text:
        return f'"{region.text[:60]}"'
    from agent.native import sight
    by = sight.label_near(region, regions or []) if region.box else ""
    return (f'the shape next to "{by[:40]}"' if by else "the region") + f" at {region.box[0]},{region.box[1]}"


def _near(ocr, box, rows: float = 1.5) -> str:
    """OCR words next to `box` (within one and a half of its height around it), nearest first."""
    if not box:
        return ""
    h = max(12, box[3] - box[1])
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    near = []
    for text, (l, t, r, b) in ocr or ():
        if l < box[2] + 6 * h and r > box[0] - 6 * h and t < box[3] + rows * h and b > box[1] - rows * h:
            if not (l >= box[0] and r <= box[2] and t >= box[1] and b <= box[3]):
                near.append((abs((l + r) / 2 - cx) + abs((t + b) / 2 - cy), text))
    words = " ".join(t for _, t in sorted(near)).split()
    return " ".join(words[:limits.get(None, "gate.near_words")])


OWN_REAL_INPUT = ("on cuse's own desktop only clicks by sight work (UI Automation or a posted click); keys, "
                  "typing, drags and scrolls would reach the person's desktop. Use app_type / app_key there.")


# ------------------------------------------------------------------ the tools

def screen_find(args: dict, ctx: Context) -> ToolResult:
    hwnd, r = _pick_window(ctx, args.get("window", 0))
    if r:
        return r
    target = str(args.get("target") or "").strip()
    if hwnd != _browser_window(ctx):
        _app()._touch(ctx, hwnd)            # app_read(0) and app_key now mean this window too
    found = _find(ctx, hwnd, target)
    if found.get("refusal"):
        return found["refusal"]
    shot, regions = found["shot"], found["regions"]
    head = _poor_line(found) + f"Looked at {_where(shot)}, {shot.image.width}x{shot.image.height}"
    head += " (covered in part: what covers it may show)" if shot.covered else ""
    head += f"; {len(shot.blacked)} password field(s) blacked out" if shot.blacked else ""
    data = offer_image(ctx, shot, {"route": found["route"], "seconds": round(found.get("seconds", 0), 2),
                                   "hwnd": hwnd, "pid": shot.pid})
    if found["found"] is not None:
        reg = found["found"]
        how = {"structure": "by its accessible name", "text": "by its text (OCR)", "marks": "by the vision model "
               "picking a mark", "grounding": "by the grounding model", "jev-list": "by Jev, from the window's list",
               "jev-box": "by Jev, on the window's picture"}.get(found["route"], found["route"])
        n = f"mark {reg.n}" if reg.n else "a point (no mark)"
        if not reg.n:
            _st(ctx)["regions"] = regions + [reg]
            reg.n = (max((x.n for x in regions), default=0) + 1)
            n = f"mark {reg.n}"
        return ToolResult(f"{head}.\nFound {target!r} {how}: {n}, {_what(reg, regions)} at {reg.centre[0]},{reg.centre[1]}.\n"
                          f"To act on it: screen_click(target=\"{reg.n}\") (or screen_drag / screen_scroll with that "
                          f"number). The click checks the window first and looks again after, so there is no need "
                          f"to confirm the place by other means.\n"
                          f"Marks ({HOW}):\n{_listing(regions)}", data=data)
    if found["many"]:
        return ToolResult(f"{head}.\n{len(found['many'])} places match {target!r}; pick one by number:\n"
                          f"{_listing(found['many'])}\nAll marks:\n{_listing(regions)}", data=data)
    if target:
        if found.get("vision_error"):
            why = f" (the vision model did not answer: {found['vision_error']})"
        elif sending(ctx, shot):
            why = ""
        else:
            why = " (no vision model may see it here: only its text was searched; pick a mark by number if one is it)"
        return ToolResult(f"{head}.\nNothing matches {target!r}{why}. Marks ({HOW}):\n{_listing(regions)}",
                          ok=False, data=data)
    return ToolResult(f"{head}.\nMarks ({HOW}):\n{_listing(regions)}", data=data)


def _click_one(ctx: Context, target: str, button: str, count: int) -> ToolResult:
    from agent import primitives

    def act(shot, region, route):
        point, r = _screen_point(ctx, shot, region)
        if r:
            return r
        if (r := _covered(shot, point)):
            return r
        if _own():                      # no real pointer there: UI Automation, else a posted click
            from agent.native import posted, stop
            stop.refuse()
            how = _on(posted.click, point[0], point[1], button, count)
            if not how:
                return _refuse("nothing was sent: no window takes input at that point on cuse's desktop.")
            route = f"{route}, {how}"
        else:
            if (r := _turn(ctx)):
                return r
            missed = primitives.reach(*point, window=shot.hwnd)
            if missed:
                return _refuse(f"nothing was sent: {missed.get('why')}"
                               + (f" by {_app().quote(missed.get('by') or '', 60)}" if missed.get("by") else ""))
            done, r = _by_hand(ctx, shot, [("click", {"target": _point(point), "button": button, "count": count})], [point])
            if r:
                return r
            if not done:
                primitives.pyautogui.click(point[0], point[1], clicks=count, button=button)
        after, there, whole = _after(ctx, shot, region.box)
        word = {1: "Clicked", 2: "Double-clicked"}.get(count, f"Clicked {count} times")
        word = word if button == "left" else f"{word} ({button})"
        said = f"{word} {_what(region, _st(ctx).get('regions'))} in {_where(shot)} ({route})."
        key = (shot.hwnd, _norm(target))
        tried = _st(ctx)["tried"]
        if there or whole:
            tried.pop(key, None)
            return ToolResult(said + (" The window changed there." if there else " The window changed elsewhere.")
                              + _st(ctx).get("change", "") + " Marks from before are stale: screen_find again before using a number.",
                              changed=True,
                              data={"route": route, "point": point})
        if parse_target(target)[0] not in ("mark", "point"):
            tried.setdefault(key, []).append(tuple(region.box))
        return ToolResult(said + " Nothing visibly changed. It is not clicked again blind: the next screen_click "
                          "of the same words tries another place, or screen_read to look first.", changed=False,
                          data={"route": route, "point": point})
    return _with_moved(ctx, target, act)


def screen_click(args: dict, ctx: Context) -> ToolResult:
    target = str(args.get("target") or "").strip()
    if not target:
        return _refuse("target is empty: words, a mark number, or \"exact text\".")
    button = str(args.get("button") or "left").lower()
    if button not in ("left", "right", "middle"):
        return _refuse("button is left, right or middle.")
    try:
        count = max(1, min(3, int(args.get("count") or 1)))
    except (TypeError, ValueError):
        return _refuse("count is 1, 2 or 3.")
    return _click_one(ctx, target, button, count)


def _focused_secret() -> bool:
    try:
        import uiautomation as auto
        return bool(auto.GetFocusedControl().IsPassword)
    except Exception:
        return False


def _type_piece(ctx: Context, shot, piece: str) -> ToolResult | None:
    """A run of characters typed, or one line break or Tab pressed as its key: through control, else by cuse. The refusal when stopped."""
    from agent import primitives
    from agent.native.window import REAL_TEXT_PART
    if piece in "\t\n":
        key = "tab" if piece == "\t" else "enter"
        done, r = _by_hand(ctx, shot, [("key", {"keys": key})])
        if not r and not done:
            primitives.pyautogui.press(key)
        return r
    calls = [("type", {"text": piece[n:n + REAL_TEXT_PART]}) for n in range(0, len(piece), REAL_TEXT_PART)]
    done, r = _by_hand(ctx, shot, calls, whole=piece)
    if r or done == len(calls):
        return r
    if done and not _front(shot.hwnd):
        return _refuse(f"stopped after {done * REAL_TEXT_PART} characters: {_where(shot)} is no longer in front." + _admin_note())
    primitives.type_text(piece[done * REAL_TEXT_PART:])
    return None


def _moved_to(app, shot, start: dict) -> str:
    """Why typing stops where the last Enter or Tab left the keyboard, or "". The gate judged only the control that had it at the `start`."""
    from agent.native import sight
    if sight.foreground() != shot.hwnd:             # the person's window, or a dialog that Enter opened
        return "the window in front changed"
    now = app._focused()
    if not now:
        return "where the keyboard went could not be read"
    return app._focus_refusal(now) if now.get("secret") or now.get("id") != start.get("id") else ""


def _missing(app, start: dict, text: str) -> list[tuple[int, str]]:
    """app._lost for the field the text was typed in, when it still has the keyboard. The app gets a moment to take in the last of it."""
    def plain(value) -> str:
        return str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    end = time.monotonic() + app.LOST_WAIT
    while start and not start.get("secret"):
        now = app._focused()
        if now.get("secret") or now.get("id") != start.get("id"):
            break
        lost = app._lost(plain(start.get("value")), plain(now.get("value")), plain(text))
        if not lost or time.monotonic() >= end:
            return lost
        time.sleep(0.05)
    return []


def screen_type(args: dict, ctx: Context) -> ToolResult:
    if _own():
        return _refuse(OWN_REAL_INPUT)
    app, text = _app(), str(args.get("text") or "")
    if not text:
        return _refuse("text is empty.")
    shot = _st(ctx).get("shot")
    if shot is None:
        return _refuse("no window has been looked at: screen_find, then screen_click the field first.")
    if not _front(shot.hwnd):
        return _refuse(f"nothing was typed: {_where(shot)} is not in front and could not be brought there."
                       + (_admin_note() or " screen_click inside it first."))
    if (r := _turn(ctx)):
        return r
    if why := app_press.changed(ctx, "screen_type", args, shot.hwnd, app_press.combos_of(text)):
        return ToolResult(why, ok=False, changed=False)
    pieces = app._type_parts(text)
    start = focus = app._focused()
    if not focus and any(p in "\t\n" for p in pieces):
        return _refuse("nothing was typed: where the keyboard is in this window cannot be read, and the text has Tab or Enter in it, "
                       "which could move it into a password field or a terminal unseen. Type it in parts without them, with "
                       "screen_key Tab or Enter between.")
    typed, stopped = 0, ""
    for piece in pieces:
        if typed and (stopped := _moved_to(app, shot, start)):
            break
        if r := _type_piece(ctx, shot, piece):
            if not typed:
                return r
            stopped = r.text
            break
        typed += 1
        if piece in "\t\n" and typed < len(pieces):
            focus = app._after_key(app._focused, focus)         # it may take a moment to move
    after, _, whole = _after(ctx, shot)
    said = _st(ctx).get("change", "") if whole else " Nothing visibly changed: the keyboard focus may not be in a field."
    if stopped:
        _st(ctx)["stale"] = True
        return ToolResult(f"Typing into {_where(shot)} stopped after {typed} of {len(pieces)} parts (the text between Tabs and line breaks, "
                          f"and each of those): {stopped.rstrip('.')}. Nothing after that was typed." + said, ok=False, changed=whole)
    lost = _missing(app, start, text)
    return ToolResult(f"Typed {len(text)} characters into {_where(shot)}." + (" " + app._lost_said(lost) if lost else "") + said,
                      ok=not lost, changed=whole)


def screen_key(args: dict, ctx: Context) -> ToolResult:
    if _own():
        return _refuse(OWN_REAL_INPUT)
    from agent import primitives
    app = _app()
    raw = str(args.get("keys") or "")
    try:
        combos = app._keys(raw)
    except ValueError as e:
        return _refuse(f"{e}: use key names like Enter, Escape, Tab, Down, ctrl+a; several apart by spaces.")
    if not combos:
        return _refuse("no keys given.")
    from ..policy import mode as rule
    for combo in combos:
        if {"ctrl", "alt"} <= set(combo) and ({"delete", "del"} & set(combo)):
            return _refuse("ctrl+alt+delete is never sent: Windows does not take it from a program, and it is the person's.")
        if "win" in combo and rule("system_keys", ctx.config) not in ("ask", "allow"):     # the gate judged ask/allow
            return _refuse("keys with the Windows key go to Windows itself, not the app: not sent.")
        if combo == ["alt", "f4"] and rule("foreign_tabs", ctx.config) != "allow":
            return _refuse("alt+F4 closes the window: use app_close, which closes only this run's windows.")
    shot = _st(ctx).get("shot")
    if shot is None:
        return _refuse("no window has been looked at: screen_find first.")
    if any(map(app_press._presses, combos)):
        _front(shot.hwnd)                           # first: a window behind does not say what has the keyboard
    if why := app_press.changed(ctx, "screen_key", args, shot.hwnd, combos):
        return ToolResult(why, ok=False, changed=False)
    if args.get("scancode"):
        return _scan_keys(ctx, shot, combos)
    gui = primitives.pyautogui
    done, r = _by_hand(ctx, shot, _control_keys(combos)) if _front(shot.hwnd) else (0, None)
    if r:
        return r
    for combo in combos[done:]:
        if not _front(shot.hwnd):
            return _refuse(f"stopped: {_where(shot)} is no longer in front, so the keys left were not sent."
                           + _admin_note())
        names = [app.GUI_NAMES.get(k, k) for k in combo]
        gui.press(names[0]) if len(names) == 1 else gui.hotkey(*names)
    after, _, whole = _after(ctx, shot)
    return ToolResult(f"Pressed {' '.join('+'.join(c) for c in combos)} in {_where(shot)}."
                      + (" The window changed." + _st(ctx).get("change", "") if whole else " Nothing visibly changed."),
                      changed=whole)


def _control_keys(combos, **how) -> list:
    """The chords control presses as cuse does, up to the first it does not: which key a symbol is on differs by keyboard."""
    out = []
    for combo in combos:
        if any(len(k) == 1 and not (k.isascii() and k.isalnum()) for k in combo):
            break
        out.append(("key", {"keys": "+".join(combo), **how}))
    return out


def _real_input_turn(ctx: Context) -> ToolResult | None:
    """Before game input (the person's real keyboard and mouse): the screen unlocked, the person's
    turn respected and their own input paused (background-input.md: their pause wins)."""
    from agent import primitives
    from agent.native import stop
    if (r := _turn(ctx)):
        return r
    try:
        primitives.check_unlocked()
        primitives.check_turn()
        primitives.wait_for_pause()
        primitives.check_unlocked()
    except stop.ControlStopped:
        raise
    except Exception as e:
        return _refuse(f"nothing was sent: {clean_text(str(e))[:160]}")
    return None


def clean_text(text: str) -> str:
    return " ".join(text.split())


def _vks(combo: list[str]) -> list[int]:
    """Virtual keys for a combo of app._keys names: modifiers, named keys, single characters."""
    from agent import primitives
    app = _app()
    out = []
    for k in combo:
        if k in primitives.SCAN_MODIFIERS:
            out.append(primitives.SCAN_MODIFIERS[k])
        elif k in app.VK:
            out.append(app.VK[k])
        elif len(k) == 1:
            code = ctypes_vk(k)
            if code < 0:
                raise ValueError(f"{k!r} has no key on this keyboard layout")
            if code & 0x100:
                out.append(0x10)            # shift for a capital or a symbol
            out.append(code & 0xFF)
        else:
            raise ValueError(f"unknown key {k!r}")
    return out


def ctypes_vk(ch: str) -> int:
    import ctypes
    return ctypes.windll.user32.VkKeyScanW(ord(ch)) if ch else -1


def _scan_keys(ctx: Context, shot, combos) -> ToolResult:
    """screen_key(scancode=true): hardware scan codes, for games and windows that read raw input."""
    if _own():
        return _refuse(OWN_REAL_INPUT)
    from agent import primitives
    try:
        chords = [_vks(c) for c in combos]
    except ValueError as e:
        return _refuse(f"{e}.")
    if (r := _real_input_turn(ctx)):
        return r
    done, r = _by_hand(ctx, shot, _control_keys(combos, scancode=True, hold_ms=30)) if _front(shot.hwnd) else (0, None)
    if r:
        return r
    for chord in chords[done:]:
        if not _front(shot.hwnd):
            return _refuse(f"stopped: {_where(shot)} is no longer in front, so the keys left were not sent."
                           + _admin_note())
        primitives.send_scan_chord(chord)
    after, _, whole = _after(ctx, shot)
    return ToolResult(f"Pressed {' '.join('+'.join(c) for c in combos)} as scan codes in {_where(shot)}."
                      + (" The window changed." + _st(ctx).get("change", "") if whole else " Nothing visibly changed."),
                      changed=whole, data={"input": "scancode"})


def screen_move(args: dict, ctx: Context) -> ToolResult:
    """The pointer moved by an amount, as a mouse moves it (games that read raw input: look, aim)."""
    if _own():
        return _refuse(OWN_REAL_INPUT)
    from agent import primitives
    shot = _st(ctx).get("shot")
    if shot is None:
        return _refuse("no window has been looked at: screen_find first.")
    try:
        dx, dy = int(args.get("dx")), int(args.get("dy"))
        steps = int(args.get("steps") or 1)
    except (TypeError, ValueError):
        return _refuse("dx, dy and steps must be whole numbers.")
    if abs(dx) > 5000 or abs(dy) > 5000 or not 1 <= steps <= 100:
        return _refuse("dx and dy are at most 5000, steps 1 to 100.")
    if not _front(shot.hwnd):
        return _refuse(f"{_where(shot)} is not in front"
                       + (f".{note}" if (note := _admin_note()) else ": bring it forward with screen_click first."))
    if (r := _real_input_turn(ctx)):
        return r
    done, r = _by_hand(ctx, shot, [("move_pointer", {"dx": dx, "dy": dy, "steps": steps})])
    if r:
        return r
    if not done:
        primitives.move_relative(dx, dy, steps)
    after, _, whole = _after(ctx, shot)
    return ToolResult(f"Moved the pointer by ({dx}, {dy}) in {steps} step(s) in {_where(shot)}."
                      + (" The window changed." + _st(ctx).get("change", "") if whole else " Nothing visibly changed."),
                      changed=whole, data={"input": "relative"})




def _watch_box(ctx: Context, shot, region: str):
    """The window-relative box to watch: "" the whole window, a mark number, or "x,y,w,h"."""
    region = (region or "").strip()
    if not region:
        return (0, 0, shot.image.width, shot.image.height)
    if region.isdigit():
        r = next((x for x in _st(ctx).get("regions") or () if x.n == int(region)), None)
        if r is None:
            raise ValueError(f"there is no mark {region}: screen_find lists the marks")
        return tuple(r.box)
    parts = [int(p) for p in region.replace(" ", "").split(",")]
    if len(parts) != 4 or parts[2] <= 0 or parts[3] <= 0:
        raise ValueError("region is empty, a mark number, or x,y,width,height in the window")
    x, y, w, h = parts
    return (max(0, x), max(0, y), min(shot.image.width, x + w), min(shot.image.height, y + h))


def watch_done(until: str, prev, frame, still_for: float, text_now: str, ask=None) -> str:
    """Why the watch ends with this frame, or "". `until`: "change", "still", "text:<words>", or a
    description `ask(frame)` judges (only on a frame that changed)."""
    from agent.native import sight
    moved = prev is not None and sight.changed(prev, frame)
    u = (until or "change").strip()
    if u.lower() == "change":
        return "it changed" if moved else ""
    if u.lower() == "still":
        return "it stopped changing" if still_for >= 1.0 else ""
    if u.lower().startswith("text:"):
        want = _norm(u[5:])
        return f"{u[5:].strip()!r} shows" if want and want in _norm(text_now) else ""
    if (moved or prev is None) and ask is not None:
        return f"seen: {u}" if ask(frame) else ""
    return ""


def _watch_by_control(ctx: Context, shot, box: tuple, until: str, every: float, end: float, ask=None) -> tuple[str | None, int, str]:
    """(why the watch ends or "" when time ran out, pictures taken, the text there), watched by control up to the time `end`. The first is
    None when control cannot: cuse watches itself for the time that is left. A description is judged by `ask`, on the first picture and
    then only when control saw it change."""
    from agent import primitives
    from agent.native import control_sight
    how, words = until.lower(), until[5:].strip()
    kind = "changed" if ask or how == "change" else "still" if how == "still" else "text"
    frames = 0
    while (left := end - time.monotonic()) > 0:
        if ctx.cancel.is_set():
            return "the run was stopped", frames, ""
        frame = None
        if ask:
            now = _capture(ctx, shot.hwnd)
            if now is None:
                return None, frames, ""
            rect, frames = now.rect, frames + 1
            frame = now.image.crop(_within(box, now.image.size))
            if frame.width and frame.height and ask(frame):
                return f"seen: {until}", frames, ""
            left = max(0.001, end - time.monotonic())
        else:
            rect = _on(primitives.window_rect, shot.hwnd)
        if rect is None:
            return None, frames, ""
        x0, y0, x1, y1 = _within(box, (rect[2] - rect[0], rect[3] - rect[1]))
        if x1 <= x0 or y1 <= y0:
            return None, frames, ""
        with _pointer_hidden(ctx, 0 if _own() else shot.hwnd):
            got, why = control_sight.watch(shot.hwnd, (rect[0] + x0, rect[1] + y0, rect[0] + x1, rect[1] + y1), kind, left, every,
                                           text=words, before=frame, cancelled=ctx.cancel.is_set, **({} if censored(ctx) else {"censor": False}))
        if got is None:
            return "the run was stopped" if why == control_sight.STOPPED else \
                "the window is gone or cannot be seen" if why == "not_found" else None, frames, ""
        frames += got.frames
        if ask and got.changed or got.resized and kind != "changed":
            continue                        # look at it anew, at the size it has now
        if not got.met:
            return "", frames, got.words
        return {"changed": "it changed", "still": "it stopped changing"}.get(kind, f"{words!r} shows"), frames, got.words
    return "", frames, ""


def _within(box, size) -> tuple:
    return max(0, box[0]), max(0, box[1]), min(size[0], box[2]), min(size[1], box[3])


def screen_watch(args: dict, ctx: Context) -> ToolResult:
    """Watch a region of the window last looked at until something happens or time runs out,
    with no reply from the model per frame. Real-time play (reactions under a second) is out of
    reach of any model in the loop; turn-based games, editors and canvas apps are not."""
    from agent.native import sight
    shot = _st(ctx).get("shot")
    if shot is None:
        return _refuse("no window has been looked at: screen_find first.")
    until = str(args.get("until") or "change").strip()
    every = max(limits.get(ctx.config, "sight.watch_min_ms"), int(args.get("every_ms") or 500)) / 1000
    limit = min(limits.get(ctx.config, "sight.watch_max"), max(0.5, float(args.get("max_seconds") or 10)))
    try:
        box = _watch_box(ctx, shot, str(args.get("region") or ""))
    except ValueError as e:
        return _refuse(f"{e}.")
    words = until.lower() not in ("change", "still") and not until.lower().startswith("text:")
    ask = None
    if words and sending(ctx, shot):
        def ask(frame):
            small, _ = _small(frame)
            raw = ask_vision(ctx, small, f"Has this happened in the picture: {until}? Answer only yes or no.",
                             max_tokens=limits.get(ctx.config, "sight.pick_tokens"))
            return raw.strip().lower().startswith("yes")
    elif words:
        until = "text:" + until             # no model may see it: its words must show
    start, prev, frames, still_since, why, text = time.monotonic(), None, 0, time.monotonic(), "", ""
    watched = False
    if _by_control(ctx):
        why, frames, text = _watch_by_control(ctx, shot, box, until, every, start + limit, ask)
        watched, why = why is not None, why or ""
        still_since = time.monotonic()      # what cuse has not watched itself does not count as still
        if why:
            _st(ctx)["shot"] = _capture(ctx, shot.hwnd) or shot
    while not watched and time.monotonic() - start < limit:
        if ctx.cancel.is_set():
            why = "the run was stopped"
            break
        now = _capture(ctx, shot.hwnd)
        if now is None:
            why = "the window is gone or cannot be seen"
            break
        frame = now.image.crop(box)
        frames += 1
        if prev is not None and sight.changed(prev, frame):
            still_since = time.monotonic()
        if until.lower().startswith("text:"):
            try:
                text = " ".join(t for t, _ in sight.ocr_regions(frame))
            except Exception:
                text = ""
        why = watch_done(until, prev, frame, time.monotonic() - still_since, text, ask)
        if why:
            _st(ctx)["shot"] = now
            break
        prev = frame
        time.sleep(every)
    seconds = round(time.monotonic() - start, 1)
    if not why:
        return ToolResult(f"Watched {_where(shot)} for {seconds} s ({frames} frames): {until!r} did not happen.",
                          ok=True, changed=False, data={"frames": frames, "seconds": seconds, "met": False})
    return ToolResult(f"Watched {_where(shot)} for {seconds} s ({frames} frames): {why}."
                      + (f" Text there now: {text[:300]}" if text else "") + " Look again (screen_find) before acting.",
                      changed=True, data={"frames": frames, "seconds": seconds, "met": True})


def screen_drag(args: dict, ctx: Context) -> ToolResult:
    if _own():
        return _refuse(OWN_REAL_INPUT)
    from agent import primitives
    if args.get("points"):
        return _drag_path(ctx, args.get("points"))
    start, end = str(args.get("from") or "").strip(), str(args.get("to") or "").strip()
    if not start or not end:
        return _refuse("from and to are both needed: words, mark numbers, or \"exact text\".")
    s = _st(ctx)
    # Both ends from one look: the second resolve must not look again and renumber the first.
    s.pop("renumbered", None)
    old_end = None
    if s.get("stale") and parse_target(end)[0] == "mark":
        old_end = next((x for x in s.get("regions") or [] if x.n == parse_target(end)[1]), None)
    shot, a, _, r = _resolve(ctx, start)
    if r:
        return r
    keep = (s.get("regions"), s.get("stale"))
    if old_end is not None and not s.get("stale"):      # the first end renumbered the marks: the second follows by text
        same = [x for x in s["regions"] if old_end.text and _norm(x.text) == _norm(old_end.text)]
        if len(same) != 1:
            return _refuse("the window changed since the marks were made: call screen_find again.")
        b, r = same[0], None
    elif parse_target(end)[0] == "mark":
        _, b, _, r = _resolve(ctx, end)
    else:
        found = _find(ctx, shot.hwnd, end)
        b, r = found.get("found"), found.get("refusal")
        if b is None and r is None:
            r = _refuse(f"{len(found['many'])} places match {end!r}: use a mark number.\n" + _listing(found["many"])
                        if found.get("many") else f"nothing in the window matches {end!r}.")
        shot = found.get("shot") or shot
        if parse_target(start)[0] == "mark":
            s["regions"], s["stale"] = keep
    if r:
        return r
    from agent.native import sight
    try:
        p0, p1 = sight.to_screen(shot, a.centre), sight.to_screen(shot, b.centre)
    except (sight.Moved, ValueError) as e:
        return _refuse(f"{e}: call screen_find again.")
    for p in (p0, p1):
        if (r := _covered(shot, p)):
            return r
    if (r := _turn(ctx)):
        return r
    missed = primitives.reach(*p0, window=shot.hwnd)
    if missed:
        return _refuse(f"nothing was sent: {missed.get('why')}")
    done, r = _by_hand(ctx, shot, [("drag", {"from": _point(p0), "to": _point(p1)})], [p0, p1])
    if r:
        return r
    if not done:
        from agent.native import stop
        gui = primitives.pyautogui
        gui.mouseDown(p0[0], p0[1])
        try:
            steps = 12
            for i in range(1, steps + 1):
                gui.moveTo(round(p0[0] + (p1[0] - p0[0]) * i / steps), round(p0[1] + (p1[1] - p0[1]) * i / steps))
                time.sleep(0.02)
            stop.refuse()                   # before the drop
            gui.mouseUp(p1[0], p1[1])
        except BaseException:
            primitives.let_go(p0)
            raise
    box = (min(a.box[0], b.box[0]), min(a.box[1], b.box[1]), max(a.box[2], b.box[2]), max(a.box[3], b.box[3]))
    after, there, whole = _after(ctx, shot, box)
    return _renumbered(ctx, ToolResult(
        f"Dragged from {_what(a, s.get('regions'))} to {_what(b, s.get('regions'))} in {_where(shot)}."
        + (" The window changed between the two points." if there else
           " The window changed elsewhere." if whole else " Nothing visibly changed.")
        + s.get("change", ""), changed=whole))


PATH_MAX = 400


def _path(raw) -> tuple[list | None, str]:
    """A drag path as [(x, y)], from "@x,y" strings or [x, y] pairs; (None, why) when malformed."""
    if isinstance(raw, str):
        raw = re.findall(r"@?\s*\d+\s*,\s*\d+", raw)
    if not isinstance(raw, list) or not 2 <= len(raw) <= PATH_MAX:
        return None, f"points is a list of 2 to {PATH_MAX} points like \"@120,48\"."
    out = []
    for p in raw:
        if isinstance(p, (list, tuple)) and len(p) == 2:
            try:
                out.append((int(p[0]), int(p[1])))
                continue
            except (TypeError, ValueError):
                pass
        text = str(p).strip()
        how, want = parse_target(text if text.startswith("@") else "@" + text)
        if how != "point":
            return None, f"{text[:30]!r} is not a point like \"@120,48\"."
        out.append(want)
    return out, ""


def _drag_path(ctx: Context, raw) -> ToolResult:
    """point-click.md 3: every point checked first, then one stroke through them all."""
    from agent import primitives
    from agent.native import sight
    pts, why = _path(raw)
    if pts is None:
        return _refuse(why)
    s = _st(ctx)
    screen_pts, shot = [], None
    for p in pts:
        shot, region, _, r = _point_region(s, p)
        if r:
            return r
        try:
            q = sight.to_screen(shot, p)
        except (sight.Moved, ValueError) as e:
            return _refuse(f"{e}: call screen_find again. Nothing was sent.")
        if (r := _covered(shot, q)):
            return r
        screen_pts.append(q)
    if (r := _turn(ctx)):
        return r
    missed = primitives.reach(*screen_pts[0], window=shot.hwnd)
    if missed:
        return _refuse(f"nothing was sent: {missed.get('why')}")
    first, *between, last = [_point(p) for p in screen_pts]
    done, r = _by_hand(ctx, shot, [("drag", {"from": first, "to": last, **({"via": between} if between else {})})], screen_pts)
    if r:
        return r
    if not done:
        from agent.native import stop
        gui = primitives.pyautogui
        gui.mouseDown(*screen_pts[0])
        try:
            for a, b in zip(screen_pts, screen_pts[1:]):
                steps = max(1, min(12, max(abs(b[0] - a[0]), abs(b[1] - a[1])) // 4))
                for i in range(1, steps + 1):
                    gui.moveTo(round(a[0] + (b[0] - a[0]) * i / steps), round(a[1] + (b[1] - a[1]) * i / steps))
                    time.sleep(0.01)
            stop.refuse()                   # before the drop
            gui.mouseUp(*screen_pts[-1])
        except BaseException:
            primitives.let_go(screen_pts[0])
            raise
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    after, there, whole = _after(ctx, shot, (min(xs), min(ys), max(xs) + 1, max(ys) + 1))
    return ToolResult(f"Dragged through {len(pts)} points from @{pts[0][0]},{pts[0][1]} to @{pts[-1][0]},{pts[-1][1]} "
                      f"in {_where(shot)}." + (" The window changed along the path." if there else
                                               " The window changed elsewhere." if whole else " Nothing visibly changed.")
                      + s.get("change", ""), changed=whole)


def screen_scroll(args: dict, ctx: Context) -> ToolResult:
    if _own():
        return _refuse(OWN_REAL_INPUT)
    from agent import primitives
    target = str(args.get("target") or "").strip()
    way = str(args.get("direction") or "down").lower()
    if way not in ("up", "down", "left", "right"):
        return _refuse("direction is up, down, left or right.")
    try:
        amount = max(1, min(20, int(args.get("amount") or 3)))
    except (TypeError, ValueError):
        return _refuse("amount is a number of wheel steps, 1 to 20.")

    def act(shot, region, route):
        point, r = _screen_point(ctx, shot, region)
        if r:
            return r
        if (r := _covered(shot, point)):
            return r
        if (r := _turn(ctx)):
            return r
        missed = primitives.reach(*point, window=shot.hwnd)
        if missed:
            return _refuse(f"nothing was sent: {missed.get('why')}")
        turn = {"dx": amount if way == "right" else -amount} if way in ("left", "right") else {"dy": amount if way == "up" else -amount}
        done, r = _by_hand(ctx, shot, [("scroll", {"target": _point(point), **turn})], [point])
        if r:
            return r
        if not done:
            primitives.wheel(amount if way in ("up", "right") else -amount, *point, sideways=way in ("left", "right"))
        after, there, whole = _after(ctx, shot)
        return ToolResult(f"Scrolled {way} {amount} at {_what(region, _st(ctx).get('regions'))} in {_where(shot)}."
                          + (" The window changed." + _st(ctx).get("change", "") if whole else
                             " Nothing visibly changed: the end may be reached."),
                          changed=whole)

    if target:
        return _with_moved(ctx, target, act)
    hwnd, r = _pick_window(ctx, 0)
    if r:
        return r
    found = _find(ctx, hwnd, "")
    if found.get("refusal"):
        return found["refusal"]
    from agent.native import sight
    shot = found["shot"]
    w, h = shot.image.size
    middle = sight.Region(0, (w // 2 - 4, h // 2 - 4, w // 2 + 4, h // 2 + 4), "point", "the middle of the window")
    try:
        return act(shot, middle, "point")
    except sight.Moved as e:
        return _refuse(f"{e}: try again.")


def screen_read(args: dict, ctx: Context) -> ToolResult:
    hwnd, r = _pick_window(ctx, 0)
    if r:
        return r
    question = str(args.get("question") or "").strip()
    found = _find(ctx, hwnd, "")
    if found.get("refusal"):
        return found["refusal"]
    shot = found["shot"]
    ocr = _st(ctx).get("ocr") or []
    lines, row, last = [], [], None
    for text, box in ocr:
        if last is not None and box[1] > last + 8:
            lines.append("  ".join(row))
            row = []
        row.append(text)
        last = box[1] if last is None or box[1] > last + 8 else last
    if row:
        lines.append("  ".join(row))
    text = "\n".join(lines)[:4000] or "(OCR read no text)"
    head = _poor_line(found) + f"{_where(shot)}"
    if question and limits.get(ctx.config, "sight.text_first") and ocr and not visual_question(question):
        # speed-screen.md 15: the text and the marks answer most questions; the model reads them.
        return ToolResult(f"{head}. Answer the question from the text and marks below (no vision model was "
                          f"asked: ask about colours, shapes or pictures to get one):\nText read (OCR):\n{text}\n"
                          f"Marks ({HOW}):\n{_listing(found['regions'])}",
                          data=offer_image(ctx, shot, {"route": "text", "hwnd": hwnd}))
    if question and sending(ctx, shot):
        small, _ = _small(shot.image)
        try:
            answer = " ".join(ask_vision(ctx, small, describe_prompt(ctx, question, found["regions"])).split())
            _st(ctx)["last_description"] = answer[:600]
            return ToolResult(f"{head}. The vision model: {answer[:3000]}\nText read (OCR):\n{text}",
                              data=offer_image(ctx, shot, {"route": "vision", "hwnd": hwnd}))
        except Exception as e:              # the vision host is down: the text stands
            down = f"{type(e).__name__}: {str(e)[:120]}"
    else:
        down = ""
    note = (f" (the vision model did not answer: {down}; the text is all there is)" if down else
            "" if not question else " (no vision model may see this window here: its text is all there is)")
    return ToolResult(f"{head}. Text read (OCR){note}:\n{text}\nMarks ({HOW}):\n{_listing(found['regions'])}",
                      data=offer_image(ctx, shot, {"route": "text", "hwnd": hwnd}))


_VISUAL = re.compile(
    r"\b(colou?rs?|colou?red|shapes?|icons?|images?|pictures?|photos?|drawings?|drawn|charts?|graphs?|"
    r"diagrams?|plots?|logos?|look(s|ing)? like|appear(s|ance)?|style|fonts?|bold|italic|"
    r"highlight(ed)?|shaded|greyed|grayed|blurr(y|ed)|faces?|animals?|objects?|rotat\w*|"
    r"red|green|blue|yellow|orange|purple|pink|black|white|grey|gray|brown)\b", re.I)


def visual_question(question: str) -> bool:
    """A question about how something looks, which the window's text cannot answer (speed-screen.md 15)."""
    return bool(_VISUAL.search(question or ""))


def describe_prompt(ctx: Context, question: str, regions=()) -> str:
    """A purposeful description (computer-use-next.md 2): the question, then what changed since the
    last look, the controls that matter for the current plan step by their mark numbers, and any
    dialog, banner or overlay in front."""
    from agent.native import sight
    step = next((s.get("step") or s.get("text") or "" for s in ctx.state.get("plan") or ()
                 if s.get("status") == "in_progress"), "")
    last = _st(ctx).get("last_description") or ""
    regions = list(regions)
    marks = sight.listing(regions[:limits.get(ctx.config, "sight.list_max")], regions)[:2500] if regions else ""
    return (f"Answer about this window: {question}\n"
            + (f"The task's current step: {step}\n" if step else "")
            + (f"Last time it looked like this: {last}\nSay first what changed since then.\n" if last else "")
            + (f"Numbered marks on the window (name controls by these numbers):\n{marks}\n" if marks else "")
            + "Then name the controls that matter for the question or the step, each with its mark number "
              "and its visible label, and any dialog, banner or overlay in front. Describe only what is "
              "visible; if something is not there, say so. Be brief.")


# ------------------------------------------------------------------ the facts

def _region_for_facts(ctx: Context, target: str):
    """The region a target names, from the last look only (no capture, no model): the gate
    asks before the tool runs."""
    s = _st(ctx)
    how, want = parse_target(target)
    regions = s.get("regions") or []
    if how == "mark":
        return next((r for r in regions if r.n == want), None)
    if how == "point":
        return _point_region(s, want)[1]
    hits = match_text(regions, how, want)
    return hits[0] if len(hits) == 1 else None


def _base_facts(ctx: Context) -> dict:
    app = _app()
    s = _st(ctx)
    shot = s.get("shot")
    hwnd = shot.hwnd if shot is not None else 0
    if not hwnd:
        try:
            hwnd, r = _pick_window(ctx, 0)
            hwnd = 0 if r else hwnd
        except Exception:
            hwnd = 0
    title = app.clean(app.DESKTOP.title(hwnd))[:120] if hwnd and app.DESKTOP.exists(hwnd) else ""
    return {"app": app.DESKTOP.app_of(hwnd) if hwnd and app.DESKTOP.exists(hwnd) else "", "title": title,
            "pid": shot.pid if shot is not None else (app.DESKTOP.pid(hwnd) if hwnd else 0),
            "by_sight": True, "role": "", "secret": False}


def _plain_move_facts(args: dict, ctx: Context) -> dict:
    facts = _base_facts(ctx)
    facts["label"] = f"move the pointer by ({args.get('dx')}, {args.get('dy')})"
    return facts


def _under(s: dict, region) -> str:
    """The words the last look read where an exact point lies; "" for another target. They are the smallest named box that
    holds the point, else those in the smallest drawn shape that holds it or in one round that a few lines high (a button's
    padding, or an icon inside a button), else, with no shape there, those within about a line of it. Read from all that was
    seen, not from the numbered regions alone, which are cut at sight.max_marks."""
    if getattr(region, "source", "") != "point":
        return ""
    x, y = region.box[:2]

    def holding(boxes):
        held = [b for b in boxes if b[0][0] <= x < b[0][2] and b[0][1] <= y < b[0][3]]
        return sorted(held, key=lambda b: (b[0][2] - b[0][0]) * (b[0][3] - b[0][1]))
    words = [*((tuple(r.box), r.text) for r in s.get("regions") or () if r.text), *(s.get("named") or ()),
             *((tuple(b), text) for text, b in s.get("ocr") or () if text)]
    if held := holding(words):
        return held[0][1]
    shapes = holding([(tuple(b), "") for b in s.get("shapes") or ()])
    for n, ((l, t, r, b), _) in enumerate(shapes):
        inside = [(text, wb - wt) for (wl, wt, wr, wb), text in words if l <= (wl + wr) / 2 < r and t <= (wt + wb) / 2 < b]
        if inside and (n == 0 or b - t <= 5 * max(h for _, h in inside)):
            return " ".join(dict.fromkeys(text for text, _ in inside))
    if shapes:
        return ""
    held = holding([((wl - 2 * (wb - wt), wt - (wb - wt), wr + 2 * (wb - wt), wb + (wb - wt)), text)
                    for (wl, wt, wr, wb), text in words])
    return held[0][1] if held else ""


def target_facts(args: dict, ctx: Context) -> dict:
    """screen_click and screen_scroll: the window's app and title, and the words inside and next
    to the target (OCR), since a click by sight has no role or label of its own."""
    target = str(args.get("target") or "").strip()
    f = _base_facts(ctx)
    region = _region_for_facts(ctx, target) if target else None
    inside = region.text if region is not None else ""
    f.update(label=(inside or target)[:120], target=target[:120], inside=inside[:120],
             near=_near(_st(ctx).get("ocr"), region.box if region is not None else None),
             under=_under(_st(ctx), region)[:120], action="click" if "button" in args else "scroll")
    if f["action"] == "click":
        f["button"] = str(args.get("button") or "left")
    return f


def drag_facts(args: dict, ctx: Context) -> dict:
    f = _base_facts(ctx)
    ocr = _st(ctx).get("ocr")
    if args.get("points"):
        path = [_point_region(_st(ctx), p)[1] for p in _path(args.get("points"))[0] or []]
        path = [r for r in path if r is not None]
        f.update(action="drag", label=f"drag a path of {len(path)} points"[:120], inside="",
                 near=" | ".join(dict.fromkeys(_near(ocr, r.box) for r in path[:: max(1, len(path) // 4)]))[:240])
        return f
    a = _region_for_facts(ctx, str(args.get("from") or ""))
    b = _region_for_facts(ctx, str(args.get("to") or ""))
    f.update(action="drag", label=f"drag {(a.text if a else args.get('from')) or ''} to "
                                  f"{(b.text if b else args.get('to')) or ''}"[:120],
             inside=" | ".join(x.text for x in (a, b) if x is not None and x.text)[:120],
             unnamed=not all(x is not None and x.text for x in (a, b)),
             near=" | ".join(_near(ocr, x.box) for x in (a, b) if x is not None)[:240])
    return f


def _focus_facts(ctx: Context) -> dict:
    """Where the keyboard is in the window looked at, as app_type's facts say it (app-type.md, open
    items 5): a document, a multi-line edit or a grid cell does not run what is typed into it. {}
    when it cannot be told: the gate then judges the text as a command box would."""
    shot = _st(ctx).get("shot")
    if shot is None:
        return {}
    try:
        app = _app()
        focus = app.focus_of(shot.hwnd)
    except Exception:
        return {}
    # Review of round 5, R1: a page or an app drawn in a browser engine says "document" for its
    # whole surface, a terminal drawn in it too (xterm.js); typed by sight, it is not told apart.
    # Only a native Edit or RichEdit document, a multi-line edit or a grid is passed on as one.
    if focus.get("role") == "document" and not app.NATIVE_TEXT_CLASS.match(str(focus.get("cls") or "")):
        return {}
    return focus


def type_facts(args: dict, ctx: Context) -> dict:
    f = _base_facts(ctx)
    f.update(action="type", label="the field with the keyboard focus", secret=_focused_secret(),
             focus=_focus_facts(ctx))
    return _pressed(ctx, f, lambda: app_press.combos_of(str(args.get("text") or "")))


def _pressed(ctx: Context, f: dict, combos) -> dict:
    """The facts with the control that Enter or Space among the keys presses (app_press), when UI Automation has one."""
    shot = _st(ctx).get("shot")
    if shot is not None:
        f.update(app_press.told(f["app"], f["title"],
                                lambda: app_press.by_keys(ctx, shot.hwnd, combos(), f["focus"], f["app"], f["title"])))
    return f


def key_facts(args: dict, ctx: Context) -> dict:
    f = _base_facts(ctx)
    f.update(action="key", label=f"keys {args.get('keys', '')}"[:120], focus=_focus_facts(ctx))
    return _pressed(ctx, f, lambda: _app()._keys(str(args.get("keys") or "")))


# ------------------------------------------------------------------ registration

def _safe(name: str, run):
    def wrapped(args: dict, ctx: Context) -> ToolResult:
        try:
            return run(args, ctx)
        except Exception as e:
            if type(e).__name__ == "ControlStopped":
                raise                   # app.unless_stopped says it
            if type(e).__name__ == "Interrupted":
                return _refuse(f"stopped: {e}.")
            if type(e).__name__ in ("ScreenLocked", "FailSafeException"):
                return _refuse("Stopped: the screen is locked or the emergency stop was used. Nothing more was sent.")
            cause = (str(e).strip().splitlines() or [""])[0][:200]
            return ToolResult(f"{name} failed: {type(e).__name__}: {cause}", ok=False)
    return wrapped


TARGET = {"type": "string", "description": "words (\"the blue Export button at the top right\"), a mark number "
                                           "from the last screen_find, \"exact text\" in quotation marks, or an exact "
                                           "point \"@x,y\" in window pixels of the last screen_find (marks list "
                                           "their place and size), for drawn surfaces like a canvas"}

TOOLS = [
    ("screen_find", "Look at a window (a number from app_list, or 0 for the window in use) and find a target in "
     "it by its text, or by a vision model when allowed; lists numbered marks of what is there. For windows "
     "whose controls app_read does not list: canvas apps, custom-drawn windows. target may be empty to list.",
     {"window": {"type": "integer", "description": "a window's number from app_list, or 0"}, "target": TARGET},
     screen_find, "read", None),
    ("screen_click", "Click a target in the window last looked at, by sight. A target in words or \"exact text\" "
     "is found by this call itself: no screen_find is needed first. Checks the window under the point "
     "first; says whether the window changed. Clicks you can predict go in one do_steps.",
     {"target": TARGET, "button": {"type": "string", "enum": ["left", "right", "middle"]},
      "count": {"type": "integer", "description": "1, or 2 for a double click"}},
     screen_click, "act", target_facts),
    ("screen_type", "Type text where the keyboard focus is in the window last looked at (screen_click the field "
     "first). A line break is pressed as Enter and a tab as Tab.", {"text": {"type": "string"}}, screen_type, "act", type_facts),
    ("screen_key", "Press keys in the window last looked at, e.g. 'Enter', 'ctrl+z', 'Down Down Enter'. "
     "scancode=true sends hardware scan codes, for games that ignore ordinary keys.",
     {"keys": {"type": "string"}, "scancode": {"type": "boolean", "description": "send as scan codes (games)"}},
     screen_key, "act", key_facts, ("scancode",)),
    ("screen_move", "Move the pointer by an amount (dx, dy), as a mouse does, for games that read raw "
     "mouse input (look, aim). The window last looked at must be in front.",
     {"dx": {"type": "integer"}, "dy": {"type": "integer"},
      "steps": {"type": "integer", "description": "split into this many moves, 1 to 100"}},
     screen_move, "act", _plain_move_facts, ("steps",)),
    ("screen_watch", "Watch the window last looked at (or a part of it) until something happens: "
     "until='change', 'still', 'text:<words>', or a description a vision model checks; every_ms between "
     "looks, max_seconds at most 120. No reply is spent per frame. Not for reactions under a second.",
     {"region": {"type": "string", "description": "\"\" for the whole window, a mark number, or x,y,w,h"},
      "until": {"type": "string"}, "every_ms": {"type": "integer"}, "max_seconds": {"type": "integer"}},
     screen_watch, "read", None, ("region", "every_ms", "max_seconds")),
    ("screen_drag", "Drag from one target to another in the window last looked at (move a card, draw a line), "
     "or through `points` for a stroke (then from and to are left out).",
     {"from": TARGET, "to": TARGET,
      "points": {"type": "array", "items": {"type": "string"},
                 "description": "a stroke: 2 to 400 points like \"@120,48\", window pixels of the last screen_find"}},
     screen_drag, "act", drag_facts),
    ("screen_scroll", "Scroll the wheel over a target (empty: the middle of the window) of the window in use.",
     {"target": TARGET, "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
      "amount": {"type": "integer", "description": "wheel steps, 1 to 20"}},
     screen_scroll, "act", target_facts),
    ("screen_read", "Read the window in use by sight: its text (OCR), and with a question, a vision model's "
     "answer when one may see it. Empty question: the text only. A question goes to the vision model and costs "
     "about 2 s, while marks and the window's text come without one: ask one only when marks and text cannot "
     "answer it.",
     {"question": {"type": "string"}}, screen_read, "read", None),
]

for _n, _d, _p, _run, _effect, _facts, *_opt in TOOLS:
    register(Tool(name=_n, description=_d, parameters=params(_p, *_opt), run=unless_stopped(_safe(_n, _run)), toolset="screen",
                  effect=_effect, available=available, facts=facts_unless_stopped(_facts)))
