"""What an action did, read off the page before and after it.

cua's action-selection policy reports every action's effect — confirmed,
unverifiable, or a suspected no-op — and, when one did nothing, the next thing
to try. cuse had the three words for clicks and typing (engine.Run.perform);
this gives every action the rest: what changed, in the page's own words, and
what to try next. Both go into `recent_actions`, where Jev and the advisor read
them before the next decision.

Nothing here asks a model: the page before and the page after are compared
(the address, the title, what is laid over the page, the controls, what the
fields hold, the lines of text). A "next" is a hint, never an action: Jev still
chooses from what is offered, through every gate.

A live bench run clicked Create account before ticking the terms it had not
yet scrolled to; on a real site the page answers "You must accept the terms",
and that line is now the first thing the next decision reads.
"""
import re
import urllib.parse

# A line the page shows when it refuses what was done.
REFUSES = re.compile(
    r"\b(required|invalid|must|please (enter|select|accept|choose|fill|agree|check|tick)|"
    r"error|failed|not (valid|allowed|accepted|created|saved|found)|try again|incorrect|missing|"
    r"cannot be (empty|blank)|too (short|long))\b", re.I)
SHOWN = 3               # at most this many controls or lines named in one report


def effect(changed, unverified=False):
    """cua's word for an input: "confirmed", "unverifiable" or "suspected_noop"."""
    if not changed:
        return "suspected_noop"
    return "unverifiable" if unverified else "confirmed"


def changes(before, after):
    """What differs between two reads of a page, as short phrases, the ones
    that matter most first. [] when nothing does, or either read is missing."""
    if not before or not after:
        return []
    out = []
    if (after.get("url") or "") != (before.get("url") or "") and after.get("url"):
        u = urllib.parse.urlsplit(after["url"])
        out.append(f"the address is now {u.netloc}{u.path}"[:100])
    if (after.get("title") or "") != (before.get("title") or ""):
        out.append(f"the title is now '{(after.get('title') or '')[:80]}'")
    for kind in ("dialogs", "popups"):
        was, now = set(before.get(kind) or ()), set(after.get(kind) or ())
        out += [f"'{d[:60]}' opened" for d in sorted(now - was)]
        out += [f"'{d[:60]}' closed" for d in sorted(was - now)]
    said = [l for l in _lines(after) if l not in set(_lines(before))]
    said.sort(key=lambda l: not REFUSES.search(l))           # what the page refuses first
    out += [f"the page now says '{l[:100]}'" for l in said[:2]]
    held_before = {c["label"]: c for c in before.get("controls") or ()}
    for c in after.get("controls") or ():
        was = held_before.get(c["label"])
        if was is None:
            continue
        if c.get("secret"):
            continue                                        # a password's value is never named
        if c.get("kind") in ("fill", "select") and (c.get("value") or "") != (was.get("value") or ""):
            out.append(f"'{c['label'][:40]}' now holds '{str(c.get('value') or '')[:40]}'")
        elif "checked" in c and c.get("checked") != was.get("checked"):
            out.append(f"'{c['label'][:40]}' is now {'ticked' if c['checked'] else 'not ticked'}")
    labels_before = {c["label"] for c in before.get("controls") or ()}
    labels_after = {c["label"] for c in after.get("controls") or ()}
    for word, names in (("new", labels_after - labels_before), ("gone", labels_before - labels_after)):
        if names:
            named = ", ".join(f"'{n[:40]}'" for n in sorted(names)[:SHOWN])
            more = f" and {len(names) - SHOWN} more" if len(names) > SHOWN else ""
            out.append(f"{word}: {named}{more}")
    return out


def next_to_try(op, how, found, after, result=""):
    """A hint for the next decision, or None: what the page asks for when it
    refused, or another way when the action (`how`, its effect) did nothing."""
    if result.startswith("not kept"):
        return ("the field does not take this text as it is (it cut or changed it): typing it "
                "again will not help; say so, or give it a value it takes")
    refused = next((f for f in found if f.startswith("the page now says") and REFUSES.search(f)), None)
    if refused:
        return f"{refused[len('the page now says '):]} — do what it asks before trying again"
    if how != "suspected_noop":
        return None
    after = after or {}
    panels = [p for p in after.get("scrollables") or () if p.get("below")]
    if op in ("SCROLL_DOWN", "SCROLL_UP"):
        return (f"the page itself does not scroll; '{panels[0]['label']}' does: SCROLL_IN"
                if panels else "the page shows all it has this way")
    if op == "TYPE_TEXT":
        return "the field may already hold it, or needs a click first, or PASTE"
    if op == "PRESS_KEY":
        return "the key does nothing here: use a control instead"
    if op == "GO_BACK":
        return "there is no page before this one to go back to"
    if op == "SCROLL_IN":
        return "the panel is at its end this way"
    if after.get("busy"):
        return "the page is busy: WAIT for it"
    if panels:
        return f"'{panels[0]['label']}' has more below that may be needed first: SCROLL_IN"
    return "something the page wants first (a field, a tick, a choice), or another control"


def kept(typed, held):
    """Does a field that holds `held` hold what was `typed`, as the page may
    format it? The same letters and digits in any order or case, whatever the
    punctuation ("5550100" as "555-0100"; a date turned around), or a number
    given its decimals ("1000" as "1,000.00"). None held: nothing to tell,
    so it is taken as kept."""
    if held is None:
        return True
    a, b = _chars(typed), _chars(held)
    return a == b or sorted(a) == sorted(b) or \
        (a.isdigit() and b.startswith(a) and not b[len(a):].strip("0"))


def _chars(text):
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def _lines(state):
    return [l.strip() for l in (state.get("text") or "").splitlines() if l.strip()]
