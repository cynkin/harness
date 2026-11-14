"""Small helpers the device layer took from the retired engine (legacy/agent_engine/).

Each lived in an old-engine module that the device layer used for one thing:
memory.site_key, engine.page_text and reader's hidden browsers. They live here
now; the legacy modules import them back from here.
"""
import os
import urllib.parse

from . import policy


# ------------------------------------------------------------ was memory.site_key

def site_key(address):
    """The site a page belongs to: its host, or a local file's path. "" when unknown."""
    parts = urllib.parse.urlparse(address or "")
    if parts.scheme in ("http", "https") and parts.hostname:
        host = parts.hostname.lower()
        return host[4:] if host.startswith("www.") else host
    if parts.scheme == "file":
        return urllib.parse.unquote(parts.path).lower()
    return ""


# ------------------------------------------------------------ was engine.page_text

LIST_HEAD = "THE PAGE'S MAIN LIST, top first (each row's fields marked [a], [b], ...):"


def page_text(state):
    """A page's text, with what its fields and documents hold that the text does
    not show: a desktop app's text is its labels, and a live run that opened a
    note to say what it held was never given the note's words."""
    from .loop import strip_addressed
    text, _ = strip_addressed(state.get("text") or "", rest=False)
    # Cut as the text is: a notice to the agent in a block is not read either.
    held = [t for b in state.get("blocks") or ()
            if (t := strip_addressed(b.get("text") or "", rest=False)[0].strip()) and t not in text]
    text = "\n".join([text, *held]).strip() if held else text
    # The page's main list, its rows in order (observe.js): "the top 3 mails"
    # are its first rows, not the lines of text above them. Each row's fields
    # (a mail's sender, subject, snippet, time) are lettered: a reader names
    # rows and a field, and code takes the text.
    rows = []
    for row in state.get("list") or ():
        fields = [f for x in ([row] if isinstance(row, str) else row)
                  if (f := strip_addressed(x, rest=False)[0].strip())]
        if fields:
            rows.append(fields)
    if rows:
        text = LIST_HEAD + "\n" + "\n".join(
            f"{i}. " + " ".join(f"[{'abcdefgh'[j]}] {f}" for j, f in enumerate(fields[:8]))
            for i, fields in enumerate(rows, 1)) + "\n\n" + text
    return text


# ------------------------------------------------------------ was reader's hidden browsers

def reader_settings():
    """policy.toml [reader]: the order the sources are tried in, and the hidden
    browsers, first found first used."""
    return {"sources": ["api", "site", "hidden", "jina", "crawl"], "browsers": ["moli", "edge", "chrome"],
            "moli": "", **(policy.POLICY.get("reader") or {})}


def hidden_browsers(settings=None):
    """[(name, program)] of the hidden browsers in [reader] browsers that are
    here, in that order: moli from [reader] moli or the PATH; Edge and Chrome
    where Windows says they are installed."""
    import shutil
    from . import surface
    settings = settings or reader_settings()
    found = []
    for name in settings["browsers"]:
        program = (settings["moli"] or shutil.which("moli")) if name == "moli" else surface.browser_exe(name)
        if program and not os.path.isabs(program):     # a path in policy.toml: from the repository
            program = str(policy.path().parent / program)
        if program and os.path.exists(program):
            found.append((name, program))
    return found


FAILED_HIDDEN = set()           # programs that would not start hidden, this process
