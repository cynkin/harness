"""Seeing and pointing inside a web page (internal notes, "Tools").

For what the page's controls cannot give: pictures, canvas, maps, puzzles, a check drawn in a
frame from another site. `browser_look` asks the vision model about a screenshot of the run's
tab; `browser_point` clicks, double-clicks, hovers or drags at a place in the page, given as
words (the vision model finds it) or as "x,y" in page pixels. Input goes through the browser
(CDP), so it works in a hidden browser and reaches frames from other sites; it never moves the
person's pointer. Nothing here knows any site or any kind of check.
"""
from __future__ import annotations

import io
import math
import random
import re
import time

from agent.native import stop

from .. import judged, limits
from ..types import Context, Tool, ToolResult
from . import browser as web
from . import browser_files, browser_press
from .registry import params, register
from .stopped import facts_unless_stopped

XY = re.compile(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*")
ACTIONS = ("click", "double", "hover", "drag")


def _shot(page):
    """The tab as a PIL image, and the device-pixel ratio to turn its pixels into page pixels."""
    from PIL import Image
    img = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
    try:
        dpr = float(page.evaluate("window.devicePixelRatio") or 1) or 1.0
    except Exception:
        dpr = 1.0
    return img, dpr


def _save(img, ctx: Context) -> str:
    folder = (ctx.workdir or ".")
    from pathlib import Path
    out = Path(folder) / ".cuse" / "shots"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"page-{int(time.time() * 1000)}.png"
    img.save(path)
    from ..gate import made_by_tool
    made_by_tool(ctx, path)
    return str(path)


POINT_PROMPT = ("The image is {size} pixels. Give the centre of this, in the image's own pixels, as "
                "exactly `x,y` and nothing else (x from the left edge, y from the top edge): ")


def _locate_hosted(config, spec: str, img, description: str) -> tuple[float, float]:
    """Where `description` is in `img` (its pixels), asked of the hosted vision model `spec` alone.
    The reply must be exactly "x,y" inside the picture as sent; anything else is refused."""
    from . import system
    text, (sw, sh) = system.ask_hosted(config, spec, img, POINT_PROMPT + description,
                                       max_tokens=limits.get(None, "sight.pick_tokens"))
    reply = text.strip().strip("`").strip()
    if reply.startswith("(") and reply.endswith(")"):
        reply = reply[1:-1]
    m = XY.fullmatch(reply)
    if not m:
        raise ValueError(f"the vision model did not give x,y for {description[:60]!r} "
                         f"(it said {web.render.quote(text, 60)}). Describe the target differently or give x,y.")
    x, y = float(m.group(1)), float(m.group(2))
    if not (0 <= x <= sw and 0 <= y <= sh):
        raise ValueError(f"the vision model's point ({x:g}, {y:g}) is outside the {sw}x{sh} picture. "
                         "Describe the target differently or give x,y.")
    return x * img.width / sw, y * img.height / sh


def _where(spec: str, img, dpr: float, config=None) -> tuple[float, float, str]:
    """`spec` as page pixels: "x,y" as given, or words the vision model finds in the shot."""
    m = XY.fullmatch(spec or "")
    if m:
        return float(m.group(1)), float(m.group(2)), f"({m.group(1)}, {m.group(2)})"
    from . import system
    choice = system.vision_choice(config) if config is not None else None
    if choice is not None and choice[0] == "hosted":
        x, y = _locate_hosted(config, choice[1], img, spec)
    else:
        from agent import vision
        x, y = vision.locate(img, spec)
    return x / dpr, y / dpr, f"{web.render.quote(spec, 80)} at ({round(x / dpr)}, {round(y / dpr)})"


def _mouse(page, kind: str, x: float, y: float, held: bool = False, count: int = 1) -> None:
    event = {"type": kind, "x": x, "y": y}
    if kind != "mouseMoved" or held:
        event.update(button="left", buttons=1 if (held or kind == "mousePressed") else 0, clickCount=count)
    page.call("Input.dispatchMouseEvent", **event)


GLIDE_SECONDS = 6.0     # one glide's budget: a page whose input stalls must not push the call past its limit


def _glide(page, a: tuple[float, float], b: tuple[float, float], held: bool, at: list | None = None) -> None:
    """Move from a to b along an eased path, as a hand does: a slider or a puzzle piece that
    follows the pointer gets every point on the way, not one jump. Past GLIDE_SECONDS (a page
    whose input events stall, as headless Chrome does at times) the rest is one move to b. `at`: kept as the
    point the pointer has got to."""
    dist = math.dist(a, b)
    steps = max(8, min(60, int(dist / 10)))
    nx, ny = ((a[1] - b[1]) / dist, (b[0] - a[0]) / dist) if dist else (0.0, 0.0)
    began = time.monotonic()
    for i in range(1, steps + 1):
        if time.monotonic() - began > GLIDE_SECONDS:
            break
        t = i / steps
        e = t * t * (3 - 2 * t)
        wobble = math.sin(math.pi * t) * random.uniform(-1.5, 1.5)
        x, y = a[0] + (b[0] - a[0]) * e + nx * wobble, a[1] + (b[1] - a[1]) * e + ny * wobble
        _mouse(page, "mouseMoved", x, y, held=held)
        if at is not None:
            at[:] = x, y
        time.sleep(random.uniform(0.008, 0.02))
    _mouse(page, "mouseMoved", b[0], b[1], held=held)


def browser_look(args: dict, ctx: Context) -> ToolResult:
    page = web._page(ctx)
    if page is None:
        return web._no_page()
    question = (args.get("question") or "").strip()
    if not question:
        return ToolResult("question is empty: ask one thing about the page.", ok=False)
    from . import system
    choice = system.vision_choice(ctx.config)
    if choice is None:
        return ToolResult("no vision model is set (models.vision in cuse.toml).", ok=False)
    model = choice[1]
    img, dpr = _shot(page)
    path = _save(img, ctx)
    answer = " ".join(system.ask_vision(ctx.config, choice, img, question).split())
    if not answer:
        return ToolResult("the vision model gave no answer. Ask a simpler, more specific question.", ok=False,
                          data={"path": path})
    w, h = round(img.width / dpr), round(img.height / dpr)
    return ToolResult(f"looking at the page ({w}x{h} page pixels): {answer[:1500]}",
                      data={"path": path, "model": model})


def browser_point(args: dict, ctx: Context) -> ToolResult:
    page = web._page(ctx)
    if page is None:
        return web._no_page()
    if (r := web._dialog_open(page)):
        return r
    action = (args.get("action") or "click").strip().lower()
    if action not in ACTIONS:
        return ToolResult(f"action must be one of {', '.join(ACTIONS)}, not {action!r}.", ok=False)
    target = (args.get("target") or "").strip()
    to = (args.get("to") or "").strip()
    if not target:
        return ToolResult('target is empty: say where, in words or as "x,y" page pixels.', ok=False)
    if action == "drag" and not to:
        return ToolResult('a drag needs `to`: where to let go, in words or as "x,y".', ok=False)
    before, watched = ctx.state.get("browser_seen"), False
    was, spots = judged.take("browser_point", args, ctx), _spots(ctx, page)
    ctx.state.pop("browser_spots", None)            # good for this one call
    x, y, said = spots(target)
    x2, y2, said2 = spots(to) if action == "drag" else (x, y, said)
    _glide(page, (max(0.0, x - random.uniform(40, 90)), max(0.0, y + random.uniform(-30, 30))), (x, y), False)
    if was is not None and action != "hover":       # after the pointer came: what it brings up can lie over what was judged
        places = [[x, y], [x2, y2]][:2 if action == "drag" else 1]
        now = browser_press.at_places(ctx, web._form_info(ctx, places), places)
        if why := judged.changed(was, {"press": now}):
            return ToolResult(why, ok=False, changed=False)
    if action == "hover":
        words = f"pointed at {said}"
    elif action == "drag":
        _mouse(page, "mousePressed", x, y)
        at, drop = [x, y], (x2, y2)
        try:
            time.sleep(random.uniform(0.08, 0.16))
            _glide(page, (x, y), (x2, y2), True, at)
            time.sleep(random.uniform(0.05, 0.12))
            stop.refuse()
        except stop.ControlStopped:
            drop = at               # where it is: at its end the drag would still be made
            raise
        finally:                    # the button is let go whatever happened: never left held for the next call
            try:
                _mouse(page, "mouseReleased", *drop)
            except Exception:  # noqa: BLE001
                pass
        words = f"dragged from {said} to {said2}"
    else:
        watched = browser_files.watch(page, before)
        for n in range(1, 3 if action == "double" else 2):
            _mouse(page, "mousePressed", x, y, count=n)
            time.sleep(random.uniform(0.04, 0.09))
            _mouse(page, "mouseReleased", x, y, count=n)
        words = f"{'double-clicked' if action == 'double' else 'clicked'} {said}"
    time.sleep(0.3)
    if watched and (asked := browser_files.asked(page)):
        words += f". {asked.rstrip('.')}"
    state = web._look(ctx, page)
    return ToolResult(f"{words}.\n" + web._full(page, state), changed=web._sign(state) != web._sign(before),
                      signature=web._sign(state))


SPOT_KEPT = 20.0        # seconds; a click on a picture that was found longer ago looks again


def _spots(ctx: Context, page):
    """spots(target) -> (x, y, its words), as _where. A place in words is looked for by the vision model once: the gate asks
    first (_point_facts) and the click then uses the same answer, as long as the page has not been read again since and the
    answer is not older than SPOT_KEPT (a picture can change while the person thinks)."""
    seen, shot = ctx.state.get("browser_seen"), []
    kept = ctx.state.get("browser_spots") or {}
    if kept.get("read") is not seen or not kept:
        kept = ctx.state["browser_spots"] = {"read": seen, "at": {}}

    def spots(target: str) -> tuple[float, float, str]:
        if XY.fullmatch(target):
            return _where(target, None, 1.0)
        if target not in kept["at"] or time.monotonic() - kept["at"][target][0] > SPOT_KEPT:
            if not shot:
                shot.append(_shot(page))
            try:
                found = _where(target, *shot[0], ctx.config)
            except ValueError as e:                 # it is not there: the call says so, and looks no second time
                found = e
            kept["at"][target] = (time.monotonic(), found)
        found = kept["at"][target][1]
        if isinstance(found, ValueError):
            raise found
        return found
    return spots


def _point_facts(args: dict, ctx: Context) -> dict:
    """A click by place is judged as browser_click on the control there (`press`, issue 134), and can press a form's button:
    "x,y" is looked up in the page; for words any form of the page counts (browser.SENT_JS, issue 94). Words are found here
    when a vision model is set, so that what is there is known before the click; the click does not look again."""
    out = web._page_facts(lambda a: f"{a.get('action') or 'click'} {a.get('target', '')}"[:120])(args, ctx)
    action = str(args.get("action") or "click").strip().lower()
    target, to = (str(args.get(k) or "").strip() for k in ("target", "to"))
    page = ctx.state.get("browser")
    if action not in ("click", "double", "drag") or not target or page is None or (action == "drag" and not to):
        return out
    ctx.state.pop("browser_unread", None)
    info, press, known = None, None, bool(XY.fullmatch(target))
    from . import system
    if known or system.vision_choice(ctx.config) is not None:
        spots = _spots(ctx, page)
        try:
            places = [list(spots(target)[:2])]
            info = web._form_info(ctx, places)
            press = browser_press.at_places(ctx, info, places)
            if action == "drag" and press:          # a click only when it ends on the control it began on
                places.append(list(spots(to)[:2]))
                press = browser_press.at_places(ctx, web._form_info(ctx, places), places)
        except Exception:  # noqa: BLE001            it could not be found: the call will say so
            pass
    if press is None and action != "drag":
        press = browser_press.at_places(ctx, None, [])
    if press:
        if press.get("unsure"):                     # an answer for one place is none for another
            press["unsure"] += f" ({web.render.clean(' to '.join(filter(None, (target, to))))[:120]})"
        out["press"] = press
    if action != "drag" and known and not web._password_frames(ctx):
        out.update(web._password_to(ctx, [info], "press"))
    elif action != "drag":
        out.update(web._password_anywhere(ctx))
    return out


register(Tool(
    name="browser_look",
    description="Ask the vision model one question about a picture of the page as it is now: images, "
                "canvas, maps, puzzles, a check drawn in a frame. Works in a hidden browser. Positions it "
                "gives are page pixels, for browser_point.",
    parameters=params({"question": {"type": "string", "description": "One specific question."}}),
    run=web._safe("browser_look", browser_look), toolset="browser", effect="read",
    available=web.available))

register(Tool(
    name="browser_point",
    description="Click, double-click, hover or drag at a place in the page that has no control id: an "
                "image tile, a canvas, a slider, a puzzle piece. `target` (and `to` for a drag) is words "
                "the vision model finds, or \"x,y\" in page pixels. Reaches frames from other sites; works "
                "in a hidden browser; never moves the person's pointer. Returns the page read after.",
    parameters=params({"target": {"type": "string"},
                       "action": {"type": "string", "enum": list(ACTIONS)},
                       "to": {"type": "string", "description": "for a drag: where to let go"}},
                      optional=("action", "to")),
    run=web._safe("browser_point", browser_point), toolset="browser", effect="act",
    available=web.available,
    facts=facts_unless_stopped(_point_facts)))
