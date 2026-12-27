"""The research pane's server side (docs/designs/research-pane.md, sections 3, 5 and 6).

- `digest(events, rows, live)`: the session's searches, pages, crawls, datasets, browser visits
  and numbered sources, from its `tool` events and the person's own `research.jsonl` rows. Pure.
- `export_dataset`: one dataset as CSV or JSON for the person.
- `Workbench`: what the person does in the pane: searches, crawls (paused or stopped from the
  pane, as the run's own), the pane's own isolated browser when no run is going, and the notes
  that tell a run what the person did.

Nothing the person types in a page is ever stored here: only addresses, titles, searches, crawls.
"""
from __future__ import annotations

import contextlib
import json
import re
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, quote, urldefrag, urlparse, urlunparse

from ..session import log_lines


def Refused(message: str, status: int = 409):     # noqa: N802  (runs.Refused, imported when raised)
    """runs.Refused, imported late: digest() and the dev mock server need nothing of the runs."""
    from .runs import Refused as R
    return R(message, status)

BROWSER_LINE = re.compile(r"URL (https?://\S+) \| TITLE ([^|\n]*)")
SECRET_PARAM = re.compile(r"pass|pwd|token|key|secret|auth|code|otp|session|sig|cred", re.I)
READS = ("web_fetch", "web_crawl", "web_extract")


def same(url: str) -> str:
    u = urlparse(urldefrag(url or "")[0])
    return f"{u.scheme.lower()}://{(u.netloc or '').lower()}{u.path.rstrip('/')}" + (f"?{u.query}" if u.query else "")


def host(url: str) -> str:
    h = (urlparse(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def masked(url: str) -> str:
    """An address as a note may carry it: no fragment, and the values of parameters whose names
    look secret replaced."""
    u = urlparse(urldefrag(url or "")[0])
    q = "&".join(f"{quote(k, safe='')}=" + ("•••" if SECRET_PARAM.search(k) else quote(v, safe=""))
                 for k, v in parse_qsl(u.query, keep_blank_values=True))
    netloc = u.netloc.rsplit("@", 1)[-1]
    return urlunparse((u.scheme, netloc, u.path, u.params, q, ""))[:400]


def _first_line(text: str) -> str:
    text = re.sub(r"</?data>", "", str(text or "")).strip()
    return (text.splitlines() or [""])[0][:200]


def _title_in(content: str) -> str:
    m = re.search(r"PAGE: (.+)", str(content or ""))
    return m.group(1).strip()[:200] if m else ""


def _cites(answer: str, url: str, key: str) -> bool:
    """The answer names this address: whole, not as the tail of a longer host or path
    (toscrape.com is not cited by books.toscrape.com/...)."""
    for u in {url, key, key.split("://", 1)[-1]}:
        u = u.rstrip("/")
        if u and re.search(r"(?<![\w.\-/])" + re.escape(u) + r"(?!/?[\w\-%?#=&]|\.\w)", answer):
            return True
    return False


def digest(events: list[dict], rows: list[dict] | None = None, live: dict | None = None) -> dict:
    """Everything the research pane shows, from the record."""
    searches, pages, crawls, datasets, visits = [], [], [], [], []
    reads: dict[str, list] = {}            # same(url) -> how it was read
    answer = " ".join(str(e.get("answer") or "") for e in events if e.get("type") == "end")

    def read(url: str, how: str, title: str, t: float, by: str) -> None:
        if url:
            reads.setdefault(same(url), []).append((how, url, title, t, by))

    for e in events:
        if e.get("type") != "tool":
            continue
        name, args, data = e.get("name") or "", e.get("args") or {}, e.get("data") or {}
        seq, t, ok = e.get("seq"), e.get("t"), e.get("ok", True)
        if name == "web_search":
            results = data.get("results")
            if results is None:          # an older log: the addresses only
                results = [{"title": "", "url": u, "snippet": ""} for u in data.get("urls") or []]
            searches.append({"seq": seq, "t": t, "by": "run", "query": args.get("query") or data.get("query") or "",
                             "ok": ok, "results": results, "error": "" if ok else _first_line(e.get("content"))})
        elif name == "web_fetch":
            url = args.get("url") or data.get("url") or ""
            title = data.get("title") or _title_in(e.get("content"))
            pages.append({"seq": seq, "t": t, "by": "run", "url": url, "host": host(url), "title": title,
                          "tool": name, "ok": ok, "chars": data.get("chars") or 0, "seconds": e.get("seconds") or 0,
                          "error": "" if ok else _first_line(e.get("content")),
                          "question": args.get("question") or ""})
            if ok:
                read(url, "fetched", title, t, "run")
        elif name == "web_crawl" and isinstance(data.get("crawl"), dict):
            c = {**data["crawl"], "seq": seq, "t": t, "state": "done"}
            crawls.append(c)
            for p in c.get("pages") or []:
                if p.get("status") == "ok":
                    read(p["url"], "crawled", p.get("title") or "", t, "run")
        elif name == "web_extract" and isinstance(data.get("dataset"), dict):
            d = {**data["dataset"], "seq": seq, "t": t, "by": "run"}
            datasets.append(d)
            for u in d.get("sources") or []:
                read(u, "extracted", "", t, "run")
        elif name.startswith("browser_"):
            url = args.get("url") if name == "browser_open" else ""
            m = BROWSER_LINE.search(str(e.get("content") or ""))
            title = m.group(2).strip() if m else ""
            url = (m.group(1) if m else "") or url or ""
            if url and (not visits or same(visits[-1]["url"]) != same(url)):
                visits.append({"seq": seq, "t": t, "by": "run", "url": url, "host": host(url), "title": title,
                               "tool": name})
            if url and ok:
                read(url, "browsed", title, t, "run")

    for r in rows or []:
        kind, t = r.get("kind"), r.get("t")
        if kind == "search":
            searches.append({"seq": None, "t": t, "by": "person", "query": r.get("query") or "", "ok": r.get("ok", True),
                             "results": r.get("results") or [], "error": r.get("error") or ""})
        elif kind == "crawl" and isinstance(r.get("crawl"), dict):
            c = {**r["crawl"], "seq": None, "t": t, "state": "done"}
            crawls.append(c)
            for p in c.get("pages") or []:
                if p.get("status") == "ok":
                    read(p["url"], "crawled", p.get("title") or "", t, "person")
        elif kind == "visit" and r.get("url"):
            visits.append({"seq": None, "t": t, "by": "person", "url": r["url"], "host": host(r["url"]),
                           "title": r.get("title") or "", "tool": "pane"})
            read(r["url"], "visited", r.get("title") or "", t, "person")

    done = {c.get("id") for c in crawls}
    for c in (live or {}).values():         # crawls going now: their newest progress
        if c.get("id") not in done:
            crawls.append({**c, "seq": None, "t": c.get("t") or time.time(),
                           "state": c.get("state") if c.get("state") in ("paused", "running") else "running"})

    for s in searches:
        for n, r in enumerate(s["results"], 1):
            r["n"], r["host"] = n, host(r.get("url") or "")
            r["opened"] = same(r.get("url") or "") in reads
    sources, order = [], sorted(reads.items(), key=lambda kv: min(x[3] or 0 for x in kv[1]))
    for n, (key, used) in enumerate(order, 1):
        url = used[0][1]
        title = next((x[2] for x in used if x[2]), "")
        if not title:
            title = next((r.get("title") for s in searches for r in s["results"] if same(r.get("url") or "") == key), "")
        cited = bool(answer) and _cites(answer, url, key)
        sources.append({"n": n, "url": url, "host": host(url), "title": title or "",
                        "how": sorted({x[0] for x in used}), "by": sorted({x[4] for x in used}), "cited": cited})
    for s in searches:
        for r in s["results"]:
            r["cited"] = any(x["cited"] and same(x["url"]) == same(r.get("url") or "") for x in sources)
    key = lambda x: x.get("t") or 0             # noqa: E731
    searches.sort(key=key, reverse=True)
    crawls.sort(key=key, reverse=True)
    datasets.sort(key=key, reverse=True)
    pages.sort(key=key, reverse=True)
    visits.sort(key=key)
    return {"searches": searches, "pages": pages, "crawls": crawls, "datasets": datasets, "visits": visits,
            "sources": sources,
            "counts": {"searches": len(searches), "pages": len(pages), "crawls": len(crawls),
                       "datasets": len(datasets), "sources": len(sources), "cited": sum(s["cited"] for s in sources),
                       "rows": sum(int(d.get("count") or 0) for d in datasets)}}


def export_dataset(events: list[dict], folder: Path, dataset_id: str, fmt: str) -> dict:
    """{filename, kind, content} of one dataset; the whole file when it is in the session folder."""
    from ..tools.crawl import to_csv
    if fmt not in ("csv", "json"):
        raise Refused("format is csv or json.", 400)
    found = next((e["data"]["dataset"] for e in events if e.get("type") == "tool" and e.get("name") == "web_extract"
                  and isinstance((e.get("data") or {}).get("dataset"), dict)
                  and e["data"]["dataset"].get("id") == dataset_id), None)
    if found is None:
        raise Refused("No such dataset in this task.", 404)
    columns, rows = list(found.get("columns") or []), list(found.get("rows") or [])
    try:
        path = Path(found.get("json") or "").resolve()
        if path.is_file() and path.is_relative_to(folder.resolve()):
            whole = json.loads(path.read_text(encoding="utf-8"))
            columns, rows = whole.get("columns") or columns, whole.get("rows") or rows
    except (OSError, ValueError):
        pass
    name = re.sub(r"[^\w.-]+", "-", str(found.get("name") or "dataset")).strip("-")[:60] or "dataset"
    if fmt == "json":
        return {"filename": f"{name}.json", "kind": "application/json",
                "content": json.dumps({"name": found.get("name"), "columns": columns, "rows": rows,
                                       "sources": found.get("sources") or []}, ensure_ascii=False, indent=1)}
    return {"filename": f"{name}.csv", "kind": "text/csv", "content": to_csv(columns, rows)}


# ------------------------------------------------------------------ the person's side

def start_isolated():
    """The pane's own browser: agent.web.hidden.isolated (a seeded throwaway profile, refused
    when none can be seeded; one isolated browser at a time on this PC). (stack, cdp)."""
    from agent import browser as programs
    from agent.web import hidden
    stack = contextlib.ExitStack()
    try:
        cdp = stack.enter_context(hidden.isolated(programs.find(programs.pick() or "chrome")))
    except BaseException:
        stack.close()
        raise
    return stack, cdp


class Tab:
    """What the pane's Cast needs of a page: its browser connection (for the URL) and its target."""

    def __init__(self, cdp, target: str):
        self.cdp, self.target = cdp, target


class Own:
    def __init__(self, sid, stack, cdp, box):
        self.sid, self.stack, self.cdp, self.box = sid, stack, cdp, box
        self.used = time.monotonic()


def _search(query: str) -> list:
    from agent import webtools
    return webtools.search(query)


class Workbench:
    """The person's research in the pane. `may(sid)`: whether the person has the pane now (no
    run going, or a take-over). `starter`, `searcher`, `getter` are replaced in tests."""

    def __init__(self, runs, may, starter=start_isolated, searcher=_search, getter=None, clock=time.monotonic):
        self.runs, self.may, self.starter, self.searcher, self.getter = runs, may, starter, searcher, getter
        self.clock = clock
        self.lock = threading.RLock()
        self.crawls: dict[str, dict] = {}       # id -> {sid, control, progress}
        self.own: Own | None = None
        self.watch = None

    # -- the record

    def _file(self, sid: str) -> Path:
        return self.runs.dir(sid) / "research.jsonl"

    def append(self, sid: str, row: dict) -> dict:
        row = {"t": round(time.time(), 3), **row}
        with self.lock, open(self._file(sid), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        self._publish(sid, {"kind": row.get("kind")})
        return row

    def rows(self, sid: str, since: float = 0.0) -> list[dict]:
        out = []
        try:
            for line in log_lines(self._file(sid).read_text(encoding="utf-8")):
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if (row.get("t") or 0) >= since:
                    out.append(row)
        except OSError:
            pass
        return out

    def _publish(self, sid: str, message: dict) -> None:
        hub = getattr(self.runs, "hub", None)
        if hub is not None:
            with contextlib.suppress(Exception):
                hub.publish({"type": "research", "session": sid, **message})

    def _check(self, sid: str) -> None:
        if not self.may(sid):
            raise Refused("Take over first: the run is using the browser and the web now.")

    # -- searches and crawls

    def search(self, sid: str, query: str) -> dict:
        from ..tools.browser_render import clean
        query = " ".join(str(query or "").split())[:300]
        if not query:
            raise Refused("Write what to search for.", 400)
        self._check(sid)
        try:
            found = self.searcher(query) or []
            results = [{"title": clean(t), "url": u, "snippet": clean(s[:240])} for t, u, s in found]
            return self.append(sid, {"kind": "search", "query": query, "ok": True, "results": results})
        except Exception as e:
            return self.append(sid, {"kind": "search", "query": query, "ok": False, "results": [],
                                     "error": f"{type(e).__name__}: {str(e)[:160]}"})

    def crawl(self, sid: str, body: dict) -> dict:
        from agent.web import scrape
        from .. import limits
        from ..tools.crawl import crawl_job, settings
        start = str(body.get("url") or "").strip()
        if not re.match(r"https?://", start):
            raise Refused("The address must start with http:// or https://.", 400)
        self._check(sid)
        opts = settings(body, limits.current())
        crawl_id = uuid.uuid4().hex[:8]
        control = scrape.Control()
        entry = {"sid": sid, "control": control,
                 "progress": {"kind": "crawl", "id": crawl_id, "by": "person", "start": start, "state": "running",
                              "max_pages": opts["max_pages"], "depth": opts["depth"], "delay": opts["delay"],
                              "scope": scrape.site(start) if opts["same_site"] else "", "pages": [], "robots": [],
                              "queued": [], "t": time.time()}}
        with self.lock:
            self.crawls[crawl_id] = entry

        def progress(p: dict) -> None:
            entry["progress"] = {**entry["progress"], **p, "state": p.get("state") or "running"}
            self._publish(sid, {"kind": "crawl", "id": crawl_id, "progress": entry["progress"]})

        def work() -> None:
            try:
                record = crawl_job(start, opts, control=control, on_progress=progress, crawl_id=crawl_id,
                                   by="person", get=self.getter)
                texts = record.pop("_texts")
                body_text = "\n\n".join(f"=== {u}\nTITLE: {t}\n\n{x}" for u, t, x in texts if x)
                out = self.runs.dir(sid) / "out"
                out.mkdir(exist_ok=True)
                saved = out / f"crawl-{crawl_id}.txt"
                saved.write_text(body_text, encoding="utf-8")
                record["saved"] = str(saved.resolve())
                self.append(sid, {"kind": "crawl", "crawl": record})
            except Exception as e:
                self.append(sid, {"kind": "crawl", "crawl": {**entry["progress"], "stopped": "error",
                                                             "error": str(e)[:200]}})
            finally:
                with self.lock:
                    self.crawls.pop(crawl_id, None)
        threading.Thread(target=work, daemon=True, name=f"crawl-{crawl_id}").start()
        return {"id": crawl_id, **opts}

    def live_crawls(self, sid: str) -> dict:
        """id -> newest progress of every crawl going now in this session, the run's and the person's."""
        out = {}
        with self.lock:
            for cid, entry in self.crawls.items():
                if entry["sid"] == sid:
                    out[cid] = {**entry["progress"], "state": "paused" if entry["control"].paused else
                                entry["progress"].get("state", "running")}
        live = self.runs.live.get(sid)
        box = getattr(live, "research", None) if live is not None else None
        if isinstance(box, dict):
            controls = box.get("crawls") or {}
            for cid, p in list((box.get("progress") or {}).items()):
                if cid in controls:
                    out[cid] = {**p, "state": "paused" if controls[cid].paused else p.get("state", "running")}
        return out

    def control(self, sid: str, crawl_id: str, act: str) -> dict:
        if act not in ("pause", "resume", "stop"):
            raise Refused("pause, resume or stop.", 400)
        control = None
        with self.lock:
            entry = self.crawls.get(crawl_id)
            if entry and entry["sid"] == sid:
                control = entry["control"]
        if control is None:
            live = self.runs.live.get(sid)
            box = getattr(live, "research", None) if live is not None else None
            control = ((box or {}).get("crawls") or {}).get(crawl_id) if isinstance(box, dict) else None
        if control is None:
            raise Refused("That crawl is not going.", 404)
        if act == "stop":
            control.stop.set()
            control.pause(False)
        else:
            control.pause(act == "pause")
        self._publish(sid, {"kind": "crawl", "id": crawl_id, "act": act})
        return {"ok": True, "state": "stopping" if act == "stop" else ("paused" if act == "pause" else "running")}

    # -- the pane's own browser (no run going)

    def box(self, sid: str) -> dict | None:
        own = self.own
        return own.box if own is not None and own.sid == sid else None

    def touch(self, sid: str) -> None:
        own = self.own
        if own is not None and own.sid == sid:
            own.used = self.clock()

    def open(self, sid: str, url: str = "") -> dict:
        from agent.web import hidden
        url = str(url or "").strip()
        if url and not re.match(r"https?://", url):
            raise Refused("The address must start with http:// or https://.", 400)
        if self.runs.running(sid):
            raise Refused("A run is going: take over its browser instead.")
        with self.lock:
            if self.own is not None and self.own.sid != sid:
                raise Refused("The pane's browser is open in another task; close it there first (one isolated "
                              "browser at a time).")
            if self.own is None:
                try:
                    stack, cdp = self.starter()
                except (hidden.Busy, hidden.NotStarted) as e:
                    raise Refused(f"The browser was not started: {e}.") from None
                try:
                    target = cdp.call("Target.createTarget", url=url or "about:blank")["targetId"]
                except Exception:
                    stack.close()
                    raise
                self.own = Own(sid, stack, cdp, {"page": Tab(cdp, target), "own": True})
                self._watch()
            elif url:
                self.own.box["navigate"] = url       # the Cast sends it on its own connection
            self.own.used = self.clock()
        if url:
            self.append(sid, {"kind": "visit", "url": url, "title": ""})
        return {"ok": True}

    def close(self, sid: str | None = None, last: dict | None = None) -> bool:
        """Close the pane's own browser (of `sid`, or whichever is open). `last`: the page it showed,
        kept as a visit for a later run."""
        with self.lock:
            own = self.own
            if own is None or (sid is not None and own.sid != sid):
                return False
            self.own = None
        own.box.pop("page", None)
        if last and last.get("url") and not str(last["url"]).startswith("about:"):
            with contextlib.suppress(Exception):
                self.append(own.sid, {"kind": "visit", "url": last["url"], "title": last.get("title") or "", "last": True})
        with contextlib.suppress(Exception):
            own.stack.close()                    # hidden.browser's exit: its own processes, by id
        return True

    def _watch(self) -> None:
        if self.watch is not None and self.watch.is_alive():
            return

        def loop() -> None:
            from .pane import _limit
            while True:
                time.sleep(2)
                own = self.own
                if own is None:
                    return
                idle = float(_limit("pane.idle_seconds", 600))
                if self.runs.running(own.sid) or self.clock() - own.used > idle:
                    self.close(own.sid, own.box.get("last"))
        self.watch = threading.Thread(target=loop, daemon=True, name="pane-browser-watch")
        self.watch.start()

    # -- telling a run

    def offer(self, sid: str) -> dict | None:
        """What a later run may be offered: the person's pane use since the session's last run."""
        try:
            events = self.runs.events(sid)
        except Exception:
            events = []
        since = max([e.get("t") or 0 for e in events if e.get("type") in ("end", "start")] + [0])
        rows = self.rows(sid, since)
        own = self.box(sid)
        if not rows and own is None:
            return None
        visits = [r for r in rows if r.get("kind") == "visit"]
        page = (own or {}).get("last") or (visits[-1] if visits else None)
        return {"url": (page or {}).get("url") or "", "title": (page or {}).get("title") or "",
                "host": host((page or {}).get("url") or ""), "searches": sum(r.get("kind") == "search" for r in rows),
                "crawls": sum(r.get("kind") == "crawl" for r in rows), "since": since, "open": own is not None}

    def continue_note(self, sid: str) -> str:
        offer = self.offer(sid)
        if not offer:
            return ""
        rows = self.rows(sid, offer["since"])
        return note("Before this run, the person used the research pane.", page=offer, rows=rows,
                    end="Continue from there if it helps; you are not bound to it.")


def note(head: str, page: dict | None = None, opened=(), closed=(), rows=(), switched: bool = False,
         end: str = "") -> str:
    """The harness's note to a run about what the person did in the pane. Page titles are page
    text: wrapped as data. Never a key, a typed text or a field value."""
    from ..prompts import wrap
    lines, titles = [f"[harness] {head}"], []
    if page and page.get("url"):
        lines.append(f"The tab shown now: {masked(page['url'])}")
        if page.get("title"):
            titles.append(f"{masked(page['url'])}: {page['title']}")
    if switched:
        lines.append("Your browser tab is moved to that tab at your next browser call.")
    if opened:
        lines.append("Tabs the person opened: " + ", ".join(masked(t.get("url") or "") or "(blank)" for t in opened))
    if closed:
        lines.append("Tabs the person closed: " + ", ".join(masked(t.get("url") or "") or "(blank)" for t in closed))
    searches = [r for r in rows if r.get("kind") == "search"]
    if searches:
        lines.append("Searches the person ran (see them with web_search if you need the results): "
                     + "; ".join(f"{r.get('query')!r} ({len(r.get('results') or [])} results)" for r in searches[:10]))
    crawls = [r.get("crawl") or {} for r in rows if r.get("kind") == "crawl"]
    if crawls:
        lines.append("Crawls the person ran: " + "; ".join(
            f"{masked(c.get('start') or '')} ({sum(p.get('status') == 'ok' for p in c.get('pages') or [])} pages"
            + (f", text in {c['saved']}" if c.get("saved") else "") + ")" for c in crawls[:5]))
    visits = [r for r in rows if r.get("kind") == "visit" and not r.get("last")]
    if visits:
        lines.append("Addresses the person opened: " + ", ".join(dict.fromkeys(masked(r["url"]) for r in visits[-8:])))
    if titles:
        lines.append("Page titles (page text):\n" + wrap("\n".join(titles)))
    lines.append("Nothing the person typed into a page is passed on.")
    if end:
        lines.append(end)
    return "\n".join(lines)
