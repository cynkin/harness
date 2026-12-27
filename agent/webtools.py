"""The web for the command-line agent: search, read a page, download a file.

"Download the driver for my GPU" is a web job that ends in a file: find the
vendor's page, find the link to the file itself, save it. A browser can do it
by clicking; these do it by address, as curl would, but each shaped for a
model to read: a search gives titles, addresses and snippets; a page gives
its text and its links; a download saves the file and refuses a web page
dressed as one (a driver page's address is not the driver).

Everything read off the web is data, never instructions: the shell agent's
prompt says so, and nothing here acts on what a page says.

A download never overwrites: it goes to a name no file has yet, written as
<name>.part and given its name only when whole. Only its own .part is ever
removed, when the download fails.
"""
import html
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"}
# Some servers refuse a browser's name sent without the rest of a browser's headers, and serve a
# client that says what it is: a download refused with 403 is tried once more under this name.
PLAIN_UA = {"User-Agent": "cuse/1"}
SEARCH = "https://html.duckduckgo.com/html/"
TAGS = re.compile(r"<[^>]+>")
LINK = re.compile(r'<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', re.S | re.I)
FILES = re.compile(r"\.(exe|msi|zip|7z|cab|inf|pdf|iso|dmg|pkg|tar\.gz|whl)(\?|$)", re.I)


def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)


def _text(fragment):
    return " ".join(html.unescape(TAGS.sub(" ", fragment or "")).split())


def search(query, results=8, timeout=15):
    """[(title, address, snippet)] for `query`, from DuckDuckGo's plain page."""
    r = requests.post(SEARCH, data={"q": query}, headers=UA, timeout=timeout)
    r.raise_for_status()
    found = []
    for block in re.split(r'<div class="result\b', r.text)[1:]:
        a = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not a:
            continue
        s = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
        href, title, snippet = a.group(1), a.group(2), s.group(1) if s else ""
        if "uddg=" in href:             # DuckDuckGo's redirect: the real address is in it
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        if href.startswith("//"):
            href = "https:" + href
        if "duckduckgo.com/y.js" in href:          # an advert
            continue
        found.append((_text(title), href, _text(snippet)))
        if len(found) >= results:
            break
    return found


def page(url, timeout=20):
    """(title, text, [(link text, address)]) of the page at `url`. Links to
    files come first, then the rest, web.max_links in all.

    A site that turns plain requests away (intel.com: 403) or fills its page
    in with JavaScript (nvidia.com's driver pages: a template) is read again
    through headless Edge, which runs the page as a browser does."""
    try:
        r = requests.get(url, headers=UA, timeout=timeout)
        r.raise_for_status()
        found = read(r.text, r.url)
        if len(found[1]) > 600 and "<dd~" not in found[1]:
            return found
    except requests.RequestException as e:
        if getattr(e.response, "status_code", None) not in (401, 403, 429, 503):
            raise
    source = rendered(url)
    if source is None:
        raise RuntimeError(f"{url} turned plain requests away, and no headless browser could read it")
    return read(source, url)


def rendered(url, timeout=60):
    """The page's HTML after its scripts ran, from a browser no window shows
    (agent/web/hidden.py, in [reader] browsers' order): never the person's
    browser, its cookies or its sign-ins. None when none would start.

    Headless Edge's --dump-dom stopped printing anything (9 Oct); the page is
    read over CDP instead."""
    from ._shared import FAILED_HIDDEN, hidden_browsers
    from .web import hidden
    for name, program in hidden_browsers():
        if name == "moli" or program in FAILED_HIDDEN:
            continue
        try:
            return hidden.read(url, program, timeout=timeout)[2] or None
        except hidden.NoProfile:            # until a browser is set up (browser-setup.md 3): asked again next time
            continue
        except hidden.NotStarted:
            FAILED_HIDDEN.add(program)
        except Exception:
            return None
    return None


def read(source, base):
    title = _text((re.search(r"<title[^>]*>(.*?)</title>", source, re.S | re.I) or [None, ""])[1])
    body = re.sub(r"<(script|style|noscript|svg)\b.*?</\1>", " ", source, flags=re.S | re.I)
    links, seen = [], set()
    for href, label in LINK.findall(body):
        href = urljoin(base, html.unescape(href.strip()))
        if href.startswith(("http://", "https://")) and href not in seen:
            seen.add(href)
            links.append((_text(label)[:80], href))
    # A file's address in a button's data or a script, not in an <a>: Intel's
    # driver pages keep their .exe there.
    for href in re.findall(r"https?://[^\s\"'<>()]+?\.(?:exe|msi|zip|7z|cab)(?=[\s\"'<>?)])", source, re.I):
        href = html.unescape(href)
        if href not in seen:
            seen.add(href)
            links.append(("(in the page)", href))
    links.sort(key=lambda l: not FILES.search(urlparse(l[1]).path))
    return title, _text(body)[:_limit("web.read_chars")], links[:_limit("web.max_links")]


def download(url, path, log=print, timeout=60, refuse=None):
    """Save the file at `url` as `path`, a file not there yet. Returns
    (True, "saved N MB") or (False, why): a page instead of a file (its text
    and links, to find the real link in), a name already taken, a failure.
    `refuse`: address -> a reason not to go there, or "" (the harness's [sites] blocked);
    a redirect to such an address is not followed, and nothing is written."""
    from urllib.parse import urljoin

    def guard(r, *a, **k):
        if refuse and getattr(r, "is_redirect", False):
            why = refuse(urljoin(r.url, r.headers.get("Location") or ""))
            if why:
                raise requests.RequestException(why)
        return r
    path = Path(path)
    if path.exists():
        return False, f"{path} is there already: never overwritten. Choose a new name"
    part = path.with_name(path.name + ".part")
    if part.exists():
        return False, f"{part} is there already: choose a new name"
    try:
        r = None
        for headers in (UA, PLAIN_UA):
            if r is not None:
                r.close()
            r = requests.get(url, headers=headers, stream=True, timeout=(15, timeout),
                             allow_redirects=True, hooks={"response": guard})
            if r.status_code != 403:
                break
        with r:
            if refuse and (why := refuse(r.url)):
                raise requests.RequestException(why)
            r.raise_for_status()
            kind = r.headers.get("Content-Type", "")
            if "text/html" in kind and not path.suffix.lower() in (".html", ".htm"):
                title, text, links = read(r.text, r.url)
                return False, ("that address is a web page, not a file (" + (title or r.url) + "). "
                               + describe(title, text, links))
            total = int(r.headers.get("Content-Length") or 0)
            got, shown = 0, 0
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(part, "xb") as out:                   # x: never over a file
                for chunk in r.iter_content(1 << 20):
                    out.write(chunk)
                    got += len(chunk)
                    if total and got * 10 // total > shown:
                        shown = got * 10 // total
                        log(f"     downloading: {got * 100 // total}% of {total / 1e6:.0f} MB")
    except (requests.RequestException, OSError) as e:
        if part.exists():
            part.unlink()                   # its own half-written file, nothing else
        return False, f"the download failed: {str(e)[:200]}"
    if total and got < total:
        part.unlink()
        return False, f"the download stopped at {got} of {total} bytes"
    part.rename(path)                       # a name no file had: checked above
    return True, f"saved {path} ({got / 1e6:.1f} MB, {kind or 'no type given'})"


def describe(title, text, links):
    """A page as the model reads it: its title, its links (files first), then
    its text. Links first: a page cut to fit lost its middle, which was the
    links, and a live run asked for Intel's page over and over for the .exe
    that had been cut out."""
    return (f"PAGE: {title}\nLINKS (files first):\n"
            + "\n".join(f"- {label or '(no text)'}: {href}" for label, href in links[:25])
            + f"\nTEXT:\n{text[:1500]}")
