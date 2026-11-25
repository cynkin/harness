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
from collections import OrderedDict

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


class Store:
    """What this run has seen, by source. One per run; a sub-agent shares its parent's."""

    def __init__(self):
        self.seen: dict[str, OrderedDict] = {s: OrderedDict() for s in SOURCES}

    def saw(self, source: str, text: str, step: int | None = None, where: str = "") -> None:
        """Remember the distinctive pieces of a result. `where`: the page, file or tool it came from."""
        if source not in SOURCES:
            source = "outside"                      # unknown is treated as untrusted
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
        """Every distinctive piece of an action's text that came from private or outside content."""
        out = []
        for kind, p in pieces(text):
            o = self.origin(p)
            if o and o[0] in ("private", "outside"):
                out.append({"piece": p, "kind": kind, "source": o[0], "step": o[2], "where": o[3]})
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
        if o and o[0] == "outside" and not is_named(dest):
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
