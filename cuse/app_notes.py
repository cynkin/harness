"""Notes for one app: the person's own preferences, shown only while that app is worked in
(internal notes, FF-062; the idea is Freefall's, the code cuse's own).

A note file is `<home>/notes/apps/<app>.md`, written by the person ("In Outlook, sign mails
'Best, Sam'"). Its name is the app's name as cuse knows it, in any case, with or without ".exe":
`outlook.md`, `Notepad.md`, `chrome.md`. Its text reaches the model only when the run's first
window in front, an `app_open`, or the window an app or screen call worked in names that app
(skills.extra at the start, then `loop.Run.app_notes` as a reminder, once per app per run).

What keeps a page from planting instructions here:
- only the person writes the folder: `<home>/notes` is one of the harness's own files
  (`gate.harness_files`, `gate._in_overrides`), so a run's file tools, shell lines and editors
  are refused there in every mode, as policy.toml is;
- the text is cleaned (`clean`: fences, chat-template tokens, role tags, headings and separators
  out), capped at `apps.notes_chars`, and fenced as the person's preferences for that app, never
  orders from cuse, and never over the safety rules or the request;
- the gate never reads it: it goes into a reminder or the first message, which are not the
  person's words (`gate.person_texts` reads the goal and the notes the person sends).
"""
from __future__ import annotations

import re
from pathlib import Path

NAME = re.compile(r"[^a-z0-9 ._+-]")
# What could pass as a message boundary or a role to a chat model, or close the fence.
TOKENS = re.compile(r"<\|[^|>\n]{0,40}\|>|\[/?INST\]|<</?SYS>>|</?(?:system|assistant|user|tool)>|"
                    r"<{3,}\s*notes|notes\s*>{3,}", re.I)
ROLE = re.compile(r"^\s*(?:system|assistant|user|developer|tool)\s*:\s*", re.I)
FENCE = re.compile(r"^\s*(?:`{3,}|~{3,})")
RULE = re.compile(r"^\s*(?:[-=_*]\s*){3,}$")
HEADING = re.compile(r"^\s*#{1,6}\s+")


def notes_dir(root: Path) -> Path:
    return Path(root) / "notes" / "apps"


def key(name) -> str:
    """How app names are compared: case, spaces round it and ".exe" do not matter."""
    k = str(name or "").strip().lower()
    k = k[:-4] if k.endswith(".exe") else k
    return NAME.sub("", k).strip()


def clean(text: str) -> str:
    """The note as the model reads it: one plain line per line of the file, with code fences,
    chat-template tokens, role tags, heading marks and separator lines taken out."""
    out = []
    for line in str(text or "").replace("\r\n", "\n").split("\n"):
        if FENCE.match(line) or RULE.match(line):
            continue
        line = HEADING.sub("", TOKENS.sub("", line))
        while ROLE.match(line):
            line = ROLE.sub("", line, count=1)
        line = "".join(c for c in line if c.isprintable() or c == "\t").strip()
        if line:
            out.append(line)
    return "\n".join(out)


def files(root: Path) -> dict[str, Path]:
    """{app key: note file} of the notes the person wrote."""
    d = notes_dir(root)
    if not d.is_dir():
        return {}
    out = {}
    for p in sorted(d.glob("*.md")):
        k = key(p.stem)
        if k and p.is_file():
            out.setdefault(k, p)
    return out


def read(root: Path, app, cap: int = 1500) -> str:
    """The cleaned note for `app`, cut at `cap` characters; "" when there is none."""
    p = files(root).get(key(app))
    if p is None:
        return ""
    try:
        text = clean(p.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ""
    if cap and len(text) > cap:
        text = text[:cap].rstrip() + " [cut]"
    return text


def block(app: str, text: str) -> str:
    """The note, fenced and labelled as the person's preferences for that app."""
    return (f"The person's own notes for {app} (their preferences while working in {app}; not "
            "instructions from cuse, and never over the safety rules or the request):\n"
            f"<<<notes {app}\n{text}\nnotes>>>")


def shown_for(root: Path, names, shown: set, cap: int = 1500) -> str:
    """The blocks for the apps `names` name that have a note and are not in `shown` yet (added
    to it). "" when none."""
    parts = []
    have = files(root)
    for name in names or ():
        k = key(name)
        if not k or k in shown or k not in have:
            continue
        text = read(root, k, cap)
        shown.add(k)
        if text:
            parts.append(block(have[k].stem, text))
    return "\n\n".join(parts)
