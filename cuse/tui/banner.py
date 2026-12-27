"""The start screen (docs/designs/cli-site-design.md, "A Stage"): the pixel wordmark, the
tagline, the run's settings as quiet rows, the keys. No box. Under 80 columns: one line instead.
The tool names by set are drawn by tools_table() for /tools.

gather() reads what is configured; banner() only draws, so tests draw a fixed Info.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from rich.console import Group
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from .theme import Theme

# "cuse" in pixel letters, after the website's Silkscreen wordmark: 5 rows, a pixel is two
# columns wide (a square on most terminal fonts), one pixel between letters.
GLYPHS = {
    "c": (".###", "#...", "#...", "#...", ".###"),
    "u": ("#..#", "#..#", "#..#", "#..#", ".##."),
    "s": (".###", "#...", ".##.", "...#", "###."),
    "e": ("####", "#...", "###.", "#...", "####"),
}
TAGLINE = "Your computer, on autopilot."


def pixels(word: str = "cuse") -> list[str]:
    """The word as rows of '#' (on) and '.' (off) pixels."""
    return [".".join(GLYPHS[ch][r] for ch in word) for r in range(5)]


def wordmark_rows(unicode: bool = True) -> list[str]:
    on, off = ("██", "  ") if unicode else ("##", "  ")
    return ["".join(on if p == "#" else off for p in row) for row in pixels()]


WORDMARK = wordmark_rows()
WORDMARK_ASCII = wordmark_rows(False)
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
    """The one-line header for narrow terminals and `cuse "goal"`."""
    t = Text()
    t.append("cuse", style="accent.b" if not theme.site else "bold")
    t.append(f" {info.version}", style="muted")
    t.append("  ")
    t.append(_model(info.model), style="accent")
    t.append(f"  {info.mode} mode", style="muted")
    return t


def wordmark(theme: Theme) -> Text:
    """The pixel wordmark, five rows."""
    rows = WORDMARK if theme.unicode else WORDMARK_ASCII
    return Text("\n".join(rows), style="mark", no_wrap=True)


def tail(text: str, n: int, ellipsis: str = "…") -> str:
    """The end of a long path, which says the most: …\\reports\\2026."""
    return text if len(text) <= n else ellipsis + text[-(n - len(ellipsis)):]


def reach(info: Info) -> str:
    """41 tools  3 skills  1 MCP server  1 hook."""
    parts = [_plural(info.tools, "tool"), _plural(len(info.skills), "skill"),
             _plural(len(info.mcp), "MCP server")]
    if info.hooks:
        parts.append(_plural(info.hooks, "hook"))
    return "  ".join(parts)


def _settings(info: Info, theme: Theme, width: int) -> Table:
    room = max(8, width - len("session") - 3)
    e = theme.marks["ellipsis"]
    g = Table.grid(padding=(0, 3))
    g.add_column(style="label", no_wrap=True)
    g.add_column(no_wrap=True, overflow="ellipsis")
    g.add_row("model", Text(tail(_model(info.model), room, e), style="accent"))
    g.add_row("mode", info.mode)
    g.add_row("folder", tail(info.workdir, room, e))
    if info.session:
        g.add_row("session", tail(info.session, room, e))
    g.add_row("reach", Text(reach(info), overflow="ellipsis"))
    return g


def tools_table(info: Info) -> Table:
    """The tools by tool set, for /tools."""
    g = Table.grid(padding=(0, 2))
    g.add_column(no_wrap=True, style="accent")
    g.add_column(ratio=1, overflow="fold")
    names = sorted(info.toolsets, key=lambda s: (ORDER.index(s) if s in ORDER else len(ORDER), s))
    for s in names:
        g.add_row(s, Text(", ".join(short_name(t, s) for t in info.toolsets[s]), style="default"))
    return g


def below(info: Info, theme: Theme, width: int) -> Group:
    """Everything under the wordmark: the tagline, the settings, the keys."""
    inner = min(width, MAX_WIDTH) - 2
    keys = Text()
    keys.append("/help", style="accent")
    keys.append(" for commands    ", style="muted")
    keys.append("Esc", style="accent")
    keys.append(" stops a run    ", style="muted")
    keys.append(info.version, style="muted")
    return Group(Text(TAGLINE, style="bold"), Text(""), _settings(info, theme, inner - 12),
                 Text(""), keys)


def small_mark() -> list[str]:
    """The wordmark in half blocks for the window's header: the five pixel rows in three text
    rows, a pixel one column wide (half a cell tall, so still square)."""
    rows = pixels() + ["." * len(pixels()[0])]
    half = {("#", "#"): "█", ("#", "."): "▀", (".", "#"): "▄"}
    return ["".join(half.get(pair, " ") for pair in zip(rows[r], rows[r + 1])) for r in range(0, 6, 2)]


SCALES = (1, 2, 3)
DEFAULT_SCALE = 2         # the wordmark: the size the hero run draws it, so the start never shrinks


def mark_rows(scale: int = 1, unicode: bool = True) -> list[str]:
    """The header's mark at /scale `scale`: 1 the small half-block mark (3 rows), 2 the pixel
    wordmark (5 rows), 3 the wordmark at double size (10 rows, 4 columns a pixel)."""
    if scale <= 1:
        return small_mark()
    if scale == 2:
        return wordmark_rows(unicode)
    on = "████" if unicode else "####"
    rows = ["".join(on if p == "#" else "    " for p in row) for row in pixels()]
    return [r for row in rows for r in (row, row)]


def fit_scale(scale: int, width: int) -> int:
    """The largest scale up to `scale` whose mark leaves the info 30 columns beside it."""
    for s in range(max(1, min(int(scale or 1), 3)), 0, -1):
        if len(mark_rows(s)[0]) + 3 + 4 + 30 <= width or s == 1:
            return s
    return 1


def window_header(info: Info, theme: Theme, width: int, scale: int = DEFAULT_SCALE):
    """The window's header (cli-site-design.md, "The window"): the mark at its /scale with the
    name and version, the model and mode, the working folder beside it. Narrow or ASCII: one line."""
    if width < NARROW or not theme.unicode:
        return Padding(header(info, theme), (1, 0, 1, 2))
    marks = mark_rows(fit_scale(scale, width))
    room = max(12, min(width, MAX_WIDTH + len(marks[0]) - 19) - len(marks[0]) - 3 - 4)
    e = theme.marks["ellipsis"]
    sep = " · " if theme.unicode else " - "
    rows = [Text.assemble(("cuse", "bold"), (f"  {info.version}", "muted")),
            Text.assemble((tail(_model(info.model), room // 2, e), "accent"), (f"{sep}{info.mode} mode", "muted")),
            Text(tail(info.workdir, room, e), style="muted")]
    g = Table.grid(padding=(0, 3))
    g.add_column(no_wrap=True)
    g.add_column(no_wrap=True, overflow="ellipsis")
    rows += [Text("")] * (len(marks) - len(rows))
    for m, r in zip(marks, rows):
        g.add_row(Text(m, style="mark"), r)
    return Padding(g, (1, 0, 1, 2))


def banner(info: Info, theme: Theme, width: int, *, mark: bool = True):
    """The start screen as one renderable for a console `width` columns wide. mark=False leaves
    out the wordmark and the blank lines around it (the intro has drawn them already)."""
    if width < NARROW:
        return Padding(header(info, theme), (1, 0, 1, 2))
    rest = below(info, theme, width)
    if not mark:
        return Padding(rest, (0, 0, 1, 2))
    return Padding(Group(wordmark(theme), Text(""), rest), (1, 0, 1, 2))
