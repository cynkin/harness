"""Custom slash commands (docs/designs/parity.md, F2): a markdown file is a prompt with arguments.

    ---
    description: Review the change in a folder
    argument-hint: <folder>
    ---
    Review the code in $ARGUMENTS and list the three worst faults with file and line.

They live in `<home>/commands/` (the person's own), `<workdir>/.cuse/commands/` (the project's)
and an intact plugin's `commands` folders. `/name args` in the terminal or the app's composer
becomes the request, with `$ARGUMENTS` (or `$1`, `$2`, ...) filled in. A command only ever
writes a request: it runs nothing itself, and every step of the run passes the gate as usual.
The person's own commands win over a project's, which win over a plugin's, by name; a built-in
command of the terminal always wins.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import limits
from .config import PROJECT_FILE

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
MAX_CHARS = 20_000


@dataclass
class Command:
    name: str
    description: str
    hint: str
    body: str
    level: str            # home | project | plugin
    path: str


def _parse(text: str, path: Path, level: str) -> Command | None:
    name = path.stem.lower()
    if not NAME.match(name):
        return None
    meta, body = {}, text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            k, sep, v = line.partition(":")
            if sep:
                meta[k.strip().lower()] = v.strip().strip("'\"")
        body = m.group(2)
    return Command(name, meta.get("description", ""), meta.get("argument-hint", ""), body.strip()[:limits.get(None, "context.command_chars")],
                   level, str(path))


def folders(root, workdir=None) -> list[tuple[Path, str]]:
    out = [(Path(root) / "commands", "home")]
    if workdir:
        out.append((Path(workdir) / PROJECT_FILE.parent / "commands", "project"))
    try:
        from . import plugins
        out += [(d, "plugin") for d in plugins.folders(root, "commands")]
    except Exception:  # noqa: BLE001  (a broken plugin store hides no one's own commands)
        pass
    return out


def load_all(root, workdir=None) -> dict[str, Command]:
    found: dict[str, Command] = {}
    for folder, level in folders(root, workdir):
        for f in sorted(folder.glob("*.md")) if folder.is_dir() else ():
            try:
                c = _parse(f.read_text(encoding="utf-8"), f, level)
            except (OSError, UnicodeDecodeError):
                continue
            if c is not None:
                found.setdefault(c.name, c)
    return found


def expand(c: Command, args: str) -> str:
    """The request the command makes: $ARGUMENTS is everything after the name, $1.. the words.
    A command that names no argument gets them appended, so nothing typed is lost."""
    args = str(args or "").strip()
    words = args.split()
    text = c.body.replace("$ARGUMENTS", args)
    text = re.sub(r"\$(\d)", lambda m: words[int(m.group(1)) - 1] if 0 < int(m.group(1)) <= len(words) else "", text)
    if args and "$ARGUMENTS" not in c.body and not re.search(r"\$\d", c.body):
        text = f"{text}\n\n{args}"
    return text.strip()


def resolve(line: str, root, workdir=None) -> tuple[str, Command | None]:
    """`/name args` -> (the request, the command) when name is a custom command, else (line, None)."""
    line = str(line or "").strip()
    if not line.startswith("/"):
        return line, None
    name, _, args = line[1:].partition(" ")
    c = load_all(root, workdir).get(name.lower())
    if c is None:
        return line, None
    return expand(c, args), c


def listing(root, workdir=None) -> list[dict]:
    return [{"name": c.name, "description": c.description, "hint": c.hint, "level": c.level}
            for c in load_all(root, workdir).values()]
