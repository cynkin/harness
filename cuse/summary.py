"""Plain-words summaries of tool calls, for the terminal (a port of cuse/app/ui/summary.js).

    summarize("write_file", {"path": "a/b.csv"}, "...")  -> Summary("fileEdit", "Wrote b.csv", None)
    ongoing("Wrote b.csv")                               -> "Writing b.csv"
    imperative("Wrote b.csv")                            -> "Write b.csv"

The app keeps its own JS copy; keep the two tables in step when a tool is added.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass
class Summary:
    icon: str
    text: str
    detail: str | None = None


def clip(s, n: int) -> str:
    s = "" if s is None else str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def basename(p) -> str:
    p = "" if p is None else str(p)
    parts = [x for x in re.split(r"[\\/]", p) if x]
    return parts[-1] if parts else p


def host(u) -> str:
    try:
        h = urlparse(str(u or "")).netloc
    except ValueError:
        h = ""
    return re.sub(r"^www\.", "", h) if h else clip(u or "", 60)


def q(s, n: int = 60) -> str:
    return f"“{clip(' '.join(str('' if s is None else s).split()), n)}”"


def label(content, verb: str) -> str | None:
    """The label a browser or app tool names in its result: clicked [76] link "A Year": ..."""
    m = re.search(verb + r' \[\d+\] [\w ]*?"([^"]{1,200})"', str(content or ""))
    return m.group(1) if m else None


def _app(a: dict) -> str:
    return a.get("app") or a.get("name") or a.get("title") or a.get("window") or ""


def _lower(s: str) -> str:
    return s[:1].lower() + s[1:] if s else s


def _clicked(a, c, where):
    lab = label(c, "clicked")
    return f"Clicked {q(lab)}" if lab else where(a)


def _typed(a, c):
    lab = label(c, "filled")
    return f"Typed {q(a.get('text'), 40)}" + (f" into {q(lab, 40)}" if lab else "")


def _files(paths) -> str:
    """Files given to a page, as one name or a count."""
    paths = paths if isinstance(paths, (list, tuple)) else [paths]
    return (basename(paths[0]) or "a file") if len(paths) == 1 else f"{len(paths)} files"


def _tabs(a):
    return {"switch": "Switched tabs", "close": "Closed a tab"}.get(a.get("action"), "Listed the open tabs")


# name -> (icon, (args, content) -> sentence, (args) -> detail or None)
TABLE = {
    "browser_open": ("globe", lambda a, c: f"Opened {host(a.get('url'))}", None),
    "browser_click": ("cursor", lambda a, c: _clicked(a, c, lambda a: "Clicked on the page"), None),
    "browser_gesture": ("cursor", lambda a, c: _clicked(a, c, lambda a: "Dragged on the page" if a.get("how") == "drag"
                                                         else "Pointed on the page" if a.get("how") == "hover"
                                                         else "Clicked on the page"), None),
    "browser_fill": ("type", _typed, None),
    "browser_fill_form": ("type", lambda a, c: f"Filled {len(a.get('fields') or [])} fields", None),
    "browser_select": ("list", lambda a, c: f"Chose {q(a.get('option'))}", None),
    "browser_upload": ("file", lambda a, c: f"Attached {_files(a.get('paths'))} to the page", None),
    "browser_read": ("eye", lambda a, c: "Read the page", None),
    "browser_scroll": ("scroll", lambda a, c: f"Scrolled {a.get('direction') or 'the page'}", None),
    "browser_key": ("key", lambda a, c: f"Pressed {clip(a.get('keys'), 40)}", None),
    "browser_find": ("search", lambda a, c: f"Looked for {q(a.get('text'))} on the page", None),
    "browser_tabs": ("app", lambda a, c: _tabs(a), None),
    "browser_dialog": ("app", lambda a, c: "Dismissed a dialog" if a.get("accept") is False else "Answered a dialog", None),
    "web_fetch": ("globe", lambda a, c: f"Fetched {host(a.get('url'))}", None),
    "web_search": ("search", lambda a, c: f"Searched the web for {q(a.get('query'))}", None),
    "web_crawl": ("globe", lambda a, c: f"Crawled {host(a.get('url'))}", None),
    "web_extract": ("list", lambda a, c: f"Extracted rows from {host(a.get('url') or next(iter(a.get('urls') or []), ''))}", None),
    "download": ("download", lambda a, c: f"Downloaded {basename(a.get('path')) or host(a.get('url'))}", None),
    "shell_run": ("terminal", lambda a, c: "Ran a command",
                  lambda a: clip(str(a.get("command") or "").split("\n")[0], 120)),
    "bash_run": ("terminal", lambda a, c: "Ran a bash command",
                 lambda a: clip(str(a.get("command") or "").split("\n")[0], 120)),
    "shell_output": ("terminal", lambda a, c: "Read a command's output", None),
    "read_file": ("file", lambda a, c: f"Read {basename(a.get('path'))}", None),
    "write_file": ("fileEdit", lambda a, c: f"Wrote {basename(a.get('path'))}", None),
    "edit_file": ("fileEdit", lambda a, c: f"Edited {basename(a.get('path'))}", None),
    "move_file": ("fileEdit", lambda a, c: f"Moved {basename(a.get('source'))} to {basename(a.get('destination'))}", None),
    "list_dir": ("folder", lambda a, c: f"Listed {basename(a.get('path')) or 'a folder'}", None),
    "find_files": ("search", lambda a, c: f"Looked for {a.get('pattern') or 'files'} in {basename(a.get('path')) or 'a folder'}", None),
    "search_text": ("search", lambda a, c: f"Searched files for {q(a.get('pattern'))}", None),
    "update_plan": ("list", lambda a, c: "Updated the plan", None),
    "use_tools": ("list", lambda a, c: f"Opened the {a.get('set', '')} tools", None),
    "tool_search": ("search", lambda a, c: f"Looked for tools: {q(a.get('words'))}", None),
    "note": ("note", lambda a, c: "Made a note", lambda a: clip(a.get("text"), 120)),
    "ask_user": ("question", lambda a, c: "Asked you a question", lambda a: clip(a.get("question"), 120)),
    "wait": ("clock", lambda a, c: f"Waited {a.get('seconds', '')} s", None),
    "finish": ("check", lambda a, c: "Finished", None),
    "delegate": ("branch", lambda a, c: f"Asked a sub-agent to {_lower(clip(a.get('task'), 70))}", None),
    "clipboard_read": ("copy", lambda a, c: "Read the clipboard", None),
    "clipboard_write": ("copy", lambda a, c: "Copied to the clipboard", None),
    "screenshot": ("eye", lambda a, c: "Took a screenshot", None),
    "look": ("eye", lambda a, c: "Looked at the screen", None),
    "remember": ("bookmark", lambda a, c: "Saved to memory", lambda a: clip(a.get("text") or a.get("fact"), 120)),
    "memory_rewrite": ("bookmark", lambda a, c: "Rewrote its memory", None),
    "skill_view": ("book", lambda a, c: f"Read the skill {q(a.get('name'))}", None),
    "skill_save": ("book", lambda a, c: f"Saved the skill {q(a.get('name'))}", None),
    "app_list": ("app", lambda a, c: "Listed the open windows", None),
    "app_open": ("app", lambda a, c: f"Opened {_app(a) or 'an app'}", None),
    "app_read": ("eye", lambda a, c: f"Read {_app(a) or 'the window'}", None),
    "app_click": ("cursor", lambda a, c: _clicked(a, c, lambda a: f"Clicked in {_app(a) or 'the window'}"), None),
    "app_click_at": ("cursor", lambda a, c: "Clicked a point in the window", None),
    "app_fill": ("type", _typed, None),
    "app_select": ("list", lambda a, c: f"Chose {q(a.get('option'))}", None),
    "app_key": ("key", lambda a, c: f"Pressed {clip(a.get('keys'), 40)}", None),
    "app_type": ("type", lambda a, c: f"Typed {q(a.get('text'), 40)}", None),
    "app_scroll": ("scroll", lambda a, c: f"Scrolled {a.get('direction') or 'the window'}", None),
    "app_close": ("x", lambda a, c: f"Closed {_app(a) or 'a window'}", None),
    "app_window": ("app", lambda a, c: {"minimize": "Minimised", "maximize": "Maximised", "restore": "Restored",
                                         "move": "Moved", "resize": "Resized"}.get(a.get("action"), "Placed")
                   + f" {_app(a) or 'a window'}", None),
    "terminal_open": ("terminal", lambda a, c: "Opened a terminal", None),
    "terminal_send": ("terminal", lambda a, c: "Ran a command in the terminal", lambda a: clip(a.get("text"), 120)),
    "terminal_read": ("terminal", lambda a, c: "Read the terminal's output", None),
    "terminal_close": ("terminal", lambda a, c: "Closed the terminal", None),
    "remote_run": ("terminal", lambda a, c: f"Ran a command on {q(a.get('host'), 40)}", lambda a: clip(a.get("command"), 120)),
    "remote_copy": ("copy", lambda a, c: f"Copied a file {'from' if a.get('direction') == 'get' else 'to'} {q(a.get('host'), 40)}", lambda a: clip(a.get("remote_path"), 120)),
    "run_code": ("terminal", lambda a, c: "Ran a short program", lambda a: clip(a.get("purpose"), 120)),
    "run_plan": ("list", lambda a, c: "Ran a plan over many records", None),
    "do_steps": ("list", lambda a, c: f"Ran {len(a.get('steps') or [])} steps in a row", None),
    "replay": ("retry", lambda a, c: f"Repeated the steps for {len(a.get('rows') or [])} rows", None),
    "plan_words": ("list", lambda a, c: "Planned the steps in words", None),
    "process_list": ("list", lambda a, c: "Listed the programs it started", None),
    "process_stop": ("stop", lambda a, c: "Stopped a program it started", None),
    "app_file_dialog": ("file", lambda a, c: f"Chose {basename(a.get('path'))} in the file dialog", None),
    "app_survey": ("eye", lambda a, c: "Looked through the window's menus", None),
    "browser_look": ("eye", lambda a, c: "Looked at the page", lambda a: clip(a.get("question"), 120)),
    "browser_point": ("cursor", lambda a, c: "Pointed at a place on the page", lambda a: clip(a.get("target"), 120)),
    "browser_sign_in": ("key", lambda a, c: "Typed a saved sign-in", None),
    "browser_devtools": ("globe", lambda a, c: "Looked at the page's developer view", None),
    "screen_click": ("cursor", lambda a, c: f"Clicked {q(a.get('target'), 40)} on the screen", None),
    "screen_drag": ("cursor", lambda a, c: "Dragged on the screen", None),
    "screen_find": ("search", lambda a, c: f"Looked for {q(a.get('target'), 40)} on the screen", None),
    "screen_key": ("key", lambda a, c: f"Pressed {q(a.get('keys'), 40)}", None),
    "screen_move": ("cursor", lambda a, c: "Moved the pointer", None),
    "screen_read": ("eye", lambda a, c: "Read the screen", lambda a: clip(a.get("question"), 120)),
    "screen_scroll": ("scroll", lambda a, c: "Scrolled on the screen", None),
    "screen_type": ("type", lambda a, c: f"Typed {q(a.get('text'), 40)}", None),
    "screen_watch": ("eye", lambda a, c: "Watched the screen", lambda a: clip(a.get("until"), 120)),
    "read_document": ("file", lambda a, c: f"Read {basename(a.get('path'))}", None),
    "render_document": ("eye", lambda a, c: f"Looked at pages of {basename(a.get('path'))}", None),
    "convert_document": ("file", lambda a, c: f"Converted {basename(a.get('path'))} to {a.get('to') or ''}", None),
    "recalculate_sheet": ("table", lambda a, c: f"Recalculated {basename(a.get('path'))}", None),
    "transcribe": ("file", lambda a, c: f"Wrote down the speech in {basename(a.get('path'))}", None),
    "speak": ("play", lambda a, c: "Turned text into speech", lambda a: clip(a.get("text"), 120)),
    "publish": ("globe", lambda a, c: f"Published the page {q(a.get('title'), 40)}", None),
    "report": ("note", lambda a, c: "Sent a progress note", lambda a: clip(a.get("text"), 120)),
    "session_search": ("search", lambda a, c: f"Searched past tasks for {q(a.get('query'), 40)}", None),
    "task_start": ("branch", lambda a, c: "Started a sub-agent", lambda a: clip(a.get("task"), 120)),
    "task_wait": ("clock", lambda a, c: "Waited for its sub-agents", None),
    "task_list": ("list", lambda a, c: "Listed its sub-agents", None),
    "task_result": ("branch", lambda a, c: "Read a sub-agent's answer", None),
    "task_send": ("branch", lambda a, c: "Sent a sub-agent a message", lambda a: clip(a.get("text"), 120)),
    "task_cancel": ("stop", lambda a, c: "Stopped a sub-agent", None),
    "workflow": ("branch", lambda a, c: "Ran several sub-agents", None),
    "settings_list": ("sliders", lambda a, c: "Listed cuse's settings", None),
    "limit_set": ("sliders", lambda a, c: f"Changed the limit {q(a.get('key'), 40)}", None),
    "schedule_add": ("clock", lambda a, c: "Added a schedule", lambda a: clip(a.get("goal"), 120)),
    "schedule_remove": ("clock", lambda a, c: "Removed a schedule", None),
    "schedule_next": ("clock", lambda a, c: "Set its next run", lambda a: clip(a.get("when"), 120)),
    "automation_add": ("folder", lambda a, c: "Added an automation", lambda a: clip(a.get("goal"), 120)),
    "automation_remove": ("folder", lambda a, c: "Removed an automation", None),
}


def sandbox_word(name: str | None, data) -> str:
    """" (sandboxed)" / " (ran outside the sandbox)" for a shell step whose result data says so;
    "" when the sandbox is off (no key) or for any other tool."""
    if name not in ("shell_run", "bash_run") or not isinstance(data, dict) or not isinstance(data.get("sandboxed"), bool):
        return ""
    return " (sandboxed)" if data["sandboxed"] else " (ran outside the sandbox)"


def summarize(name: str | None, args, content=None, data=None) -> Summary:
    """The icon, the sentence and an optional second line for one tool call. `data`: the
    result's data, for the sandbox word on a shell step."""
    s = _summarize(name, args, content)
    s.text += sandbox_word(name, data)
    return s


def _summarize(name: str | None, args, content=None) -> Summary:
    row = TABLE.get(name or "")
    a = args if isinstance(args, dict) else {}
    if row is None:
        icon = "globe" if (name or "").startswith("browser_") else "app" if (name or "").startswith("app_") else "dot"
        return Summary(icon, name or "A tool", None)
    try:
        text = row[1](a, content)
    except Exception:
        text = name
    detail = None
    if row[2]:
        try:
            detail = row[2](a) or None
        except Exception:
            detail = None
    return Summary(row[0], text, detail)


def note_text(e: dict) -> str:
    """One line for a harness note: reminders, compaction, retries, the check."""
    kind = e.get("type")
    if kind == "reminder":
        return "Reminded the agent of its plan" if "plan" in (e.get("kinds") or []) else "Reminded the agent"
    if kind == "compaction":
        return "Shortened older results to save room"
    if kind == "compaction_short":
        return "Could not shorten the history enough; carried on"
    if kind == "retry":
        return ("Retried the model" + (f" (attempt {e['attempt']})" if e.get("attempt") else "")
                + (f": {e['reason']}" if e.get("reason") else ""))
    if kind == "verify":
        return "The check agreed" if e.get("ok") else "The check did not agree; the agent carried on"
    if kind == "system":
        return "Instructions given to the agent"
    return str(kind)


ANSWER = {"once": "Allowed once", "session": "Allowed for this run", "always": "Always allowed",
          "no": "Not allowed"}

# The past-tense verbs the table starts its sentences with, and their other forms.
_VERBS = {
    "Opened": ("Opening", "Open"), "Clicked": ("Clicking", "Click"), "Typed": ("Typing", "Type"),
    "Attached": ("Attaching", "Attach"), "Chose": ("Choosing", "Choose"), "Read": ("Reading", "Read"), "Scrolled": ("Scrolling", "Scroll"),
    "Pressed": ("Pressing", "Press"), "Looked": ("Looking", "Look"), "Switched": ("Switching", "Switch"),
    "Closed": ("Closing", "Close"), "Listed": ("Listing", "List"), "Answered": ("Answering", "Answer"),
    "Dismissed": ("Dismissing", "Dismiss"), "Fetched": ("Fetching", "Fetch"),
    "Searched": ("Searching", "Search"), "Downloaded": ("Downloading", "Download"),
    "Ran": ("Running", "Run"), "Wrote": ("Writing", "Write"), "Edited": ("Editing", "Edit"),
    "Updated": ("Updating", "Update"), "Made": ("Making", "Make"), "Asked": ("Asking", "Ask"),
    "Waited": ("Waiting", "Wait"), "Finished": ("Finishing", "Finish"), "Copied": ("Copying", "Copy"),
    "Took": ("Taking", "Take"), "Saved": ("Saving", "Save"), "Rewrote": ("Rewriting", "Rewrite"),
    "Added": ("Adding", "Add"), "Changed": ("Changing", "Change"), "Converted": ("Converting", "Convert"),
    "Dragged": ("Dragging", "Drag"), "Moved": ("Moving", "Move"), "Planned": ("Planning", "Plan"),
    "Pointed": ("Pointing", "Point"), "Published": ("Publishing", "Publish"),
    "Recalculated": ("Recalculating", "Recalculate"), "Removed": ("Removing", "Remove"),
    "Repeated": ("Repeating", "Repeat"), "Sent": ("Sending", "Send"), "Set": ("Setting", "Set"),
    "Started": ("Starting", "Start"), "Stopped": ("Stopping", "Stop"), "Turned": ("Turning", "Turn"),
    "Watched": ("Watching", "Watch"),
}


def _form(text: str, i: int) -> str:
    first, _, rest = text.partition(" ")
    forms = _VERBS.get(first)
    if not forms:
        return text
    return forms[i] + (" " + rest if rest else "")


def ongoing(text: str) -> str:
    """"Wrote b.csv" -> "Writing b.csv": the step in progress."""
    return _form(text, 0)


def imperative(text: str) -> str:
    """"Wrote b.csv" -> "Write b.csv": what an approval would allow."""
    return _form(text, 1)


def progress_line(event):
    """Only coordinator-owned labels and counts, never observed content."""
    kind = event["type"]
    if kind == "workflow_progress":
        return (f"{event['stage']} {event['status']} · {event['completed']}/{event['total']} complete · "
                f"{event['active']} running · {event['verified']} verified · ${event['cost']:.4f}")
    if kind == "procedure":
        saved = event.get("seconds_saved", 0)
        suffix = f" · estimated {saved:.2f}s saved" if saved > 0 else ""
        return f"Procedure {event.get('intent', '')} {event['action']}{suffix}"
    if kind == "criteria":
        return f"Verified {event['met']} of {event['total']} checks"
    if kind == "route":
        return f"Model role {event['role']}"
    issue = event.get("failure", "").replace("_", " ")
    return f"Using {event['method']}" + (f" · {issue}" if issue else "")
