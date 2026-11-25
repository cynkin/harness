"""cuse as a library (docs/sdk.md, docs/designs/reach.md section 4).

    from cuse import sdk
    outcome = sdk.run("summarise notes.txt", workdir="C:/work", mode="ask")
    d = sdk.device(); d.tools(); d.call("look", {})

A thin wrapper: `run` is `cuse.loop.run` with the app's own gate, a callback approver and an event
listener; `device` is the `cuse.mcp_device` tool set in this process, every call through the gate.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable

from .approve import Approver
from .loop import Outcome

__all__ = ["run", "device", "Outcome"]


class _CallbackApprover(Approver):
    """Asks `approve(question, facts) -> bool`; no callback, or one that fails, is a no."""

    def __init__(self, approve: Callable[[str, dict], bool] | None):
        self.approve = approve
        self.asked: list[tuple[str, dict]] = []

    def ask(self, tool, args, decision):
        question = str(decision.reason or f"May cuse run {tool.name}?")
        facts = {"tool": tool.name, "args": dict(args or {}), "kind": decision.kind,
                 "verdict": decision.verdict, "reason": decision.reason}
        self.asked.append((question, facts))
        if self.approve is None:
            return "no"
        try:
            return "once" if self.approve(question, facts) else "no"
        except Exception:
            return "no"


def run(goal: str, workdir=None, mode: str = "ask", toolsets: Iterable[str] | None = None,
        on_event: Callable[[dict], None] | None = None,
        approve: Callable[[str, dict], bool] | None = None, **loop_kwargs) -> Outcome:
    """Run `goal` and return the loop's Outcome (status, answer, steps, usage, session_id).

    workdir   the working folder (default: the current one); the run stays inside it.
    mode      "plan" | "ask" | "edits" | "goal" (cuse.config.MODES), as on the command line.
    toolsets  tool sets to offer (default: the configuration's).
    on_event  called with each event dict the run logs (steps, tool results, approvals).
    approve   (question, facts) -> bool, asked when the gate asks the person; True is "once".
              Default: every such question is refused. Anything the gate denies stays denied.
    Other keyword arguments (driver=, gate=, checker=, config=, ...) go to cuse.loop.run.
    """
    from . import config as cfgmod
    from . import loop
    from .session import Session
    wd = Path(workdir or Path.cwd()).resolve()
    cfg = loop_kwargs.pop("config", None) or cfgmod.load(workdir=wd)
    if mode not in cfgmod.MODES:
        raise ValueError(f"mode must be one of {', '.join(cfgmod.MODES)}")
    cfg.mode = mode
    session = loop_kwargs.pop("session", None) or Session.new(
        goal, root=Path(cfg.root) / "runs" / "sessions", workdir=wd)
    if on_event is not None:
        session.listener = on_event
    approver = loop_kwargs.pop("approver", None) or _CallbackApprover(approve)
    loop_kwargs.setdefault("state", {"ask_user": lambda q: ""})
    return loop.run(goal, config=cfg, approver=approver, session=session, toolsets=toolsets,
                    workdir=wd, **loop_kwargs)


class _DeviceHandle:
    """The device tools in this process: `tools()` lists names, `call(name, args)` runs one
    through the gate and returns the tool's ToolResult. `close()` ends its session."""

    def __init__(self, inner):
        self._d = inner

    def tools(self) -> list[str]:
        return sorted(self._d.tools)

    def call(self, name: str, args: dict | None = None):
        return self._d.call(name, dict(args or {}))

    def close(self) -> None:
        self._d.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def device(mode: str = "ask", goal: str = "", approve: Callable[[str, dict], bool] | None = None,
           **kwargs) -> _DeviceHandle:
    """cuse's app_*, screen_* and look tools in this process (see cuse.mcp_device.Device)."""
    from .mcp_device import Device
    return _DeviceHandle(Device(mode=mode, goal=goal, approver=_CallbackApprover(approve), **kwargs))
