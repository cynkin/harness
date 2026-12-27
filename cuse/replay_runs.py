"""Replay a finished task without the model (speed-screen.md 13, part 7).

After a run that ended `done` with its finish checked "yes", its actions on windows, screens and
pages are kept by the goal's exact text. The next run with the same goal first sends them in bounded
`do_steps` lists; the first surprise hands over to the driver with what ran. Every step goes
through the gate as any step does.

Kept only when every action can be named again: a control by its label, a mark by its text
(a page's numbered element is not: a page changes between visits). A run that typed hidden text
(a password), typed into a password field, or typed or opened words the goal does not hold (text
read from a page or a file: the gate asks before such text leaves, and a kept copy would come
back as text of unknown origin) is never kept. The window is found again by its title and app.
The working folder is written as {workdir} and filled in with the new run's; a run whose kept
steps still name another absolute path is not kept.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

FAMILIES = ("app_", "screen_", "browser_")
LIST_TOOLS = {"do_steps", "replay", "run_plan"}
# Reads that may choose the window first; `look` is found again as screen_find (no question asked).
CHOOSERS = {"look"}
# Actions that bring their own window: a list may start with them and no read before.
OPENERS = {"app_open", "browser_open"}
# A control as app results name it: [12] button "Save As..."
_CONTROL = re.compile(r'\[(\d+)\]\s+[\w ]+?\s+"([^"]+)"')
_MARK_TEXT = re.compile(r'Clicked "([^"]+)"|Dragged "([^"]+)"|Scrolled "([^"]+)"')
HIDDEN = "•••"
# The window a read looked at: app_read's WINDOW "x" line, screen_find's Looked at "x".
_TITLE = re.compile(r'(?:WINDOW|Looked at) "([^"]+)"(?: \(([^,)]+))?')     # (pythonw, process 7)
# app_list's rows: [3] "Notes" (powershell)
_LISTED = re.compile(r'^\[(\d+)\]\s+"([^"]+)"(?:\s+\(([^)]+)\))?', re.M)
# Args whose words are typed into or sent to something: they must come from the goal.
TYPED = ("text", "value", "url", "query", "keys", "path")
# In `keys`, the names of keys are not text: ctrl+s, {Enter}, a single character.
KEY_NAMES = {"ctrl", "control", "alt", "shift", "win", "windows", "cmd", "enter", "return", "tab", "esc",
             "escape", "del", "delete", "backspace", "back", "up", "down", "left", "right", "home", "end",
             "pageup", "pagedown", "pgup", "pgdn", "space", "insert", "ins", "menu", "apps"} | {
             f"f{n}" for n in range(1, 25)}
_WORD = re.compile(r"\w+", re.U)
_ABSOLUTE = re.compile(r"(?<![\w])[A-Za-z]:[\\/]|\\\\[\w.]")


def window_number(listing: str, title: str, app: str = "") -> int | None:
    """The number app_list gives the one window called `title` (of `app`, when known), or None
    (none or several)."""
    found = [int(n) for n, t, a in _LISTED.findall(listing or "") if t == title and (not app or a == app)]
    return found[0] if len(found) == 1 else None


def opening_window(listing: str, goal: str, front: bool = False) -> int | None:
    """speed-screen.md 15: the number of the one listed window whose title (at least 4 characters,
    a title cut short with "…" by its kept part) the goal contains, any case; with `front`, else
    the first window listed. None when none fits, or several do."""
    listed = [(int(n), t) for n, t, _ in _LISTED.findall(listing or "")]
    words = " ".join(goal.split()).lower()
    named = []
    for n, title in listed:
        kept = " ".join(title.rstrip("…").split()).lower()
        if len(kept) >= 4 and kept in words:
            named.append(n)
    if len(named) == 1:
        return named[0]
    if front and not named and listed:
        return listed[0][0]
    return None


def _file(goal: str) -> Path:
    from .config import home
    key = hashlib.sha1(" ".join(goal.split()).encode("utf-8")).hexdigest()[:16]
    return home() / "runs" / "replays" / f"{key}.json"


def _named(name: str, args: dict, content: str, raw_label: str = "") -> dict | None:
    """The call's args with window-bound numbers turned into names, or None when one can't be."""
    args = dict(args)
    if name.startswith("browser_") and ({"id", "ids", "fields"} & set(args)):
        return None                     # a page's element numbers mean another element next visit
    if name.startswith("app_") and "id" in args and not args.get("label"):
        # The action's own line comes first ("clicked [2] button ..."); a dialog it opened is
        # listed after it and may reuse the number for another control.
        try:
            want = int(args["id"])
        except (TypeError, ValueError):
            want = None
        label = raw_label or next((lab for n, lab in _CONTROL.findall(content or "") if int(n) == want), None)
        if not label or label.endswith("\u2026") and not raw_label:     # cut short by quote()
            return None
        args.pop("id")
        args["label"] = label
    if name.startswith("screen_") and str(args.get("target", "")).strip().isdigit():
        m = _MARK_TEXT.search(content or "")
        text = next((g for g in (m.groups() if m else ()) if g), None)
        if not text:
            return None
        args["target"] = text
    return args


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _from_goal(args: dict, goal_words: set[str]) -> bool:
    """Every word typed or sent by the call is one the goal holds (or the working folder)."""
    for key in TYPED:
        for text in _strings(args.get(key)):
            words = {w.lower() for w in _WORD.findall(text.replace("{workdir}", " "))}
            if key == "keys":
                words = {w for w in words if w not in KEY_NAMES and len(w) > 1}
            if words - goal_words:
                return False
    return True


def _hidden(value) -> bool:
    if isinstance(value, str):
        return HIDDEN in value
    if isinstance(value, dict):
        return any(_hidden(v) for v in value.values())
    if isinstance(value, list):
        return any(_hidden(v) for v in value)
    return False


def _paths_of(workdir: str) -> re.Pattern | None:
    """The working folder however a call wrote it: either slash, any case."""
    parts = [p for p in re.split(r"[\\/]+", workdir.rstrip("\\/")) if p]
    if not parts:
        return None
    return re.compile(r"[\\/]+".join(re.escape(p) for p in parts), re.I)


def _with_workdir(value, old, new: str):
    if isinstance(value, str):
        if not old:
            return value
        if isinstance(old, re.Pattern):
            return old.sub(lambda m: new, value)
        return value.replace(old, new)
    if isinstance(value, dict):
        return {k: _with_workdir(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_with_workdir(v, old, new) for v in value]
    return value


def learn(events: list[dict], effects: dict[str, str], workdir: str, goal: str = "") -> list[dict] | None:
    """The run's actions as do_steps steps, or None when it can't be kept. `effects`: tool name ->
    its effect ("read" calls are left out, the list reads the window after)."""
    steps = []
    windows = {}
    goal_words = {w.lower() for w in _WORD.findall(goal)}
    folder = _paths_of(workdir) if workdir else None
    for e in events:
        if e.get("type") not in ("tool", "substep") or not e.get("ok"):
            continue
        name = e.get("name") or ""
        if e["type"] == "tool" and name in LIST_TOOLS:
            continue                    # its steps are logged one by one as substeps
        if e.get("ran") is False:
            continue
        if not name.startswith(FAMILIES) and name not in CHOOSERS:
            continue
        if name == "app_list":
            windows.clear()  # a fresh listing can reassign every number
            continue
        if effects.get(name, "read") == "read":
            # Every explicit switch must be resolvable before replay starts.
            args = e.get("args") or {}
            window = args.get("window")
            if isinstance(window, int) and window > 0:
                m = _TITLE.search(str(e.get("content") or ""))
                if not m or _hidden(args) or _hidden(m.group(1)):
                    return None
                where = {"title": m.group(1)}
                if m.group(2):
                    where["app"] = m.group(2)
                windows[window] = where
                if name.startswith("app_"):
                    if not _from_goal(args, goal_words):
                        return None
                    steps.append({"tool": name, "args": dict(args, window=where), "expect": ""})
                else:
                    steps.append({"tool": "screen_find", "args": {"window": where, "target": ""},
                                  "expect": ""})
            continue
        if e.get("changed") is False:
            continue                    # it changed nothing then; inside a list it would stop it
        args = e.get("args") or {}
        content = str(e.get("content") or "")
        if _hidden(args) or re.search(r"\bpassword\b", content.split("\n", 1)[0], re.I):
            return None
        raw = str((e.get("data") or {}).get("label") or "")
        named = _named(name, args, content, raw)
        if named is None:
            return None
        if named.get("window"):
            window = named["window"]
            if not isinstance(window, int) or window not in windows:
                return None
            named["window"] = windows[window]
        named = _with_workdir(named, folder, "{workdir}")
        if not _from_goal(named, goal_words) or any(_ABSOLUTE.search(t) for t in _strings(named)):
            return None
        steps.append({"tool": name, "args": named, "expect": ""})
    if not any(effects.get(s["tool"], "read") != "read" for s in steps):
        return None
    if not isinstance((steps[0]["args"] or {}).get("window"), dict) and steps[0]["tool"] not in OPENERS:
        return None                     # no window chosen first: the first step would find none in use
    return steps


def keep(goal: str, steps: list[dict]) -> None:
    path = _file(goal)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"goal": goal, "steps": steps, "saved": time.time()}, ensure_ascii=False),
                        encoding="utf-8")
    except OSError:
        pass


def kept(goal: str, workdir: str) -> list[dict] | None:
    try:
        data = json.loads(_file(goal).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if " ".join(str(data.get("goal", "")).split()) != " ".join(goal.split()):
        return None
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        return None
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("args"), dict):
            return None
        if not isinstance(step.get("tool"), str) or not step["tool"].startswith(FAMILIES):
            return None
        window = step["args"].get("window")
        if isinstance(window, dict):
            if not isinstance(window.get("title"), str) or not window["title"]:
                return None
        elif window:
            return None  # stale numeric window from an older recording
    return [_with_workdir(s, "{workdir}", workdir) for s in steps]


def forget(goal: str) -> None:
    try:
        _file(goal).unlink()
    except OSError:
        pass
