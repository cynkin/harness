"""The start screen: the wordmark, then a panel with the run's settings at the left and the
tools by tool set, MCP servers and skills at the right. Under 80 columns: one line instead.

gather() reads what is configured; banner() only draws, so tests draw a fixed Info.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from rich.console import Group
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .theme import Theme

# "cuse" in block letters; █ takes the accent, the box-drawing shadow the shade.
WORDMARK = [
    " ██████╗██╗   ██╗███████╗███████╗",
    "██╔════╝██║   ██║██╔════╝██╔════╝",
    "██║     ██║   ██║███████╗█████╗  ",
    "██║     ██║   ██║╚════██║██╔══╝  ",
    "╚██████╗╚██████╔╝███████║███████╗",
    " ╚═════╝ ╚═════╝ ╚══════╝╚══════╝",
]
WORDMARK_ASCII = [
    "  ___ _   _ ___ ___ ",
    " / __| | | / __| __|",
    "| (__| |_| \\__ \\ _| ",
    " \\___|\\___/|___/___|",
]
MAX_WIDTH = 112          # the banner stops growing here: wide terminals keep it readable
NARROW = 80


@dataclass
class Info:
    version: str = "0.1.0"
    model: str = ""
    mode: str = "ask"
    workdir: str = ""
    session: str = ""                                        # "" = a new session
    toolsets: dict[str, list[str]] = field(default_factory=dict)   # set -> tool names
    mcp: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    hooks: int = 0

    @property
    def tools(self) -> int:
        return sum(len(v) for v in self.toolsets.values())


def short_name(tool: str, toolset: str) -> str:
    """browser_open -> open, read_file -> read, update_plan -> update plan."""
    name = tool
    if name.startswith(toolset + "_"):
        name = name[len(toolset) + 1:]
    if name.endswith("_file"):
        name = name[:-5]
    return name.replace("_", " ")


def gather(cfg, workdir: Path | str, session: str = "") -> Info:
    """What is configured here. Anything that fails to load is left out, never fatal."""
    try:
        from importlib.metadata import version
        ver = version("cuse")
    except Exception:
        ver = "0.1.0"
    toolsets: dict[str, list[str]] = {}
    try:
        from ..tools import registry
        for t in registry.tools_for(set(cfg.toolsets) | {"core"}):
            toolsets.setdefault(t.toolset, []).append(t.name)
    except Exception:
        pass
    skills: list[str] = []
    try:
        from .. import skills as skills_module
        skills = [name for name, _ in skills_module.skills(cfg.root)]
    except Exception:
        pass
    mcp = getattr(cfg, "mcp", None) or {}
    hooks = getattr(cfg, "hooks", None) or []
    chain = cfg.chain("driver") if hasattr(cfg, "chain") else []
    return Info(version=ver, model=chain[0] if chain else "no model set", mode=cfg.mode,
                workdir=str(workdir), session=session, toolsets=toolsets,
                mcp=sorted(mcp) if isinstance(mcp, dict) else [], skills=skills,
                hooks=len(hooks) if isinstance(hooks, list) else 0)


ORDER = ("core", "browser", "app", "shell", "files", "web", "system", "agents", "memory", "mcp")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def counts(info: Info) -> str:
    parts = [_plural(info.tools, "tool"), _plural(len(info.skills), "skill"),
             f"{len(info.mcp)} MCP"]
    if info.hooks:
        parts.append(_plural(info.hooks, "hook"))
    return " · ".join(parts)


def _model(spec: str) -> str:
    return spec.split(":", 1)[1] if ":" in spec else spec


def header(info: Info, theme: Theme) -> Text:
    """The one-line header for narrow terminals."""
    sep = f" {theme.marks['sep']} "
    t = Text()
    t.append("cuse", style="accent.b")
    t.append(f" {info.version}{sep}{_model(info.model)}{sep}{info.mode} mode", style="muted")
    return t


def _wordmark(theme: Theme) -> Text:
    rows = WORDMARK if theme.unicode else WORDMARK_ASCII
    t = Text(no_wrap=True)
    for i, row in enumerate(rows):
        if i:
            t.append("\n")
        for ch in row:
            t.append(ch, style="accent" if ch == "█" or not theme.unicode else "shade")
    return t


def _side(info: Info, theme: Theme) -> Text:
    sep = f" {theme.marks['sep']} "
    t = Text(no_wrap=True, overflow="ellipsis")
    t.append("\n")
    t.append("cuse", style="accent.b")
    t.append(f" {info.version}\n", style="muted")
    t.append("An agent that works this PC for you\n")
    t.append(counts(info) + "\n", style="muted")
    t.append("/help", style="accent")
    t.append(" for commands" + sep, style="muted")
    t.append("Esc", style="accent")
    t.append(" stops a run", style="muted")
    return t


def tail(text: str, n: int, ellipsis: str = "…") -> str:
    """The end of a long path, which says the most: …\reports\2026."""
    return text if len(text) <= n else ellipsis + text[-(n - len(ellipsis)):]


def _settings(info: Info, theme: Theme, width: int) -> Table:
    room = max(8, width - len("session") - 2)
    e = theme.marks["ellipsis"]
    g = Table.grid(padding=(0, 2))
    g.add_column(style="label", no_wrap=True)
    g.add_column(no_wrap=True, overflow="ellipsis")
    g.add_row("model", Text(tail(_model(info.model), room, e), style="accent"))
    g.add_row("mode", info.mode)
    g.add_row("folder", tail(info.workdir, room, e))
    g.add_row("session", Text(tail(info.session, room, e)) if info.session else Text("new", style="muted"))
    return g


def _section(title: str) -> Text:
    return Text(title, style="accent.b")


def _tools(info: Info, theme: Theme) -> Table:
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True, style="accent")
    g.add_column(ratio=1, overflow="fold")
    names = sorted(info.toolsets, key=lambda s: (ORDER.index(s) if s in ORDER else len(ORDER), s))
    for s in names:
        g.add_row(s, Text(", ".join(short_name(t, s) for t in info.toolsets[s]), style="default"))
    return g


def _list(names: list[str], empty: str) -> Text:
    return Text(", ".join(names), style="default") if names else Text(empty, style="muted")


def banner(info: Info, theme: Theme, width: int):
    """The start screen as one renderable for a console `width` columns wide."""
    if width < NARROW:
        return Padding(header(info, theme), (1, 0, 1, 2))
    inner = min(width, MAX_WIDTH) - 2           # the two-column left margin
    top = Table.grid(padding=(0, 4))
    top.add_column(no_wrap=True, width=len(WORDMARK[0]) if theme.unicode else len(WORDMARK_ASCII[0]))
    top.add_column(no_wrap=True, ratio=1, overflow="ellipsis")
    top.add_row(_wordmark(theme), _side(info, theme))

    right = [_section("Tools"), _tools(info, theme)]
    if info.mcp:
        right += [Text(""), _section("MCP servers"), _list(info.mcp, "")]
    right += [Text(""), _section("Skills"), _list(info.skills, "none yet")]
    body = Table.grid(padding=(0, 3), expand=True)
    left_width = 38 if inner >= 100 else 28
    body.add_column(width=left_width)
    body.add_column(ratio=1)
    body.add_row(_settings(info, theme, left_width), Group(*right))
    panel = Panel(body, border_style="shade", padding=(1, 2), width=inner)
    return Padding(Group(top, Text(""), panel), (1, 0, 1, 2))
