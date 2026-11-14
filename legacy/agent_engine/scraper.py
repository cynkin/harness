"""Every item of a list on a page, as rows: the scraper.

"List every book on books.toscrape.com with its price and rating" is a list
the page holds whole, and a model reading the page's text reads only as much
as fits (advisor.extract: 6000 characters, so a long list came back cut
short). So the work is split, as Crawl4AI's schema extraction and
ScrapeGraph do it: a model says WHAT, code pulls it.

1. The page's repeated blocks (three or more siblings of one tag and class,
   with text: products, table rows, results) are found in the page itself
   (web/scrape.js), and the biggest few shown to the model as two items each.
2. The model picks the block the request means and names each field with a CSS
   selector inside one item (or an attribute: a link's href, an image's src).
3. Code applies that to every item of the block: fifty books are fifty rows,
   whatever their text adds up to.

Checked in code: a field empty in most rows means the selector was wrong, and
the model is asked again, with what went wrong (DeepSeek). Nothing fits: the
model reads the rows off the page's text, as before (advisor.extract).

Works on any page with a JavaScript console: the hidden browser's (a public
page the request names: nothing opens) or the person's own tab over CDP.
Only the page shown is read: following "next page" is the crawler's job.
"""
import csv
import io
import json
import re
from pathlib import Path

from . import advisor

JS = (Path(__file__).parent / "web" / "scrape.js").read_text(encoding="utf-8")
MOST_LISTS = 6          # repeated blocks shown to the model
FILLED = 0.5            # a field must be found in at least half the rows, and a row half its fields
WHOLE = "__whole__"     # web/scrape.js's: an item's whole text, to tell a wrong selector by

PROMPT = """A person asked an agent: {goal}
The part to do now: {what}

The page has these repeated blocks (lists), each shown by its first two items as
HTML. Pick the list whose items are what the request wants as rows, and name
the fields each row has: the ones the request names, else the few that tell the
items apart (a name, a price, a link...).

For each field: "name", a short lower-case key; "selector", a CSS selector for
the element inside ONE item ("" for the item itself); "attribute", null for
the element's text, or the attribute to take ("href" for a link's address,
"src" for an image, "title", "datetime"...). Selectors use the tags and classes
the HTML shows; never nth-child counts or ids that differ between items. A field
that is in the element shown as "after" (the row right after each item) has a
selector starting with "+": "+ span.score". A selector that matches several
elements in an item (its tags) gives all of them.
"list" is null when no block is what the request wants.
"more_pages": true when the request wants the list beyond this page (all of
it, every page, the whole catalogue, a number of items more than shown here);
false when this page's items are what it asks for.
{trouble}
{lists}

JSON:"""
SCHEMA = {"type": "object", "properties": {
    "list": {"type": ["integer", "null"]},
    "more_pages": {"type": "boolean"},
    "fields":{"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "selector": {"type": "string"},
        "attribute": {"type": ["string", "null"]}},
        "required": ["name", "selector", "attribute"]}}},
    "required": ["list", "fields"]}


def _call(page, name, *args):
    """web/scrape.js's `name`(*args), in `page`."""
    return page.evaluate(f"({JS}).{name}(...{json.dumps(list(args))})")


def scrape(page, what, goal, log=print, pages=True):
    """(columns, rows, how) for the list `what` asks for on `page`, or None.
    `how` says which way the rows were read, for the log. `pages`: when the
    model says the request wants more than this page, its next pages are
    followed (agent/crawler.py; the tab moves on to them)."""
    try:
        lists = _call(page, "candidates", MOST_LISTS) or []
    except Exception as e:
        log(f"  scrape: the page's lists could not be read ({str(e)[:100]})")
        lists = []
    trouble = ""
    for hard in (False, True):
        if not lists or advisor.name() is None:
            break
        shown = "\n\n".join(f"LIST {c['list']}: {c['count']} items of <{c['tag']}>\n first: {c['first']}\n"
                            f" second: {c['second']}" + (f"\n after: {c['after']}" if c.get("after") else "")
                            for c in lists)
        try:
            reply = json.loads(advisor._ask(advisor.name(), PROMPT.format(
                goal=goal, what=what, lists=shown, trouble=trouble), SCHEMA, "scraper calls",
                num_predict=600, hard=hard))
        except Exception as e:
            log(f"  scrape: no selectors written ({str(e)[:100]})")
            continue
        if reply.get("list") is None or not reply.get("fields"):
            # Asked once more, of DeepSeek: a list of ten quotes was "none" (live, 9 Oct).
            log("  scrape: none of the page's lists is the one asked for" + ("" if hard else "; asking again"))
            trouble = "\nAn earlier answer said no list fits: look again at each list's items.\n"
            continue
        fields = [f for f in reply["fields"] if f.get("name") and f["name"] != WHOLE]
        rows = filled(fields, _call(page, "apply", reply["list"], fields) or [])
        # A field holding the whole item, where others are fields of it, is a
        # selector that found nothing smaller (Hacker News' points: the title row).
        empty = [f["name"] for f in fields
                 if rows and sum(r.get(f["name"]) is not None and not whole(r, f["name"], fields)
                                 for r in rows) < FILLED * len(rows)]
        for r in rows:
            r.pop(WHOLE, None)
        if rows and not empty:
            how = f"selectors, list {reply['list']} of {len(lists)}"
            if reply.get("more_pages") and pages:
                # The list's next pages, by its own next link (agent/crawler.py).
                from . import crawler
                scope = next(c["scope"] for c in lists if c["list"] == reply["list"])
                more, went = crawler.next_pages(page, reply["list"], scope, fields, what, goal, log)
                rows += more
                how += f", over {went + 1} pages" if went else ", one page (no next page found)"
            return [f["name"] for f in fields], rows, how
        trouble = (f"\nAn earlier answer picked list {reply['list']} and its fields "
                   f"{', '.join(empty) or '(all)'} came back empty in most items: fix those selectors.\n")
        log(f"  scrape: {', '.join(empty) or 'every field'} empty in most rows; asking again")
    # Nothing fitted: the rows read off the page's text by a model, as before.
    from . import engine
    try:
        text = engine.page_text(page.observe())
    except Exception:
        return None
    rows = advisor.extract(f"{goal}\n(now: {what})", [text], rows=True)
    if not rows:
        return None
    columns = list(dict.fromkeys(k for r in rows for k in r))
    return columns, rows, "read off the page's text by a model (cut to what fits)"


def whole(row, name, fields):
    """Is field `name` the item's whole text while another field is a smaller
    part of it? Then its selector found nothing of its own. (An item that is
    only its title, its other fields in the row after, is fine.)"""
    text, every = row.get(name), row.get(WHOLE) or ""
    return text == every and any(
        g["name"] != name and row.get(g["name"]) and row[g["name"]] != every and row[g["name"]] in every
        for g in fields)


def filled(fields, rows):
    """The rows with at least half their fields found: a table's header row,
    or a spacer, has none of them."""
    return [r for r in rows if sum(r.get(f["name"]) is not None for f in fields) >= FILLED * len(fields)]


def as_csv(columns, rows):
    """The rows as CSV text: a header, then one line a row."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows([{c: ("" if r.get(c) is None else r.get(c)) for c in columns} for r in rows])
    return out.getvalue()


def as_lines(columns, rows, most=30):
    """The rows for a person to read: one line each, the first `most`."""
    lines = [f"{n}. " + " | ".join(str(r.get(c)) for c in columns if r.get(c) is not None)
             for n, r in enumerate(rows[:most], 1)]
    if len(rows) > most:
        lines.append(f"... and {len(rows) - most} more")
    return "\n".join(lines)


def address(text):
    """The public page a step names, as a URL, or None."""
    from .reader import URL, _address
    found = URL.search(text or "")
    if not found:
        return None
    url = _address(found.group(0))
    return url if re.match(r"https?://", url, re.I) else "https://" + url


def hidden(url, what, goal, log=print, timeout=30):
    """scrape() on `url` in a hidden browser (web/hidden.py): nothing opens,
    nothing of the person's is used. None when no hidden browser starts."""
    from . import reader
    from .web import hidden as hidden_web
    for name, program in reader.hidden_browsers():
        if name == "moli" or program in reader._failed:
            continue                    # moli's CLI runs no script in the page
        try:
            with hidden_web.page(url, program, timeout=timeout) as page:
                return scrape(page, what, goal, log)
        except hidden_web.NotStarted:
            reader._failed.add(program)
    return None
