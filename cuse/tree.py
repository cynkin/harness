"""The family of a session: its forks, and theirs (docs/designs/session-tree.md).

    nodes = family(root, session_id)      # oldest ancestor first, depth-first
    print(render(nodes, current=session_id))

A fork is a session whose log has a `fork {source, at}` event (Session.fork: cuse --fork, /fork,
/rewind). Nothing here writes; it only reads runs/sessions/*/events.jsonl.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .session import log_lines

MARK = '"type": "fork"'


@dataclass
class Node:
    id: str
    parent: str = ""
    at: int | None = None           # the parent's event this branch was cut after
    status: str = ""                # the last end's status; "" while none
    first: str = ""                 # the first request
    last: str = ""                  # the last request, when it differs
    cost: float = 0.0
    depth: int = 0
    children: list[str] = field(default_factory=list)


def _events(path: Path) -> list[dict]:
    out = []
    try:
        for line in log_lines(path.read_text(encoding="utf-8")):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                break               # a line cut short by a crash ends the log, as Session.load
    except OSError:
        pass
    return out


def _parent(path: Path) -> tuple[str, int | None]:
    """(source, at) of the fork event, the last one (a fork of a fork carries both), or ("", None)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return "", None
    if MARK not in text:
        return "", None
    source, at = "", None
    for line in text.splitlines():
        if MARK in line:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("type") == "fork":
                source, at = str(e.get("source") or ""), e.get("at")
    return source, at


def _node(root: Path, sid: str, parent: str, at) -> Node:
    events = _events(root / sid / "events.jsonl")
    # A fork copies its parent's log, so its own part starts after the fork event.
    own = events
    for i, e in enumerate(events):
        if e.get("type") == "fork":
            own = events[i + 1:]
    goal = next((e.get("goal", "") for e in events if e.get("type") == "start"), "")
    asks = [str(e.get("request") or "") for e in own if e.get("type") == "user" and e.get("request")]
    ends = [e for e in own if e.get("type") == "end"]
    cost = sum(float((e.get("usage") or {}).get("cost") or 0.0) for e in ends)
    return Node(sid, parent, at, ends[-1].get("status", "") if ends else "", goal,
                asks[-1] if asks and asks[-1] != goal else "", round(cost, 6))


def family(root, session_id: str) -> list[Node]:
    """The tree holding `session_id`, from its oldest ancestor down (depth-first, children by id)."""
    root = Path(root)
    parents: dict[str, tuple[str, int | None]] = {}
    for d in root.iterdir() if root.is_dir() else []:
        f = d / "events.jsonl"
        if f.is_file():
            parents[d.name] = _parent(f)
    if session_id not in parents:
        raise ValueError(f"no session {session_id} in {root}")
    top, seen = session_id, set()
    while parents.get(top, ("", None))[0] in parents and top not in seen:
        seen.add(top)
        top = parents[top][0]
    kids: dict[str, list[str]] = {}
    for sid, (src, _) in parents.items():
        if src:
            kids.setdefault(src, []).append(sid)
    out: list[Node] = []

    def walk(sid: str, depth: int) -> None:
        src, at = parents.get(sid, ("", None))
        n = _node(root, sid, src if depth else "", at if depth else None)
        n.depth, n.children = depth, sorted(kids.get(sid, []))
        out.append(n)
        for c in n.children:
            walk(c, depth + 1)
    walk(top, 0)
    return out


def _short(text: str, n: int = 60) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def render(nodes: list[Node], current: str = "") -> str:
    """An indented list: one line a session, the current one marked."""
    lines = []
    for n in nodes:
        cut = f" (from event {n.at})" if n.at is not None else ""
        said = _short(n.last or n.first)
        mark = "* " if n.id == current else "  "
        cost = f" ${n.cost:.4f}" if n.cost else ""
        lines.append(f"{mark}{'  ' * n.depth}{n.id}{cut}  {n.status or 'open'}{cost}  {said}")
    return "\n".join(lines)
