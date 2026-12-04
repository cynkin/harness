"""web_crawl and web_extract (docs/designs/research-pane.md, section 1): many pages of one site
read politely, and pages turned into rows that each name their source.

The engine is agent/web/scrape.py. Both tools are toolset "web", effect "read", facts {"url"}:
the gate judges them as web_fetch, and the loop wraps their text as data.
"""
from __future__ import annotations

import csv
import io
import json
import re
import uuid
from urllib.parse import urlparse

from .. import limits
from ..types import Context, Tool, ToolResult
from .browser_render import clean
from .files import safe
from .registry import params, register

STOPPED = {"done": "it read every page it found", "cap": "at the page cap", "time": "at the time limit",
           "person": "the person stopped it", "cancelled": "the run was stopped"}


def _int(value, default: int, cap: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, min(n, cap))


def settings(args: dict, config) -> dict:
    """The crawl's settings: what the model (or the person) asked, never past the limits."""
    cap = limits.get(config, "web.crawl_pages")
    deepest = limits.get(config, "web.crawl_depth")
    same_site = args.get("same_site")
    return {"max_pages": max(1, _int(args.get("max_pages"), cap, cap)) if args.get("max_pages") else cap,
            "depth": _int(args.get("depth"), deepest, deepest) if args.get("depth") is not None else deepest,
            "same_site": True if same_site is None else bool(same_site),
            "follow": str(args.get("follow") or "")[:200],
            "delay": float(limits.get(config, "web.crawl_delay")),
            "seconds": float(limits.get(config, "web.crawl_seconds"))}


def crawl_job(start: str, opts: dict, *, control=None, cancel=None, on_progress=None, crawl_id: str = "",
              by: str = "run", get=None, config=None) -> dict:
    """Run one crawl and return its record (the `data.crawl` of the tool, page texts under
    "_texts"). Shared by the tool and the person's crawls in the app."""
    from agent.web import scrape

    from .. import gate
    base = get or scrape.http_get
    config = config if config is not None else limits.current()

    def guarded(url, *a, **k):
        """[sites] blocked (free-mode.md): a link to a blocked site is not followed, and a page
        that lands on one is dropped (the gate judged only the start address)."""
        if gate.blocked_in(url, config):
            return {"url": url, "code": None, "type": "", "text": None,
                    "error": "on [sites] blocked in policy.toml: not read"}
        got = base(url, *a, **k)
        if isinstance(got, dict) and gate.blocked_in(str(got.get("url") or ""), config):
            return {"url": url, "code": None, "type": "", "text": None,
                    "error": "it went on to a site on [sites] blocked in policy.toml: not read"}
        return got
    get = guarded
    crawl_id = crawl_id or uuid.uuid4().hex[:8]
    head = {"id": crawl_id, "by": by, "start": start, "scope": scrape.site(start) if opts["same_site"] else "",
            "max_pages": opts["max_pages"], "depth": opts["depth"], "delay": opts["delay"],
            "follow": opts["follow"]}

    def progress(p: dict) -> None:
        if on_progress:
            on_progress({"kind": "crawl", **head, **p})
    kw = {"get": get} if get else {}
    got = scrape.crawl(start, max_pages=opts["max_pages"], depth=opts["depth"], same_site=opts["same_site"],
                       follow=opts["follow"], delay=opts["delay"], seconds=opts["seconds"], on_page=progress,
                       control=control, cancel=cancel, **kw)
    for p in got["pages"]:
        p["title"] = clean(p.get("title") or "")
    texts = [(p["url"], p.get("title") or "", p.pop("text", "") or "") for p in got["pages"]]
    return {**head, "pages": got["pages"], "robots": got["robots"], "queued": got["queued"],
            "stopped": got["stopped"], "seconds": got["seconds"], "_texts": texts}


def _boxed(ctx: Context):
    box = ctx.state.get("research_box")
    return box.setdefault("crawls", {}) if isinstance(box, dict) and getattr(ctx, "depth", 0) == 0 else None


@safe("Check the address; for one page use web_fetch.")
def web_crawl(args: dict, ctx: Context) -> ToolResult:
    from agent.web import scrape
    start = (args.get("url") or "").strip()
    if not re.match(r"https?://", start):
        return ToolResult("url must start with http:// or https://.", ok=False)
    opts = settings(args, ctx.config)
    crawl_id = uuid.uuid4().hex[:8]
    control = scrape.Control()
    crawls = _boxed(ctx)
    if crawls is not None:
        crawls[crawl_id] = control
    report = ctx.state.get("on_research")
    try:
        record = crawl_job(start, opts, control=control, cancel=ctx.cancel, crawl_id=crawl_id, config=ctx.config,
                           on_progress=report if callable(report) else None)
    finally:
        if crawls is not None:
            crawls.pop(crawl_id, None)
    texts = record.pop("_texts")
    pages = record["pages"]
    body = "\n\n".join(f"=== {url}\nTITLE: {title}\n\n{clean(text)}" for url, title, text in texts if text)
    saved = ctx.session.save_output(body or "(no page gave readable text)")
    record["saved"] = str(saved)
    read = [p for p in pages if p["status"] not in ("robots",)]
    scope = f"same site: {record['scope']}" if record["scope"] else "any site"
    lines = [f"CRAWL of {start} ({scope}), depth {opts['depth']}, at most {opts['max_pages']} pages, "
             f"{opts['delay']:g} s between requests"
             + (f", following links that match {opts['follow']!r}" if opts["follow"] else "") + ":",
             f"read {len(read)} pages in {record['seconds']:g} s; stopped: {STOPPED.get(record['stopped'], record['stopped'])}"
             + (f" ({len(record['queued'])} more links queued)" if record["queued"] else "") + "."]
    if record["robots"]:
        lines.append(f"robots.txt refused {len(record['robots'])} addresses (not read).")
    excerpt = limits.get(ctx.config, "web.crawl_excerpt") or 0
    text_of = {url: text for url, _, text in texts}
    for n, p in enumerate(pages, 1):
        code = p["code"] if p["code"] is not None else p["status"]
        lines.append(f"{n}. [{code}] depth {p['depth']}  {p['title'] or '(no title)'}\n   {p['url']}"
                     + (f"  ({p['chars']} characters)" if p["chars"] else f"  ({p['error'] or p['status']})"))
        text = " ".join(clean(text_of.get(p["url"], "")).split())
        if excerpt and text:
            lines.append("   " + text[:excerpt] + ("…" if len(text) > excerpt else ""))
    lines.append(f"Every page's full text is in {saved}: read_file or search_text it. Turn pages into rows "
                 f"with web_extract.")
    ok = any(p["status"] == "ok" for p in pages)
    if not ok and pages and pages[0]["status"] == "robots":
        lines.insert(0, f"robots.txt of {urlparse(start).netloc} does not allow crawling {start}.")
    return ToolResult("\n".join(lines), ok=ok, data={"crawl": record})


# ------------------------------------------------------------------ web_extract

WHATS = ("auto", "tables", "jsonld", "meta", "links")


def _page(url: str, ctx_config) -> tuple:
    """(Doc, problem): the page parsed, read again in a hidden browser when it has almost no text
    (as web_fetch does)."""
    from agent import webtools
    from agent.web import scrape
    from .. import gate
    got = scrape.http_get(url)
    if gate.blocked_in(str(got.get("url") or ""), ctx_config if ctx_config is not None else limits.current()):
        return None, "it went on to a site on [sites] blocked in policy.toml: not read"
    if got.get("error"):
        return None, got["error"]
    if (got.get("code") or 0) >= 400:
        return None, f"HTTP {got['code']}"
    if got.get("text") is None:
        return None, f"a file ({got.get('type') or 'no type'}), not a page"
    doc = scrape.Doc(got["text"], got.get("url") or url)
    if len(doc.readable()) < (limits.get(ctx_config, "web.empty") or 0):
        rendered = webtools.rendered(url)
        if rendered:
            doc = scrape.Doc(rendered, url)
    return doc, ""


def rows_of(doc, what: str, selector: str, fields: dict | None, table) -> tuple[list[dict], str, str]:
    """(rows, how, note) from one page."""
    from agent.web import scrape
    if selector:
        return scrape.records(doc, selector, fields), "records", ""
    if what in ("auto", "tables"):
        found = scrape.tables(doc)
        if found:
            if isinstance(table, int) and not isinstance(table, bool) and 0 <= table < len(found):
                pick = table
            else:
                pick = max(range(len(found)), key=lambda i: len(found[i]["rows"]) * len(found[i]["columns"]))
            note = ""
            if len(found) > 1:
                note = "tables on the page (table=N picks one): " + "; ".join(
                    f"{i}) {len(t['rows'])} rows: {', '.join(t['columns'][:5])}" for i, t in enumerate(found))
            return found[pick]["rows"], f"table {pick}", note
        if what == "tables":
            return [], "tables", "no table on the page"
    if what in ("auto", "jsonld"):
        items = scrape.jsonld(doc)
        if items or what == "jsonld":
            return items, "jsonld", "" if items else "no JSON-LD on the page"
    if what == "meta":
        return [scrape.meta(doc)], "meta", ""
    return doc.links(), "links", ""


def to_csv(columns: list[str], rows: list[dict]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(columns)
    for r in rows:
        w.writerow([r.get(c, "") for c in columns])
    return out.getvalue()


def gate_url(args: dict) -> str:
    """The one address the gate judges for a call with several: one carrying a user name and
    password first, then one with a query (where a secret could ride), else the first."""
    urls = [str(u) for u in [args.get("url") or ""] + list(args.get("urls") or []) if str(u or "").strip()]
    for test in (lambda u: re.search(r"://[^/?#\s]*@", u), lambda u: "?" in u):
        hit = next((u for u in urls if test(u)), None)
        if hit:
            return hit
    return urls[0] if urls else ""


@safe("Check the addresses and the selector.")
def web_extract(args: dict, ctx: Context) -> ToolResult:
    from agent.web import scrape
    urls = [u.strip() for u in (args.get("urls") or []) if isinstance(u, str) and u.strip()]
    if (args.get("url") or "").strip():
        urls.insert(0, args["url"].strip())
    urls = list(dict.fromkeys(urls))
    if not urls:
        return ToolResult("Give url (or urls).", ok=False)
    bad = [u for u in urls if not re.match(r"https?://", u)]
    if bad:
        return ToolResult(f"every address must start with http:// or https://: {bad[0]}", ok=False)
    cap = limits.get(ctx.config, "web.extract_pages")
    skipped = urls[cap:]
    urls = urls[:cap]
    what = (args.get("what") or "auto").strip().lower()
    if what not in WHATS:
        return ToolResult(f"what is one of {', '.join(WHATS)}.", ok=False)
    selector = (args.get("selector") or "").strip()
    fields = args.get("fields") or None
    if fields is not None and not isinstance(fields, dict):
        return ToolResult('fields is an object: {"name": "sub-selector", "link": "a@href"}.', ok=False)
    if fields and not selector:
        return ToolResult("fields need a selector: the element each record is.", ok=False)
    if selector:
        try:
            scrape.parse_selector(selector)
            for spec in (fields or {}).values():
                sel = str(spec).partition("@")[0].strip()
                if sel and sel != ".":
                    scrape.parse_selector(sel)
        except scrape.SelectorError as e:
            return ToolResult(f"selector: {e}. Supported: tag, .class, #id, [attr], [attr=v], ^= $= *=, "
                              f"descendant, > and commas.", ok=False)
    rows: list[dict] = []
    columns: list[str] = []
    problems, notes, hows = [], [], set()
    for url in urls:
        doc, problem = _page(url, ctx.config)
        if doc is None:
            problems.append(f"{url}: {problem}")
            continue
        got, how, note = rows_of(doc, what, selector, fields, args.get("table"))
        hows.add(how)
        if note:
            notes.append(f"{url}: {note}")
        for r in got:
            row = {k: clean(str(v)) for k, v in r.items()}
            row["_source"] = url
            for k in row:
                if k not in columns and k != "_source":
                    columns.append(k)
            rows.append(row)
    columns.append("_source")
    dataset_id = uuid.uuid4().hex[:8]
    name = " ".join(str(args.get("name") or "").split())[:60] or (
        f"{'records' if selector else '/'.join(sorted(hows)) or what} from {urlparse(urls[0]).netloc}")
    folder = ctx.session.dir / "out"
    folder.mkdir(parents=True, exist_ok=True)
    json_path = folder / f"dataset-{dataset_id}.json"
    csv_path = folder / f"dataset-{dataset_id}.csv"
    json_path.write_text(json.dumps({"name": name, "columns": columns, "rows": rows, "sources": urls},
                                    ensure_ascii=False, indent=1), encoding="utf-8")
    csv_path.write_text(to_csv(columns, rows), encoding="utf-8-sig")
    keep = limits.get(ctx.config, "web.extract_rows")
    dataset = {"id": dataset_id, "name": name, "columns": columns, "rows": rows[:keep], "count": len(rows),
               "sources": urls, "json": str(json_path.resolve()), "csv": str(csv_path.resolve()),
               "selector": selector, "fields": fields or {}, "how": sorted(hows), "problems": problems}
    shown = limits.get(ctx.config, "web.extract_shown") or 0
    lines = [f"DATASET {name!r}: {len(rows)} rows, {len(columns)} columns ({', '.join(columns)}) from "
             f"{len(urls) - len(problems)} of {len(urls)} pages."]
    lines += notes
    if problems:
        lines.append("not read: " + "; ".join(problems))
    if skipped:
        lines.append(f"{len(skipped)} addresses past the limit of {cap} were not read: call again with them.")
    if rows:
        lines.append(" | ".join(columns))
        for r in rows[:shown]:
            lines.append(" | ".join(str(r.get(c, "")).replace("\n", " ")[:120] for c in columns))
        if len(rows) > shown:
            lines.append(f"[{len(rows) - shown} more rows in the files]")
    lines.append(f"All rows: {json_path.resolve()} and {csv_path.resolve()} (read_file them, or copy the CSV "
                 f"where the person wants it).")
    return ToolResult("\n".join(lines), ok=bool(rows), data={"dataset": dataset})


register(Tool(
    name="web_crawl",
    description="Read many pages of a site without a browser: breadth first from url, following its links "
                "(same site by default), obeying robots.txt, with a pause between requests and a page cap. "
                "Gives each page's status, title and an excerpt, and saves every page's full text to a file.",
    parameters=params({"url": {"type": "string", "description": "Full http(s) address to start from."},
                       "max_pages": {"type": "integer", "description": "Most pages to read (the limit caps it)."},
                       "depth": {"type": "integer", "description": "Link levels to follow; 0 = only the start page."},
                       "same_site": {"type": "boolean", "description": "Stay on the start page's site (default true)."},
                       "follow": {"type": "string", "description": "Only follow links whose address contains this "
                                                                   "(a regular expression is allowed)."}},
                      optional=("max_pages", "depth", "same_site", "follow")),
    run=web_crawl, toolset="web", effect="read", parallel_safe=False,
    facts=lambda args, ctx: {"url": args.get("url", "")}))

register(Tool(
    name="web_extract",
    description="Turn web pages into rows (scraping), each row with its source address: a CSS selector with "
                "fields (\"a@href\" for an attribute), or without one the largest table, JSON-LD items, meta "
                "tags or links. Several urls give one dataset. Saves the whole dataset as JSON and CSV.",
    parameters=params({"url": {"type": "string", "description": "Full http(s) address of the page."},
                       "urls": {"type": "array", "items": {"type": "string"},
                                "description": "More pages to read the same way (the limit caps them)."},
                       "selector": {"type": "string", "description": "CSS selector of the element each record is."},
                       "fields": {"type": "object", "additionalProperties": {"type": "string"},
                                  "description": "Column name -> sub-selector inside a record; \"sel@attr\" for an "
                                                 "attribute, \"@attr\" for the record's own, \"\" for its text."},
                       "table": {"type": "integer", "description": "Which table (0 = the first) when not the largest."},
                       "what": {"type": "string", "enum": list(WHATS),
                                "description": "Without a selector: auto, tables, jsonld, meta or links."},
                       "name": {"type": "string", "description": "A short name for the dataset."}},
                      optional=("url", "urls", "selector", "fields", "table", "what", "name")),
    run=web_extract, toolset="web", effect="read", parallel_safe=True, facts=lambda args, ctx: {"url": gate_url(args)}))
