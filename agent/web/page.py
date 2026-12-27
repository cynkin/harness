"""One browser tab: observe it, act on it, wait for it to settle.

Everything goes through the page's own DOM over CDP. A control is addressed by
the id observe.js gave its node, never by coordinates the model chose and never
by a selector: the model picks a row from a table, and the row is the node.
"""
import base64
import contextlib
import hashlib
import json
import re
import time
from pathlib import Path

from .. import timing
from ..native import stop
from .cdp import CDPError, DialogOpen


def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)


# A cross-origin frame (an advert) that takes longer than browser.frame_timeout is left out
# of the page, not waited on: bing.com's froze a live run for 15 s, then crashed it.
OBSERVE = Path(__file__).with_name("observe.js").read_text(encoding="utf-8")

# `$` in every script below. A form has its fields as members and a document its named forms and images, before the
# DOM's own: with a field named "closest", form.closest is that field (open issue 96). $(e) is what to read a member
# of e from: e itself, or for those two a stand-in that asks the prototype, as for any other element. It is only for
# `$(e).member`: e, not the stand-in, is what is compared, kept, or given to a function. The page's objects are not changed.
MEMBERS = """(() => {
  const nodeName = Object.getOwnPropertyDescriptor(Node.prototype, 'nodeName').get;
  const own = {
    get(e, key) {
      const v = Reflect.get(Object.getPrototypeOf(e), key, e);
      return typeof v === 'function' ? (...args) => Reflect.apply(v, e, args) : v;
    },
    set: (e, key, value) => Reflect.set(Object.getPrototypeOf(e), key, value, e),
  };
  return e => {
    const name = e && nodeName.call(e);
    return name === 'FORM' || name === '#document' || name === 'form' ? new Proxy(e, own) : e;
  };
})()"""


def script(source):
    """`source`, a function to run in a page, with `$` in its reach."""
    return f"(($) => {source})({MEMBERS})"


# The mutation counter settle() watches, installed on a document observe.js has
# not read yet (a page just navigated to).
WATCH = """(() => {
  const c = window.__cuse ||= {ids: new WeakMap(), nodes: new Map(), next: 1, mutations: 0};
  if (!c.watching) {
    new MutationObserver(() => { c.mutations++; }).observe(document, {
      subtree: true, childList: true, attributes: true, characterData: true});
    c.watching = true;
  }
  return c.mutations;
})()"""

PULSE = "[$(document).readyState, window.__cuse && window.__cuse.watching ? window.__cuse.mutations : -1]"

# Checks, then prepares, one input on one observed node. Run immediately before
# the input itself, so what it checks is what the input meets:
#   * the node is the one observed, unchanged (JEV's freshness guard)
#   * it is scrolled into view — choosing a control below the fold is enough
#   * a hit at its centre reaches it, or it is covered, and by what
# A native select and a date field are set through the DOM: a select's popup is
# drawn by the browser outside the page, and typing into a date field's
# segments depends on the locale.
ACT = """(a => {
  const c = window.__cuse, e = c && c.nodes.get(a.id);
  if (!e || !$(e).isConnected) return {ok: false, why: 'gone'};
  if (c.guard(e) !== a.guard) return {ok: false, why: 'changed'};
  if ($(e).matches(':disabled') || !c.shown(e)) return {ok: false, why: 'disabled or hidden'};
  $(e).scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
  // Where it can be hit: its centre, or another part when something small
  // lies over the middle (observe's paint-order sampling).
  const r = c.rectOf(e), [ok, hit, at] = c.reachable(e, r);
  if (!ok) return {ok: false, why: 'covered', by: hit ? c.coverName(hit) : 'something in front of it'};
  const x = r.x + r.width * at[0], y = r.y + r.height * at[1];
  const fire = () => {
    $(e).dispatchEvent(new Event('input', {bubbles: true}));
    $(e).dispatchEvent(new Event('change', {bubbles: true}));
  };
  if (a.kind === 'select') {
    const o = [...e.options].find(o => o.value === a.value && !o.disabled);
    if (!o) return {ok: false, why: 'no such option'};
    e.value = a.value;
    fire();
    return {ok: true, value: o.label};
  }
  if (a.kind === 'fill' && a.set) {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, a.text);
    fire();
    return e.value === a.text ? {ok: true, value: e.value}
                              : {ok: false, why: 'the field did not accept ' + JSON.stringify(a.text)};
  }
  return {ok: true, x, y};
})"""

FILL_MANY = """(items => items.map(a => {
  const c = window.__cuse, e = c && c.nodes.get(a.id);
  if (!e || !$(e).isConnected) return {ok: false, why: 'gone'};
  if (c.guard(e) !== a.guard) return {ok: false, why: 'changed'};
  if ($(e).matches(':disabled') || !c.shown(e)) return {ok: false, why: 'disabled or hidden'};
  const proto = $(e).tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
              : $(e).tagName === 'INPUT' ? HTMLInputElement.prototype : null;
  if (!proto) return {ok: false, why: 'not a plain field'};
  $(e).scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
  e.focus();
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(e, a.text);
  e.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertText', data: a.text}));
  e.dispatchEvent(new Event('change', {bubbles: true}));
  e.blur();
  return {ok: true, value: e.value};
}))"""

GESTURE = """(a => {
  const c = window.__cuse, e = c && c.nodes.get(a.id);
  if (!e || !$(e).isConnected) return {ok: false, why: 'gone'};
  if (c.guard(e) !== a.guard) return {ok: false, why: 'changed'};
  if (!c.shown(e)) return {ok: false, why: 'disabled or hidden'};
  const point = n => { const r = c.rectOf(n); return [r.x + r.width / 2, r.y + r.height / 2]; };
  $(e).scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
  const r = c.rectOf(e), [ok, hit, at] = c.reachable(e, r);
  if (!ok) return {ok: false, why: 'covered', by: hit ? c.coverName(hit) : 'something in front of it'};
  const x = r.x + r.width * at[0], y = r.y + r.height * at[1];
  if (a.how !== 'drag') return {ok: true, x, y};  // and right, triple, ctrl and shift
  const t = c.nodes.get(a.to.id);
  if (!t || !$(t).isConnected) return {ok: false, why: 'the place to drop it on is gone'};
  if (c.guard(t) !== a.to.guard) return {ok: false, why: 'the place to drop it on changed'};
  const [x2, y2] = point(t);
  if (y2 < 0 || y2 > innerHeight || x2 < 0 || x2 > innerWidth)
    return {ok: false, why: 'it and the place to drop it on are not on the screen together'};
  if (!$(e).draggable) return {ok: true, x, y, x2, y2};
  // The browser's own drag and drop: a mouse sent over CDP does not start it,
  // so its events are fired here, with one DataTransfer as a person's drag has.
  const data = new DataTransfer();
  const fire = (n, type, px, py) => $(n).dispatchEvent(new DragEvent(type,
    {bubbles: true, cancelable: true, dataTransfer: data, clientX: px, clientY: py}));
  fire(e, 'dragstart', x, y);
  fire(t, 'dragenter', x2, y2);
  fire(t, 'dragover', x2, y2);
  fire(t, 'drop', x2, y2);
  fire(e, 'dragend', x2, y2);
  return {ok: true, dropped: true};
})"""

VALUE = """(id => { const e = window.__cuse && window.__cuse.nodes.get(id);
  return e ? ($(e).isContentEditable ? $(e).innerText : $(e).value) : null; })"""

# Everything either surface runs in a page, by name, each a function of one
# argument. A CDP Page evaluates them (Page.run); the extension ships them as
# page.js (tab.content_script), so both read a page with the same code.
SCRIPTS = {
    "observe": f"(() => (\n{OBSERVE}\n))",
    "pulse": f"(() => {PULSE})",
    "watch": f"(() => {WATCH})",
    "act": ACT,
    "fill_many": FILL_MANY,
    # A double-click, a hover or a drag: checked like ACT, the drop target too.
    "gesture": GESTURE,
    "value": VALUE,
    # Where a control is, for the corners on screen (agent/panel/edge.py):
    # scrolled to the middle first, as ACT then finds it.
    "box": """(id => { const c = window.__cuse, e = c && c.nodes.get(id);
      if (!e || !$(e).isConnected || !c.shown(e)) return null;
      $(e).scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
      const r = c.rectOf(e); return [r.x, r.y, r.width, r.height]; })""",
    "uploaded": """(id => { const e = window.__cuse && window.__cuse.nodes.get(id);
      return e ? [...e.files].map(f => f.name) : null; })""",
    "scroll": "(d => { const s = (d === 'down' || d === 'right') ? 1 : -1; "
              "if (d === 'left' || d === 'right') scrollBy(s * innerWidth * 0.8, 0); "
              "else scrollBy(0, s * innerHeight * 0.8); return true; })",
    "loaded": "(() => location.href !== 'about:blank' && $(document).readyState)",
    "href": "(() => location.href)",
    "title": "(() => $(document).title)",
    # The whole of it, for a reader (hidden.read).
    "html": "(() => $(document).documentElement.outerHTML)",
    "whole_text": "(() => $(document).body ? $(document).body.innerText : '')",
    # What one CSS pixel is on screen: agent/web/tab.py turns a control's
    # centre into the point a real click goes to.
    "viewport": "(() => [innerWidth, innerHeight, devicePixelRatio])",
    # The browser's Back, and opening an address in this tab. Left to a timer,
    # so the call returns before the document it runs in goes away.
    "back": "(() => { if (history.length < 2) return false; setTimeout(() => history.back(), 0); return true; })",
    "navigate": "(u => { setTimeout(() => location.assign(u), 0); return true; })",
    # SCROLL_IN: one panel scrolled by most of its height. True if it moved.
    "scroll_in": "(([id, way]) => { const n = window.__cuse && window.__cuse.nodes.get(id), e = $(n); "
                 "if (!e || !e.isConnected) return false; const before = e.scrollTop, left = e.scrollLeft; "
                 "if (way === 'end') e.scrollTop = e.scrollHeight; "
                 "else if (way === 'left' || way === 'right') "
                 "e.scrollBy({left: (way === 'right' ? 1 : -1) * e.clientWidth * 0.8, behavior: 'instant'}); "
                 "else e.scrollBy({top: (way === 'down' ? 1 : -1) * e.clientHeight * 0.8, behavior: 'instant'}); "
                 # A page in the background fires 'scroll' only when it next
                 # draws: the terms fixture's "I accept" waited on it. Now, as
                 # a person's scroll has it.
                 "const moved = e.scrollTop !== before || e.scrollLeft !== left; "
                 "if (moved) e.dispatchEvent(new Event('scroll')); "
                 "return moved; })",
    # Is something of the page's own over this point, in front of a frame there?
    "covers_frame": "(([x, y]) => { const h = $(document).elementFromPoint(x, y); return !h || $(h).tagName !== 'IFRAME'; })",
    # Which phrases the page holds anywhere.
    "holds": """(ps => { const t = ($(document).body.innerText || '').toLowerCase();
      return ps.filter(p => t.includes(p.toLowerCase())); })""",
}
SCRIPTS = {name: script(source) for name, source in SCRIPTS.items()}

# Where a control is about to be used, for the pointer (pointer.js): checked and scrolled
# exactly as ACT and GESTURE check and scroll it, so a run reads the same page with the
# pointer on or off. Nothing is dispatched.
AIM = script("""(a => { const c = window.__cuse, e = c && c.nodes.get(a.id);
  if (!e || !$(e).isConnected || c.guard(e) !== a.guard) return null;
  if ((!a.gesture && $(e).matches(':disabled')) || !c.shown(e)) return null;
  $(e).scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
  const r = c.rectOf(e); return [r.x + r.width / 2, r.y + r.height / 2]; })""")

# The browser pointer (docs/designs/live-view.md, B): display only, in a world of its own.
POINTER = f"""(($) => {{
{Path(__file__).with_name("pointer.js").read_text(encoding="utf-8")}
}})({MEMBERS});"""
POINTER_WORLD = "cuse-pointer"
POINTER_GLIDE = {"on": 0.25, "fast": 0.08}      # seconds the pointer glides before the input


KEYS = {"Enter": ("Enter", 13, "\r"), "Escape": ("Escape", 27, None)}

# A key as agent/keys.py names it -> (key, code, Windows key code), for CDP.
NAMED_KEYS = {"enter": ("Enter", "Enter", 13), "esc": ("Escape", "Escape", 27),
              "tab": ("Tab", "Tab", 9), "space": (" ", "Space", 32),
              "backspace": ("Backspace", "Backspace", 8), "delete": ("Delete", "Delete", 46),
              "insert": ("Insert", "Insert", 45), "home": ("Home", "Home", 36),
              "end": ("End", "End", 35), "pageup": ("PageUp", "PageUp", 33),
              "pagedown": ("PageDown", "PageDown", 34), "left": ("ArrowLeft", "ArrowLeft", 37),
              "up": ("ArrowUp", "ArrowUp", 38), "right": ("ArrowRight", "ArrowRight", 39),
              "down": ("ArrowDown", "ArrowDown", 40)}
MODIFIER_BITS = {"alt": 1, "ctrl": 2, "shift": 8}


def cdp_key(name):
    """(key, code, Windows key code) for one key: "down", "s", "f5"."""
    if name in NAMED_KEYS:
        return NAMED_KEYS[name]
    if re.fullmatch(r"f\d{1,2}", name):
        return name.upper(), name.upper(), 111 + int(name[1:])
    if re.fullmatch(r"[a-z]", name):
        return name, f"Key{name.upper()}", ord(name.upper())
    if re.fullmatch(r"[0-9]", name):
        return name, f"Digit{name}", ord(name)
    raise ValueError(f"no such key: {name}")


class PageChanged(RuntimeError):
    """The document went away under a call: a navigation, or a reload."""


# A frame from another site numbers its controls from 1, as the page does. In a read, the ids of the
# n-th such frame start at n times this, so an id names one control over the page and all its frames.
FRAME_IDS = 100_000


def own_id(control):
    """The control's id in its own document: what a script run there knows it by."""
    return control.get("own_id", control["id"])


def fingerprint(state):
    """The page's meaning, not its pixels: what a change of state looks like.

    Judging change by pixels missed a small green "Saved" line in the indexed
    arm, and the model then clicked Cancel on a correct save (03-results.md).
    """
    content = {k: state[k] for k in ("url", "title", "text")}
    content["controls"] = [{k: v for k, v in c.items() if k != "guard"} for c in state["controls"]]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


class Dom:
    """What any surface that runs SCRIPTS in a page shares: reading it, and
    waiting for it to settle. A subclass supplies run() and its own input."""

    def run(self, fn, arg=None):
        """SCRIPTS[fn](arg) in the page. Raises PageChanged when the document went away."""
        raise NotImplementedError

    def back(self):
        """The browser's Back (browser-use's go_back). False when this tab has
        no page before this one."""
        marked = self._mark_document()
        try:
            went = self.run("back")
        except PageChanged:
            went = True                     # it went while answering
        if went:
            self._await_departure(marked)   # the timer, then the old document goes
            self.settle()
        return bool(went)

    def navigate(self, url):
        """Open `url` in this tab, as typing it in the address bar would."""
        marked = self._mark_document()
        try:
            self.run("navigate", url)
        except PageChanged:
            pass
        self._await_departure(marked)
        self.settle()

    def _mark_document(self):
        """Put the page's change counter on the current document, so its going shows."""
        try:
            self.run("watch")
            return True
        except (PageChanged, TypeError):
            return False

    def _await_departure(self, marked, cap=0.2):
        """Wait until the old document is gone, at most `cap` seconds.

        A navigation starts on a timer, so settle() run at once would find the old page
        complete and quiet. The old document is gone when it stops answering, is not
        "complete", or a fresh one has no counter. Without a mark, or if it never goes
        (an in-page change), this takes the whole cap, as the fixed pause did.
        """
        if not marked:
            timing.sleep(cap)
            return
        with timing.timed("waiting on purpose"):
            end = time.monotonic() + cap
            while time.monotonic() < end:
                try:
                    ready, count = self.run("pulse")
                except (PageChanged, TypeError):
                    return
                if ready != "complete" or count == -1:
                    return
                time.sleep(min(0.01, max(end - time.monotonic(), 0)))

    def holds(self, phrases):
        """Which of `phrases` the page holds anywhere, in view or not."""
        return self.run("holds", list(phrases)) or []

    def observe(self, attempts=10):
        """The page as observe.js reads it, plus its fingerprint."""
        with timing.timed("observe"):
            return self._observe(attempts)

    def _observe(self, attempts):
        if getattr(self, "dialog", None) and self.dialog():
            return self.dialog_state(getattr(self, "_last_state", None))
        for attempt in range(attempts):
            try:
                state = self.run("observe")
            except PageChanged:
                state = None
            if state is not None:
                state["fingerprint"] = fingerprint(state)
                self._last_state = state
                return state
            time.sleep(0.05)
        raise PageChanged("the page did not settle long enough to be read")

    def settle(self, quiet=0.15, cap=1.5, load_cap=10.0):
        """Wait until the DOM has stopped changing for `quiet` seconds.

        Bounded: at most `cap` once the document is loaded — an animation or a
        clock never goes quiet — and `load_cap` while a new one is loading.
        Timed from here, not from inside the page, so a background tab's
        throttled timers cannot stretch it. Returns the seconds it took.
        """
        with timing.timed("settle"):
            return self._settle(quiet, cap, load_cap)

    def _settle(self, quiet, cap, load_cap):
        start = time.monotonic()
        if getattr(self, "dialog", None) and self.dialog():
            return 0.0                      # nothing moves under the page's own dialog
        last, since = None, start
        while True:
            now = time.monotonic()
            try:
                ready, count = self.run("pulse")
            except (PageChanged, TypeError):
                ready, count = None, None
            if ready != "complete":
                if now - start > load_cap:
                    return now - start
                last, since = None, now
            else:
                if count == -1:
                    count = self.run("watch")
                if count != last:
                    last, since = count, now
                elif now - since >= quiet:
                    return now - start
                if now - start > cap:
                    return now - start
            time.sleep(0.03)

    def _wait_loaded(self, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if self.run("loaded") == "complete":
                    return
            except PageChanged:
                pass
            time.sleep(0.03)

    def screen_box(self, control):
        """(left, top, right, bottom) of `control` on screen, or None."""
        if control.get("frame"):
            return None                     # in a cross-origin frame's own document
        r = self.run("box", control["id"])
        if not r:
            return None
        from .tab import css_on_screen
        hwnd = self._window()
        at = css_on_screen(hwnd, *self.run("viewport")) if hwnd else None
        if at is None:
            return None
        left, top, scale = at
        x, y, w, h = r
        return (round(left + x * scale), round(top + y * scale),
                round(left + (x + w) * scale), round(top + (y + h) * scale))

    def browser_popup(self):
        """(hwnd, name) of a menu or dialog the browser opened over this page, or None."""
        from .tab import browser_popup
        try:
            return browser_popup(self._window())
        except (PageChanged, OSError):
            return None

    def _window(self):
        """The browser window showing this page, found by its title."""
        from .tab import browser_window, user32
        hwnd = getattr(self, "_hwnd", None)
        if not (hwnd and user32.IsWindow(hwnd)):
            hwnd = self._hwnd = browser_window(self.run("title") or "")
        return hwnd

    def title(self):
        return self.run("title")

    def site(self):
        """What memory files this page's lessons under: its host."""
        from .._shared import site_key
        try:
            return site_key(self.run("href"))
        except PageChanged:
            return ""


class Page(Dom):
    # Clicks and keys go to the page over CDP, never through the OS: the person
    # using the machine meanwhile does not collide with them (Run.person_active).
    os_input = False
    # The browser is the person's own (everyday): only tabs this Page opened, or that one of them
    # opened, are followed and closed; the person's tabs are left exactly as they are.
    shared = False
    gives_files = True              # upload() works: a file goes to an input without a file dialog

    def __init__(self, cdp, url, visible=True, size=(1120, 780), load_timeout=15, shared=False):
        """Open `url` in a new tab.

        `visible`: the tab is brought to the front and the page fills the
        window, so the person watches the tab the agent is working in. A first
        version worked in a background tab while the person looked at another.
        Otherwise it stays in the background at a fixed `size`, for headless tests.
        """
        stop.refuse()
        self.cdp = cdp
        self.visible, self.size, self.shared = visible, size, shared
        self.tabs = self._page_targets()
        self.opened = []            # every tab this Page owns, closed with it
        self.worked = []            # every tab the run has worked in, in order
        self.frames = {}            # a cross-origin frame's id -> its CDP session
        target = cdp.call("Target.createTarget", url="about:blank", background=not visible)["targetId"]
        try:
            self._attach(target)
            self.call("Page.navigate", url=url)
            self._wait_loaded(load_timeout)
            self.settle()
        except stop.ControlStopped:         # the run never gets this Page, so nobody else would close its tab
            self.opened = [target]
            self.close()
            raise

    @classmethod
    def existing(cls, cdp, target, visible=True):
        """The tab `target`, already open: the person's own, so never closed by close()."""
        page = cls.__new__(cls)
        page.cdp, page.visible, page.size = cdp, visible, (1120, 780)
        page.tabs = page._page_targets()
        page.opened, page.worked, page.frames = [], [], {}
        page._attach(target, own=False)
        page.settle()
        return page

    def _page_targets(self):
        return {t["targetId"] for t in self.cdp.call("Target.getTargets")["targetInfos"]
                if t["type"] == "page"}

    def _attach(self, target, own=True):
        """Go to work in tab `target`. All of it or nothing: whoever calls asks about Control's stop just before, and from here on it
        is not asked, else a tab would be left attached whose dialogs are not heard."""
        if getattr(self, "session", None):
            try:
                self.cdp.call("Target.detachFromTarget", sessionId=self.session)
            except CDPError:
                pass                        # its tab is gone
        self.target = target
        if own and target not in self.opened:
            self.opened.append(target)
        if target not in self.worked:
            self.worked.append(target)
        self.tabs.add(target)
        self.session = self.cdp.call("Target.attachToTarget", targetId=target,
                                     flatten=True)["sessionId"]
        if self.visible:
            self.cdp.call("Target.activateTarget", targetId=target)
            self._send("Page.bringToFront")
        else:
            if getattr(self.cdp, "windowless", False):
                # Behind the browser's empty first tab Chrome draws this one about once a second, and input and
                # pictures wait for that: 950 ms a fill, 3 ms in front (23 Dec).
                self.cdp.call("Target.activateTarget", targetId=target)
            self._send("Emulation.setDeviceMetricsOverride", width=self.size[0],
                      height=self.size[1], deviceScaleFactor=1, mobile=False)
        # Focus and blur events still arrive when the window is not in front,
        # so a page that waits for focus behaves as it would for a person.
        self._send("Emulation.setFocusEmulationEnabled", enabled=True)
        # Page events on: a dialog the page opens is then heard (cdp.DialogOpen).
        self._send("Page.enable")
        self._pointer_install()

    def follow_new_tab(self):
        """Move to a tab the page just opened, as a person's browser would. True if it did.

        A target="_blank" link opens a new tab and takes the focus; from then on
        the page to read is that one. Any page target that was not there before
        is taken as it: a link opened with noopener has no opener to match on.
        """
        new = self._page_targets() - self.tabs
        if not new:
            return False
        rows = {t["targetId"]: t for t in self.cdp.call("Target.getTargets")["targetInfos"]}
        mine = set(self.opened) | {self.target}
        if getattr(self, "shared", False):
            # The person's own browser (everyday): a tab they opened meanwhile has no opener of
            # ours. It is never followed, so never owned, so never closed (gaps item 3).
            self.tabs |= {t for t in new if rows.get(t, {}).get("openerId") not in mine}
            new = {t for t in new if rows.get(t, {}).get("openerId") in mine}
            if not new:
                return False
        new = sorted(new, key=lambda t: rows.get(t, {}).get("openerId") != self.target)
        stop.refuse()
        self._attach(new[0])
        self._wait_loaded(15)
        self.settle()
        return True

    # ------------------------------------------------ cross-origin frames
    # browser-use's cross_origin_iframes. A frame from another site (a payment
    # form, a sign-in) is a document observe.js cannot reach from the page. Over
    # CDP it is a target of its own: attached, read with the same script, and
    # its controls placed where its frame is on the page. A click goes to the
    # page at that point, and Chrome gives it to the frame.

    def observe(self, attempts=10):
        state = super().observe(attempts)
        with timing.timed("observe"):
            frames = self._cross_origin_frames(state)
        if frames:
            state["fingerprint"] = fingerprint(state)
        return state

    def _cross_origin_frames(self, state):
        """Add each cross-origin frame's controls and text to `state`. True if any."""
        try:
            iframes = [t for t in self.cdp.call("Target.getTargets")["targetInfos"]
                       if t["type"] == "iframe"]
        except CDPError:
            return False
        # Each names the frame it is in: this page's, and frames within those.
        children, ours = [], {self.target}
        for _ in range(4):
            more = [t["targetId"] for t in iframes
                    if t.get("parentId") in ours and t["targetId"] not in ours]
            if not more:
                break
            children += more
            ours |= set(more)
        self.frames = {f: s for f, s in self.frames.items() if f in children}
        read = []
        for frame in children:
            try:
                inner, _place = self._frame_run(frame, "observe"), self._frame_origin(frame)
            except (CDPError, PageChanged, KeyError, TypeError, TimeoutError):
                continue            # a frame that does not answer (bing.com's ads, live 27 Sept)
            read.append((frame, inner))
        return self._add_frames(state, read, self._frame_numbers())

    def _frame_numbers(self):
        """{frame: its number}, from 1 in the order first read and never given again: its ids stay the same."""
        return self.__dict__.setdefault("_numbered", {})

    @staticmethod
    def _add_frames(state, read, numbers):
        """[(frame, what observe read in it)] into `state`, under ids of their own. True if any."""
        added = False
        for frame, inner in read:
            if not inner:
                continue
            first = FRAME_IDS * numbers.setdefault(frame, len(numbers) + 1)
            named = lambda row: {**row, "id": first + row["id"], "own_id": row["id"], "frame": frame}
            inner["controls"] = [named(c) for c in inner["controls"]]
            for c in inner["controls"]:
                c.pop("covered_by", None)
            state["controls"] += inner["controls"]
            if inner.get("uploads"):            # shown, but out of upload()'s reach
                state["uploads"] = [*(state.get("uploads") or ()), *map(named, inner["uploads"])]
            if inner.get("text"):
                state["text"] = (state["text"] + "\n" + inner["text"]).strip()[:4000]
            added = True
        return added

    def _frame_session(self, frame):
        if frame not in self.frames:
            self.frames[frame] = self.cdp.call("Target.attachToTarget", targetId=frame, flatten=True,
                                               timeout=_limit("browser.frame_timeout"))["sessionId"]
        return self.frames[frame]

    def _frame_run(self, frame, fn, arg=None):
        """SCRIPTS[fn](arg) in a cross-origin frame's own document."""
        return self.frame_evaluate(frame, f"({SCRIPTS[fn]})({json.dumps(arg)})")

    def frame_evaluate(self, frame, expression):
        stop.refuse()
        r = self.cdp.call("Runtime.evaluate", session=self._frame_session(frame), timeout=_limit("browser.frame_timeout"),
                          expression=expression, returnByValue=True)
        if r.get("exceptionDetails"):
            raise PageChanged("the frame threw")
        return r.get("result", {}).get("value")

    def _frame_origin(self, frame):
        """Where the frame's own (0, 0) is on the page, in CSS pixels."""
        owner = self.call("DOM.getFrameOwner", frameId=frame)
        quad = self.call("DOM.getBoxModel", backendNodeId=owner["backendNodeId"])["model"]["content"]
        return quad[0], quad[1]

    def _act_in_frame(self, control, text, option):
        """Page.act for a control in a cross-origin frame: checked and scrolled
        in the frame, the frame scrolled into the page's view, then a click at
        the page's point for it."""
        frame = control["frame"]
        a = {"id": own_id(control), "kind": control["kind"], "guard": control["guard"]}
        if control["kind"] == "select":
            a["value"] = option["value"]
        if control["kind"] == "fill" and control.get("format") and text is not None:
            a.update(set=True, text=text)
        try:
            owner = self.call("DOM.getFrameOwner", frameId=frame)
            self.call("DOM.scrollIntoViewIfNeeded", backendNodeId=owner["backendNodeId"])
            detail = self._frame_run(frame, "act", a)
            ox, oy = self._frame_origin(frame)
        except (CDPError, KeyError):
            return False, {"why": "gone"}
        if not detail or not detail.get("ok"):
            return False, detail or {"why": "gone"}
        if control["kind"] == "select" or a.get("set"):
            return True, detail
        x, y = detail["x"] + ox, detail["y"] + oy
        if self.run("covers_frame", [x, y]):
            return False, {"why": "covered", "by": "something in front of its frame"}
        self._pointer("type" if control["kind"] == "fill" and text is not None else "click", x, y, wait=True)
        try:
            for kind in ("mousePressed", "mouseReleased"):
                self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        except PageChanged:
            if self.dialog():               # the click opened the page's own dialog: it worked
                return True, {"dialog": self.dialog().get("message", "")}
            raise
        if control["kind"] == "fill" and text is not None:
            self.call("Input.dispatchKeyEvent", type="keyDown", key="a", code="KeyA",
                      modifiers=2, commands=["selectAll"])
            self.call("Input.dispatchKeyEvent", type="keyUp", key="a", code="KeyA", modifiers=2)
            self.call("Input.insertText", text=text)
            detail["value"] = self._frame_run(frame, "value", a["id"])
        return True, detail

    def open_tabs(self, every=False):
        """The tabs this run has worked in and that are still open, in order:
        [{"id", "title", "url", "here", "ours"}]. The person's other tabs are
        never listed: a run has no business in their mail. every=True (policy.toml
        [approval] foreign_tabs = "allow", free-mode.md): every tab of the browser."""
        rows = {t["targetId"]: t for t in self.cdp.call("Target.getTargets")["targetInfos"]
                if t["type"] == "page"}
        order = list(self.worked) + ([t for t in rows if t not in self.worked] if every else [])
        return [{"id": t, "title": rows[t]["title"], "url": rows[t]["url"],
                 "here": t == self.target, "ours": t in self.opened}
                for t in order if t in rows]

    def switch_tab(self, target, every=False):
        """Work in another tab of this run's (any tab, with every=True)."""
        stop.refuse()
        if target not in {t["id"] for t in self.open_tabs(every)}:
            return False
        stop.refuse()
        self._attach(target, own=False)
        # Tabs opened since this page was last worked in (by a later plan
        # step) are not ones its next click opens (live, 8 Oct: the hdmi cable
        # tab was followed as if a click on the usb c hub results opened it).
        self.tabs |= self._page_targets()
        self.settle()
        return True

    def close_tab(self, every=False):
        """Close the tab worked in now, if this run opened it (any tab, with every=True), and
        go on in the tab before it. False for the person's own tab, or the only one."""
        tabs = self.open_tabs(every)
        rest = [t for t in tabs if not t["here"]]
        if not rest or (self.target not in self.opened and not every):
            return False
        stop.refuse()
        closing = self.target
        self.cdp.call("Target.closeTarget", targetId=closing)
        if closing in self.opened:
            self.opened.remove(closing)
        if closing in self.worked:
            self.worked.remove(closing)
        self.session = None                 # its session went with it
        self._attach(rest[-1]["id"], own=False)
        self.settle()
        return True

    def call(self, method, **params):
        if self.dialog() and method.startswith(("Runtime.", "Input.", "DOM.")):
            # The page is stopped under its own dialog: nothing runs in it until answered.
            raise PageChanged("the page's own dialog is open")
        if params.get("type") not in ("keyUp", "mouseReleased"):        # what is held is let go also while Control is stopped
            stop.refuse()
        return self._send(method, **params)

    def _send(self, method, **params):
        try:
            return self.cdp.call(method, session=self.session, **params)
        except DialogOpen as e:
            raise PageChanged(f"the page opened its own dialog: {e}") from None
        except TimeoutError as e:
            # A page that does not answer (loading, or held back by the browser
            # behind a locked screen) is read again, never the end of the run
            # (live, 8 Oct: amazon.in's search, the run ended in a traceback).
            raise PageChanged(f"the page did not answer: {e}") from None

    def dialog(self):
        """The page's own open dialog: {"type", "message", "defaultPrompt"}, or None."""
        return getattr(self.cdp, "dialogs", {}).get(getattr(self, "session", None))

    def dialog_state(self, last):
        """The page as a person sees it under its own dialog: only the dialog's
        buttons (and a prompt's text box), inside a layer named for it."""
        d = self.dialog()
        layer = f"the page's own {d.get('type', 'dialog')}: {d.get('message', '')[:120]}"
        row = lambda i, kind, role, label: {"id": i, "kind": kind, "role": role, "label": label,
                                            "guard": "dialog", "where": "in view", "inside": layer,
                                            "dialog": True}
        controls = []
        if d.get("type") == "prompt":
            controls.append({**row("dialog:text", "fill", "textbox", "The dialog's answer"),
                             "value": getattr(self, "_dialog_text", "")})
        controls.append(row("dialog:ok", "click", "button", "OK"))
        if d.get("type") in ("confirm", "prompt", "beforeunload"):
            controls.append(row("dialog:cancel", "click", "button", "Cancel"))
        state = {**(last or {}), "controls": controls, "scrollables": [], "blocks": {},
                 "text": f"The page shows its own {d.get('type', 'dialog')} box: {d.get('message', '')}"}
        state["fingerprint"] = fingerprint(state)
        return state

    def answer_dialog(self, control, text=None):
        """OK or Cancel on the page's own dialog; `text` into a prompt's box first."""
        if control["id"] == "dialog:text":
            self._dialog_text = text or ""
            return True, {"value": self._dialog_text}
        accept = control["id"] == "dialog:ok"
        stop.refuse()
        try:
            self.cdp.call("Page.handleJavaScriptDialog", session=self.session, accept=accept,
                          promptText=getattr(self, "_dialog_text", ""))
        except CDPError as e:
            return False, {"why": str(e)}
        self.cdp.dialogs.pop(self.session, None)
        self._dialog_text = ""
        return True, {}

    def evaluate(self, expression, await_promise=False):
        try:
            r = self.call("Runtime.evaluate", expression=expression, returnByValue=True,
                          awaitPromise=await_promise)
        except CDPError as e:
            raise PageChanged(str(e)) from None
        if r.get("exceptionDetails"):
            detail = r["exceptionDetails"].get("exception", {}).get("description") \
                or r["exceptionDetails"].get("text")
            raise PageChanged(f"the page threw: {detail}")
        return r.get("result", {}).get("value")

    def run(self, fn, arg=None):
        return self.evaluate(f"({SCRIPTS[fn]})({json.dumps(arg)})")

    def act(self, control, text=None, option=None, sure=None):
        """One input on one observed control. Returns (ok, detail).

        Nothing is sent to the page when the check fails: `detail["why"]` says
        why — "covered" (with `by`), "changed", "gone", "disabled or hidden".
        `sure`: asked last, after the click and right before the text goes in; when it
        says no, nothing is typed ("form changed").
        """
        if control.get("dialog"):
            return self.answer_dialog(control, text)
        if control.get("frame"):
            return self._act_in_frame(control, text, option)
        a = {"id": control["id"], "kind": control["kind"], "guard": control["guard"]}
        if control["kind"] == "select":
            a["value"] = option["value"]
        if control["kind"] == "fill" and control.get("format") and text is not None:
            a.update(set=True, text=text)
        if a.get("set") and sure is not None and not sure():
            return False, {"why": "form changed"}
        self._pointer_at(control, {"select": "select"}.get(control["kind"])
                         or ("type" if control["kind"] == "fill" and text is not None else "click"))
        detail = self.run("act", a)
        if not detail or not detail.get("ok"):
            return False, detail or {"why": "gone"}
        if control["kind"] == "select" or a.get("set"):
            return True, detail
        x, y = detail["x"], detail["y"]
        # The pointer goes there first, as a person's does: a menu or a tip a
        # hover revealed sees it arrive and stays open for the press.
        self.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        try:
            for kind in ("mousePressed", "mouseReleased"):
                self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        except PageChanged:
            if self.dialog():               # the click opened the page's own dialog: it worked
                return True, {"dialog": self.dialog().get("message", "")}
            raise
        if control["kind"] == "fill" and text is not None:
            # Replace what is there: select all, then insert. Ctrl+A with the
            # browser's own selectAll command, which works whatever the page
            # does with the key.
            self.call("Input.dispatchKeyEvent", type="keyDown", key="a", code="KeyA",
                      modifiers=2, commands=["selectAll"])
            self.call("Input.dispatchKeyEvent", type="keyUp", key="a", code="KeyA", modifiers=2)
            if sure is not None and not sure():
                return False, {"why": "form changed"}
            if text:
                self.call("Input.insertText", text=text)
            else:                           # emptied: what a field held before was nothing
                for kind in ("keyDown", "keyUp"):
                    self.call("Input.dispatchKeyEvent", type=kind, key="Delete", code="Delete",
                              windowsVirtualKeyCode=46)
            detail["value"] = self.run("value", control["id"])
        return True, detail

    def fill_many(self, pairs):
        """Several plain fields of the top page in one call: [(control, text)] -> [(ok, detail)].
        The value is set as the page's own setter would and input/change fired; a field that is
        in a frame, or that does not keep the text, comes back not ok for the caller to type."""
        items = [{"id": c["id"], "guard": c["guard"], "text": text} for c, text in pairs]
        if pairs:
            self._pointer_at(pairs[-1][0], "type")
        return self._filled(pairs, self.run("fill_many", items) or [])

    @staticmethod
    def _filled(pairs, out):
        """The page's answers to fill_many, one for each of `pairs`."""
        return [(bool(d.get("ok")) and d.get("value") == text, d) for d, (_, text) in zip(out, pairs)] + [(False, {"why": "gone"})] * (len(pairs) - len(out))

    def gesture(self, control, how, to=None):
        """A double-click, a hover, or a drag onto `to`, as mouse events at the
        controls' centres, checked first as act() checks a click."""
        a = {"id": control["id"], "guard": control["guard"], "how": how,
             "to": to and {"id": to["id"], "guard": to["guard"]}}
        self._pointer_at(control, {"hover": "hover", "drag": "drag"}.get(how, "click"), gesture=True)
        detail = self.run("gesture", a)
        if not detail or not detail.get("ok") or detail.get("dropped"):
            return bool(detail and detail.get("ok")), detail or {"why": "gone"}
        x, y = detail["x"], detail["y"]
        mouse = lambda kind, px, py, **k: self.call("Input.dispatchMouseEvent", type=kind, x=px, y=py, **k)

        def let_go(at, **k):
            with contextlib.suppress(Exception):    # never waited for long: a page that stalls gets it when it goes on
                mouse("mouseReleased", *at, timeout=3, **k)

        def press(**k):
            try:
                mouse("mousePressed", x, y, **k)
            except stop.ControlStopped:
                raise                               # it was not sent
            except Exception:
                let_go((x, y), **k)                 # it may have been
                raise
        mouse("mouseMoved", x, y)
        if how in ("double", "triple"):
            for n in range(1, 3 if how == "double" else 4):
                press(button="left", clickCount=n)
                mouse("mouseReleased", x, y, button="left", clickCount=n)
        elif how == "right":
            press(button="right", clickCount=1)
            mouse("mouseReleased", x, y, button="right", clickCount=1)
        elif how in ("ctrl", "shift"):
            # A click with a key held: CDP's modifiers, 2 Ctrl and 8 Shift.
            held = {"ctrl": 2, "shift": 8}[how]
            press(button="left", clickCount=1, modifiers=held)
            mouse("mouseReleased", x, y, button="left", clickCount=1, modifiers=held)
        elif how == "drag":
            press(button="left", clickCount=1)
            x2, y2 = detail["x2"], detail["y2"]
            at = x, y
            try:
                for n in range(1, 6):       # a hand's path, not a jump
                    to_x, to_y = x + (x2 - x) * n / 5, y + (y2 - y) * n / 5
                    mouse("mouseMoved", to_x, to_y, button="left", buttons=1)
                    at = to_x, to_y
                stop.refuse()
            except BaseException:           # let go where it is: at its end the drag would still be made
                let_go(at, button="left", clickCount=1)
                raise
            mouse("mouseReleased", x2, y2, button="left", clickCount=1)
        return True, detail

    def scroll_in(self, panel, way="down"):
        """Scroll one panel (state["scrollables"]) and not the page: "down", "up",
        or "end", straight to its last line. True if it moved."""
        self._pointer("scroll", way=way)
        return bool(self.run("scroll_in", [int(panel), way]))

    def upload(self, upload_id, paths):
        """Give the files at `paths` to the file input observed as `upload_id`,
        as a person picking them in the file dialog would. Returns (ok, detail). detail["held"]: they were
        given, and the input holds that now: often nothing, when the page takes a file and empties it."""
        try:
            node = self.call("Runtime.evaluate", returnByValue=False,
                             expression=f"window.__cuse && window.__cuse.nodes.get({int(upload_id)})")
            object_id = node.get("result", {}).get("objectId")
            if not object_id:
                return False, {"why": "gone"}
            self.call("DOM.setFileInputFiles", files=[str(p) for p in paths], objectId=object_id)
        except CDPError as e:
            return False, {"why": str(e)}
        except PageChanged:
            if not self.dialog():
                raise
            return True, {"files": None}        # its change handler opened the page's own dialog
        # Chrome fires the input's change event itself, as for a person's pick.
        try:
            held = self.run("uploaded", upload_id) or []
        except PageChanged:                     # given, and the page went on by itself: never given twice
            return True, {"files": None}
        if held != [Path(p).name for p in paths]:
            return False, {"why": f"the input holds {held!r}", "held": held}
        return True, {"files": held}

    def key(self, name):
        self._pointer("key")
        key, code, text = KEYS[name]
        down = dict(type="keyDown", key=key, code=key, windowsVirtualKeyCode=code)
        if text:
            down["text"] = text
        self.call("Input.dispatchKeyEvent", **down)
        self.call("Input.dispatchKeyEvent", type="keyUp", key=key, code=key,
                  windowsVirtualKeyCode=code)

    def shortcut(self, keys):
        """A key or shortcut ("ctrl+s", "down") to the page, as Puppeteer's
        keyboard.press sends it: only the page gets it, never the browser, so
        Ctrl+W closes no tab here."""
        *mods, name = keys.split("+")
        key, code, vk = cdp_key(name)
        self._pointer("key")
        bits = sum(MODIFIER_BITS[m] for m in mods)
        text = {"enter": "\r", "space": " "}.get(name, key if len(key) == 1 else "")
        text = "" if {"ctrl", "alt"} & set(mods) else text.upper() if "shift" in mods else text
        down = dict(type="keyDown" if text else "rawKeyDown", key=key, code=code,
                    windowsVirtualKeyCode=vk, modifiers=bits)
        if text:
            down["text"] = text
        self.call("Input.dispatchKeyEvent", **down)
        self.call("Input.dispatchKeyEvent", type="keyUp", key=key, code=code,
                  windowsVirtualKeyCode=vk, modifiers=bits)

    def scroll(self, direction):
        self._pointer("scroll", way=direction)
        self.run("scroll", direction)

    def screenshot(self):
        with self.pointer_hidden():
            return base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"])

    # ------------------------------------------------------------ the pointer
    # docs/designs/live-view.md, B. Display only: pointer.js runs in an isolated world the
    # page's scripts cannot reach, is told where the next input goes, and is never read
    # back. Every failure here is silent and the input goes on exactly as without it.

    pointer = None          # "on" or "fast" while drawn; None (off) otherwise
    step = ""               # the words in its pill: the step under way

    def set_pointer(self, mode):
        """Draw the pointer in this (visible) tab and the tabs it moves to: "on", "fast" or off."""
        self.pointer = mode if mode in POINTER_GLIDE and self.visible else None
        self._pointer_install()
        self._pointer("step")

    def point_step(self, words):
        """The pill's words for the step under way (page-derived names already quoted)."""
        self.step = str(words or "")[:60]
        self._pointer("step")

    def _pointer_install(self):
        """pointer.js on every new document of this tab, in its own world."""
        if not self.pointer:
            return
        try:
            self.cdp.call("Page.addScriptToEvaluateOnNewDocument", session=self.session,
                          source=POINTER, worldName=POINTER_WORLD, timeout=_limit("browser.pointer_cap"))
        except Exception:
            pass

    def _pointer_eval(self, call, timeout, await_promise=False):
        """`call` in the pointer's world of the top document; pointer.js is evaluated again
        first, which keeps the instance there or makes it anew (a document it missed)."""
        if getattr(self, "_pointer_frame", (None,))[0] != self.session:
            tree = self.cdp.call("Page.getFrameTree", session=self.session, timeout=timeout)
            self._pointer_frame = (self.session, tree["frameTree"]["frame"]["id"])
        world = self.cdp.call("Page.createIsolatedWorld", session=self.session, timeout=timeout,
                              frameId=self._pointer_frame[1], worldName=POINTER_WORLD)
        self.cdp.call("Runtime.evaluate", session=self.session, timeout=timeout,
                      contextId=world["executionContextId"], expression=f"{POINTER}\n;{call}",
                      awaitPromise=await_promise, returnByValue=False, silent=True)

    def _pointer(self, kind, x=None, y=None, wait=False, **more):
        """Show one move of the pointer; with `wait`, until its glide ends (at most
        browser.pointer_cap in all, the call included). Returns nothing: nothing is read back."""
        if not self.pointer or not getattr(self, "session", None) or self.dialog():
            return
        start = time.monotonic()
        glide = POINTER_GLIDE[self.pointer]
        a = {"kind": kind, "step": self.step, "glide": round(glide * 1000), **more}
        if x is not None and y is not None:
            a.update(x=x, y=y)
        try:
            self._pointer_eval(f"globalThis.__cusePointer.show({json.dumps(a)})", _limit("browser.pointer_cap"))
        except Exception:
            return
        if wait:
            pause = min(glide, _limit("browser.pointer_cap")) - (time.monotonic() - start)
            if pause > 0:
                time.sleep(pause)

    def _pointer_at(self, control, kind, gesture=False):
        """The pointer to `control`, checked and scrolled as the input then finds it."""
        if not self.pointer:
            return
        try:
            at = self.evaluate(f"({AIM})({json.dumps({'id': control['id'], 'guard': control['guard'], 'gesture': gesture})})")
        except Exception:
            return
        if at:
            self._pointer(kind, at[0], at[1], wait=True)

    @contextlib.contextmanager
    def pointer_hidden(self):
        """The pointer out of sight for a screenshot taken for the model or the checker."""
        hid = False
        if self.pointer and getattr(self, "session", None) and not self.dialog():
            try:
                self._pointer_eval("globalThis.__cusePointer.hide()", _limit("browser.pointer_cap"), await_promise=True)
                hid = True
            except Exception:
                pass
        try:
            yield
        finally:
            if hid:
                try:
                    self._pointer_eval("globalThis.__cusePointer.unhide()", _limit("browser.pointer_cap"))
                except Exception:
                    pass

    browser = "chrome"              # "msedge" for a tab of the person's Edge

    # A window this run opened, as the engine's SWITCH_WINDOW and CLOSE_WINDOW see it.
    def is_open(self):
        try:
            return self.target in self._page_targets()
        except CDPError:
            return False

    def show(self):
        stop.refuse()
        self.cdp.call("Target.activateTarget", targetId=self.target)
        self.call("Page.bringToFront")

    def close_window(self):
        """Close the tabs this Page opened; the person's own tab stays."""
        if not self.opened:
            return False
        self.close()
        return True

    def app(self):
        return self.browser

    def close(self, keep=None):
        """Close every tab this Page opened or followed, and nothing else;
        `keep`: one of them left open (the page a run ends on, for the person)."""
        for target in self.opened:
            if target == keep:
                continue
            try:
                self.cdp.call("Target.closeTarget", targetId=target)
            except Exception:
                pass                        # already closed by the page itself
        self.opened = [target] if keep in self.opened else []
