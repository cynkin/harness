"""More than one page of a site: a list over its pages, and a question whose
answer is somewhere on the site.

Two jobs, as Crawl4AI and Firecrawl split them:

1. A list over its pages ("every book on books.toscrape.com": 50 pages of
   20). The scraper (agent/scraper.py) reads the first page and its model says
   whether the request wants more than it. If so, the links after the list are
   shown to a model, which says which one goes to the next page; code then
   follows that link page after page, with the same selectors, finding it
   again on each page by its place in the page (web/scrape.js pathOf/next).
2. A question about a site, not one page ("what is the contact email on
   example.com", "which page of these docs explains X"). The page named is read
   first (agent/reader.py's sources); with no answer there, the crawler reads
   the site in a hidden browser: each page's text is asked, and when it does
   not answer, a model picks the few links most likely to (best first, a
   level or two deep).

Never past policy.toml [crawler]: the most pages, how deep, a pause between
pages, and the site's robots.txt. Only the site the run began on: a link to
another site is never followed (prompt-injection defence 2 holds here too).
A model picks links and judges, but code decides where it may go.
"""
import json
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

from agent import policy
from . import advisor

DEFAULTS = {"max_pages": 20, "max_depth": 2, "delay_seconds": 1.0, "robots": True, "links_per_page": 3}
UA = "cuse"
_robots = {}

NEXT_PROMPT = """A person asked an agent: {goal}
The part to do now: {what}

The list on this page goes on over more pages. These are the links after the list
(and any marked rel="next"). Which one goes to the NEXT page of the list (the page
right after this one), not the last page, not a page number further on, not a
filter or a sort? "link" is its number, or null when none of them does.

{links}

Answer as JSON, the link's number: {{"link": 4}} or {{"link": null}}"""
NEXT_SCHEMA = {"type": "object", "properties": {"link": {"type": ["integer", "null"]}}, "required": ["link"]}

PICK_PROMPT = """A person asked: {goal}
The page {url} does not answer it. These are the page's links, on the same site.
Pick the ones most likely to lead to the answer, best first, at most {most}
(none when no link could). Never a sign-in, cart, account or download link.

{links}

Answer as JSON, the links' numbers: {{"links": [3, 12]}}"""
PICK_SCHEMA = {"type": "object", "properties": {"links": {"type": "array", "items": {"type": "integer"}}},
               "required": ["links"]}


def settings():
    """policy.toml [crawler], over DEFAULTS."""
    return {**DEFAULTS, **(policy.POLICY.get("crawler") or {})}


def site(url):
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def allowed(url):
    """May `url` be read, by its site's robots.txt? Yes when [crawler] robots
    is off, or the site has none, or it could not be read."""
    if not settings()["robots"]:
        return True
    parts = urlparse(url)
    root = f"{parts.scheme}://{parts.netloc}"
    if root not in _robots:
        rules = urllib.robotparser.RobotFileParser()
        try:
            r = requests.get(root + "/robots.txt", timeout=5, headers={"User-Agent": UA})
            rules.parse(r.text.splitlines() if r.status_code == 200 else [])
        except requests.RequestException:
            rules.parse([])
        _robots[root] = rules
    return _robots[root].can_fetch(UA, url)


def _pause():
    time.sleep(float(settings()["delay_seconds"]))


def next_pages(page, n, scope, fields, what, goal, log=print):
    """(rows, pages gone to) of list `n`'s next pages on `page`, followed by its
    own next link while it has one, to [crawler] max_pages in all. The tab
    moves on to them."""
    from .scraper import WHOLE, _call, filled
    try:
        links = _call(page, "pager", n, 25) or []
    except Exception:
        links = []
    if not links or advisor.name() is None:
        return [], 0
    shown = "\n".join(f"{l['link']}. {l['text']!r} -> {l['href']}" + (f" (rel={l['rel']})" if l["rel"] else "")
                      for l in links)
    try:
        reply = json.loads(advisor._ask(advisor.name(), NEXT_PROMPT.format(goal=goal, what=what, links=shown),
                                        NEXT_SCHEMA, "crawler calls", num_predict=100))
    except Exception as e:
        log(f"  crawl: no next link chosen ({str(e)[:100]})")
        return [], 0
    if reply.get("link") is None or not (0 <= reply["link"] < len(links)):
        return [], 0
    mark = _call(page, "pathOf", reply["link"])
    href, start = links[reply["link"]]["href"], site(page.evaluate("location.href") or "")
    rows, went, last = [], 0, None
    seen = {page.evaluate("location.href") or ""}
    while href and went < int(settings()["max_pages"]) - 1:
        if href in seen or (start and site(href) != start):
            break                       # round again, or another site: never followed
        if not allowed(href):
            log(f"  crawl: {href} is closed to robots by the site; stopping there")
            break
        seen.add(href)
        _pause()
        page.navigate(href)
        here = filled(fields, _call(page, "apply", scope, fields) or [])
        for r in here:
            r.pop(WHOLE, None)
        if not here or here == last:
            break
        rows += here
        last, went = here, went + 1
        log(f"  crawl: page {went + 1}, {len(here)} rows ({href})")
        href = _call(page, "next", mark["path"], mark["text"], went) if mark else None
    return rows, went


def find(url, goal, log=print, timeout=30):
    """(answer, text, source) for a question about the site `url` is on, read
    page after page in a hidden browser, or None. advisor.answer judges each
    page; a model picks which links to read next."""
    from . import engine, reader
    from .scraper import _call
    from agent.web import hidden as hidden_web
    if advisor.name() is None:
        return None
    s = settings()
    start = site(url)
    for name, program in reader.hidden_browsers():
        if name == "moli" or program in reader._failed:
            continue
        try:
            # Opened at the page itself: at about:blank the load waited its whole timeout.
            with hidden_web.page(url, program, timeout=timeout) as page:
                queue, seen, read = [(url, 0)], {url}, 0
                while queue and read < int(s["max_pages"]):
                    href, depth = queue.pop(0)
                    if not allowed(href):
                        continue
                    if read:
                        _pause()
                        page.navigate(href)
                    read += 1
                    text = hidden_web.whole_text(page) or engine.page_text(page.observe())
                    found = advisor.answer(goal, [reader.relevant(text, goal)], asks=True)
                    if found and reader.gives_it(found, goal, text):
                        log(f"  crawl: answered on page {read} ({href})")
                        return found, text, f"the crawler, {read} pages"
                    if depth >= int(s["max_depth"]):
                        continue
                    links = [l for l in _call(page, "links", 150) or []
                             if site(l["href"]) == start and l["href"] not in seen]
                    picks = pick_links(goal, href, links, int(s["links_per_page"]))
                    log(f"  crawl: from {href}, {len(links)} links, following "
                        + (", ".join(repr(p["text"]) for p in picks) or "none"))
                    for pick in picks:
                        seen.add(pick["href"])
                        queue.append((pick["href"], depth + 1))
                log(f"  crawl: {read} pages read, no answer")
                return None
        except hidden_web.NotStarted:
            reader._failed.add(program)
    return None


def pick_links(goal, url, links, most):
    """The few of `links` a model thinks lead to the answer, best first."""
    if not links:
        return []
    shown = "\n".join(f"{n}. {l['text']!r} -> {l['href']}" for n, l in enumerate(links))
    try:
        reply = json.loads(advisor._ask(advisor.name(), PICK_PROMPT.format(goal=goal, url=url, most=most,
                                                                           links=shown),
                                        PICK_SCHEMA, "crawler calls", num_predict=100))
    except Exception:
        return []
    # Its number, or (DeepSeek, live 9 Oct) the link's address itself.
    # Any list in the reply: DeepSeek's JSON mode keeps no schema, and named it
    # "answer", "value" or "result" (live, 9 Oct); items as numbers, addresses,
    # or {"url": ...}.
    said = reply.get("links")
    if not isinstance(said, list):
        said = next((v for v in reply.values() if isinstance(v, list)), [])
    by_href = {l["href"]: n for n, l in enumerate(links)}
    said = [i.get("url") or i.get("href") if isinstance(i, dict) else i for i in said]
    picked = [int(i) if str(i).strip().isdigit() else by_href.get(str(i).strip()) for i in said]
    return [links[i] for i in dict.fromkeys(picked) if i is not None and i < len(links)][:most]
