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
from .registry import params, register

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
    Off unless `[desktop] handover = "on"` (the loader does not read that table yet: Opus)."""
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


def _capture(ctx: Context, hwnd: int):
    from agent.native import sight
    if _own():
        shot = _on(sight.capture, hwnd)
        # The screen-crop fallback would show the person's desktop, not this one: no picture instead.
        return None if shot is None or shot.covered else shot
    with _pointer_hidden(ctx, hwnd):
        return sight.capture(hwnd)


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
    """Keep the (blacked-out) picture of `shot` for the driver: data["image_path"], data["surface"]."""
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
        data["image_path"] = str(path)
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


# ------------------------------------------------------------------ looking

def _look(ctx: Context, hwnd: int) -> tuple[object, list, list, ToolResult | None]:
    """(shot, OCR items, accessibility boxes, refusal) for window `hwnd`, after the guard."""
    app = _app()
    if (r := app._guard(ctx, hwnd)):
        return None, [], [], r
    shot = _capture(ctx, hwnd)
    if shot is None:
        return None, [], [], _refuse("the window is minimised, hidden or too small to look at: restore it first.")
    from agent.native import sight
    ocr = sight.ocr_regions(shot.image)
    try:
        uia = _on(sight.uia_regions, hwnd, shot.rect)
    except Exception:
        uia = []
    return shot, ocr, uia, None


def _core(target: str) -> str:
    words = re.findall(r"[\w'&.-]+", target.lower())
    return " ".join(w for w in words if w not in STOP).strip()


def parse_target(target: str) -> tuple[str, object]:
    """("mark", n) | ("exact", text) | ("words", text)."""
    t = (target or "").strip()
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


def _find(ctx: Context, hwnd: int, target: str, avoid=()) -> dict:
    """Look at `hwnd` and find `target`. {"shot", "regions", "found" (Region|None), "route",
    "many" (several equal matches), "refusal", "seconds", "poor"}."""
    from agent.native import sight
    started = time.monotonic()
    shot, ocr, uia, r = _look(ctx, hwnd)
    if r:
        return {"refusal": r}
    regions = sight.candidates(ocr, uia, sight.edge_regions(shot.image))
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
    s.update(shot=shot, regions=regions, ocr=ocr, stale=False)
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
    if len(hits) == 1:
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
        if s.get("stale"):
            return None, None, "", _refuse("the window changed since the marks were made: call screen_find again.")
        region = next((r for r in s["regions"] if r.n == want), None)
        if region is None:
            return None, None, "", _refuse(f"there is no mark {want} in the last screen_find.")
        return shot, region, "mark", None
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


def _screen_point(ctx: Context, shot, region) -> tuple[tuple | None, ToolResult | None]:
    """The region's centre on the screen now; a window that moved is looked at again by the
    caller (Moved is raised through)."""
    from agent.native import sight
    try:
        return _on(sight.to_screen, shot, region.centre), None
    except ValueError as e:
        return None, _refuse(str(e))


def _covered(shot, point) -> ToolResult | None:
    """Nothing is sent when another window is at the point."""
    from agent.native import sight
    other = _on(sight.check_point, shot, *point)
    if other is None:
        return None
    app = _app()
    what = (f"{app.quote(other['title'] or '(no title)', 80)} ({app.DESKTOP.app_of(other['hwnd']) or 'another app'}, "
            f"process {other['pid']})") if other.get("hwnd") else "nothing (the edge of the screen)"
    same = other.get("pid") == shot.pid and other.get("hwnd")
    return _refuse(f"nothing was sent: at that point is {what}, not {_where(shot)}"
                   + (" — a window of the same app that appeared, likely a dialog: read it (screen_read or app_read) "
                      "and answer it first." if same else ". Bring the right window forward or deal with that one first."))


def _front(hwnd: int) -> bool:
    """The window in front, for keys; True when it is."""
    import ctypes
    from agent.native import sight
    if sight.foreground() == hwnd:
        return True
    try:
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.15)
    return sight.foreground() == hwnd


def _after(ctx: Context, before, box=None) -> tuple[object, bool, bool]:
    """Look, act, look: (the new shot, did the region change, did the window change)."""
    from agent.native import sight
    time.sleep(SETTLE if SETTLE != limits.get_default("sight.settle") else limits.get(ctx.config, "sight.settle"))
    after = _capture(ctx, before.hwnd)
    if after is None:
        return None, True, True
    region = sight.grow(box, 40, before.image.size) if box else None
    whole = sight.changed(before.image, after.image)
    there = sight.changed(before.image, after.image, region) if region else whole
    s = _st(ctx)
    s["shot"] = after
    s["change"] = ""
    if whole:
        s["stale"] = True
        try:
            ocr_after = sight.ocr_regions(after.image)
            s["change"] = change_summary(sight.changed_box(before.image, after.image), s.get("ocr") or [], ocr_after)
            s["ocr"] = ocr_after
        except Exception:
            pass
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


def _with_moved(ctx: Context, target: str, act):
    """Run `act(shot, region, route)`; if the window moved since the look, look again once
    (a target by mark number cannot be found again: the model is told to find it again)."""
    from agent.native import sight
    shot, region, route, r = _resolve(ctx, target)
    if r:
        return r
    try:
        return act(shot, region, route)
    except sight.Moved as e:
        if parse_target(target)[0] == "mark":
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
               "picking a mark", "grounding": "by the grounding model"}[found["route"]]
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
            from agent.native import posted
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
        if parse_target(target)[0] != "mark":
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


def screen_type(args: dict, ctx: Context) -> ToolResult:
    if _own():
        return _refuse(OWN_REAL_INPUT)
    from agent import primitives
    text = str(args.get("text") or "")
    if not text:
        return _refuse("text is empty.")
    shot = _st(ctx).get("shot")
    if shot is None:
        return _refuse("no window has been looked at: screen_find, then screen_click the field first.")
    if not _front(shot.hwnd):
        return _refuse(f"nothing was typed: {_where(shot)} is not in front and could not be brought there. "
                       "screen_click inside it first.")
    if (r := _turn(ctx)):
        return r
    primitives.type_text(text)
    after, _, whole = _after(ctx, shot)
    return ToolResult(f"Typed {len(text)} characters into {_where(shot)}."
                      + (_st(ctx).get("change", "") if whole else " Nothing visibly changed: the keyboard focus may not be in a field."),
                      changed=whole)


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
    if args.get("scancode"):
        return _scan_keys(ctx, shot, combos)
    gui = primitives.pyautogui
    for combo in combos:
        if not _front(shot.hwnd):
            return _refuse(f"stopped: {_where(shot)} is no longer in front, so the keys left were not sent.")
        names = [app.GUI_NAMES.get(k, k) for k in combo]
        gui.press(names[0]) if len(names) == 1 else gui.hotkey(*names)
    after, _, whole = _after(ctx, shot)
    return ToolResult(f"Pressed {' '.join('+'.join(c) for c in combos)} in {_where(shot)}."
                      + (" The window changed." + _st(ctx).get("change", "") if whole else " Nothing visibly changed."),
                      changed=whole)


def _real_input_turn(ctx: Context) -> ToolResult | None:
    """Before game input (the person's real keyboard and mouse): the screen unlocked, the person's
    turn respected and their own input paused (background-input.md: their pause wins)."""
    from agent import primitives
    if (r := _turn(ctx)):
        return r
    try:
        primitives.check_unlocked()
        primitives.check_turn()
        primitives.wait_for_pause()
        primitives.check_unlocked()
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
    for chord in chords:
        if not _front(shot.hwnd):
            return _refuse(f"stopped: {_where(shot)} is no longer in front, so the keys left were not sent.")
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
        return _refuse(f"{_where(shot)} is not in front: bring it forward with screen_click first.")
    if (r := _real_input_turn(ctx)):
        return r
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
    while time.monotonic() - start < limit:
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
    start, end = str(args.get("from") or "").strip(), str(args.get("to") or "").strip()
    if not start or not end:
        return _refuse("from and to are both needed: words, mark numbers, or \"exact text\".")
    s = _st(ctx)
    # Both ends from one look: the second resolve must not look again and renumber the first.
    shot, a, _, r = _resolve(ctx, start)
    if r:
        return r
    keep = (s.get("regions"), s.get("stale"))
    if parse_target(end)[0] == "mark":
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
    gui = primitives.pyautogui
    gui.mouseDown(p0[0], p0[1])
    try:
        steps = 12
        for i in range(1, steps + 1):
            gui.moveTo(round(p0[0] + (p1[0] - p0[0]) * i / steps), round(p0[1] + (p1[1] - p0[1]) * i / steps))
            time.sleep(0.02)
    finally:
        gui.mouseUp(p1[0], p1[1])
    box = (min(a.box[0], b.box[0]), min(a.box[1], b.box[1]), max(a.box[2], b.box[2]), max(a.box[3], b.box[3]))
    after, there, whole = _after(ctx, shot, box)
    return ToolResult(f"Dragged from {_what(a, s.get('regions'))} to {_what(b, s.get('regions'))} in {_where(shot)}."
                      + (" The window changed between the two points." if there else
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
        units = amount * 120 * (1 if way in ("up", "left") else -1)
        gui = primitives.pyautogui
        gui.hscroll(-units, point[0], point[1]) if way in ("left", "right") else gui.scroll(units, point[0], point[1])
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


def target_facts(args: dict, ctx: Context) -> dict:
    """screen_click and screen_scroll: the window's app and title, and the words inside and next
    to the target (OCR), since a click by sight has no role or label of its own."""
    target = str(args.get("target") or "").strip()
    f = _base_facts(ctx)
    region = _region_for_facts(ctx, target) if target else None
    inside = region.text if region is not None else ""
    f.update(label=(inside or target)[:120], target=target[:120], inside=inside[:120],
             near=_near(_st(ctx).get("ocr"), region.box if region is not None else None),
             action="click" if "button" in args else "scroll")
    if f["action"] == "click":
        f["button"] = str(args.get("button") or "left")
    return f


def drag_facts(args: dict, ctx: Context) -> dict:
    f = _base_facts(ctx)
    ocr = _st(ctx).get("ocr")
    a = _region_for_facts(ctx, str(args.get("from") or ""))
    b = _region_for_facts(ctx, str(args.get("to") or ""))
    f.update(action="drag", label=f"drag {(a.text if a else args.get('from')) or ''} to "
                                  f"{(b.text if b else args.get('to')) or ''}"[:120],
             inside=" | ".join(x.text for x in (a, b) if x is not None and x.text)[:120],
             near=" | ".join(_near(ocr, x.box) for x in (a, b) if x is not None)[:240])
    return f


def type_facts(args: dict, ctx: Context) -> dict:
    f = _base_facts(ctx)
    f.update(action="type", label="the field with the keyboard focus", secret=_focused_secret())
    return f


def key_facts(args: dict, ctx: Context) -> dict:
    f = _base_facts(ctx)
    f.update(action="key", label=f"keys {args.get('keys', '')}"[:120])
    return f


# ------------------------------------------------------------------ registration

def _safe(name: str, run):
    def wrapped(args: dict, ctx: Context) -> ToolResult:
        try:
            return run(args, ctx)
        except Exception as e:
            if type(e).__name__ in ("ScreenLocked", "FailSafeException"):
                return _refuse("Stopped: the screen is locked or the emergency stop was used. Nothing more was sent.")
            cause = (str(e).strip().splitlines() or [""])[0][:200]
            return ToolResult(f"{name} failed: {type(e).__name__}: {cause}", ok=False)
    return wrapped


TARGET = {"type": "string", "description": "words (\"the blue Export button at the top right\"), a mark number "
                                           "from the last screen_find, or \"exact text\" in quotation marks"}

TOOLS = [
    ("screen_find", "Look at a window (a number from app_list, or 0 for the window in use) and find a target in "
     "it by its text, or by a vision model when allowed; lists numbered marks of what is there. For windows "
     "whose controls app_read does not list: canvas apps, custom-drawn windows. target may be empty to list.",
     {"window": {"type": "integer", "description": "a window's number from app_list, or 0"}, "target": TARGET},
     screen_find, "read", None),
    ("screen_click", "Click a target in the window last looked at, by sight. Checks the window under the point "
     "first; says whether the window changed.",
     {"target": TARGET, "button": {"type": "string", "enum": ["left", "right", "middle"]},
      "count": {"type": "integer", "description": "1, or 2 for a double click"}},
     screen_click, "act", target_facts),
    ("screen_type", "Type text where the keyboard focus is in the window last looked at (screen_click the field "
     "first).", {"text": {"type": "string"}}, screen_type, "act", type_facts),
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
    ("screen_drag", "Drag from one target to another in the window last looked at (move a card, draw a line).",
     {"from": TARGET, "to": TARGET}, screen_drag, "act", drag_facts),
    ("screen_scroll", "Scroll the wheel over a target (empty: the middle of the window) of the window in use.",
     {"target": TARGET, "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
      "amount": {"type": "integer", "description": "wheel steps, 1 to 20"}},
     screen_scroll, "act", target_facts),
    ("screen_read", "Read the window in use by sight: its text (OCR), and with a question, a vision model's "
     "answer when one may see it. Empty question: the text only.",
     {"question": {"type": "string"}}, screen_read, "read", None),
]

for _n, _d, _p, _run, _effect, _facts, *_opt in TOOLS:
    register(Tool(name=_n, description=_d, parameters=params(_p, *_opt), run=_safe(_n, _run), toolset="screen",
                  effect=_effect, available=available, facts=_facts))
