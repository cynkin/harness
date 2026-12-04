"""Mock data and routes for the research pane (docs/designs/research-pane.md), used by
mock_server.py: a finished research run with searches, a crawl, two datasets, browser visits and
cited sources; a running one whose crawl goes on live and whose hidden browser streams pictures;
and the pane's routes (take over, tabs, navigation, the person's searches and crawls, the pane's own
browser). The digest itself is the real cuse.app.research.digest, so the mock shows what the app
would. Pictures are drawn with Pillow when it is there; without it the Browser view says so.
"""
from __future__ import annotations

import base64
import io
import json
import random
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from cuse.app import research

ROWS: dict[str, list] = {}          # sid -> the person's research.jsonl rows
LIVE: dict[str, dict] = {}          # sid -> {crawl id: progress}
CONTROLS: dict[str, dict] = {}      # crawl id -> {"paused": bool, "stop": bool}
PANE: dict[str, dict] = {}          # sid -> {mode, taken, tabs: [{id, url, title}], active, run}
PICTURES: dict[str, str] = {}       # url -> base64 jpeg
DONE_ID = "20261114-133000-aa0d"
LIVE_ID = "20261114-172500-aa0e"
# The Screen module's run (app-v4.md 6a): starts with no browser; POST /api/dev/screen moves it
# through its states (none, open = connecting, live, end) so each can be looked at.
SCREEN_ID = "20261114-173500-aa0f"
CFG: dict = {}                      # mock_server's STATE["config"]: [browser] pane off turns the pane off

BOOKS = "https://books.toscrape.com"
TRAVEL = f"{BOOKS}/catalogue/category/books/travel_2/index.html"
MYSTERY = f"{BOOKS}/catalogue/category/books/mystery_3/index.html"
PROVENCE = f"{BOOKS}/catalogue/a-year-in-provence-provence-1_421/index.html"
WIKI = "https://en.wikipedia.org/wiki/A_Year_in_Provence"

CATEGORIES = ["travel_2", "mystery_3", "historical-fiction_4", "sequential-art_5", "classics_6", "philosophy_7",
              "romance_8", "womens-fiction_9", "fiction_10", "childrens_11", "religion_12", "nonfiction_13",
              "music_14", "default_15", "science-fiction_16", "sports-and-games_17", "add-a-comment_18",
              "fantasy_19", "new-adult_20", "young-adult_21", "science_22", "poetry_23"]

TRAVEL_BOOKS = [("It's Only the Himalayas", "£45.17", "Two", "In stock (19 available)", "its-only-the-himalayas_981"),
                ("Full Moon over Noah's Ark", "£49.43", "Four", "In stock (15 available)", "full-moon-over-noahs-ark_811"),
                ("See America: A Celebration of Our National Parks", "£48.87", "Three", "In stock (14 available)", "see-america_732"),
                ("Vagabonding: An Uncommon Guide to the Art of Long-Term World Travel", "£36.94", "Two", "In stock (8 available)", "vagabonding_552"),
                ("Under the Tuscan Sun", "£37.33", "Three", "In stock (7 available)", "under-the-tuscan-sun_504"),
                ("A Summer In Europe", "£44.34", "Two", "In stock (7 available)", "a-summer-in-europe_458"),
                ("The Great Railway Bazaar", "£30.54", "One", "In stock (6 available)", "the-great-railway-bazaar_446"),
                ("A Year in Provence (Provence #1)", "£56.88", "Four", "In stock (15 available)", "a-year-in-provence-provence-1_421"),
                ("The Road to Little Dribbling: Adventures of an American in Britain", "£23.21", "One", "In stock (3 available)", "the-road-to-little-dribbling_277"),
                ("Neither Here nor There: Travels in Europe", "£38.95", "Three", "In stock (3 available)", "neither-here-nor-there_198"),
                ("1,000 Places to See Before You Die", "£26.08", "Five", "In stock (1 available)", "1000-places-to-see-before-you-die_1")]
MYSTERY_BOOKS = [("Sharp Objects", "£47.82", "Four"), ("In a Dark, Dark Wood", "£19.63", "One"),
                 ("The Past Never Ends", "£56.50", "Four"), ("A Murder in Time", "£16.64", "One"),
                 ("The Murder of Roger Ackroyd (Hercule Poirot #4)", "£44.10", "Four"), ("The Last Mile (Amos Decker #2)", "£54.21", "Two"),
                 ("That Darkness (Gardiner and Renner #1)", "£13.92", "One"), ("Tastes Like Fear (DI Marnie Rome #3)", "£10.69", "One"),
                 ("A Time of Torment (Charlie Parker #14)", "£48.35", "Five"), ("A Study in Scarlet (Sherlock Holmes #1)", "£16.73", "Two"),
                 ("Poisonous (Max Revere Novels #3)", "£26.80", "Three"), ("Murder at the 42nd Street Library", "£54.36", "Four"),
                 ("Most Wanted", "£35.28", "Three"), ("Hide Away (Eve Duncan #20)", "£11.84", "Four"),
                 ("Boar Island (Anna Pigeon #19)", "£59.48", "Three"), ("The Widow", "£27.26", "Two"),
                 ("Playing with Fire", "£13.71", "Three"), ("What Happened on Beale Street (Secrets of the South Mysteries #2)", "£25.37", "Five"),
                 ("The Bachman Books", "£52.13", "Three"), ("The Exiled", "£43.45", "Two")]

SEARCH_POOL = [
    ("All products | Books to Scrape - Sandbox", f"{BOOKS}/", "We love being scraped! A fictional bookstore of 1000 books in 50 categories, built for practising web scraping."),
    ("Travel | Books to Scrape - Sandbox", TRAVEL, "Travel: 11 results. It's Only the Himalayas £45.17 In stock. Full Moon over Noah's Ark £49.43 In stock…"),
    ("Mystery | Books to Scrape - Sandbox", MYSTERY, "Mystery: 32 results, showing 1 to 20. Sharp Objects £47.82 In stock. In a Dark, Dark Wood £19.63…"),
    ("Toscrape: web scraping sandbox", "https://toscrape.com/", "Two sandboxes for scraping: a bookstore with prices and ratings, and a quotes site with pagination, logins and infinite scroll."),
    ("Quotes to Scrape", "https://quotes.toscrape.com/", "“The world as we have created it is a process of our thinking.” by Albert Einstein. Tags: change, deep-thoughts…"),
    ("Web scraping - Wikipedia", "https://en.wikipedia.org/wiki/Web_scraping", "Web scraping is data scraping used for extracting data from websites. Software may access the Web directly using HTTP…"),
    ("robots.txt - Wikipedia", "https://en.wikipedia.org/wiki/Robots.txt", "robots.txt is the filename used for implementing the Robots Exclusion Protocol, a standard used by websites to indicate…"),
    ("html.parser — Simple HTML and XHTML parser", "https://docs.python.org/3/library/html.parser.html", "This module defines a class HTMLParser which serves as the basis for parsing text files formatted in HTML…"),
]
PROVENCE_POOL = [
    ("A Year in Provence - Wikipedia", WIKI, "A Year in Provence is a 1989 best-selling memoir by Peter Mayle about his first year in Provence, and the local events and customs."),
    ("A Year in Provence (Provence #1) | Books to Scrape - Sandbox", PROVENCE, "£56.88 In stock (15 available). Peter Mayle's account of a year spent in a farmhouse in the Luberon…"),
    ("A Year in Provence by Peter Mayle | Open Library", "https://openlibrary.org/works/OL1952581W", "First published in 1989. Subjects: Description and travel, Social life and customs, Provence (France)."),
    ("Peter Mayle - Wikipedia", "https://en.wikipedia.org/wiki/Peter_Mayle", "Peter Mayle was a British businessman turned author famous for his series of books detailing life in Provence."),
    ("A Year in Provence (TV series) - Wikipedia", "https://en.wikipedia.org/wiki/A_Year_in_Provence_(TV_series)", "A 1993 BBC television adaptation starring John Thaw and Lindsay Duncan, in twelve episodes."),
]


def _res(pool):
    return [{"title": t, "url": u, "snippet": s} for t, u, s in pool]


def _cat(slug):
    name = slug.rsplit("_", 1)[0].replace("-", " ").title().replace("S ", "s ")
    return f"{BOOKS}/catalogue/category/books/{slug}/index.html", f"{name} | Books to Scrape - Sandbox"


def _crawl_pages(rnd):
    pages = [{"url": f"{BOOKS}/catalogue/category/books_1/index.html", "depth": 0, "from": "", "status": "ok", "code": 200,
              "title": "All products | Books to Scrape - Sandbox", "chars": 6120, "ms": 212, "links": 94}]
    for slug in CATEGORIES:
        url, title = _cat(slug)
        pages.append({"url": url, "depth": 1, "from": pages[0]["url"], "status": "ok", "code": 200, "title": title,
                      "chars": rnd.randint(2600, 8800), "ms": rnd.randint(120, 460), "links": rnd.randint(30, 70)})
    pages.insert(7, {"url": f"{BOOKS}/catalogue/category/books_1/page-2.html", "depth": 1, "from": pages[0]["url"], "status": "ok",
                     "code": 200, "title": "All products | Books to Scrape - Sandbox", "chars": 6044, "ms": 198, "links": 94})
    pages.insert(12, {"url": f"{BOOKS}/catalogue/category/books/crime_51/index.html", "depth": 1, "from": pages[0]["url"],
                      "status": "http", "code": 404, "title": "", "chars": 0, "ms": 88, "error": ""})
    pages.insert(3, {"url": f"{BOOKS}/admin/", "depth": 1, "from": pages[0]["url"], "status": "robots", "code": None,
                     "title": "", "chars": 0, "ms": 0, "error": "robots.txt disallows it"})
    return pages[:26]


def seed(m, now):
    """The finished research run and the live one, built with mock_server's helpers (m)."""
    rnd = random.Random(7)
    s = m.new_session(DONE_ID, "Find the cheapest travel and mystery books on books.toscrape.com rated four stars or more, "
                               "and write a CSV with title, price, rating and stock.", now - 5 * 3600)
    m._assistant(s, "I'll search for the sandbox's category pages first, then crawl the catalogue.")
    m._tool(s, "web_search", {"query": "books to scrape travel mystery categories"}, "<data>\nresults…\n</data>", secs=0.9)
    s["events"][-1]["data"] = {"query": "books to scrape travel mystery categories", "results": _res(SEARCH_POOL)}
    m._tool(s, "web_fetch", {"url": "https://toscrape.com/", "offset": 0}, "<data>\nPAGE: Scraping Sandbox\n…\n</data>", secs=0.4)
    s["events"][-1]["data"] = {"url": "https://toscrape.com/", "chars": 1840, "title": "Scraping Sandbox", "links": 6}
    m._assistant(s, "The catalogue has 50 categories. Crawling one level from the catalogue's first page, same site only.")
    pages = _crawl_pages(rnd)
    m._tool(s, "web_crawl", {"url": pages[0]["url"], "depth": 1, "max_pages": 25}, "<data>\nCRAWL of …\n</data>", secs=31.4)
    s["events"][-1]["data"] = {"crawl": {"id": "c-books", "by": "run", "start": pages[0]["url"], "scope": "books.toscrape.com",
                                         "max_pages": 25, "depth": 1, "delay": 1.0, "follow": "", "pages": pages,
                                         "robots": [{"url": f"{BOOKS}/admin/", "allowed": False}],
                                         "queued": [_cat(c)[0] for c in ("horror_31", "humor_30", "business_35", "biography_36", "thriller_37", "contemporary_38", "spirituality_39", "academic_40", "self-help_41", "historical_42", "christian_43", "suspense_44")],
                                         "stopped": "cap", "seconds": 31.4,
                                         "saved": r"C:\Users\you\AppData\Roaming\cuse\sessions\20261114-133000-aa0d\out\0003.txt"}}
    m._assistant(s, "Extracting each book card from Travel and Mystery with a selector.")
    rows = [{"title": t, "price": p, "rating": r, "stock": st, "link": f"{BOOKS}/catalogue/{slug}/index.html", "_source": TRAVEL}
            for t, p, r, st, slug in TRAVEL_BOOKS]
    rows += [{"title": t, "price": p, "rating": r, "stock": "In stock", "link": f"{BOOKS}/catalogue/{t.lower().split(' (')[0].replace(' ', '-').replace(',', '')}_{900 - i}/index.html",
              "_source": MYSTERY} for i, (t, p, r) in enumerate(MYSTERY_BOOKS)]
    fields = {"title": "h3 a@title", "price": ".price_color", "rating": "p.star-rating@class", "stock": ".availability", "link": "h3 a@href"}
    m._tool(s, "web_extract", {"urls": [TRAVEL, MYSTERY], "selector": "article.product_pod", "fields": fields, "name": "Travel and mystery books"},
            "<data>\nDATASET 'Travel and mystery books': 31 rows…\n</data>", secs=1.3)
    s["events"][-1]["data"] = {"dataset": {"id": "ds-books", "name": "Travel and mystery books", "columns": ["title", "price", "rating", "stock", "link", "_source"],
                                           "rows": rows, "count": len(rows), "sources": [TRAVEL, MYSTERY], "json": "", "csv": "",
                                           "selector": "article.product_pod", "fields": fields, "how": ["records"], "problems": []}}
    m._tool(s, "browser_open", {"url": PROVENCE, "isolated": True},
            f"<data>\nURL {PROVENCE} | TITLE A Year in Provence (Provence #1) | Books to Scrape - Sandbox\n[1] link \"Home\"\n</data>", secs=2.1)
    m._tool(s, "web_extract", {"url": PROVENCE, "what": "tables", "name": "Product information: A Year in Provence"}, "<data>\nDATASET…\n</data>", secs=0.5)
    info = [("UPC", "e10e1e165dc8be4a"), ("Product Type", "Books"), ("Price (excl. tax)", "£56.88"), ("Price (incl. tax)", "£56.88"),
            ("Tax", "£0.00"), ("Availability", "In stock (15 available)"), ("Number of reviews", "0")]
    s["events"][-1]["data"] = {"dataset": {"id": "ds-provence", "name": "Product information: A Year in Provence", "columns": ["field", "value", "_source"],
                                           "rows": [{"field": k, "value": v, "_source": PROVENCE} for k, v in info], "count": 7,
                                           "sources": [PROVENCE], "json": "", "csv": "", "selector": "", "fields": {}, "how": ["table 0"], "problems": []}}
    m._tool(s, "web_search", {"query": "a year in provence peter mayle"}, "<data>\nresults…\n</data>", secs=0.8)
    s["events"][-1]["data"] = {"query": "a year in provence peter mayle", "results": _res(PROVENCE_POOL)}
    m._tool(s, "web_fetch", {"url": WIKI, "question": "When was it published and what is it about?"}, "<data>\nPAGE: A Year in Provence - Wikipedia\nANSWER…\n</data>", secs=2.6)
    s["events"][-1]["data"] = {"url": WIKI, "chars": 9120, "title": "A Year in Provence - Wikipedia"}
    m._tool(s, "web_fetch", {"url": "https://openlibrary.org/works/OL1952581W"}, "https://openlibrary.org/works/OL1952581W turned this reader away and no hidden browser could read it. Use browser_open.", ok=False, secs=1.1)
    m._tool(s, "write_file", {"path": m.WORKDIR + r"\books.csv", "content": "title,price,rating,stock\n…"}, "Wrote 1,204 characters to books.csv.", changed=True)
    m._ev(s, "change", n=1, tool="write_file", paths=[m.WORKDIR + r"\books.csv"])
    s["changes"] = [{"n": 1, "tool": "write_file", "paths": [m.WORKDIR + r"\books.csv"], "when": now - 5 * 3600 + 60}]
    m.finish(s, "done", "Of the 31 travel and mystery books, 9 are rated four stars or more. The cheapest is \"Hide Away (Eve Duncan #20)\" at "
                        "£11.84; \"1,000 Places to See Before You Die\" (£26.08) is the cheapest travel book and the only five-star one. "
                        f"books.csv in your working folder has all 31 rows.\n\nSources: {TRAVEL}, {MYSTERY}, {WIKI}", cost=0.0112)
    t0 = s["events"][-1]["t"]
    ROWS[DONE_ID] = [{"t": t0 - 600, "kind": "search", "query": "books to scrape poetry", "ok": True,
                      "results": _res([SEARCH_POOL[0], (_cat("poetry_23")[1], _cat("poetry_23")[0], "Poetry: 19 results. A Light in the Attic £51.77 In stock…"), SEARCH_POOL[3]])}]

    # the live one: a crawl going on now, a hidden browser in the pane
    live = m.new_session(LIVE_ID, "Collect every quote on quotes.toscrape.com with its author and tags into quotes.csv.", now - 95, status="running")
    live["clock"] = now - 90
    m._assistant(live, "Opening the site in the isolated browser to see how it pages.")
    m._tool(live, "browser_open", {"url": "https://quotes.toscrape.com/", "isolated": True},
            "<data>\nURL https://quotes.toscrape.com/ | TITLE Quotes to Scrape\n[1] link \"Login\"\n[2] link \"Next →\"\n</data>", secs=2.4)
    m._tool(live, "web_search", {"query": "quotes to scrape pagination tags"}, "<data>\nresults…\n</data>", secs=0.7)
    live["events"][-1]["data"] = {"query": "quotes to scrape pagination tags", "results": _res([SEARCH_POOL[4], SEARCH_POOL[3], SEARCH_POOL[5], SEARCH_POOL[6]])}
    m._assistant(live, "Ten pages of quotes, linked by Next. Crawling the site two levels deep, following /page/ and /tag/ links.")
    live["clock"] = now
    PANE[LIVE_ID] = {"mode": "run", "taken": False, "active": "T1", "history": [],
                     "tabs": [{"id": "T1", "url": "https://quotes.toscrape.com/page/3/", "title": "Quotes to Scrape", "run": True},
                              {"id": "T2", "url": "https://quotes.toscrape.com/author/Albert-Einstein/", "title": "Albert Einstein | Quotes to Scrape", "run": False}]}
    threading.Thread(target=_live_crawl, args=(m, live), daemon=True, name="mock-crawl").start()
    CFG.clear()
    CFG.update({"_": m.STATE["config"]})
    _screen_seed(m, now)


SCREEN_GOAL = "Find the cheapest four-star travel book on books.toscrape.com and put it in the basket."


def _screen_seed(m, now):
    s = m.new_session(SCREEN_ID, SCREEN_GOAL, now - 70, status="running")
    s["clock"] = now - 66
    m._assistant(s, "I'll open the catalogue in the isolated browser and sort the travel books by rating.")
    m._tool(s, "web_search", {"query": "books to scrape travel category"}, "<data>\nresults…\n</data>", secs=0.8)
    s["clock"] = now
    PANE[SCREEN_ID] = {"mode": None, "taken": False, "tabs": [], "active": None, "history": [], "hold": False}


def screen_step(m, h, body):
    """POST /api/dev/screen {step}: none | open (connecting) | live | end | again."""
    s = m.SESSIONS.get(SCREEN_ID)
    st = PANE.setdefault(SCREEN_ID, {"mode": None, "taken": False, "tabs": [], "active": None, "history": []})
    step = str(body.get("step") or "")
    if step in ("none", "again"):
        st.update(mode=None, taken=False, tabs=[], active=None, hold=False)
        if s["status"] != "running":
            s["ended"] = None
            m.set_status(s, "running")
    elif step in ("open", "live"):
        if st["mode"] is None:
            m.append(s, {"type": "tool", "call_id": "call_scr_open", "name": "browser_open", "args": {"url": TRAVEL, "isolated": True},
                         "content": "<data>\nURL … | TITLE Travel | Books to Scrape - Sandbox\n</data>", "ok": True, "seconds": 2.2})
        st.update(mode="run", tabs=[{"id": "S1", "url": TRAVEL, "title": "Travel | Books to Scrape - Sandbox", "run": True}], active="S1",
                  hold=step == "open")
    elif step == "end":
        st["taken"] = False
        m.append(s, {"type": "tool", "call_id": "call_scr_fin", "name": "finish", "args": {"status": "done"}, "content": "Finished.", "ok": True, "seconds": 0.0})
        m.append(s, {"type": "end", "status": "done", "answer": "\"1,000 Places to See Before You Die\" is the cheapest four-star-or-better travel book "
                                                             "at £26.08; it is in the basket.", "seconds": round(time.time() - s["started"], 1), "verified": "yes"})
        m.set_status(s, "done")
    else:
        return h._err(400, "step is one of none, open, live, end, again")
    m.broadcast({"type": "research", "session": SCREEN_ID, "kind": "pane"})
    return h._send(200, info(s))


# The agent's pointer on the Screen run's page (live-view.md): it moves between the book cards'
# "Add to basket" buttons and clicks each one; on every fourth it types. Fractions of 1120 x 780.
_TARGETS = [((260 + (i % 4) * 210 + 90) / 1120, (172 + (i // 4) * 290 + 261) / 780) for i in range(8)]


def _pointer(t):
    k = int(t / 1.6)
    x, y = _TARGETS[k % len(_TARGETS)]
    return {"x": round(x, 4), "y": round(y, 4), "click": k, "typing": k % 4 == 3}


def _quote_pages():
    out = [f"https://quotes.toscrape.com/page/{n}/" for n in range(1, 11)]
    for tag in ("love", "inspirational", "life", "humor", "books", "reading", "friendship", "friends", "truth", "simile"):
        out.append(f"https://quotes.toscrape.com/tag/{tag}/")
    return out


def _live_crawl(m, s, crawl_id="c-quotes", start="https://quotes.toscrape.com/", by="run", cap=40, pace=2.2):
    rnd = random.Random(3)
    todo = _quote_pages()
    p = {"kind": "crawl", "id": crawl_id, "by": by, "start": start, "scope": urlparse(start).hostname, "max_pages": cap, "depth": 2,
         "delay": 1.0, "follow": "/page/|/tag/" if by == "run" else "", "pages": [], "robots": [], "queued": list(todo), "state": "running",
         "t": time.time(), "seconds": 0.0}
    CONTROLS[crawl_id] = {"paused": False, "stop": False}
    LIVE.setdefault(s["id"], {})[crawl_id] = p
    began = time.time()
    p["pages"].append({"url": start, "depth": 0, "from": "", "status": "ok", "code": 200, "title": "Quotes to Scrape", "chars": 2410, "ms": 184})
    while p["queued"] and len(p["pages"]) < cap:
        c = CONTROLS[crawl_id]
        if c["stop"]:
            break
        if c["paused"]:
            p["state"] = "paused"
            time.sleep(0.5)
            continue
        p["state"] = "running"
        time.sleep(pace)
        url = p["queued"].pop(0)
        if url.endswith("/tag/simile/") and by == "run":
            p["pages"].append({"url": "https://quotes.toscrape.com/login", "depth": 1, "from": start, "status": "robots", "code": None,
                               "title": "", "chars": 0, "ms": 0, "error": "robots.txt disallows it"})
            p["robots"].append({"url": "https://quotes.toscrape.com/login", "allowed": False})
        title = "Quotes to Scrape" if "/page/" in url else f"Quotes tagged with \"{url.rstrip('/').rsplit('/', 1)[-1]}\" | Quotes to Scrape"
        p["pages"].append({"url": url, "depth": 1 if "/page/" in url else 2, "from": start, "status": "ok", "code": 200,
                           "title": title, "chars": rnd.randint(1800, 3400), "ms": rnd.randint(110, 380)})
        if "/page/" in url and rnd.random() < 0.7:
            for tag in rnd.sample(["change", "deep-thoughts", "thinking", "world", "abilities", "choices", "aliteracy", "adulthood", "be-yourself", "miracles"], 2):
                extra = f"https://quotes.toscrape.com/tag/{tag}/page/1/"
                if extra not in p["queued"]:
                    p["queued"].append(extra)
        p["seconds"] = round(time.time() - began, 1)
        m.broadcast({"type": "research", "session": s["id"], "kind": "crawl", "id": crawl_id, "progress": {"id": crawl_id}})
    p["state"] = "done"
    record = {k: v for k, v in p.items() if k not in ("kind", "state", "t")}
    record.update(stopped="person" if CONTROLS[crawl_id]["stop"] else ("cap" if p["queued"] else "done"), seconds=round(time.time() - began, 1),
                  saved=r"C:\Users\you\AppData\Roaming\cuse\sessions\%s\out\crawl-%s.txt" % (s["id"], crawl_id))
    with m.LOCK:
        LIVE.get(s["id"], {}).pop(crawl_id, None)
    if by == "run":
        m.append(s, {"type": "tool", "call_id": f"call_{crawl_id}", "name": "web_crawl", "args": {"url": start, "depth": 2, "follow": "/page/|/tag/"},
                     "content": "<data>\nCRAWL…\n</data>", "ok": True, "seconds": record["seconds"], "data": {"crawl": record}})
    else:
        ROWS.setdefault(s["id"], []).append({"t": time.time(), "kind": "crawl", "crawl": record})
        m.broadcast({"type": "research", "session": s["id"], "kind": "crawl"})


# ------------------------------------------------------------------ pictures

def picture(url: str, title: str) -> str:
    if url in PICTURES:
        return PICTURES[url]
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return ""

    def font(size, bold=False):
        for name in (("segoeuib.ttf" if bold else "segoeui.ttf"), "arial.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default()
    w, h = 1120, 780
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    host = urlparse(url).hostname or ""
    rnd = random.Random(url)
    if url.startswith("about:"):
        d.text((w // 2 - 60, h // 2 - 10), "New tab", fill=(170, 170, 170), font=font(22))
    elif "quotes" in host:
        d.text((60, 34), "Quotes to Scrape", fill=(51, 51, 51), font=font(38))
        d.text((w - 120, 48), "Login", fill=(51, 122, 183), font=font(18))
        d.line((40, 100, w - 40, 100), fill=(230, 230, 230), width=2)
        quotes = ["“The world as we have created it is a process of our thinking. It cannot be changed without changing our thinking.”",
                  "“It is our choices, Harry, that show what we truly are, far more than our abilities.”",
                  "“There are only two ways to live your life. One is as though nothing is a miracle.”",
                  "“The person, be it gentleman or lady, who has not pleasure in a good novel, must be intolerably stupid.”",
                  "“Imperfection is beauty, madness is genius and it's better to be absolutely ridiculous than absolutely boring.”"]
        authors = ["Albert Einstein", "J.K. Rowling", "Albert Einstein", "Jane Austen", "Marilyn Monroe"]
        y = 124
        for i in range(5):
            q = quotes[(i + rnd.randint(0, 4)) % 5]
            d.rounded_rectangle((60, y, 780, y + 116), radius=6, outline=(220, 220, 220), width=2)
            d.text((80, y + 14), q[:78], fill=(40, 40, 40), font=font(17))
            d.text((80, y + 38), q[78:156], fill=(40, 40, 40), font=font(17))
            d.text((80, y + 64), "by " + authors[i], fill=(90, 90, 90), font=font(15))
            for k, tag in enumerate(["change", "thinking", "world"][: 2 + i % 2]):
                d.rounded_rectangle((80 + k * 96, y + 88, 168 + k * 96, y + 108), radius=4, fill=(125, 168, 210))
                d.text((88 + k * 96, y + 89), tag, fill=(255, 255, 255), font=font(13))
            y += 128
        d.text((820, 124), "Top Ten tags", fill=(51, 51, 51), font=font(22))
        for k, tag in enumerate(["love", "inspirational", "life", "humor", "books", "reading", "friendship", "truth"]):
            d.text((830, 164 + k * 30), tag, fill=(51, 122, 183), font=font(16 + (8 - k)))
    else:
        d.rectangle((0, 0, w, 64), fill=(245, 245, 220))
        d.text((40, 16), "Books to Scrape", fill=(230, 108, 31), font=font(26))
        d.text((262, 26), "We love being scraped!", fill=(140, 140, 140), font=font(14))
        d.text((40, 82), "Home  /  Books  /  " + (title.split("|")[0].strip()[:40] or "Travel"), fill=(120, 120, 120), font=font(14))
        d.rectangle((40, 116, 230, 740), fill=(250, 250, 250), outline=(230, 230, 230))
        for k, c in enumerate(["Travel", "Mystery", "Historical Fiction", "Sequential Art", "Classics", "Philosophy", "Romance",
                               "Womens Fiction", "Fiction", "Childrens", "Religion", "Nonfiction", "Music", "Science Fiction"]):
            d.text((56, 128 + k * 30), c, fill=(51, 122, 183), font=font(14))
        d.text((260, 112), title.split("|")[0].strip()[:42], fill=(40, 40, 40), font=font(30))
        books = TRAVEL_BOOKS + [(t, p, r, "In stock", "") for t, p, r in MYSTERY_BOOKS]
        for i in range(8):
            x, y = 260 + (i % 4) * 210, 172 + (i // 4) * 290
            b = books[(i + rnd.randint(0, 20)) % len(books)]
            shade = rnd.randint(60, 180)
            d.rectangle((x + 30, y, x + 150, y + 160), fill=(shade, 90 + shade // 3, 140), outline=(200, 200, 200))
            d.text((x + 30, y + 168), "★" * {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}[b[2]], fill=(230, 180, 40), font=font(16))
            d.text((x + 10, y + 192), b[0][:24], fill=(51, 122, 183), font=font(14))
            d.text((x + 10, y + 216), b[1], fill=(70, 140, 70), font=font(20, True))
            d.rounded_rectangle((x + 10, y + 248, x + 170, y + 274), radius=4, fill=(51, 122, 183))
            d.text((x + 50, y + 252), "Add to basket", fill=(255, 255, 255), font=font(14))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=70)
    PICTURES[url] = base64.b64encode(buf.getvalue()).decode()
    return PICTURES[url]


# ------------------------------------------------------------------ routes

def _pane(s):
    st = PANE.setdefault(s["id"], {"mode": None, "taken": False, "tabs": [], "active": None, "history": []})
    running = s["status"] in ("running", "waiting", "paused")
    if st["mode"] == "run" and not running:
        st.update(mode=None, taken=False, tabs=[], active=None)
    return st, running


def info(s):
    st, running = _pane(s)
    tab = next((t for t in st["tabs"] if t["id"] == st["active"]), None)
    on = (CFG.get("_") or {}).get("browser", {}).get("pane", True) is not False
    available = on and st["mode"] in ("run", "own") and tab is not None
    return {"enabled": on, "available": available, "taken": st["taken"], "running": running, "mode": st["mode"] if available else None,
            "input": (st["mode"] == "run" and st["taken"]) or st["mode"] == "own",
            "url": tab["url"] if tab else "", "title": tab["title"] if tab else "",
            "tabs": [{"id": t["id"], "url": t["url"], "title": t["title"], "active": t["id"] == st["active"], "run": t.get("run", False)} for t in st["tabs"]]}


def _title_for(url):
    for pool in (SEARCH_POOL, PROVENCE_POOL):
        for t, u, _ in pool:
            if u.rstrip("/") == url.rstrip("/"):
                return t
    host = urlparse(url).hostname or url
    return "Quotes to Scrape" if "quotes" in host else (f"{host}" if "toscrape" not in host else "Books to Scrape - Sandbox")


def person_may(s):
    st, running = _pane(s)
    return not running or st["taken"]


def route(m, h, method, s, p, qs, body):
    """The /pane and /research routes of the mock, as cuse/app/server.py serves them."""
    sid = s["id"]
    st, running = _pane(s)
    sub = p[2] if len(p) > 2 else ""
    if p[1] == "pane":
        if method == "GET" and not sub:
            return h._send(200, info(s))
        if method == "POST" and sub == "take":
            if st["mode"] == "run" and not st["taken"]:
                st["taken"] = True
                st["took"] = {"url": info(s)["url"], "tabs": {t["id"] for t in st["tabs"]}, "rows": len(ROWS.get(sid, []))}
                m.append(s, {"type": "pause", "on": True})
                m.set_status(s, "paused")
            return h._send(200, info(s))
        if method == "POST" and sub == "give":
            if st["taken"]:
                st["taken"] = False
                took = st.pop("took", {})
                now = info(s)
                opened = [t for t in st["tabs"] if t["id"] not in took.get("tabs", set())]
                rows = ROWS.get(sid, [])[took.get("rows", 0):]
                if now["url"] != took.get("url") or opened or rows:
                    text = research.note("While the run was paused, the person used the browser pane.",
                                         page={"url": now["url"], "title": now["title"]}, opened=opened, rows=rows,
                                         switched=st["active"] != "T1")
                    m.append(s, {"type": "reminder", "kinds": ["pane"], "content": text})
                m.append(s, {"type": "pause", "on": False})
                m.set_status(s, "running")
            return h._send(200, info(s))
        if method == "POST" and sub == "open":
            if running:
                return h._err(409, "A run is going: take over its browser instead.")
            url = str(body.get("url") or "") or "about:blank"
            if not st["tabs"]:
                st.update(mode="own", tabs=[{"id": "OWN1", "url": url, "title": _title_for(url) if url != "about:blank" else "New tab"}], active="OWN1")
            else:
                _navigate(st, url)
            if url != "about:blank":
                ROWS.setdefault(sid, []).append({"t": time.time(), "kind": "visit", "url": url, "title": _title_for(url)})
                m.broadcast({"type": "research", "session": sid, "kind": "pane"})
            return h._send(200, info(s))
        if method == "POST" and sub == "close":
            if st["mode"] != "own":
                return h._err(404, "The pane has no browser open.")
            st.update(mode=None, tabs=[], active=None)
            return h._send(200, info(s))
        if method == "POST" and sub == "input":
            if not info(s)["input"]:
                return h._err(409, "Take over first: the run has the browser.")
            kind = body.get("kind")
            if kind == "navigate":
                _navigate(st, body.get("url") or "")
                ROWS.setdefault(sid, []).append({"t": time.time(), "kind": "visit", "url": body.get("url"), "title": _title_for(body.get("url") or "")})
            elif kind == "tab":
                a = body.get("action")
                if a == "new":
                    tid = f"N{len(st['tabs']) + random.randint(10, 99)}"
                    st["tabs"].append({"id": tid, "url": body.get("url") or "about:blank", "title": "New tab"})
                    st["active"] = tid
                elif a == "switch":
                    st["active"] = body.get("id")
                elif a == "close":
                    if len(st["tabs"]) <= 1:
                        return h._err(409, "The last tab stays open: close the browser instead.")
                    st["tabs"] = [t for t in st["tabs"] if t["id"] != body.get("id")]
                    if st["active"] == body.get("id"):
                        st["active"] = st["tabs"][-1]["id"]
            elif kind == "history" and body.get("action") == "back" and st["history"]:
                _navigate(st, st["history"].pop(), remember=False)
            m.broadcast({"type": "research", "session": sid, "kind": "pane"})
            return h._send(200, {"ok": True})
        return h._err(404, "no such endpoint")
    # research
    if method == "GET" and not sub:
        d = research.digest(s["events"], ROWS.get(sid, []), {k: dict(v) for k, v in LIVE.get(sid, {}).items()})
        rows = ROWS.get(sid, [])
        ended = max([e["t"] for e in s["events"] if e["type"] in ("end", "start")] + [0])
        recent = [r for r in rows if r["t"] >= ended]
        own = st["mode"] == "own"
        visits = [r for r in recent if r["kind"] == "visit"]
        page = info(s) if own else (visits[-1] if visits else None)
        d["offer"] = None if running or not (recent or own) else {
            "url": (page or {}).get("url", ""), "title": (page or {}).get("title", ""), "host": research.host((page or {}).get("url", "")),
            "searches": sum(r["kind"] == "search" for r in recent), "crawls": 0, "since": ended, "open": own}
        d["person"] = person_may(s)
        return h._send(200, d)
    if method == "GET" and sub == "export":
        try:
            return h._send(200, research.export_dataset(s["events"], Path("."), qs.get("dataset", [""])[0], qs.get("format", ["csv"])[0]))
        except Exception as e:      # runs.Refused in the app
            return h._err(getattr(e, "status", 404), str(e))
    if method == "POST" and sub == "search":
        if not person_may(s):
            return h._err(409, "Take over first: the run is using the browser and the web now.")
        q = " ".join(str(body.get("query") or "").split())
        if not q:
            return h._err(400, "Write what to search for.")
        pool = PROVENCE_POOL if "provence" in q.lower() or "mayle" in q.lower() else SEARCH_POOL
        rnd = random.Random(q)
        row = {"t": time.time(), "kind": "search", "query": q, "ok": True, "results": _res(rnd.sample(pool, min(len(pool), 6)))}
        ROWS.setdefault(sid, []).append(row)
        m.broadcast({"type": "research", "session": sid, "kind": "search"})
        return h._send(200, row)
    if method == "POST" and sub == "crawl" and len(p) == 3:
        if not person_may(s):
            return h._err(409, "Take over first: the run is using the browser and the web now.")
        url = str(body.get("url") or "")
        if not url.startswith(("http://", "https://")):
            return h._err(400, "The address must start with http:// or https://.")
        cid = f"p{random.randint(1000, 9999)}"
        cap = max(1, min(int(body.get("max_pages") or 25), 200))
        threading.Thread(target=_live_crawl, args=(m, s, cid, url, "person", cap, 1.2), daemon=True).start()
        return h._send(200, {"id": cid, "max_pages": cap, "depth": int(body.get("depth") or 2), "same_site": True, "follow": "", "delay": 1.0, "seconds": 180})
    if method == "POST" and sub == "crawl" and len(p) == 5:
        c = CONTROLS.get(p[3])
        if c is None or p[3] not in LIVE.get(sid, {}):
            return h._err(404, "That crawl is not going.")
        if p[4] == "stop":
            c["stop"] = True
        else:
            c["paused"] = p[4] == "pause"
        LIVE[sid][p[3]]["state"] = "paused" if c["paused"] else "running"
        m.broadcast({"type": "research", "session": sid, "kind": "crawl"})
        return h._send(200, {"ok": True})
    return h._err(404, "no such endpoint")


def _navigate(st, url, remember=True):
    tab = next((t for t in st["tabs"] if t["id"] == st["active"]), None)
    if tab is None:
        return
    if remember:
        st["history"].append(tab["url"])
    tab.update(url=url, title=_title_for(url))


def frames(m, h, sid):
    """GET /api/sessions/<id>/pane/frames: the active tab's picture, again every second."""
    s = m.SESSIONS.get(sid)
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream")
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.close_connection = True
    seq = 0
    try:
        h.wfile.write(b": pane\n\n")
        while s is not None:
            i = info(s)
            if not i["available"]:
                h.wfile.write(b"data: " + json.dumps({"end": True}).encode() + b"\n\n")
                h.wfile.flush()
                return
            screen = sid == SCREEN_ID
            jpeg = picture(i["url"], i["title"])
            if screen and PANE.get(sid, {}).get("hold"):
                h.wfile.write(b": connecting\n\n")         # the browser is there, no picture yet
            elif not jpeg:
                h.wfile.write(b": no pillow\n\n")
            else:
                seq += 1
                msg = {"seq": seq, "w": 1120, "h": 780, "jpeg": jpeg}
                if screen and not i["taken"]:
                    msg["pointer"] = _pointer(time.time())
                h.wfile.write(b"data: " + json.dumps(msg).encode() + b"\n\n")
            h.wfile.flush()
            time.sleep(0.2 if screen else 1.0)          # the Screen run streams at 5 a second
    except (OSError, ValueError):
        pass
