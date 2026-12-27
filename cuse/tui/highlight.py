"""Coloured words in the prompt (docs/designs/command-highlight.md).

Only what is valid is coloured: a /command that exists, an argument from that command's own
choices, an @path that exists in the working folder, a ! shell line. A typo stays plain.
`spans` is pure; `Paths` answers "does it exist" from a short-lived folder listing; `Lexer`
draws the spans in the prompt with the theme's `class:tok.<kind>` styles.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

_WORD = re.compile(r"\S+")
_AT = re.compile(r"(?<!\S)@(\S+)")
_DRIVE = re.compile(r"^[A-Za-z]:")
_TRAIL = re.compile(r"[,.;:!?)\]}'\"]+$")
_LATER = re.compile(r"(?<=\s)/([A-Za-z][\w-]*)(?=\s|$)")
# Any command may sit later in a prompt and runs, without an argument, when the turn ends (owner,
# 9 Dec); these may not, and so are neither offered nor coloured there.
NOT_AFTER = {"exit", "quit", "queue", "now", "btw"}


def later(text: str, is_command) -> list[tuple[int, int, str]]:
    """(start, end, name) of each run-after command in a prompt that is not itself a command."""
    if not text or text.startswith(("/", "!")):
        return []
    return [(m.start(), m.end(), m.group(1).lower()) for m in _LATER.finditer(text)
            if m.group(1).lower() not in NOT_AFTER and is_command(m.group(1).lower())]


def split_later(text: str, is_command) -> tuple[str, list[str]]:
    """The prompt without its run-after commands, and those commands in order."""
    found = later(text, is_command)
    for s, e, _ in reversed(found):
        text = text[:s] + text[e:]
    return re.sub(r"[ \t]{2,}", " ", text).strip(), [n for _, _, n in found]


def spans(text: str, is_command, choices, exists) -> list[tuple[int, int, str]]:
    """(start, end, kind) for each coloured word, in order. is_command(name) -> bool;
    choices(name) -> [(value, meta)]; exists(rel) -> bool for a path under the working folder."""
    if text.startswith("!"):
        return [(0, len(text), "shell")]
    out: list[tuple[int, int, str]] = []
    if text.startswith("/"):
        m = _WORD.match(text)
        name = m.group(0)[1:].lower() if m else ""
        if name and is_command(name):
            out.append((0, m.end(), "cmd"))
            values = {str(v).lower() for v, _ in (choices(name) or [])}
            if values:
                for w in _WORD.finditer(text, m.end()):
                    if not w.group(0).startswith("@") and w.group(0).lower() in values:
                        out.append((w.start(), w.end(), "arg"))
    for m in _AT.finditer(text):
        rel = m.group(1)
        if not exists(rel):                     # "see @a.txt, then": the comma is not the path's
            rel = _TRAIL.sub("", rel)
            if not rel or rel == m.group(1) or not exists(rel):
                continue
        out.append((m.start(), m.start() + 1 + len(rel), "file"))
    out += [(s, e, "cmd") for s, e, _ in later(text, is_command)]
    return sorted(out)


def lead(text: str, is_command, choices, exists) -> str | None:
    """The kind the whole line takes (prompt-diffs-screens.md, 1): the kind of the span that starts
    at column 0 (cmd, file, or shell for a ! line); None for plain text or a typo."""
    if not text:
        return None
    for s, _, kind in spans(text, is_command, choices, exists):
        return kind if s == 0 and kind in ("cmd", "file", "shell") else None
    return None


def safe_rel(rel: str) -> str | None:
    """A path typed after @ as folder/name with forward slashes, or None when it would leave
    the working folder (an absolute path, a drive, ..)."""
    rel = rel.replace("\\", "/")
    if not rel or rel.startswith("/") or _DRIVE.match(rel):
        return None
    parts = [p for p in rel.split("/") if p]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts) + ("/" if rel.endswith("/") and parts else "")


class Paths:
    """Folder listings under the working folder, each kept for `ttl` seconds, so colouring
    an @path while typing never lists a folder on every key."""

    def __init__(self, root, ttl: float = 2.0):
        self._root = root if callable(root) else (lambda: root)
        self.ttl = ttl
        self._cache: dict[str, tuple[float, dict[str, bool]]] = {}

    def listing(self, folder: str) -> dict[str, bool]:
        """name -> is a folder, for `folder` (relative, forward slashes); {} when unreadable."""
        key = f"{self._root()}|{folder}"
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit and now - hit[0] < self.ttl:
            return hit[1]
        names: dict[str, bool] = {}
        try:
            with os.scandir(Path(self._root()) / folder) as it:
                for e in it:
                    try:
                        names[e.name] = e.is_dir()
                    except OSError:
                        names[e.name] = False
        except OSError:
            pass
        if len(self._cache) > 64:
            self._cache.clear()
        self._cache[key] = (now, names)
        return names

    def exists(self, rel: str) -> bool:
        rel = safe_rel(rel)
        if not rel:
            return False
        want_dir = rel.endswith("/")
        folder, _, name = rel.rstrip("/").rpartition("/")
        names = self.listing(folder)
        if os.name == "nt":
            found = next((d for n, d in names.items() if n.lower() == name.lower()), None)
        else:
            found = names.get(name)
        return found is not None and (found or not want_dir)


try:
    from prompt_toolkit.lexers import Lexer as _Base
except Exception:                               # prompt_toolkit missing: no lexer
    _Base = object


class Lexer(_Base):
    """The prompt's lexer: plain text with the coloured words of `spans`."""

    def __init__(self, is_command, choices, exists):
        self.is_command, self.choices, self.exists = is_command, choices, exists

    def lex_document(self, document):
        text = document.text
        try:
            found = spans(text, self.is_command, self.choices, self.exists)
        except Exception:                       # colour is a help, never a failure
            found = []
        lines = document.lines
        starts, at = [], 0
        for line in lines:
            starts.append(at)
            at += len(line) + 1

        def get_line(i: int):
            if i >= len(lines):
                return []
            line, base = lines[i], starts[i]
            frags, pos = [], 0
            for s, e, kind in found:
                s, e = max(s - base, 0), min(e - base, len(line))
                if e <= pos or s >= len(line):
                    continue
                s = max(s, pos)
                if s > pos:
                    frags.append(("", line[pos:s]))
                frags.append((f"class:tok.{kind}", line[s:e]))
                pos = e
            if pos < len(line):
                frags.append(("", line[pos:]))
            return frags
        return get_line
