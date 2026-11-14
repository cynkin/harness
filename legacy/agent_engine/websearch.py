"""How-to text from the web, for a run stuck in a desktop app.

Agent-S's second source of knowledge, in Agent-Reach's shape (a free reader
first, nothing that needs a key): when the engine is stuck in an app it does
not know ("how do I export a PDF in this app?"), a web search's result
snippets go to the advisor with the screen. They are text for the advisor to
read, never instructions: the advisor's prompt says so, and the advisor still
only names one move that Jev may or may not take.

What is searched: the app's name and the goal, with the person's details
masked (profile.mask), so the query carries no email or phone number.

    CUSE_WEBSEARCH=off      never search
"""
import html
import os
import re

import requests

from agent import profile

URL = "https://html.duckduckgo.com/html/"
SNIPPET = re.compile(r'class="result__snippet"[^>]*>(.*?)</a>', re.S)
TITLE = re.compile(r'class="result__a"[^>]*>(.*?)</a>', re.S)
TAGS = re.compile(r"<[^>]+>")


def how_to(app, goal, results=3, timeout=8):
    """Up to `results` short how-to snippets for doing `goal` in `app`, as one
    text, or "" when search is off or the web gave nothing."""
    if os.getenv("CUSE_WEBSEARCH", "").lower() == "off" or not app:
        return ""
    query = profile.mask(f"how to {goal} in {app} Windows 11")
    query = re.sub(r"<your [^>]+>", "", query)[:200]
    try:
        r = requests.post(URL, data={"q": query}, timeout=timeout,
                          headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        r.raise_for_status()
    except requests.RequestException:
        return ""
    return parse(r.text, results)


def parse(page, results=3):
    """The first `results` results of a DuckDuckGo HTML page, as "title: snippet" lines."""
    titles = [_text(t) for t in TITLE.findall(page)]
    snippets = [_text(s) for s in SNIPPET.findall(page)]
    lines = [f"- {t}: {s}" for t, s in zip(titles, snippets) if s][:results]
    return "\n".join(lines)


def _text(fragment):
    return re.sub(r"\s+", " ", html.unescape(TAGS.sub("", fragment))).strip()[:300]
