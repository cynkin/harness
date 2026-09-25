"""A question about a named page, answered without taking over the screen.

moli's invisible reader, and Agent-Reach's Jina Reader: "how many stars does
github.com/x/y have?" needs no browser window, no mouse and no keyboard. The
page is fetched as text, the advisor reads the answer off it (advisor.answer,
every number checked against the text), and the run is over before anything
opened. Anything else, or a page that does not give the answer, runs as
always.

Only a goal that asks to be told something, names one page, and asks nothing
done: no verb that changes anything, no file, and nothing of the person's
("my orders" needs their signed-in browser, which this reader never is).

The page's own site is fetched first. A page that is built by its scripts
comes back nearly empty; then Jina Reader (r.jina.ai) renders it, and so
sees the address the goal names, never anything else.

    CUSE_READER=off       never read this way
    CUSE_READER=direct    the site itself only, never Jina
"""
import os
import re
from html.parser import HTMLParser

import requests

from . import advisor
from .loop import SITE_IN_GOAL

JINA = "https://r.jina.ai/"
URL = re.compile(r"\bhttps?://[^\s\"'<>]+|\b(?:[a-z0-9-]+\.)+(?:com|org|net|io|ai|co|dev|edu|gov"
                 r"|uk|in|de|app|me)(?:/[^\s\"'<>]*)?", re.I)
# A goal that changes something, or goes past reading a page.
DOES = re.compile(r"\b(send|book|buy|order|pay|fill|type|enter|click|press|save|write|download|"
                  r"upload|post|reply|submit|sign|log ?in|add|delete|remove|cop(y|ies)|paste|"
                  r"subscribe|star|follow|like|share|drag|open .* (in|on|with) \w+ app)\b", re.I)
# The person's own: only their signed-in browser shows it.
THEIRS = re.compile(r"\b(my|mine|our|me my)\b", re.I)
FILE = re.compile(r"\.(txt|csv|json|md|docx?|xlsx?|pdf)\b", re.I)
ENOUGH = 400            # characters of text below which a page was built by its scripts
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140 Safari/537.36"


def reads_only(goal):
    """The one page `goal` asks a question about, as a URL, or None when the
    goal asks for more than reading one page."""
    if os.getenv("CUSE_READER", "").lower() == "off":
        return None
    if not advisor.ASKS.search(goal) or DOES.search(goal) or THEIRS.search(goal) \
            or FILE.search(goal):
        return None
    pages = {u.rstrip(".,;:!?)").lower() for u in URL.findall(goal)}
    if len({s.lower() for s in SITE_IN_GOAL.findall(goal)}) != 1 or len(pages) != 1:
        return None
    page = pages.pop()
    return page if page.startswith(("http://", "https://")) else "https://" + page


def read(goal, timeout=10):
    """(answer, text, source) for a read-only `goal`, or None: the answer is
    advisor.answer's, checked against the text it was read from."""
    url = reads_only(goal)
    if url is None or advisor.name() is None:
        return None
    for source, fetch in (("the site", _direct), ("Jina Reader", _jina)):
        if source == "Jina Reader" and os.getenv("CUSE_READER", "").lower() == "direct":
            break
        text = fetch(url, timeout)
        if len(text) < ENOUGH:
            continue
        found = advisor.answer(goal, [text])
        if found:
            return found, text, source
    return None


def _direct(url, timeout):
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": AGENT})
        r.raise_for_status()
    except requests.RequestException:
        return ""
    if "html" not in r.headers.get("content-type", "html"):
        return r.text[:20000] if r.headers.get("content-type", "").startswith("text/") else ""
    return text_of(r.text)


def _jina(url, timeout):
    try:
        r = requests.get(JINA + url, timeout=timeout * 2, headers={"X-Return-Format": "text"})
        r.raise_for_status()
    except requests.RequestException:
        return ""
    return r.text[:20000]


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "head"}
    BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "section",
             "article", "header", "footer", "td", "th", "dd", "dt", "table", "ul", "ol"}

    def __init__(self):
        super().__init__()
        self.out, self.skipping = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skipping:
            self.out.append(data)


def text_of(page):
    """The words a page shows, a line per block, without its scripts and styles."""
    parser = _Text()
    parser.feed(page)
    lines = (re.sub(r"[ \t\r\f\v]+", " ", l).strip() for l in "".join(parser.out).split("\n"))
    return "\n".join(l for l in lines if l)[:20000]
