"""cuse's computer use as an MCP server over stdio (docs/designs/computer-use-next.md, section 7).

    python -m cuse.mcp_device [--mode ask|edits|goal] [--goal "the person's request"]
                              [--toolsets app,screen] [--images] [--no-elicit] [--manifest FILE]

Other harnesses (Claude Code, Hermes, the head-to-head bench) get cuse's device tools: app_*,
screen_* and look. **Every call still passes cuse's gate**, with a session of its own:

- the gate is cuse's own (`cuse.gate.Gate` through `cuse.approve.decide`, the path a run takes),
  in `ask` mode unless --mode says otherwise, so an outside harness gets cuse's safety;
- when the gate asks, the person is asked through the client (MCP elicitation). A client that
  cannot ask, or --no-elicit, gets a refusal that says what the gate wanted to ask: never a yes;
- --goal is the person's request as the person who starts the server wrote it; the gate judges
  "the request's words ask for it" by it. A client cannot change it;
- a capability manifest (--manifest, section 8) can fix a ceiling for the whole server;
- the session log is runs/sessions/<id> like any run's.

Results are the tools' own text. With --images, a screenshot the tool kept for the driver (its
passwords blacked out, unless cuse.toml says [screen] passwords = "uncensored") is returned as an image block too.
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import sys
import threading
from pathlib import Path

DEVICE_TOOLSETS = ("app", "screen")
EXTRA_TOOLS = ("look",)
ELICIT_WAIT = 300               # seconds the person has to answer a question from the gate ([limits] device.elicit_wait)
PY_TYPES = {"string": str, "integer": int, "boolean": bool, "number": float, "array": list, "object": dict}


class Device:
    """The server's one context: a session, cuse's gate, the device tools."""

    def __init__(self, mode="ask", goal="", toolsets=DEVICE_TOOLSETS, images=False, manifest=None,
                 root: Path | None = None, config=None, approver=None, source="mcp_device"):
        from . import config as cfgmod
        from .gate import Gate
        from .session import Session
        from .tools import registry
        from .types import Context
        registry.load()
        self.config = config or cfgmod.load()
        if mode not in cfgmod.MODES:
            raise ValueError(f"mode must be one of {', '.join(cfgmod.MODES)}")
        self.config.mode = mode
        if manifest is not None:
            self.config.manifest = manifest
        root = root or Path(self.config.root if hasattr(self.config, "root") else ".") / "runs" / "sessions"
        self.root, self.source = root, source
        self.session = Session.new(goal or f"(cuse.{source}: cuse's tools for another harness)", root=root,
                                   workdir=str(Path.cwd()), source=source)
        self.ctx = Context(goal=goal, session=self.session, workdir=Path.cwd(), config=self.config)
        self.ctx.gate = Gate(self.config, None, driven=True)
        self.ctx.approver = approver
        if isinstance(approver, ElicitApprover) and approver.config is None:
            approver.config = self.config
        # Never the elevated helper from here: the admin tick is the person's, in a visible session.
        self.ctx.state.update(driver_sees=bool(images), mcp_device=True, admin_auto=False, visible=False, no_admin=True)
        self.tools = {t.name: t for t in registry.tools_for(list(toolsets))
                      if t.available()}
        for name in EXTRA_TOOLS if set(toolsets) & set(DEVICE_TOOLSETS) else ():   # not for cuse.mcp_settings
            t = registry.get(name)
            if t is not None and t.available():
                self.tools[name] = t
        from .actions import Actions
        self.actions = Actions(self.ctx)
        self.lock = threading.Lock()        # one device call at a time: one pointer, one keyboard
        # One thread for every call, with COM and UI Automation set up on it once (a pooled
        # thread without them cannot read a window).
        from concurrent.futures import ThreadPoolExecutor
        self.executor = ThreadPoolExecutor(max_workers=1, initializer=_com_thread, thread_name_prefix="device")

    def call(self, name: str, args: dict) -> "ToolResult":
        """The gate, then the tool: what a run does for one call."""
        from . import approve, typed
        from .tools import stopped
        from .types import ToolResult
        tool = self.tools.get(name)
        if tool is None:
            return ToolResult(f"{name} is not one of cuse's tools on this server.", ok=False)
        with self.lock:
            if (refused := stopped.held(tool)) is not None:
                return refused
            from . import undo
            from .loop import _Seen
            call_id = f"mcp-{name}"
            if self.ctx.cancel.is_set():
                return ToolResult("Stopped.", cancelled=True)
            gate = _Seen(self.ctx.gate)
            try:
                with undo.preparing(self.ctx, call_id):
                    allowed, message = approve.decide(gate, self.ctx.approver, tool, args, self.ctx)
            except Exception as e:                  # a broken gate fails closed
                allowed, message = False, f"Not run: the permission check failed ({type(e).__name__})."
            if not allowed:
                undo.discard(self.ctx, call_id)
                self.session.append("tool", call_id=f"mcp-{name}", name=name, args=typed.scrub(name, args), content=message,
                                    ok=False, changed=False, data={"gate": "refused"})
                return ToolResult(message, ok=False, changed=False, data={"gate": "refused"})
            decision = gate.decision
            self.actions.prepare(tool, args, call_id, {decision.kind, *decision.kinds} if decision else set())
            result = self.actions.invoke(tool, args, call_id, self.ctx.cancel.is_set, lambda: tool.run(args, self.ctx))
            self.actions.settle(call_id, result)
            if message:
                result.text = f"{message}\n{result.text}"
            self.session.append("tool", call_id=f"mcp-{name}", name=name, args=typed.scrub(name, args), content=result.text,
                                ok=result.ok, changed=result.changed, signature=result.signature,
                                outcome=result.outcome, uncertain=result.uncertain, dispatched=result.dispatched,
                                confidence=result.confidence, evidence=result.evidence,
                                data={k: v for k, v in (result.data or {}).items() if k != "image"})
            return result

    def close(self) -> None:
        self.ctx.cancel.set()
        from .tools import app
        try:
            app.close(self.ctx)                 # only the windows this server's calls opened
        except Exception:
            pass
        try:
            from .tools import browser
            browser.close(self.ctx)
        except Exception:
            pass
        try:
            self.session.append("end", status="closed", answer="")
        except Exception:
            pass


def _com_thread():
    try:
        import comtypes
        comtypes.CoInitialize()
        import uiautomation as auto
        auto.InitializeUIAutomationInCurrentThread()
    except Exception:
        pass


class ElicitApprover:
    """The gate's question put to the person through the MCP client (elicitation). Anything but
    an explicit yes is a no."""

    def __init__(self, loop):
        self.loop = loop
        self.ctx = None                     # the MCP request context of the call under way
        self.config = None                  # the Device's config, for [limits] device.elicit_wait

    def ask(self, tool, args, decision) -> str:
        if self.ctx is None:
            return "no"
        from pydantic import BaseModel

        class Answer(BaseModel):
            allow: bool = False

        message = (f"cuse's gate asks before {tool.name}: {decision.reason or decision.kind}. "
                   "Allow it this once?")
        try:
            fut = asyncio.run_coroutine_threadsafe(self.ctx.elicit(message, Answer), self.loop)
            from . import limits
            got = fut.result(limits.get(self.config, "device.elicit_wait"))
        except Exception:
            return "no"
        data = getattr(got, "data", None)
        return "once" if getattr(got, "action", "") == "accept" and data is not None and data.allow else "no"


def _py_name(key: str) -> str:
    import keyword
    return key + "_" if keyword.iskeyword(key) else key


ZERO = {"string": "", "integer": 0, "number": 0, "boolean": False, "array": [], "object": {}}


def _zeros(schema: dict, args: dict) -> dict:
    """A required parameter the client left out, as the empty value a run's model sends for it."""
    out = dict(args)
    for key in schema.get("required") or ():
        if key not in out:
            kind = (schema.get("properties") or {}).get(key, {}).get("type")
            if isinstance(kind, str) and kind in ZERO:
                out[key] = type(ZERO[kind])()           # a new [] or {} each time
    return out


def _signature(schema: dict, lenient: bool = False):
    """A Python signature for a tool's JSON schema, so the MCP server lists the same parameters.
    lenient: every parameter optional (cuse's strict schemas require them all; _zeros fills them)."""
    from mcp.server.mcpserver import Context
    params = [inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context)]
    required = set() if lenient else set(schema.get("required") or ())
    annotations = {"ctx": Context}
    for key, prop in (schema.get("properties") or {}).items():
        kind = PY_TYPES.get(prop.get("type") if isinstance(prop.get("type"), str) else "string", str)
        default = inspect.Parameter.empty if key in required else None
        ann = kind if key in required else (kind | None)
        name = _py_name(key)
        if name != key:                 # "from" (screen_drag): listed under its own name all the same
            from typing import Annotated
            from pydantic import Field
            ann = Annotated[ann, Field(alias=key)]
        params.append(inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=ann))
        annotations[name] = ann
    return inspect.Signature(params), annotations


def _content(result, images: bool):
    """The tool's result for the client: its text, and an image it kept for the driver."""
    from mcp.server.mcpserver import Image
    text = result.text if result.ok else f"[not done] {result.text}"
    path = (result.data or {}).get("image_path")
    if images and path and Path(path).exists():
        return [text, Image(path=path)]
    return text


DEVICE_INSTRUCTIONS = (
    "cuse's computer use for Windows: app_* reads and drives app windows through UI Automation, "
    "screen_* works windows by sight, look reads one window three ways. Every call passes cuse's "
    "gate; a refusal says why and what to do instead.")


def build(device: Device, approver: ElicitApprover | None = None, images: bool = False,
          name: str = "cuse-device", instructions: str = DEVICE_INSTRUCTIONS, lenient: bool = False):
    """The MCP server with one tool per cuse tool in `device.tools`, each through `device.call`.
    lenient: parameters are optional for the client and a left-out one is its empty value."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations
    server = MCPServer(name, instructions=instructions)
    for name, tool in device.tools.items():
        sig, annotations = _signature(tool.parameters, lenient)

        def make(name=name):
            async def fn(*, ctx, **kwargs):
                schema = device.tools[name].parameters
                names = {_py_name(k): k for k in (schema.get("properties") or {})}
                args = {names.get(k, k): v for k, v in kwargs.items() if v is not None}
                if lenient:
                    args = _zeros(schema, args)
                if approver is not None:
                    approver.ctx = ctx
                try:
                    result = await asyncio.get_running_loop().run_in_executor(
                        device.executor, device.call, name, args)
                finally:
                    if approver is not None:
                        approver.ctx = None
                return _content(result, images)
            return fn
        fn = make()
        fn.__signature__ = sig
        fn.__annotations__ = {**annotations, "return": object}
        fn.__name__ = name
        server.add_tool(fn, name=name, description=tool.description,
                        annotations=ToolAnnotations(readOnlyHint=tool.effect == "read"))
    return server


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cuse.mcp_device")
    ap.add_argument("--mode", default="ask")
    ap.add_argument("--goal", default="")
    ap.add_argument("--toolsets", default=",".join(DEVICE_TOOLSETS))
    ap.add_argument("--images", action="store_true")
    ap.add_argument("--no-elicit", action="store_true")
    ap.add_argument("--manifest", default="")
    ap.add_argument("--own-desktop", action="store_true", help="[desktop] own = on: apps open on cuse's own desktop")
    a = ap.parse_args(argv)
    manifest = None
    if a.manifest:
        from .gate import load_manifest
        manifest = load_manifest(Path(a.manifest))
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    approver = None if a.no_elicit else ElicitApprover(loop)
    device = Device(a.mode, a.goal, tuple(t for t in a.toolsets.split(",") if t), a.images, manifest,
                    approver=approver)
    if a.own_desktop:
        device.config.desktop = {**(device.config.desktop or {}), "own": "on"}
        from .tools import app as app_tools
        why = app_tools.use_own_desktop(device.config.desktop)
        if why:
            print(f"cuse's own desktop could not be made ({why})", file=sys.stderr)
    server = build(device, approver, a.images)
    try:
        loop.run_until_complete(server.run_stdio_async())
    finally:
        device.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
