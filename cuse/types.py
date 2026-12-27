"""The shared shapes of the harness. See docs/designs/harness.md, "Interfaces"."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from .approve import Approver
    from .config import Config
    from .gate import Gate
    from .session import Session


@dataclass
class ToolResult:
    text: str                       # what the model reads
    ok: bool = True                 # False: the call failed; text says why and what to try
    changed: bool | None = None     # action tools: did the surface change? None = not applicable
    signature: str | None = None    # fingerprint of the surface after the call (stall detection)
    data: dict = field(default_factory=dict)    # for the log only, never sent to the model
    # An MCP server's answer as data (its structuredContent), for a run_code program only: apart
    # from `data`, whose keys cuse itself reads, and never logged: the log has `text`, which a
    # server SHOULD, but need not, make the same answer.
    structured: Any = None
    uncertain: bool = False         # dispatched, but the effect could not be established

    cancelled: bool = False         # known not to have entered the tool
    dispatched: bool = False        # passed the final admission check
    evidence: str = ""              # non-sensitive description of the observation
    confidence: str = "unknown"     # observed | verified | unknown

    def __post_init__(self):
        if self.uncertain or self.cancelled:
            self.ok = False

    @property
    def outcome(self) -> str:
        if self.cancelled:
            return "cancelled"
        return "uncertain" if self.uncertain else "success" if self.ok else "failed"

    def mark_uncertain(self, reason: str = "") -> None:
        self.ok, self.uncertain = False, True
        self.confidence = "unknown"
        warning = "Outcome uncertain. Check the effect before retrying. "
        self.text = warning + (reason + " " if reason else "") + self.text.removeprefix(warning)


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict                # JSON schema: flat, every property required
    run: Callable[[dict, "Context"], ToolResult]
    toolset: str                    # core | browser | app | shell | files | web | system | agents | memory
    effect: str = "read"            # read | act | write | exec | external
    available: Callable[[], bool] = lambda: True
    parallel_safe: bool | None = None   # True/False: explicit; None: loop.may_run_together decides
    # What the gate needs to know about one call, worked out by the tool, never by a model:
    # {"path", "exists"} for files, {"command", "shell", "cwd"} for the shell,
    # {"role", "label", "url", "leaves_site", "secret"} for a browser control, {"url"} for the web.
    facts: Callable[[dict, "Context"], dict] | None = None
    # Resource names are shared for reads and exclusive for mutations.
    resources: Callable[[dict, "Context"], set[str]] | None = None
    postcondition: Callable[[dict, "Context", ToolResult], bool | None] | None = None


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict
    error: str | None = None        # the arguments did not parse


@dataclass
class Usage:
    prompt: int = 0
    cached: int = 0
    completion: int = 0
    reasoning: int = 0

    def add(self, other: "Usage") -> None:
        self.prompt += other.prompt
        self.cached += other.cached
        self.completion += other.completion
        self.reasoning += other.reasoning


@dataclass
class Reply:
    content: str
    tool_calls: list[ToolCall]
    usage: Usage
    message: dict                   # the assistant message to append verbatim (keeps reasoning_content)
    model: str = ""
    seconds: float = 0.0


@dataclass
class Decision:
    verdict: str                    # allow | ask | deny
    kind: str = ""
    reason: str = ""
    source: str = ""                # the policy layer whose rule decided (cuse.policy.SOURCES), or ""
    rule: str = ""                  # that rule's text
    where: str = ""                 # "file:line" of that rule
    # Every kind of the call when it is asked (free-mode.md): the unattended yes looks at all of
    # them, not only the one that names the decision.
    kinds: tuple = field(default=(), compare=False)
    label: str = field(default="", compare=False)   # a control's whole name, when the question shortens it
    about: tuple = field(default=(), compare=False) # the button the checker was asked about (the gate's key)


@dataclass
class Context:
    goal: str
    session: "Session"
    workdir: Path
    config: "Config"
    cancel: threading.Event = field(default_factory=threading.Event)
    state: dict = field(default_factory=dict)   # tools keep their per-run state here
    gate: "Gate | None" = None
    approver: "Approver | None" = None
    depth: int = 0                  # 0 = main agent, 1 = sub-agent
