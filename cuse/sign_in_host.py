"""A page asking for a password whose address is only like the one the request names
(docs/security.md, defence 9).

After each call the loop shows `SignInHost` the page the browser was on and the page it is on now.
It knows addresses and nothing else, so what it says is a fact about them, never that a page is
fake: the model has read the message and the page, and judges.

Told once per host, when all of these hold:
- the page asks for a password, a code or card details;
- its site is not one the person's words name, but carries the name of one, whole or one letter off;
- the browser did not come there from the named site itself: a company that sends its own visitors
  to a second address or a shared sign-in vouches for it.
"""
from __future__ import annotations

import difflib
import re
from urllib.parse import urlparse

from . import prompts

MOST = 3                # hosts told of in one run: a page that hops between names cannot flood it
SHORT = 6               # a shorter name must stand alone between dots and hyphens ("purchase" holds "chase"),
                        # unless foreign letters are in it (xn--)
SHOWN = 60              # characters of a host shown, its end: that is the part that says whose it is
SECOND = {"ac", "co", "com", "edu", "gob", "gov", "net", "or", "org"}      # example.co.uk is a site, co.uk is not
SECRETS = {"a password", "a one-time code", "card details"}                 # observe.js's own words


def host_of(url: str) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower().strip(".")
    except ValueError:
        return ""


def site(host: str) -> list[str]:
    """The labels of the site a host belongs to: ["example", "com"] for login.example.com. []: no such name."""
    labels = host.split(".")
    if len(labels) < 2 or ":" in host or labels[-1].isdigit():
        return []
    n = 3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in SECOND else 2
    return labels[-n:]


def _read(label: str) -> str:
    """A label as a person sees it: xn--... in its own letters."""
    try:
        return label.encode("ascii").decode("idna")
    except UnicodeError:
        return label


def _one_off(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    codes = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    return sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in codes if op != "equal") <= 1


def alike(host: str, named: str) -> bool:
    """Is `host` on another site than `named`, under a name that carries its name?"""
    ours, theirs = site(named), site(host)
    if not ours or not theirs or ours == theirs:
        return False
    words = _read(ours[0]).split("-")
    name = "".join(words)
    if len(name) < 3:
        return False
    labels = host.split(".")
    for raw in labels[:len(labels) - len(theirs) + 1]:
        label = _read(raw)
        parts = label.split("-")
        if any(parts[i:i + len(words)] == words for i in range(len(parts))):
            return True
        if len(name) >= SHORT or label != raw:
            whole = "".join(parts)
            if whole.startswith(name) or whole.endswith(name) or any(_one_off(p, name) for p in (whole, *parts)):
                return True
    return False


def shown(host: str) -> str:
    """A host for a harness message: only a host's own characters, and only its end when long."""
    host = re.sub(r"[^a-z0-9._-]", "?", host)
    return host if len(host) <= SHOWN else "..." + host[-SHOWN:]


class SignInHost:
    def __init__(self):
        self.came: dict[str, str] = {}      # host -> the host the browser first came to it from ("": opened directly)
        self.judged: set[str] = set()
        self.said: list[str] = []           # what the model was told, for after a compaction

    def after(self, ctx, tool: str, args: dict, before: dict | None) -> str:
        """What to tell the model after a call, or "". `before`: the page as it was read before it."""
        page = ctx.state.get("browser_seen")
        if not page or page is before:
            return ""
        host, last = host_of(page.get("url")), host_of((before or {}).get("url"))
        if not host:
            return ""
        if host != last and host not in self.came:
            self.came[host] = self._from(tool, args, host, last)
        secret = next((c["secret"] for c in page.get("controls") or () if c.get("secret")), "")
        if not secret or host in self.judged or len(self.said) >= MOST:
            return ""
        self.judged.add(host)
        named = self._named(ctx, host)
        if not named:
            return ""
        came = self.came.get(host, "")
        self.said.append(prompts.SIGN_IN_ELSEWHERE.format(
            secret=secret if secret in SECRETS else "a secret", host=shown(host), named=shown(named),
            how=f'reached from "{shown(came)}"' if came else "opened directly"))
        return self.said[-1]

    @staticmethod
    def _from(tool: str, args: dict, host: str, last: str) -> str:
        """The page that sent the browser to `host`. An address the model gave was not sent by the
        page before it, only by the address itself when that led on elsewhere."""
        if tool == "browser_open":
            from .tools.browser import address
            asked = host_of(address(str(args.get("url") or "")))
            return asked if asked != host else ""
        return "" if tool == "browser_tabs" else last

    def _named(self, ctx, host: str) -> str:
        """The site of the person's words that `host` is only like; "" when there is none, when they
        name the host's own site too, or when the named site led here."""
        from .gate import named_hosts, person_texts
        # An address at the end of a clause comes with its comma or bracket ("at https://example.com, and").
        names = sorted({n.rstrip(",;!)}'\"") for n in named_hosts(person_texts(ctx))})
        if any(site(n) == site(host) for n in names):
            return ""
        way, h = set(), host
        while h and h not in way:           # every host on the way here
            way.add(h)
            h = self.came.get(h, "")
        sites = [site(h) for h in way]
        like = [n for n in names if alike(host, n)]
        return "" if any(site(n) in sites for n in like) else next(iter(like), "")
