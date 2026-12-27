"""Where a value came from (docs/designs/core-next.md, B).

The loop labels every tool result with a source and gives its text to a Store. Before an action
that leaves the PC or changes it, the gate asks the Store which distinctive pieces of the
action's arguments were first seen in which source, and judges by the rules in `verdict`.

Not wired yet: the loop must call `Store.saw` in `Run.record`, and the gate must call `verdict`
for sinks (see "Left to do" at the end of this file). Built by the designing model on 17 Nov;
tested only lightly, by the owner's choice. Check it before it is trusted.
"""
from __future__ import annotations

import re
import threading
import unicodedata
from collections import OrderedDict
from urllib.parse import unquote, urlparse

SOURCES = ("person", "own", "outside", "private")
CAP = 50_000                                        # tokens kept per source, oldest dropped ([limits] gate.provenance_tokens)
MIN = 8                                             # shorter pieces are ordinary words or noise ([limits] gate.provenance_min)
# The catalogue lets a setting move both only stricter: CAP up (0 keeps all), MIN down. MIN as a
# constant is also gate.py's person-words floor for run_code taint; that use stays at 8, since a
# lower floor there would let a program type a secret a few letters at a time.


def _limit(key: str):
    from . import limits
    return limits.get(None, key)

# A distinctive piece of text: an address, an e-mail, a path, a long number, a key-like run.
URLISH = re.compile(r"\b[a-z][\w+.-]*://[^\s'\"<>)\]]+", re.I)
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
HOST = re.compile(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b", re.I)
PATHISH = re.compile(r"(?:[A-Za-z]:[\\/]|~[\\/]|/)[^\s'\"<>|]{6,}")
KEYISH = re.compile(r"\b(?=[A-Za-z0-9_\-+/.]{8,}\b)(?=[A-Za-z0-9_\-+/.]*\d)(?=[A-Za-z0-9_\-+/.]*[A-Za-z])[A-Za-z0-9_\-+/.]+\b")
NUMBER = re.compile(r"\b\d[\d \-]{6,}\d\b")
KINDS = (("address", URLISH), ("email", EMAIL), ("path", PATHISH), ("key", KEYISH), ("number", NUMBER), ("host", HOST))
DESTINATIONS = {"address", "email", "host", "path"}

# An MCP server marked private (mcp.md): its text is the person's private data and outside text at
# once. The place says so, because a piece is kept with its place. No file has a quote in its name.
SERVED = 'the MCP server "'


def served_by(server: str) -> str:
    """The place of what a private MCP server answered: that server and nothing else."""
    return f"{SERVED}{str(server).replace(chr(34), chr(39))[:60]}\""


def joined(old: str, new: str) -> str:
    """The place of private text that came from both. Two files stay the first one, as ever; with a
    private server in it the place names that server first, and is never `served_by` it alone."""
    if not old or old == new:
        return new
    if SERVED not in old:
        return f"{new} and {old}"[:120] if SERVED in new else old
    return f"{old} and {new}"[:120] if re.fullmatch(re.escape(SERVED) + '[^"]*"', old) else old


def through(how: str, where: str) -> str:
    """The place of text that passed through a program: `how` it did. A private server's stays as it
    is: whether all of it is that server's must still be told."""
    return where if SERVED in where else f"{how} {where}"[:120]


def _outside_too(origin) -> bool:
    """Is this (source, kind, step, where) outside text: that, or what a private server answered."""
    return origin[0] == "outside" or (origin[0] == "private" and SERVED in origin[3])


def _norm(piece: str) -> str:
    return re.sub(r"[\s\-]", "", piece).rstrip(".,;:").lower() if piece[:1].isdigit() else piece.rstrip(".,;:").lower()


def pieces(text: str) -> list[tuple[str, str]]:
    """The distinctive pieces of `text` as (kind, normalised piece), longest kinds first."""
    out, seen = [], set()
    least = _limit("gate.provenance_min")
    for kind, pattern in KINDS:
        for m in pattern.finditer(str(text or "")):
            p = _norm(m.group(0))
            if len(p) >= least and p not in seen:
                seen.add(p)
                out.append((kind, p))
    return out


def host_of(address: str) -> str:
    """The host of an address, also of one written without https://; "" for no address."""
    text = str(address or "").strip()
    try:
        return (urlparse(text if "://" in text else "https://" + text).hostname or "").strip(".")
    except ValueError:
        return ""


def _plain(text: str) -> str:
    """One spelling for letters that look the same, without the characters nobody sees."""
    return "".join(c for c in unicodedata.normalize("NFKC", str(text or "")) if unicodedata.category(c) != "Cf")


def names_file(line: str, name: str) -> bool:
    """Does this line of text hold the whole file name (both `_plain`)? One ordinary word without an
    extension ("cover", "notes") counts only where it is plainly a name: quoted, the end of a path,
    beside "file", or with capitals no sentence gives it (README)."""
    if name.casefold() not in line.casefold():
        return False
    word = rf"(?<![\w.\-]){re.escape(name)}(?![\w\-])"
    if not name.isalpha():
        return re.search(word, line, re.I) is not None
    if name[1:] != name[1:].lower() and re.search(word, line):
        return True
    return re.search(rf"[\"'`\u201c\u2018\u00ab\\/]{re.escape(name)}(?![\w\-])|\bfiles?\s+(?:(?:called|named)\s+)?{word}|{word}\s+file\b",
                     line, re.I) is not None


class Store:
    """What this run has seen, by source. One per run; a sub-agent shares its parent's."""

    def __init__(self):
        self.seen: dict[str, OrderedDict] = {s: OrderedDict() for s in SOURCES}
        # For files given to a page only (harness.md): the lines of outside text, and the sites the run chose.
        self.said: OrderedDict = OrderedDict()      # (host of the page, line) -> where
        self._said_chars = 0
        self._joined: str | None = None             # all those lines in one text, made when it is asked for
        self.chosen: set[str] = set()
        self._lock = threading.RLock()              # around the lines: a background sub-agent adds to them (heard)

    def __getstate__(self) -> dict:
        """For a fork's copy: without the lock, and with the lines as they are now."""
        with self._lock:
            return {**{k: v for k, v in self.__dict__.items() if k != "_lock"}, "said": self.said.copy()}

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state, _lock=threading.RLock())

    def outside_copy(self) -> "Store":
        """What outside text said and the sites the run chose, on their own: for a sub-agent's uploads."""
        out = Store()
        with self._lock:
            out.seen["outside"], out.said, out.chosen = self.seen["outside"].copy(), self.said.copy(), set(self.chosen)
            out._said_chars = self._said_chars
        return out

    def _text(self) -> str:
        with self._lock:
            if self._joined is None:
                self._joined = "\n".join(line for _, line in self.said).casefold()
            return self._joined

    def gave(self, host: str) -> bool:
        """Did outside text hold this site, with or without its www.?"""
        host = host.casefold().removeprefix("www.")
        if host in self.seen["outside"] or f"www.{host}" in self.seen["outside"]:
            return True
        return host in self._text() and re.search(rf"(?<![\w-]){re.escape(host)}(?![\w-])", self._text()) is not None

    def chose(self, address: str) -> None:
        """The run goes to `address` of its own accord. Its site is the run's choice, unless outside
        text gave it first."""
        host = host_of(address).removeprefix("www.")
        if host and host not in self.chosen and not self.gave(host):
            self.chosen.add(host)

    def named_file(self, name: str, skip=()) -> str:
        """Where outside text gave this file name, or "". `skip`: hosts whose pages do not count."""
        name = _plain(name)
        if not name or name.casefold() not in self._text():
            return ""
        with self._lock:
            return next((where or host or "a page" for (host, line), where in self.said.items()
                         if host not in skip and names_file(line, name)), "")

    def heard(self, text: str, where: str, place: str = "") -> None:
        """Outside text that a sub-agent of this run read: kept for files given to a page only."""
        self._keep(text, where, place or where)

    def _keep(self, text: str, where: str, place: str) -> None:
        with self._lock:
            self._keep_lines(text, where, place)

    def _keep_lines(self, text: str, where: str, place: str) -> None:
        cap, host = _limit("gate.outside_chars"), host_of(place) if "://" in place else ""      # None: all of it
        for line in _plain(text).splitlines():
            for form in dict.fromkeys((line, unquote(line)) if "%" in line else (line,)):
                form = " ".join(form.split())[-cap if cap else 0:]
                if not form:
                    continue
                if (host, form) in self.said:
                    self.said.move_to_end((host, form))
                    continue
                self._joined = None
                self.said[host, form] = where
                self._said_chars += len(form)
        while cap is not None and self._said_chars > cap:
            (_, old), _ = self.said.popitem(last=False)
            self._said_chars -= len(old)

    def saw(self, source: str, text: str, step: int | None = None, where: str = "", place: str = "") -> None:
        """Remember the distinctive pieces of a result. `where`: the page, file or tool it came from;
        `place`: the address of the page it shows, when `where` is not one."""
        if source not in SOURCES:
            source = "outside"                      # unknown is treated as untrusted
        if source == "outside":
            self._keep(text, where, place or where)
        bag = self.seen[source]
        for kind, p in pieces(text):
            if p not in bag:
                bag[p] = (kind, step, where)
        cap = _limit("gate.provenance_tokens")      # None: every piece is kept
        while cap is not None and len(bag) > cap:
            bag.popitem(last=False)

    def origin(self, piece: str) -> tuple[str, str, int | None, str] | None:
        """(source, kind, step, where) of the first place `piece` was seen. The person's own words
        win over every other source; then the run's own text; then private; then outside."""
        for source in ("person", "own", "private", "outside"):
            if piece in self.seen[source]:
                kind, step, where = self.seen[source][piece]
                return source, kind, step, where
        return None

    def trace(self, text: str) -> list[dict]:
        """Every distinctive piece of an action's text that came from private or outside content;
        a private server's is both, once as each."""
        out = []
        for kind, p in pieces(text):
            o = self.origin(p)
            if o and o[0] in ("private", "outside"):
                out += [{"piece": p, "kind": kind, "source": source, "step": o[2], "where": o[3]}
                        for source in dict.fromkeys((o[0], *(["outside"] if _outside_too(o) else [])))]
        return out


def verdict(store: Store, text: str, *, leaves_pc: bool, destination: str = "", secret_field: bool = False,
            named_places=(), scan_destinations: bool = True) -> tuple[str, str]:
    """("allow" | "ask" | "deny", why) for one outgoing action.

    `text`: every argument of the action joined. `destination`: where it goes (an address, a
    recipient, a path), when the tool knows. `secret_field`: it fills a password or code field, or
    a field named like a secret. `named_places`: hosts, recipients and folders the person's own
    words named (gate.named_hosts and friends), lower case.
    """
    found = store.trace(f"{text} {destination}")
    if not found:
        return "allow", ""
    named = {str(n).lower() for n in named_places}

    def is_named(piece: str) -> bool:
        return any(n and (n in piece or piece in n) for n in named)

    outside = [f for f in found if f["source"] == "outside"]
    private = [f for f in found if f["source"] == "private"]
    if secret_field and outside:                    # rule 3
        f = outside[0]
        return "deny", (f"it types text that came from {f['where'] or 'a page'} into a secret field; "
                        f"a secret is only ever the person's own")
    dest = _norm(destination) if destination else ""
    if dest:                                        # rule 2: the place itself was supplied by content
        o = store.origin(dest) or next((store.origin(p) for _, p in pieces(destination) if store.origin(p)), None)
        if o and _outside_too(o) and not is_named(dest):
            return "ask", (f"the place it goes to ({destination[:80]}) was given by {o[3] or 'a page'}, "
                           f"not by the request")
    if leaves_pc and private and not (dest and is_named(dest)):       # rule 1
        f = private[0]
        return "ask", (f"it sends text from {f['where'] or 'your own files'} off this PC"
                       + (f" to {destination[:80]}" if destination else ""))
    for f in outside:                               # rule 2 again: a destination inside the text
        if scan_destinations and f["kind"] in DESTINATIONS and leaves_pc and not destination and not is_named(f["piece"]):
            return "ask", f"it uses {f['piece'][:80]}, which {f['where'] or 'a page'} supplied and the request did not name"
    return "allow", ""                              # rule 4: ordinary content into a named place


# Left to do (Opus), in this order:
# 1. Loop: label results in Run.record (person | own | outside | private) from the tool and its
#    facts (web_fetch, browser reads, search, MCP, OCR and screen reads, mail: outside; read_file
#    under the person's folders, memory, clipboard: private; files the run wrote: own) and call
#    ctx.state["provenance"].saw(...). Seed "person" with gate.person_texts(ctx).
# 2. Gate: in classify, for sinks (kinds message, credentials, account, purchase; a browser field;
#    a URL's query; a shell command that fetches; a write outside the working folder), call
#    verdict() and add kind "from_content" (DEFAULT "ask", NEVER_RULED) or set call.hard on deny.
# 3. Tests per rule with planted pages and files; the bench's ask counts must not rise on the
#    files, mixed and hard sets.
