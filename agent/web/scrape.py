"""Crawling and scraping without a browser (docs/designs/research-pane.md, section 1).

Standard library only: a small HTML tree from html.parser, CSS selectors enough for scraping
(tag, .class, #id, [attr], [attr=v], ^= $= *= ~=, descendant, > child, groups), tables, JSON-LD,
meta tags and links; and a polite breadth-first crawl (robots.txt obeyed, a delay between
requests, a page cap, a depth, a time limit, same site by default).

Nothing here names a site. Everything read is data: callers wrap it before a model sees it.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.robotparser
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlparse

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
        "track", "wbr"}
SKIP = {"script", "style", "noscript", "template", "svg", "head"}
BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "header",
         "footer", "nav", "ul", "ol", "table", "blockquote", "pre", "dd", "dt", "br", "hr", "main",
         "aside", "form", "figure", "figcaption", "td", "th", "title"}
FILES = re.compile(r"\.(exe|msi|zip|7z|cab|inf|pdf|iso|dmg|pkg|gz|tgz|whl|png|jpe?g|gif|webp|svg|mp[34]|"
                   r"avi|mov|webm|woff2?|ttf|css|js|ico|docx?|xlsx?|pptx?)$", re.I)
CELL_CHARS = 500
BODY_BYTES = 5_000_000


# ------------------------------------------------------------------ the tree

class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict | None = None, parent: "Node | None" = None):
        self.tag, self.attrs, self.children, self.parent = tag, attrs or {}, [], parent

    def elements(self):
        """Every element under this one, in document order (not this one)."""
        stack = [c for c in reversed(self.children) if isinstance(c, Node)]
        while stack:
            n = stack.pop()
            yield n
            stack.extend(c for c in reversed(n.children) if isinstance(c, Node))

    def classes(self) -> list[str]:
        return (self.attrs.get("class") or "").split()

    def text(self) -> str:
        """The element's visible text on one line."""
        return " ".join(_pieces(self, False).split())

    def raw(self) -> str:
        """The text inside, scripts included (for JSON-LD)."""
        return "".join(c if isinstance(c, str) else c.raw() for c in self.children)

    def find(self, tag: str) -> "Node | None":
        return next((n for n in self.elements() if n.tag == tag), None)


def _pieces(node: Node, lines: bool) -> str:
    out: list[str] = []

    def walk(n: Node) -> None:
        for c in n.children:
            if isinstance(c, str):
                out.append(c)
            elif c.tag not in SKIP:
                sep = "\n" if lines and c.tag in BLOCK and c.tag not in ("td", "th") else " "
                if c.tag in BLOCK:
                    out.append(sep)
                walk(c)
                if c.tag in BLOCK:
                    out.append(sep)
    walk(node)
    return "".join(out)


# The open element a new one closes, and where the search for it stops.
AUTO = {"li": ({"li"}, {"ul", "ol", "menu"}), "dt": ({"dt", "dd"}, {"dl"}), "dd": ({"dt", "dd"}, {"dl"}),
        "tr": ({"tr", "td", "th"}, {"table", "thead", "tbody", "tfoot"}),
        "td": ({"td", "th"}, {"tr", "table"}), "th": ({"td", "th"}, {"tr", "table"}),
        "thead": ({"thead", "tbody", "tfoot", "tr", "td", "th"}, {"table"}),
        "tbody": ({"thead", "tbody", "tfoot", "tr", "td", "th"}, {"table"}),
        "tfoot": ({"thead", "tbody", "tfoot", "tr", "td", "th"}, {"table"}),
        "option": ({"option"}, {"select", "datalist"})}
CLOSES_P = {"p", "div", "ul", "ol", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
            "header", "footer", "nav", "blockquote", "pre", "dl", "form", "main", "aside", "figure", "hr"}


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.stack = [self.root]

    def _close_to(self, names: set, stop: set) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[i].tag
            if tag in names:
                del self.stack[i:]
                return
            if tag in stop:
                return

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in AUTO:
            self._close_to(*AUTO[tag])
        if tag in CLOSES_P:
            self._close_to({"p"}, {"div", "td", "th", "li", "table", "body", "section", "article"})
        node = Node(tag, {k.lower(): (v if v is not None else "") for k, v in attrs}, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID and self.stack[-1].tag == tag.lower():
            self.stack.pop()

    def handle_endtag(self, tag):
        tag = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data:
            self.stack[-1].children.append(data)


class Doc:
    """A parsed page: `root`, its `url` (links resolve against it), and what can be read off it."""

    def __init__(self, source: str, url: str = ""):
        b = _Builder()
        try:
            b.feed(source or "")
            b.close()
        except Exception:
            pass                            # a broken page gives what was parsed so far
        self.root, self.url = b.root, url
        base = self.root.find("base")
        if base is not None and base.attrs.get("href"):
            self.url = urljoin(url, base.attrs["href"])

    def title(self) -> str:
        t = self.root.find("title")
        return t.text() if t is not None else ""

    def readable(self) -> str:
        """The page's text, one block a line."""
        body = self.root.find("body") or self.root
        lines = (" ".join(line.split()) for line in _pieces(body, True).splitlines())
        return "\n".join(line for line in lines if line)

    def select(self, selector: str) -> list[Node]:
        return select(self.root, selector)

    def links(self) -> list[dict]:
        out, seen = [], set()
        for a in self.root.elements():
            if a.tag != "a" or not a.attrs.get("href"):
                continue
            href = absolute(self.url, a.attrs["href"])
            if href and href not in seen:
                seen.add(href)
                out.append({"text": a.text()[:120], "url": href})
        return out


def absolute(base: str, href: str) -> str:
    """`href` against `base`, without its fragment; "" for anything but http(s)."""
    href = (href or "").strip()
    if not href or href.startswith(("javascript:", "mailto:", "tel:", "data:")):
        return ""
    url = urldefrag(urljoin(base, href))[0]
    return url if url.startswith(("http://", "https://")) else ""


# ------------------------------------------------------------------ selectors

_ATTR = re.compile(r"\[\s*([\w:-]+)\s*(?:([~^$*|]?=)\s*(?:\"([^\"]*)\"|'([^']*)'|([^\]\s]*)))?\s*\]")
_COMPOUND = re.compile(r"^(\*|[a-zA-Z][\w-]*)?((?:[.#][\w-]+|\[[^\]]*\])*)$")


class SelectorError(ValueError):
    pass


def _compound(text: str) -> tuple:
    m = _COMPOUND.match(text)
    if not m or not text:
        raise SelectorError(f"cannot read the selector part {text!r}")
    tag = (m.group(1) or "*").lower()
    rest = m.group(2) or ""
    ids, classes, attrs = [], [], []
    for part in re.findall(r"[.#][\w-]+|\[[^\]]*\]", rest):
        if part[0] == "#":
            ids.append(part[1:])
        elif part[0] == ".":
            classes.append(part[1:])
        else:
            a = _ATTR.fullmatch(part)
            if not a:
                raise SelectorError(f"cannot read the attribute test {part!r}")
            value = next((v for v in a.groups()[2:] if v is not None), None)
            attrs.append((a.group(1).lower(), a.group(2), value))
    return tag, ids, classes, attrs


def parse_selector(selector: str) -> list[list[tuple]]:
    """Groups of [(combinator, compound)], the first combinator being ""."""
    groups, chain, buf, comb = [], [], "", ""
    depth, quote = 0, ""

    def flush():
        nonlocal buf, comb
        if buf:
            chain.append((comb, _compound(buf)))
            buf, comb = "", " "
    for ch in (selector or "").strip() + ",":
        if quote:
            buf += ch
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'" and depth:
            quote = ch
            buf += ch
        elif ch == "[":
            depth += 1
            buf += ch
        elif ch == "]":
            depth -= 1
            buf += ch
        elif depth:
            buf += ch
        elif ch in " \t\n":
            flush()
        elif ch == ">":
            flush()
            if not chain:
                raise SelectorError("a selector cannot start with >")
            comb = ">"
        elif ch == ",":
            flush()
            if not chain:
                raise SelectorError(f"empty part in the selector {selector!r}")
            groups.append(chain)
            chain, comb = [], ""
        else:
            buf += ch
    if not groups:
        raise SelectorError("the selector is empty")
    return [[("" if i == 0 else c, comp) for i, (c, comp) in enumerate(g)] for g in groups]


def _matches(node: Node, comp: tuple) -> bool:
    tag, ids, classes, attrs = comp
    if tag != "*" and node.tag != tag:
        return False
    if ids and node.attrs.get("id") not in ids:
        return False
    have = node.classes()
    if any(c not in have for c in classes):
        return False
    for name, op, value in attrs:
        if name not in node.attrs:
            return False
        got = node.attrs[name]
        if op is None:
            continue
        if op == "=" and got != value or op == "^=" and not got.startswith(value or "\0") \
                or op == "$=" and not got.endswith(value or "\0") or op == "*=" and (value or "\0") not in got \
                or op == "~=" and value not in got.split() or op == "|=" and not (got == value or got.startswith(f"{value}-")):
            return False
    return True


def _chain(node: Node, chain: list, i: int, top: Node) -> bool:
    if not _matches(node, chain[i][1]):
        return False
    if i == 0:
        return True
    comb = chain[i][0]
    parent = node.parent
    if comb == ">":
        return parent is not None and parent is not top and _chain(parent, chain, i - 1, top)
    while parent is not None and parent is not top:
        if _chain(parent, chain, i - 1, top):
            return True
        parent = parent.parent
    return False


def select(root: Node, selector: str) -> list[Node]:
    groups = parse_selector(selector)
    return [n for n in root.elements() if any(_chain(n, g, len(g) - 1, root) for g in groups)]


# ------------------------------------------------------------------ what a page holds

def _cell(text: str) -> str:
    return " ".join((text or "").split())[:CELL_CHARS]


def _unique(names: list[str]) -> list[str]:
    out, seen = [], {}
    for i, n in enumerate(names):
        n = n or f"column {i + 1}"
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n} {seen[n]}")
    return out


def tables(doc: Doc) -> list[dict]:
    """[{columns, rows: [dict]}] for every table with a row of data."""
    found = []
    for t in doc.root.elements():
        if t.tag != "table":
            continue
        rows = []                          # (cells, all th, in thead)
        for tr in t.elements():
            if tr.tag != "tr" or _nearest(tr, "table") is not t:
                continue
            cells = []
            for c in tr.children:
                if isinstance(c, Node) and c.tag in ("td", "th"):
                    try:
                        span = max(1, min(int(c.attrs.get("colspan") or 1), 50))
                    except ValueError:
                        span = 1
                    cells += [(c.tag, _cell(c.text()))] * span
            if cells:
                rows.append(([v for _, v in cells], all(k == "th" for k, _ in cells), _nearest(tr, "thead") is not None,
                             cells[0][0] == "th" and len(cells) > 1 and all(k == "td" for k, _ in cells[1:])))
        if not rows:
            continue
        head = None
        if rows[0][2] or rows[0][1]:
            head = rows.pop(0)[0]
        elif all(r[3] for r in rows):       # a label in each row's <th>, its value in the <td>s
            head = ["field"] + ["value" if len(rows[0][0]) == 2 else f"value {i}" for i in range(1, len(rows[0][0]))]
        width = max([len(r[0]) for r in rows] + [len(head or [])])
        columns = _unique([(head[i] if head and i < len(head) else "") for i in range(width)])
        data = [dict(zip(columns, r[0] + [""] * (width - len(r[0])))) for r in rows if any(r[0])]
        if data:
            found.append({"columns": columns, "rows": data})
    return found


def _nearest(node: Node, tag: str) -> Node | None:
    p = node.parent
    while p is not None and p.tag != tag:
        if tag == "thead" and p.tag == "table":
            return None
        p = p.parent
    return p


def _flat(value, prefix: str, out: dict, depth: int = 0) -> None:
    if isinstance(value, dict):
        if depth >= 2:
            out[prefix] = _cell(value.get("name") or json.dumps(value, ensure_ascii=False))
            return
        for k, v in value.items():
            if k == "@context":
                continue
            _flat(v, f"{prefix}.{k}" if prefix else k, out, depth + 1)
    elif isinstance(value, list):
        parts = []
        for v in value:
            if isinstance(v, dict):
                parts.append(str(v.get("name") or v.get("@id") or json.dumps(v, ensure_ascii=False)))
            else:
                parts.append(str(v))
        out[prefix] = _cell("; ".join(parts))
    elif value is not None:
        out[prefix] = _cell(str(value))


def jsonld(doc: Doc) -> list[dict]:
    items = []
    for s in doc.root.elements():
        if s.tag != "script" or "ld+json" not in (s.attrs.get("type") or "").lower():
            continue
        try:
            data = json.loads(s.raw().strip())
        except ValueError:
            continue
        todo = data if isinstance(data, list) else [data]
        while todo:
            item = todo.pop(0)
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                todo = item["@graph"] + todo
                continue
            if isinstance(item, dict):
                row: dict = {}
                _flat(item, "", row)
                if row:
                    items.append(row)
    return items


def meta(doc: Doc) -> dict:
    row = {"title": _cell(doc.title())}
    for m in doc.root.elements():
        if m.tag == "meta":
            name = (m.attrs.get("property") or m.attrs.get("name") or "").lower()
            if name in ("description", "author", "keywords") or name.startswith(("og:", "twitter:", "article:")):
                row.setdefault(name, _cell(m.attrs.get("content") or ""))
        elif m.tag == "link" and "canonical" in (m.attrs.get("rel") or "").lower().split():
            row.setdefault("canonical", absolute(doc.url, m.attrs.get("href") or ""))
    return row


def _field(node: Node, spec: str, base: str) -> str:
    spec = (spec or "").strip()
    sel, _, attr = spec.partition("@") if "@" in spec else (spec, "", "")
    target = node
    if sel.strip() and sel.strip() != ".":
        found = select(node, sel.strip())
        if not found:
            return ""
        target = found[0]
    if attr:
        value = target.attrs.get(attr.strip().lower(), "")
        if attr.strip().lower() in ("href", "src", "action", "data-src", "srcset") and value:
            return absolute(base, value.split()[0]) or _cell(value)
        return _cell(value)
    return _cell(target.text())


def records(doc: Doc, selector: str, fields: dict | None) -> list[dict]:
    rows = []
    for node in doc.select(selector):
        if fields:
            row = {name: _field(node, spec, doc.url) for name, spec in fields.items()}
        else:
            link = node if node.tag == "a" else next((a for a in node.elements() if a.tag == "a"), None)
            row = {"text": _cell(node.text())}
            if link is not None and link.attrs.get("href"):
                row["link"] = absolute(doc.url, link.attrs["href"])
        if any(v for v in row.values()):
            rows.append(row)
    return rows


# ------------------------------------------------------------------ fetching

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/140.0 Safari/537.36 cuse-crawl"}


def http_get(url: str, timeout: float = 20) -> dict:
    """{url, code, type, text, error}: text only for HTML, text, JSON and XML (5 MB at most);
    a file's body is never downloaded (the response is closed at its headers)."""
    import requests
    try:
        with requests.get(url, headers=UA, timeout=timeout, stream=True, allow_redirects=True) as r:
            kind = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            out = {"url": r.url, "code": r.status_code, "type": kind, "text": None, "error": ""}
            if kind and "html" not in kind and not kind.startswith("text/") and "json" not in kind and "xml" not in kind:
                return out
            body = b""
            for chunk in r.iter_content(1 << 16):
                body += chunk
                if len(body) > BODY_BYTES:
                    break
            enc = r.encoding if "charset" in (r.headers.get("Content-Type") or "").lower() else None
            if not enc:
                m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", body[:4096], re.I)
                enc = m.group(1).decode() if m else "utf-8"
            try:
                out["text"] = body.decode(enc, errors="replace")
            except LookupError:
                out["text"] = body.decode("utf-8", errors="replace")
            return out
    except requests.RequestException as e:
        return {"url": url, "code": None, "type": "", "text": None, "error": f"{type(e).__name__}: {str(e)[:160]}"}


def site(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def same(url: str) -> str:
    """The form two addresses are compared in: no fragment, no trailing slash, host lower-case."""
    u = urlparse(urldefrag(url or "")[0])
    path = u.path.rstrip("/") or ""
    return f"{u.scheme.lower()}://{(u.netloc or '').lower()}{path}" + (f"?{u.query}" if u.query else "")


class Robots:
    """robots.txt per host, fetched once. 401/403: all disallowed; other 4xx/5xx and a missing file:
    all allowed; a network failure: allowed only for addresses named by the caller (`named`)."""

    def __init__(self, get=http_get, agent: str = "cuse-crawl"):
        self.get, self.agent, self.hosts = get, agent, {}

    def _parser(self, url: str):
        u = urlparse(url)
        key = f"{u.scheme}://{u.netloc}"
        if key not in self.hosts:
            got = self.get(key + "/robots.txt")
            p = urllib.robotparser.RobotFileParser()
            code = got.get("code")
            if code in (401, 403):
                p.disallow_all = True
                state = "denied"
            elif code is None:
                state = "unreachable"
            elif code >= 400 or got.get("text") is None:
                p.allow_all = True
                state = "none"
            else:
                p.parse((got.get("text") or "").splitlines())
                state = "read"
            self.hosts[key] = (p, state)
        return self.hosts[key]

    def allowed(self, url: str, named: bool = False) -> bool:
        p, state = self._parser(url)
        if state == "unreachable":
            return named
        return p.can_fetch(self.agent, url)

    def delay(self, url: str) -> float:
        p, state = self._parser(url)
        if state != "read":
            return 0.0
        try:
            return float(p.crawl_delay(self.agent) or 0)
        except (TypeError, ValueError):
            return 0.0


class Control:
    """The person's hand on a crawl: pause, resume, stop (checked between pages)."""

    def __init__(self):
        self.stop = threading.Event()
        self.go = threading.Event()
        self.go.set()

    def pause(self, on: bool = True) -> None:
        (self.go.clear if on else self.go.set)()

    @property
    def paused(self) -> bool:
        return not self.go.is_set()


def crawl(start: str, *, max_pages: int, depth: int, same_site: bool = True, follow: str = "",
          delay: float = 1.0, seconds: float = 180, get=http_get, robots: Robots | None = None,
          on_page=None, control: Control | None = None, cancel=None, clock=time.monotonic,
          sleep=time.sleep) -> dict:
    """Breadth first from `start`. Returns {pages: [{url, depth, from, status, code, title, chars,
    ms, text, error}], robots: [{url, allowed}], queued: [url], stopped, seconds}. `status`: ok,
    empty, file, http (an error code), error, robots."""
    robots = robots or Robots(get)
    control = control or Control()
    pattern = None
    if follow:
        try:
            pattern = re.compile(follow, re.I)
        except re.error:
            pattern = re.compile(re.escape(follow), re.I)
    home = site(start)
    queue: list[tuple[str, int, str]] = [(start, 0, "")]
    seen = {same(start)}
    pages, refused = [], []
    began, last, read = clock(), None, 0
    stopped = "done"

    def report(state: str) -> None:
        if on_page:
            try:
                on_page({"pages": [{k: v for k, v in p.items() if k != "text"} for p in pages],
                         "robots": list(refused), "queued": [u for u, _, _ in queue][:200],
                         "state": state, "seconds": round(clock() - began, 1)})
            except Exception:
                pass                    # a display that fails never stops the crawl

    while queue:
        if control.stop.is_set() or (cancel is not None and cancel.is_set()):
            stopped = "person" if control.stop.is_set() else "cancelled"
            break
        while not control.go.is_set() and not control.stop.is_set():
            report("paused")
            control.go.wait(0.5)
        if control.stop.is_set():
            stopped = "person"
            break
        if clock() - began > seconds:
            stopped = "time"
            break
        if read >= max_pages:
            stopped = "cap"
            break
        url, level, parent = queue.pop(0)
        if not robots.allowed(url, named=not parent):
            refused.append({"url": url, "allowed": False})
            pages.append({"url": url, "depth": level, "from": parent, "status": "robots", "code": None,
                          "title": "", "chars": 0, "ms": 0, "text": "", "error": "robots.txt disallows it"})
            report("running")
            continue
        wait = max(delay, min(robots.delay(url), 10.0))
        if last is not None and wait > 0:
            pause = last + wait - clock()
            if pause > 0:
                sleep(pause)
        t0 = clock()
        got = get(url)
        last = clock()
        read += 1
        row = {"url": url, "depth": level, "from": parent, "code": got.get("code"), "title": "", "chars": 0,
               "ms": int((last - t0) * 1000), "text": "", "error": got.get("error") or ""}
        if got.get("error"):
            row["status"] = "error"
        elif (got.get("code") or 0) >= 400:
            row["status"] = "http"
        elif got.get("text") is None:
            row["status"] = "file"
        else:
            source = got["text"]
            final = got.get("url") or url
            if "html" in (got.get("type") or "html"):
                doc = Doc(source, final)
                row["title"] = _cell(doc.title())[:200]
                text = doc.readable()
                links = doc.links()
            else:
                text, links = source, []
            row["text"], row["chars"] = text, len(text)
            row["links"] = len(links)
            row["status"] = "ok" if len(text.strip()) >= 20 else "empty"
            if level < depth:
                for link in links:
                    href = link["url"]
                    key = same(href)
                    if key in seen or FILES.search(urlparse(href).path):
                        continue
                    if same_site and site(href) != home:
                        continue
                    if pattern and not pattern.search(href):
                        continue
                    seen.add(key)
                    queue.append((href, level + 1, url))
        pages.append(row)
        report("running")
    else:
        stopped = "done"
    result = {"pages": pages, "robots": refused, "queued": [u for u, _, _ in queue][:200], "stopped": stopped,
              "seconds": round(clock() - began, 1)}
    report("done")
    return result
