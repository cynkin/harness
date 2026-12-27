"""The clipboard, screenshots, and `look`: how a text-only driver sees the screen.

The driver cannot read images, so `look` takes a screenshot and puts one question about it to the
`vision` role's model, which answers in words. `screenshot` only saves the picture, for the log
or for a file the goal asks for.
"""
from __future__ import annotations

import contextlib
import tempfile
import time
from pathlib import Path

from .. import limits
from ..types import Context, Tool, ToolResult
from .files import safe
from .registry import params, register
from .stopped import unless_stopped



# ------------------------------------------------------------------ clipboard

@safe("The clipboard may be held by another program: try again in a moment.")
def clipboard_read(args: dict, ctx: Context) -> ToolResult:
    from agent import clipboard
    text = clipboard.read()
    if text is None:
        return ToolResult("the clipboard holds no text (it may be empty or hold an image or files).")
    cap = limits.get(ctx.config, "apps.clipboard_chars")
    cut = text if not cap or len(text) <= cap else text[:cap] + \
        f"\n[... {len(text) - cap} more characters]"
    return ToolResult(f"the clipboard holds {len(text)} characters:\n{cut}")


@safe("The clipboard may be held by another program: try again in a moment.")
def clipboard_write(args: dict, ctx: Context) -> ToolResult:
    from agent import clipboard
    text = args.get("text") or ""
    if not clipboard.write(text):
        return ToolResult("could not put the text on the clipboard (another program holds it). Try again.",
                          ok=False)
    return ToolResult(f"put {len(text)} characters on the clipboard.", changed=True)


# ------------------------------------------------------------------ screenshot, look

def _pointer_hidden(ctx: Context):
    """The browser pointer (docs/designs/live-view.md) out of sight while the screen is taken:
    the model never sees it."""
    page = ctx.state.get("browser")
    hidden = getattr(page, "pointer_hidden", None) if getattr(page, "pointer", None) else None
    return hidden() if hidden else contextlib.nullcontext()


def _capture(target: str):
    """A PIL image of the whole screen, or of the window in front."""
    from agent import primitives
    frame = primitives.screenshot()
    if target == "window":
        handle = primitives.active_window()
        image = primitives.window_image(handle, frame) if handle else None
        if image is None:
            raise RuntimeError("the window in front could not be captured (minimised or too small)")
        return image
    return frame


def _shots_dir(ctx: Context) -> Path:
    session = getattr(ctx, "session", None)
    folder = Path(session.dir) / "shots" if session is not None else Path(tempfile.gettempdir()) / "cuse-shots"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _save(image, ctx: Context) -> Path:
    folder = _shots_dir(ctx)
    n = ctx.state.get("shots", 0) + 1
    ctx.state["shots"] = n
    path = folder / f"shot-{n:03d}-{time.strftime('%H%M%S')}.png"
    image.save(path, "PNG")
    from ..gate import made_by_tool
    made_by_tool(ctx, path)
    return path


@safe("Try target screen; the screen may be locked or switching.")
@unless_stopped
def screenshot(args: dict, ctx: Context) -> ToolResult:
    target = (args.get("target") or "screen").strip().lower()
    if target not in ("screen", "window"):
        return ToolResult(f"target is {target!r}: screen or window.", ok=False)
    image = None
    if target == "window":
        # speed-screen.md 16: the window in use (the app's own picture), not whatever is in front:
        # a terminal over the app was saved instead of it.
        from . import screen
        with contextlib.suppress(Exception):
            hwnd, refused = screen._pick_window(ctx, 0)
            if hwnd and not refused:
                shot = screen._capture(ctx, hwnd)
                image = shot.image if shot is not None else None
    if image is None:
        with _pointer_hidden(ctx):
            image = _capture(target)
    path = _save(image, ctx)
    return ToolResult(f"saved a screenshot of the {target}: {path} ({image.width}x{image.height}, "
                      f"{path.stat().st_size} bytes). You cannot see it; use look to ask about it.",
                      data={"path": str(path)})


def _vision_model(config) -> str | None:
    """The first Ollama model of the vision role, or None. The role is read on its own: an
    empty one must not fall back to the driver, which cannot see."""
    for spec in (getattr(config, "models", {}) or {}).get("vision") or []:
        provider, _, model = spec.partition(":")
        if provider == "ollama" and model:
            return model
    return None


def vision_choice(config) -> tuple[str, str] | None:
    """The first usable model of the vision role: ("ollama", model) or ("hosted", "provider:model")
    for a provider named in cuse.toml; None when the role has none. Only the role's own list is read
    (never the driver's), and a picture goes to this one model only, never down a chain."""
    providers = getattr(config, "providers", {}) or {}
    for spec in (getattr(config, "models", {}) or {}).get("vision") or []:
        provider, _, model = spec.partition(":")
        if not model:
            continue
        if provider == "ollama":
            return "ollama", model
        if provider in providers:
            return "hosted", spec
    return None


_ready = {"at": -1e9, "ok": False}


def available() -> bool:
    """A vision model is configured and, for Ollama, its host answers (a failure is checked again
    later). A hosted model is counted without a ping."""
    now = time.monotonic()
    if _ready["ok"] or now - _ready["at"] < limits.get(None, "sight.recheck"):
        return _ready["ok"]
    _ready["at"] = now
    try:
        from ..config import load
        choice = vision_choice(load())
        if choice is not None and choice[0] == "hosted":
            _ready["ok"] = True
        else:
            from agent import ollama
            _ready["ok"] = _vision_model(load()) is not None and bool(ollama.base())
    except Exception:
        _ready["ok"] = False
    return _ready["ok"]


def _hosted_model(spec: str, config):
    from .. import llm
    return llm.Model(spec, config)


def ask_hosted(config, spec: str, image, prompt: str, *, max_tokens: int) -> tuple[str, tuple[int, int]]:
    """Put `prompt` and `image` to the hosted model `spec` alone and return its words and the size
    of the picture as sent (width capped at sight.model_width). Raises on any failure."""
    import base64
    import io
    sent = image
    cap = limits.get(None, "sight.model_width")
    if cap and image.width > cap:
        k = cap / image.width
        sent = image.resize((cap, max(1, round(image.height * k))))
    buf = io.BytesIO()
    sent.save(buf, "PNG")
    uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt.replace("{size}", f"{sent.width}x{sent.height}")},
        {"type": "image_url", "image_url": {"url": uri}}]}]
    reply = _hosted_model(spec, config).chat(messages, max_tokens=max_tokens, thinking="off")
    return (reply.content or ""), (sent.width, sent.height)


def ask_vision(config, choice: tuple[str, str], image, question: str) -> str:
    """The vision model's plain answer to `question` about `image`, by whichever kind `choice` is."""
    if choice[0] == "ollama":
        return _ask(choice[1], image, question)
    text, _ = ask_hosted(config, choice[1], image, LOOK_PROMPT.format(question=question),
                         max_tokens=limits.get(None, "sight.answer_tokens"))
    return text


LOOK_PROMPT = ("Answer this question about the screenshot factually and briefly: {question}\n"
               "Describe only what is actually visible. If you cannot see the thing asked about, say so "
               "plainly rather than guessing what a screen like this usually shows.")


def _ask(model: str, image, question: str) -> str:
    from agent import ollama
    return ollama.generate(model, image=image, num_predict=limits.get(None, "sight.look_tokens"), label="vision: look", prompt=(
        f"Answer this question about the screenshot factually and briefly: {question}\n"
        f"Describe only what is actually visible. If you cannot see the thing asked about, say so "
        f"plainly rather than guessing what a screen like this usually shows."))


LOOK_MODES = ("answer", "tree", "marks", "screenshot")


def _look_window(args: dict, ctx: Context, mode: str, question: str) -> ToolResult:
    """The combined look (computer-use-next.md 2): one window as its accessibility tree (ids for
    app_click), as numbered marks (numbers for screen_click), or as a picture described (and, for
    a driver that can see, sent to it)."""
    from . import app, screen
    window = int(args.get("window") or 0)
    if mode == "tree":
        return app.app_read({"window": window, "mode": "controls"}, ctx)
    found = screen.screen_find({"window": window, "target": ""}, ctx)
    if mode == "marks" or not found.ok:
        return found
    read = screen.screen_read({"question": question or "What does this window show, and what can be done in it?"},
                              ctx)
    read.text += "\n" + found.text.split("\n", 1)[-1]
    return read


@safe("Try again in a moment, or read the window as text instead.")
@unless_stopped
def look(args: dict, ctx: Context) -> ToolResult:
    question = (args.get("question") or "").strip()
    mode = (args.get("mode") or "answer").strip().lower()
    if mode not in LOOK_MODES:
        return ToolResult(f"mode must be one of {', '.join(LOOK_MODES)}, not {mode!r}.", ok=False)
    if mode != "answer":
        return _look_window(args, ctx, mode, question)
    if not question:
        return ToolResult("question is empty: ask one thing about the screen.", ok=False)
    if args.get("window") is not None:
        # speed-screen.md 16: a question about a window is asked of that window's own picture
        # (with its text and marks), not of the whole screen, where another window may cover it.
        found = _look_window(args, ctx, "screenshot", question)
        if found.ok or int(args.get("window") or 0):
            return found
    model = _vision_model(ctx.config)
    choice = ("ollama", model) if model is not None else vision_choice(ctx.config)
    if choice is None:
        return ToolResult("no vision model is set (models.vision in cuse.toml). Read the screen as text "
                          "instead.", ok=False)
    model = choice[1]
    with _pointer_hidden(ctx):
        image = _capture("screen")
    path = _save(image, ctx)
    answer = " ".join((_ask(model, image, question) if choice[0] == "ollama"
                       else ask_vision(ctx.config, choice, image, question)).split())
    if not answer:
        return ToolResult("the vision model gave no answer. Ask a simpler, more specific question.", ok=False,
                          data={"path": str(path)})
    return ToolResult(f"looking at the screen: {answer[:1500]}", data={"path": str(path), "model": model})


register(Tool(
    name="clipboard_read",
    description="The text on the clipboard.",
    parameters=params({}),
    run=clipboard_read, toolset="system", effect="read"))

register(Tool(
    name="clipboard_write",
    description="Put text on the clipboard, for pasting into another program.",
    parameters=params({"text": {"type": "string", "description": "The text to copy."}}),
    run=clipboard_write, toolset="system", effect="act"))

register(Tool(
    name="screenshot",
    description="Save a screenshot of the screen or of the window in front as a PNG and get its path. "
                "You cannot see images: to know what is on the screen, use look.",
    parameters=params({"target": {"type": "string", "enum": ["screen", "window"],
                                  "description": "screen or window."}}),
    run=screenshot, toolset="system", effect="read"))

register(Tool(
    name="look",
    description="Ask one short question about what is on the screen now; a vision model looks and answers "
                "in words. For things text reads cannot give: images, charts, layout, what is showing. "
                "With a window and a mode, one window three ways: mode='tree' its controls with ids for "
                "app_click, 'marks' numbered marks for screen_click, 'screenshot' the picture described "
                "(and shown to a driver that can see). A question goes to the vision model and costs about "
                "2 s, while marks and the window's text come without a question: ask one only when marks "
                "and text cannot answer it.",
    parameters=params({"question": {"type": "string", "description": "One specific question."},
                       "window": {"type": "integer", "description": "a window's number from app_list, or 0"},
                       "mode": {"type": "string", "enum": list(LOOK_MODES)}}, optional=("window", "mode")),
    run=look, toolset="system", effect="read", available=available))
