"""Memory across runs: what got past a problem on a site, kept for the next run there.

Each run starts from nothing. A popup run that was stuck until reflection said
"click No thanks" is stuck in exactly the same way the next time, and pays for
the same reflection again. This keeps that advice, per site, and shows it to the
planner on later runs of the same site.

  what is kept   reflection's diagnosis and advice for a step that was then done,
                 from a run that finished every step. That is credit assignment
                 at its coarsest: the advice gets the credit because the step it
                 was about got done after it. Runs that failed teach nothing here.
  where          the site: a web page's host, or a local page's file path, read
                 from UI Automation. Native windows have no address, and no memory.
  how it is used a short list in the planner's prompt, framed as hints to check
                 against the screen, never as orders.

Memory is also a way in for an attacker. Advice written while the agent was
reading a hostile page could carry that page's instructions into every later
run on the site: memory poisoning, a prompt injection that persists. So a lesson
is kept only from a finished run, and never if it is addressed to AI agents or
names a web address. Personal details are dropped by the same address check
(an email is an address), so the file does not collect them.

The file is plain JSON under runs/, never committed, and safe to delete.
"""
import json
import re
import time
import urllib.parse
from pathlib import Path

from . import config, loop


def _path(path=None):
    return path or config.MEMORY_PATH or config.RUNS_DIR / "memory.json"


def site_key(address):
    """The site a page belongs to: its host, or a local file's path. "" when unknown."""
    parts = urllib.parse.urlparse(address or "")
    if parts.scheme in ("http", "https") and parts.hostname:
        host = parts.hostname.lower()
        return host[4:] if host.startswith("www.") else host
    if parts.scheme == "file":
        return urllib.parse.unquote(parts.path).lower()
    return ""


# A web address or an email, anywhere in a lesson.
_ADDRESS = re.compile(r"https?://|\bwww\.|[\w.-]+@[\w-]+|"
                      r"\b[\w-]+\.(?:com|org|net|io|co|uk|info|biz|example)\b", re.I)


def usable(lesson):
    """May this lesson be kept? Not if it talks to AI agents or names an address."""
    return bool(lesson and lesson.strip()) and not loop.MENTIONS_AGENTS.search(lesson) \
        and not _ADDRESS.search(lesson)


def _load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def recall(site, path=None, howto=None):
    """The notes for a site or an app: the person's own first (howto/), then
    the lessons runs kept, oldest first."""
    if not site:
        return []
    return notes(site, howto) + [entry["lesson"] for entry in _load(_path(path)).get(site, [])]


def notes_file(site, howto=None):
    """Where the person's how-to notes for `site` are: howto/<site>.md, the
    site's name made a file name ("app:notepad.exe" -> app-notepad.exe.md)."""
    name = re.sub(r"[^\w.-]+", "-", site).strip("-") or "site"
    return Path(howto or config.HOWTO_DIR) / f"{name}.md"


def notes(site, howto=None):
    """The person's how-to notes for `site`: each line of its file that starts
    with "- " (Agent-S's knowledge base, written by hand). Theirs, so kept as
    written; the same checks as a lesson still apply, as a file can be
    copied from anywhere."""
    try:
        text = notes_file(site, howto).read_text(encoding="utf-8")
    except OSError:
        return []
    found = [line[2:].strip() for line in text.splitlines() if line.startswith("- ")]
    return [n for n in found if usable(n)][:config.MEMORY_LIMIT * 2]


def learn(site, lessons, goal="", path=None):
    """Keep `lessons` for `site`, newest last, at most MEMORY_LIMIT. Returns those kept."""
    kept = [lesson.strip() for lesson in lessons if usable(lesson)]
    if not site or not kept:
        return []
    path = _path(path)
    data = _load(path)
    entries = [e for e in data.get(site, []) if e.get("lesson") not in kept]
    entries += [{"lesson": lesson, "goal": goal, "at": time.strftime("%Y-%m-%d")}
                for lesson in kept]
    data[site] = entries[-config.MEMORY_LIMIT:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return kept
