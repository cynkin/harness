"""A question about a named page, answered without taking over the screen.

moli's invisible reader, and Agent-Reach's Jina Reader: "how many stars does
github.com/x/y have?" needs no browser window, no mouse and no keyboard. The
page is fetched as text, the advisor reads the answer off it (advisor.answer,
every number checked against the text), and the run is over before anything
opened. Anything else, or a page that does not give the answer, runs as
always.

Only a goal that names one page and, as the goal sorter (a model) judges it,
only asks to be told what public pages show: nothing done, no file, nothing
of the person's ("my orders" needs their signed-in browser, which this reader
never is).

Agent-Reach's channels come first, where a site has something better than its
page: a YouTube video's captions (what the video says, which its page does
not show), a GitHub repo, issue or pull request from GitHub's API (exact
counts, not "116k"), and a feed's items. Then the page's own site; a page that
is built by its scripts comes back nearly empty, and Jina Reader (r.jina.ai)
renders it, seeing the address the goal names and never anything else.

A long text (a talk's captions, a long page) is more than the advisor reads at
once. The parts that share the most words with the goal are kept, in their
order (relevant()): retrieval, the smallest kind.

    CUSE_READER=off       never read this way
    CUSE_READER=direct    never Jina Reader
    GITHUB_TOKEN          GitHub's API with this token: more than 60 reads an hour
"""
import html
import os
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlparse

import requests

from . import advisor, policy

JINA = "https://r.jina.ai/"
URL = re.compile(r"\bhttps?://[^\s\"'<>]+|(?<![@\w.-])(?:[a-z0-9-]+\.)+(?:com|org|net|io|ai|co|dev|edu|gov"
                 r"|uk|in|de|app|me|be|tv)(?:/[^\s\"'<>]*)?", re.I)
ENOUGH = 400            # characters of text below which a page was built by its scripts
BUDGET = 6000           # characters the advisor reads at once (advisor.answer)
PART = 600              # characters in one part of a long text, for relevant()
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140 Safari/537.36"
COMMON = set("""a an the of on in at to for from by with and or is are was were be it its this that
what which who when where how many much does do did about tell me find look up check number list
give show say says said video page site repo latest top""".split())


def _address(found):
    """An address as the goal writes it, without the sentence's last marks: a
    ")" stays when it closes one the address opened (Wikipedia's
    Python_(programming_language) lost it, and the page did not exist)."""
    found = found.rstrip(".,;:!?")
    while found.endswith(")") and found.count(")") > found.count("("):
        found = found[:-1].rstrip(".,;:!?")
    return found


def reads_only(goal):
    """The one page `goal` asks a question about, as a URL, or None when the
    goal asks for more than reading one page.

    Whether it only reads is the goal sorter's to say (a model, once per goal:
    planner.sort_goal), not words: until 9 Oct a list of verbs, "my" and file
    endings decided it (issue 46). Which page is found in the goal's words: an
    address is a fact, not a judgement."""
    if os.getenv("CUSE_READER", "").lower() == "off":
        return None
    pages = {_address(u) for u in URL.findall(goal)}
    if not pages:
        return None                 # no page named: nothing to ask the model about
    from .planner import sort_goal
    sorted_ = sort_goal(goal)
    if not (sorted_["asks"] and sorted_.get("only_reads")) or sorted_["answer_from"] == "person":
        return None
    # A video's id is case-sensitive: only the site's name is compared as lower case.
    full = {p if p.lower().startswith(("http://", "https://")) else "https://" + p for p in pages}
    if len({urlparse(u).netloc.lower().removeprefix("www.") for u in full}) != 1 or \
            len({u.lower() for u in full}) != 1:
        return None
    return full.pop()


def read(goal, timeout=10):
    """(answer, text, source) for a read-only `goal`, or None: the answer is
    advisor.answer's, checked against the text it was read from."""
    url = reads_only(goal)
    if url is None or advisor.name() is None:
        return None
    from .planner import sort_goal
    if sort_goal(goal).get("rows"):
        # A list asked for whole ("every book on ..."): scraped, every item,
        # rather than answered from as much text as fits (agent/scraper.py).
        from . import scraper
        found = scraper.hidden(url, goal, goal, log=lambda *_: None)
        if found:
            columns, rows, how = found
            return scraper.as_lines(columns, rows), scraper.as_csv(columns, rows), f"a hidden browser, {how}"
    for source, fetch, least in sources(url):
        text = fetch(url, timeout)
        if len(text) < least:
            continue
        found = advisor.answer(goal, [relevant(text, goal)], asks=True)
        if found and gives_it(found, goal, text):
            return found, text, source
    if "crawl" in settings()["sources"]:
        # Not on the page named: the rest of its site, link by link (agent/crawler.py).
        from . import crawler
        return crawler.find(url, goal, log=lambda *_: None)
    return None


def gives_it(found, goal, text):
    """Is `found` the answer, and not a sentence saying the page lacks it ("The
    text does not state what language ... is written in", kept as the answer
    when GitHub's API was out of requests, live 9 Oct)? planner.is_it's look."""
    from .planner import is_it
    return is_it(found, goal, text)


def settings():
    """policy.toml [reader]: the order the sources are tried in, and the hidden
    browsers, first found first used."""
    return {"sources": ["api", "site", "hidden", "jina", "crawl"], "browsers": ["moli", "edge", "chrome"],
            "moli": "", **(policy.POLICY.get("reader") or {})}


def sources(url):
    """(source, fetch, least text) to try for `url`, in [reader] sources' order.

    api:    a site's own channel (YouTube captions, GitHub's API)
    site:   the page as the site sends it
    hidden: the page after its scripts ran, in a browser no one sees (moli's
            invisible reader, or headless Edge with a profile of its own)
    jina:   Jina Reader renders it on its own servers (it sees the address)
    """
    host = urlparse(url).netloc.lower().removeprefix("www.").removeprefix("m.")
    named = {"api": [], "site": [("the site", _direct, ENOUGH)],
             "hidden": [("a hidden browser", hidden, ENOUGH)], "jina": [("Jina Reader", _jina, ENOUGH)]}
    if host in ("youtube.com", "youtu.be") and video_id(url):
        named["api"].append(("YouTube's captions", youtube, 1))
    if host == "github.com" and github_api_path(url):
        named["api"].append(("GitHub's API", github, 1))
    order = [s for s in settings()["sources"] if s in named]
    if os.getenv("CUSE_READER", "").lower() == "direct":
        order = [s for s in order if s != "jina"]
    return [source for name in order for source in named[name]]


def hidden_browsers():
    """[(name, program)] of the hidden browsers in [reader] browsers that are
    here, in that order: moli from [reader] moli or the PATH; Edge and Chrome
    where Windows says they are installed."""
    import shutil
    from . import surface
    found = []
    for name in settings()["browsers"]:
        program = (settings()["moli"] or shutil.which("moli")) if name == "moli" else surface.browser_exe(name)
        if program and not os.path.isabs(program):     # a path in policy.toml: from the repository
            program = str(policy.path().parent / program)
        if program and os.path.exists(program):
            found.append((name, program))
    return found


_failed = set()                 # programs that would not start hidden, this process


def hidden(url, timeout):
    """The page's text after its scripts ran, in a browser no window shows:
    never the person's browser, its cookies or its sign-ins. Each browser of
    [reader] browsers is tried until one starts. "" with none. (Edge seemed not
    to start headless on 9 Oct: it hands itself to a second process and exits,
    and that copy was left running; web/hidden.py waits for it since 15 Oct.)"""
    import subprocess
    from .web import hidden as hidden_web
    for name, program in hidden_browsers():
        if program in _failed:
            continue
        if name == "moli":
            try:
                out = subprocess.run([program, "fetch", "--dump", "markdown", url], capture_output=True,
                                     timeout=timeout * 3, creationflags=hidden_web.NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                _failed.add(program)
                continue
            # Its markdown's links kept as their words only: a Wikipedia page's
            # addresses and menus filled the 20000 characters before the article.
            text = out.stdout.decode("utf-8", errors="replace")
            text = re.sub(r"!?\[([^\]]*)\]\([^)\s]*(?:\s+\"[^\"]*\")?\)", r"\1", text)
            return re.sub(r"\n\s*\n+", "\n", text)[:20000]
        try:
            title, text, _ = hidden_web.read(url, program, timeout=timeout * 3)
        except hidden_web.NotStarted:
            _failed.add(program)
            continue
        except Exception:
            return ""               # it started, and the page never loaded
        return f"{title}\n{text}"[:20000] if text.strip() else ""
    return ""


def relevant(text, goal, budget=BUDGET):
    """`text` cut to `budget` characters: its first part (a title, what it is),
    then the parts that share the most of the goal's words, all in their order.
    A goal with no words of its own ("summarise this video") gets parts spread
    evenly through the text."""
    if len(text) <= budget:
        return text
    parts, part = [], ""
    for line in text.split("\n"):
        if part and len(part) + len(line) > PART:
            parts.append(part)
            part = ""
        part += line + "\n"
    parts.append(part)
    words = {w for w in re.findall(r"[a-z0-9]{3,}", goal.lower()) if w not in COMMON} - \
        set(re.findall(r"[a-z0-9]+", " ".join(URL.findall(goal)).lower()))
    fits = max(1, budget // PART - 1)
    scores = [len(words & set(re.findall(r"[a-z0-9]{3,}", p.lower()))) for p in parts[1:]]
    if any(scores):
        picked = sorted(sorted(range(len(scores)), key=lambda i: -scores[i])[:fits])
    else:
        picked = sorted({round(i * (len(scores) - 1) / max(1, fits - 1)) for i in range(fits)})
    return (parts[0] + "".join("…\n" + parts[i + 1] for i in picked))[:budget]


# ------------------------------------------------------------------ channels

def video_id(url):
    u = urlparse(url)
    if u.netloc.lower().endswith("youtu.be"):
        return u.path.strip("/").split("/")[0] or None
    if u.path.startswith(("/shorts/", "/live/", "/embed/")):
        return u.path.split("/")[2] or None
    return (parse_qs(u.query).get("v") or [None])[0]


def youtube(url, timeout):
    """A video's title, channel, length, views and captions, one line a caption,
    with the time it is said. YouTube's Android player gives caption files that
    need no sign-in; the web page's ones come back empty."""
    vid = video_id(url)
    try:
        r = requests.post("https://www.youtube.com/youtubei/v1/player", timeout=timeout, json={
            "context": {"client": {"clientName": "ANDROID", "clientVersion": "20.10.38", "hl": "en"}},
            "videoId": vid})
        r.raise_for_status()
        player = r.json()
        about = player.get("videoDetails") or {}
        tracks = player.get("captions", {}).get("playerCaptionsTracklistRenderer", {}) \
            .get("captionTracks") or []
        # Written captions over automatic ones, English over the rest.
        tracks.sort(key=lambda t: (not t.get("languageCode", "").startswith("en"),
                                   t.get("kind") == "asr"))
        captions = requests.get(tracks[0]["baseUrl"], timeout=timeout).text if tracks else ""
    except (requests.RequestException, ValueError, KeyError):
        return ""
    if not about:
        return ""
    lines = [f"Video: {about.get('title', '')}", f"Channel: {about.get('author', '')}",
             f"Length: {_clock(int(about.get('lengthSeconds') or 0))}",
             f"Views: {int(about.get('viewCount') or 0):,}"]
    if about.get("shortDescription"):
        lines.append("Description: " + about["shortDescription"][:1500])
    said = re.findall(r'<p t="(\d+)"[^>]*>(.*?)</p>', captions, re.S)
    if said:
        lines.append("Captions:")
        lines += [f"[{_clock(int(t) // 1000)}] {_words(s)}" for t, s in said if _words(s)]
    else:
        lines.append("Captions: none")
    return "\n".join(lines)


def _clock(seconds):
    h, m, s = seconds // 3600, seconds // 60 % 60, seconds % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def _words(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def github_api_path(url):
    """The API's path for a repo, an issue, a pull request or the releases, or None."""
    parts = [p for p in urlparse(url).path.split("/") if p]
    if len(parts) == 2:
        return f"repos/{parts[0]}/{parts[1].removesuffix('.git')}"
    if len(parts) == 4 and parts[2] in ("issues", "pull") and parts[3].isdigit():
        return f"repos/{parts[0]}/{parts[1]}/issues/{parts[3]}"
    if len(parts) == 3 and parts[2] == "releases":
        return f"repos/{parts[0]}/{parts[1]}/releases"
    return None


def github(url, timeout):
    """What GitHub's API says of a repo, an issue or pull request, or the
    releases, as "name: value" lines."""
    path = github_api_path(url)
    headers = {"Accept": "application/vnd.github+json"}
    if os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"

    def get(p):
        r = requests.get("https://api.github.com/" + p, timeout=timeout, headers=headers)
        return r.json() if r.ok else None
    try:
        data = get(path)
        if data is None:
            return ""
        if path.endswith("/releases"):
            return "\n".join(f"Release {x.get('name') or x['tag_name']} (tag {x['tag_name']}), "
                             f"published {x.get('published_at', '')[:10]}"
                             f"{', a pre-release' if x.get('prerelease') else ''}" for x in data[:20])
        if "/issues/" in path:
            kind = "Pull request" if data.get("pull_request") else "Issue"
            return "\n".join([f"{kind} #{data['number']}: {data['title']}",
                              f"State: {data['state']}", f"Opened by: {data['user']['login']}",
                              f"Opened: {data['created_at'][:10]}", f"Comments: {data['comments']}",
                              "Labels: " + ", ".join(l["name"] for l in data.get("labels") or []),
                              (data.get("body") or "")[:4000]])
        release = get(path + "/releases/latest") or {}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return ""
    lines = [f"Repository: {data['full_name']}", f"Description: {data.get('description') or ''}",
             f"Stars: {data['stargazers_count']:,}", f"Forks: {data['forks_count']:,}",
             f"Watchers: {data.get('subscribers_count', 0):,}",
             f"Open issues and pull requests: {data['open_issues_count']:,}",
             f"Language: {data.get('language') or ''}",
             f"License: {(data.get('license') or {}).get('name', 'none')}",
             f"Created: {data['created_at'][:10]}", f"Last push: {data['pushed_at'][:10]}",
             f"Topics: {', '.join(data.get('topics') or [])}"]
    if data.get("homepage"):
        lines.append(f"Homepage: {data['homepage']}")
    if release:
        lines.append(f"Latest release: {release.get('name') or release.get('tag_name')} "
                     f"(tag {release.get('tag_name')}), published {release.get('published_at', '')[:10]}")
    return "\n".join(lines)


def feed(xml):
    """An RSS or Atom feed's items as lines, newest first as the feed has them;
    "" when `xml` is not a feed."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return ""
    tag = root.tag.split("}")[-1]
    if tag not in ("rss", "feed", "RDF"):
        return ""

    def child(e, name):
        return next((c for c in e if c.tag.split("}")[-1] == name), None)

    def value(e, *names):
        for n in names:
            c = child(e, n)
            if c is not None:
                return (c.text or c.get("href") or "").strip()
        return ""
    channel = child(root, "channel") if tag == "rss" else root
    items = [e for e in root.iter() if e.tag.split("}")[-1] in ("item", "entry")]
    lines = [f"Feed: {value(channel, 'title')}"] if channel is not None else []
    for n, e in enumerate(items[:50], 1):
        when = value(e, "pubDate", "published", "updated", "date")
        about = _words(value(e, "description", "summary"))[:300]
        lines.append(f"{n}. {value(e, 'title')}" + (f" ({when})" if when else "") +
                     f" {value(e, 'link')}" + (f"\n   {about}" if about else ""))
    return "\n".join(lines)


def _direct(url, timeout):
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": AGENT})
        r.raise_for_status()
    except requests.RequestException:
        return ""
    kind = r.headers.get("content-type", "html")
    if "xml" in kind or r.text.lstrip().startswith("<?xml"):
        if items := feed(r.content):
            return items
    if "html" not in kind:
        return r.text[:20000] if kind.startswith("text/") else ""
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
